// @ts-check
/**
 * CodePilot parser subprocess entry point.
 *
 * Protocol: one JSON request on stdin, one JSON response on stdout, then exit.
 *   {"command":"analyze","files":[{"path":"src/a.ts","content":"..."}]}
 *   {"command":"tsconfig","path":"tsconfig.json","content":"..."}
 *   {"command":"semver","checks":[{"name":"zod","range":"^3.23.0","version":"3.23.8"}]}
 *   {"command":"version"}
 *
 * The worker launches this with Node's permission model (`--permission`, read access to
 * this package only), a heap cap, `--disallow-code-generation-from-strings` and a
 * wall-clock timeout. The script never touches the file system or the network itself.
 */
import semver from 'semver';
import { analyzeFile, parseTsconfig, PARSER_VERSION } from './analyze.mjs';

const MAX_INPUT_BYTES = 64 * 1024 * 1024;

async function readStdin() {
  /** @type {Buffer[]} */
  const chunks = [];
  let total = 0;
  for await (const chunk of process.stdin) {
    total += chunk.length;
    if (total > MAX_INPUT_BYTES) throw new Error('input exceeds parser limit');
    chunks.push(chunk);
  }
  return Buffer.concat(chunks).toString('utf8');
}

/** @param {any} req */
function handle(req) {
  switch (req?.command) {
    case 'version':
      return { ok: true, version: PARSER_VERSION };
    case 'analyze': {
      const files = Array.isArray(req.files) ? req.files : [];
      const results = files.map((/** @type {any} */ f) => {
        if (typeof f?.path !== 'string' || typeof f?.content !== 'string') {
          return { path: String(f?.path ?? ''), ok: false, error: 'malformed file entry' };
        }
        try {
          return analyzeFile(f.path, f.content);
        } catch (err) {
          return { path: f.path, ok: false, error: `parser exception: ${String(/** @type {Error} */ (err)?.message ?? err).slice(0, 200)}` };
        }
      });
      return { ok: true, version: PARSER_VERSION, results };
    }
    case 'tsconfig':
      return parseTsconfig(String(req.path ?? 'tsconfig.json'), String(req.content ?? ''));
    case 'semver': {
      const checks = Array.isArray(req.checks) ? req.checks : [];
      return {
        ok: true,
        results: checks.map((/** @type {any} */ c) => {
          const range = String(c?.range ?? '');
          const version = c?.version == null ? null : String(c.version);
          const validRange = semver.validRange(range) !== null;
          const validVersion = version !== null && semver.valid(version) !== null;
          return {
            name: String(c?.name ?? ''),
            range,
            version,
            validRange,
            validVersion,
            satisfies: validRange && validVersion ? semver.satisfies(/** @type {string} */ (version), range) : null,
            // A range that accepts any version ("*", "x", "latest" is not a range at all).
            unbounded: validRange && (range.trim() === '*' || range.trim() === '' || /^x$/i.test(range.trim())),
          };
        }),
      };
    }
    default:
      return { ok: false, error: 'unknown command' };
  }
}

try {
  const raw = await readStdin();
  const req = JSON.parse(raw);
  process.stdout.write(JSON.stringify(handle(req)));
} catch (err) {
  process.stdout.write(JSON.stringify({ ok: false, error: String(/** @type {Error} */ (err)?.message ?? err).slice(0, 300) }));
  process.exitCode = 2;
}
