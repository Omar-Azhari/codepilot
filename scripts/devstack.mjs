#!/usr/bin/env node
/**
 * Local development orchestration for machines without Docker.
 *
 *   node scripts/devstack.mjs setup         install Python + Node dependencies
 *   node scripts/devstack.mjs db:start      start PostgreSQL 18 from the embedded-postgres binaries
 *   node scripts/devstack.mjs db:stop
 *   node scripts/devstack.mjs dev           db + Redis-protocol server + migrate + seed + api + worker + web
 *   node scripts/devstack.mjs reset         drop demo data, migrate, reseed
 *   node scripts/devstack.mjs test-backend  run pytest against a real local PostgreSQL
 *   node scripts/devstack.mjs eval          run the evaluation corpus
 *
 * Docker users do not need this file: `docker compose up --build` runs the same processes.
 */
import { spawn, spawnSync } from 'node:child_process';
import { existsSync, mkdirSync, writeFileSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const dataDir = path.join(root, '.devdata');
const pgDir = path.join(dataDir, 'pg');
const PG_PORT = Number(process.env.CODEPILOT_PG_PORT ?? 55442);
const REDIS_PORT = Number(process.env.CODEPILOT_REDIS_PORT ?? 56389);
const API_PORT = Number(process.env.CODEPILOT_API_PORT ?? 8040);
const WEB_PORT = Number(process.env.CODEPILOT_WEB_PORT ?? 3040);
const isWin = os.platform() === 'win32';
const venvPython = path.join(root, 'backend', '.venv', isWin ? 'Scripts/python.exe' : 'bin/python');
const DB_URL = `postgresql+psycopg://codepilot:codepilot@127.0.0.1:${PG_PORT}/codepilot`;
const TEST_DB_URL = `postgresql+psycopg://codepilot:codepilot@127.0.0.1:${PG_PORT}/codepilot_test`;

function log(msg) {
  process.stdout.write(`[devstack] ${msg}\n`);
}

function run(cmd, args, opts = {}) {
  const res = spawnSync(cmd, args, { stdio: 'inherit', cwd: root, shell: false, ...opts });
  if (res.status !== 0) {
    throw new Error(`${path.basename(cmd)} ${args.join(' ')} exited with ${res.status}`);
  }
  return res;
}

async function pgBinaries() {
  const platform = os.platform();
  const arch = os.arch();
  const name = {
    'win32-x64': '@embedded-postgres/windows-x64',
    'linux-x64': '@embedded-postgres/linux-x64',
    'linux-arm64': '@embedded-postgres/linux-arm64',
    'darwin-arm64': '@embedded-postgres/darwin-arm64',
    'darwin-x64': '@embedded-postgres/darwin-x64',
  }[`${platform}-${arch}`];
  if (!name) throw new Error(`No embedded PostgreSQL build for ${platform}-${arch}; use Docker or set CODEPILOT_DATABASE_URL`);
  return import(name);
}

function pythonEnv(extra = {}) {
  return {
    ...process.env,
    CODEPILOT_DATABASE_URL: process.env.CODEPILOT_DATABASE_URL ?? DB_URL,
    PYTHONUNBUFFERED: '1',
    PYTHONPATH: path.join(root, 'backend'),
    ...extra,
  };
}

function py(args, extraEnv = {}) {
  if (!existsSync(venvPython)) throw new Error('backend/.venv missing; run `npm run setup` first');
  return run(venvPython, args, { env: pythonEnv(extraEnv), cwd: path.join(root, 'backend') });
}

function pgRunning(bins) {
  if (!existsSync(path.join(pgDir, 'PG_VERSION'))) return false;
  const res = spawnSync(bins.pg_ctl, ['status', '-D', pgDir], { encoding: 'utf8' });
  return res.status === 0;
}

async function dbStart() {
  if (process.env.CODEPILOT_DATABASE_URL) {
    log('CODEPILOT_DATABASE_URL is set; using that database instead of the embedded one');
    return;
  }
  const bins = await pgBinaries();
  mkdirSync(dataDir, { recursive: true });
  if (!existsSync(path.join(pgDir, 'PG_VERSION'))) {
    log(`initialising PostgreSQL cluster in ${path.relative(root, pgDir)}`);
    const pwfile = path.join(dataDir, 'pwfile');
    writeFileSync(pwfile, 'codepilot\n');
    run(bins.initdb, ['-D', pgDir, '-U', 'codepilot', `--pwfile=${pwfile}`, '--auth=scram-sha-256', '--encoding=UTF8', '--locale=C']);
  }
  if (pgRunning(bins)) {
    log(`PostgreSQL already running on 127.0.0.1:${PG_PORT}`);
  } else {
    log(`starting PostgreSQL on 127.0.0.1:${PG_PORT}`);
    // stdio must not be inherited: the postmaster would keep the parent's pipes open.
    run(bins.pg_ctl, ['start', '-D', pgDir, '-w', '-l', path.join(dataDir, 'postgres.log'), '-o', `-p ${PG_PORT} -c listen_addresses=127.0.0.1`], { stdio: 'ignore' });
  }
  py(['-m', 'codepilot.cli', 'ensure-databases', 'codepilot', 'codepilot_test']);
}

async function dbStop() {
  const bins = await pgBinaries();
  if (pgRunning(bins)) {
    run(bins.pg_ctl, ['stop', '-D', pgDir, '-m', 'fast', '-w']);
    log('PostgreSQL stopped');
  } else {
    log('PostgreSQL is not running');
  }
}

function setup() {
  const sysPython = process.env.PYTHON ?? (isWin ? 'python' : 'python3');
  if (!existsSync(venvPython)) {
    log('creating backend/.venv');
    run(sysPython, ['-m', 'venv', path.join(root, 'backend', '.venv')]);
  }
  run(venvPython, ['-m', 'pip', 'install', '--disable-pip-version-check', '-q', '-r', 'requirements.lock'], { cwd: path.join(root, 'backend') });
  run(venvPython, ['-m', 'pip', 'install', '--disable-pip-version-check', '-q', '--no-deps', '-e', '.'], { cwd: path.join(root, 'backend') });
  const npm = isWin ? 'npm.cmd' : 'npm';
  run(npm, ['ci', '--no-audit', '--no-fund'], { cwd: path.join(root, 'parser'), shell: isWin });
  run(npm, ['ci', '--no-audit', '--no-fund'], { cwd: path.join(root, 'frontend'), shell: isWin });
  log('setup complete');
}

/** Long-running children with prefixed output; Ctrl+C stops all of them. */
function supervise(procs) {
  const children = [];
  let stopping = false;
  const stopAll = async (code = 0) => {
    if (stopping) return;
    stopping = true;
    log('stopping…');
    for (const c of children) {
      if (c.exitCode === null) {
        if (isWin) spawnSync('taskkill', ['/pid', String(c.pid), '/T', '/F'], { stdio: 'ignore' });
        else c.kill('SIGTERM');
      }
    }
    if (!process.env.CODEPILOT_DATABASE_URL) await dbStop().catch(() => {});
    process.exit(code);
  };
  process.on('SIGINT', () => stopAll(0));
  process.on('SIGTERM', () => stopAll(0));
  for (const p of procs) {
    const child = spawn(p.cmd, p.args, { cwd: p.cwd ?? root, env: p.env ?? process.env, shell: p.shell ?? false });
    children.push(child);
    const prefix = `[${p.name}]`.padEnd(9);
    const pipe = (stream, out) => {
      let buf = '';
      stream.on('data', (d) => {
        buf += d.toString();
        const lines = buf.split(/\r?\n/);
        buf = lines.pop() ?? '';
        for (const line of lines) out.write(`${prefix} ${line}\n`);
      });
    };
    pipe(child.stdout, process.stdout);
    pipe(child.stderr, process.stderr);
    child.on('exit', (code) => {
      if (!stopping) {
        log(`${p.name} exited with ${code}; shutting the stack down`);
        stopAll(code ?? 1);
      }
    });
  }
}

async function dev() {
  await dbStart();
  py(['-m', 'codepilot.cli', 'migrate']);
  py(['-m', 'codepilot.cli', 'seed', '--if-empty']);
  const redisUrl = process.env.CODEPILOT_REDIS_URL ?? `redis://127.0.0.1:${REDIS_PORT}/0`;
  const env = pythonEnv({ CODEPILOT_REDIS_URL: redisUrl });
  const procs = [];
  if (!process.env.CODEPILOT_REDIS_URL) {
    procs.push({ name: 'redis', cmd: venvPython, args: ['-m', 'codepilot.devtools.fake_redis', '--port', String(REDIS_PORT)], cwd: path.join(root, 'backend'), env });
  }
  procs.push(
    { name: 'api', cmd: venvPython, args: ['-m', 'uvicorn', 'codepilot.api.app:create_app', '--factory', '--host', '127.0.0.1', '--port', String(API_PORT)], cwd: path.join(root, 'backend'), env },
    { name: 'worker', cmd: venvPython, args: ['-m', 'codepilot.worker.main'], cwd: path.join(root, 'backend'), env },
    {
      name: 'web',
      cmd: isWin ? 'npm.cmd' : 'npm',
      args: ['run', process.env.CODEPILOT_WEB_MODE === 'production' ? 'start' : 'dev', '--', '--port', String(WEB_PORT)],
      cwd: path.join(root, 'frontend'),
      env: { ...process.env, CODEPILOT_API_ORIGIN: `http://127.0.0.1:${API_PORT}` },
      shell: isWin,
    },
  );
  log(`web http://localhost:${WEB_PORT}  api http://127.0.0.1:${API_PORT}/api/docs`);
  supervise(procs);
}

async function reset() {
  await dbStart();
  py(['-m', 'codepilot.cli', 'reset', '--yes']);
}

async function testBackend() {
  await dbStart();
  const args = ['-m', 'pytest', ...process.argv.slice(3)];
  py(args, { CODEPILOT_TEST_DATABASE_URL: process.env.CODEPILOT_TEST_DATABASE_URL ?? TEST_DB_URL, CODEPILOT_ENV: 'test' });
}

async function evaluate() {
  await dbStart();
  py(['-m', 'codepilot.cli', 'eval', ...process.argv.slice(3)], {
    CODEPILOT_DATABASE_URL: process.env.CODEPILOT_TEST_DATABASE_URL ?? TEST_DB_URL,
  });
}

const commands = { setup, 'db:start': dbStart, 'db:stop': dbStop, dev, reset, 'test-backend': testBackend, eval: evaluate };
const cmd = process.argv[2];
if (!commands[cmd]) {
  console.error(`usage: node scripts/devstack.mjs <${Object.keys(commands).join('|')}>`);
  process.exit(2);
}
try {
  await commands[cmd]();
} catch (err) {
  console.error(`[devstack] ${err.message}`);
  process.exit(1);
}
