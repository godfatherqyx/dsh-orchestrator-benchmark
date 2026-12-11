import test from 'node:test';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);

test('clsx/join-strings ESM joins only non-empty top-level strings without trimming or flattening', async () => {
  const mod = await import('clsx/join-strings');
  const fn = mod.default;
  assert.equal(typeof fn, 'function');
  assert.equal(typeof mod.joinStrings, 'function');
  assert.equal(fn(), '');
  assert.equal(fn('', null, undefined, false, 0, 123, ['nested'], { a: true }), '');
  assert.equal(fn('foo', '', 'bar', ['baz'], { qux: 1 }, 'baz'), 'foo bar baz');
  assert.equal(fn('  lead  ', 'mid'), '  lead   mid');
});

test('clsx/join-strings CJS export works identically', () => {
  const cjs = require('../dist/join-strings.js');
  assert.equal(typeof cjs, 'function');
  assert.equal(typeof cjs.joinStrings, 'function');
  assert.equal(cjs('a', null, ['b'], 'c'), 'a c');
  assert.equal(cjs.joinStrings('', false, 'x'), 'x');
});
