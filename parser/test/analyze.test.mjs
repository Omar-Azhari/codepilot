import { test } from 'node:test';
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import path from 'node:path';
import { analyzeFile, parseTsconfig } from '../src/analyze.mjs';

const here = path.dirname(fileURLToPath(import.meta.url));
const pkgDir = path.resolve(here, '..');

test('collects static, type-only, re-export, require and dynamic imports', () => {
  const src = [
    "import { a } from './a';",
    "import type { T } from '@/types';",
    "export { b } from '../b.js';",
    "const fs = require('node:fs');",
    "const lazy = await import('./lazy');",
    "const plugin = await import(pluginPath);",
  ].join('\n');
  const r = analyzeFile('src/x.ts', src);
  assert.equal(r.ok, true);
  assert.deepEqual(
    r.imports.map((i) => [i.specifier, i.kind, i.line]),
    [
      ['./a', 'static', 1],
      ['@/types', 'type', 2],
      ['../b.js', 'reexport', 3],
      ['node:fs', 'require', 4],
      ['./lazy', 'dynamic', 5],
    ],
  );
  assert.equal(r.unsupportedImports.length, 1);
  assert.equal(r.unsupportedImports[0].line, 6);
});

test('detects eval, Function constructor and string timers but not lookalikes', () => {
  const src = [
    'eval(expr);',
    'window.eval(expr);',
    'const f = new Function("a", "return a");',
    'setTimeout("tick()", 10);',
    'setTimeout(() => tick(), 10);',
    'obj.eval(expr);',
    'const s = "eval(x)";',
  ].join('\n');
  const r = analyzeFile('src/x.js', src);
  assert.deepEqual(
    r.dynamicCode.map((d) => [d.kind, d.line]),
    [
      ['eval', 1],
      ['eval', 2],
      ['function-constructor', 3],
      ['string-timer', 4],
    ],
  );
});

test('cyclomatic complexity counts decision points and excludes nested functions', () => {
  const src = `
function outer(a, b) {
  if (a && b) { return 1; }          // if + && = 2
  for (const x of a) { if (x) {} }   // for-of + if = 2
  const inner = () => { if (a) {} }; // measured separately
  return a ? 1 : b ?? 2;             // ?: + ?? = 2
}`;
  const r = analyzeFile('src/x.ts', src);
  const outer = r.functions.find((f) => f.name === 'outer');
  const inner = r.functions.find((f) => f.name === 'inner');
  assert.equal(outer.complexity, 7);
  assert.equal(inner.complexity, 2);
});

test('class members are qualified with the class name', () => {
  const r = analyzeFile('src/x.ts', 'class Dock { open(x: number) { return x > 1 ? 1 : 0; } }');
  assert.equal(r.functions[0].name, 'Dock.open');
  assert.equal(r.functions[0].complexity, 2);
});

test('comments come from trivia only, never from strings, templates or JSX text', () => {
  const src = [
    '// TODO: real comment',
    'const s = "// TODO: inside a string";',
    'const t = `/* TODO: in template */`;',
    'const el = <p>// TODO: jsx text</p>;',
    '/* FIXME block */',
  ].join('\n');
  const r = analyzeFile('src/x.tsx', src);
  assert.deepEqual(
    r.comments.map((c) => c.line),
    [1, 5],
  );
});

test('syntax errors are reported as diagnostics with line numbers', () => {
  const r = analyzeFile('src/broken.ts', 'export function f( {\n  return 1\n');
  assert.equal(r.ok, true);
  assert.ok(r.diagnostics.length > 0);
  assert.ok(r.diagnostics[0].line >= 1);
});

test('unsupported extensions are refused', () => {
  const r = analyzeFile('README.md', '# hi');
  assert.equal(r.ok, false);
  assert.equal(r.unsupported, true);
});

test('tsconfig with comments yields baseUrl and paths; extends is reported, not followed', () => {
  const r = parseTsconfig('tsconfig.json', '{ // comment\n "extends": "./base.json", "compilerOptions": { "baseUrl": ".", "paths": { "@/*": ["src/*"] } } }');
  assert.equal(r.ok, true);
  assert.equal(r.baseUrl, '.');
  assert.deepEqual(r.paths, { '@/*': ['src/*'] });
  assert.equal(r.extends, './base.json');
});

test('CLI runs under the Node permission model and answers semver checks', () => {
  const cli = path.join(pkgDir, 'src', 'cli.mjs');
  const req = JSON.stringify({
    command: 'semver',
    checks: [
      { name: 'date-fns', range: '^3.6.0', version: '4.1.0' },
      { name: 'zod', range: '^3.23.8', version: '3.23.8' },
      { name: 'left-pad', range: '*', version: '1.3.0' },
    ],
  });
  const out = spawnSync(
    process.execPath,
    ['--permission', `--allow-fs-read=${pkgDir}`, '--disallow-code-generation-from-strings', '--max-old-space-size=128', cli],
    { input: req, encoding: 'utf8', timeout: 20_000 },
  );
  assert.equal(out.status, 0, out.stderr);
  const res = JSON.parse(out.stdout);
  assert.deepEqual(
    res.results.map((r) => [r.name, r.satisfies, r.unbounded]),
    [
      ['date-fns', false, false],
      ['zod', true, false],
      ['left-pad', true, true],
    ],
  );
});

test('CLI cannot read files outside its package under the permission model', () => {
  const probe = path.join(pkgDir, 'test', 'probe-fs.mjs');
  const out = spawnSync(process.execPath, ['--permission', `--allow-fs-read=${pkgDir}`, probe], {
    encoding: 'utf8',
    timeout: 20_000,
  });
  assert.match(out.stdout, /denied/);
});
