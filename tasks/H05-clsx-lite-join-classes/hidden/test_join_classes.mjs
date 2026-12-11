import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);

test('clsx/lite ESM preserves default/clsx and exports joinClasses', async () => {
  const mod = await import('../dist/lite.mjs');
  assert.equal(typeof mod.default, 'function');
  assert.equal(typeof mod.clsx, 'function');
  assert.equal(typeof mod.joinClasses, 'function');
  assert.equal(mod.default('a', false, ['x'], 'b'), 'a b');
  assert.equal(mod.clsx('a', false, 'b'), 'a b');
  assert.equal(mod.joinClasses('a', '', null, ['x'], 'b'), 'a b');
});

test('clsx/lite CJS preserves default/clsx and exports joinClasses', () => {
  const cjs = require('../dist/lite.js');
  assert.equal(typeof cjs, 'function');
  assert.equal(typeof cjs.clsx, 'function');
  assert.equal(typeof cjs.joinClasses, 'function');
  assert.equal(cjs('a', false, 'b'), 'a b');
  assert.equal(cjs.clsx('a', false, 'b'), 'a b');
  assert.equal(cjs.joinClasses('a', false, ['x'], 'b'), 'a b');
});

test('TypeScript declarations expose joinClasses in both .d.ts and .d.mts', () => {
  const dts = fs.readFileSync('clsx.d.ts', 'utf8');
  const dmts = fs.readFileSync('clsx.d.mts', 'utf8');
  assert.match(dts, /\bjoinClasses\b/);
  assert.match(dmts, /\bjoinClasses\b/);
});

test('readme.md contains a runnable joinClasses example using clsx/lite', async () => {
  const readme = fs.readFileSync('readme.md', 'utf8');
  const blocks = [...readme.matchAll(/```(?:js|javascript)\n([\s\S]*?)```/g)].map(m => m[1]);
  const snippet = blocks.find(b => b.includes('joinClasses') && b.includes('clsx/lite'));
  assert.ok(snippet, 'Expected a JS code block in readme.md importing joinClasses from clsx/lite');
  const tmpFile = path.join(process.cwd(), 'tests_bench', '_readme_smoke.mjs');
  fs.writeFileSync(tmpFile, snippet, 'utf8');
  try {
    await import(tmpFile + '?t=' + Date.now());
  } finally {
    fs.rmSync(tmpFile, { force: true });
  }
});
