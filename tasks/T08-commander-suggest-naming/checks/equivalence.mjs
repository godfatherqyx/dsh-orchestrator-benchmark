// T08 behaviour check: the agent's suggestSimilar must return exactly what the original
// returns, for hand-picked edge cases and 4,000 generated inputs, and must not mutate inputs.
// Environment: GOLDEN, WORKSPACE (set by bench.py verify).
import { pathToFileURL } from 'node:url';
import { join } from 'node:path';
import { writeFileSync } from 'node:fs';

const load = async (root) => {
  const mod = await import(pathToFileURL(join(root, 'lib', 'suggestSimilar.js')).href);
  return mod;
};
const original = await load(process.env.GOLDEN);
const changed = await load(process.env.WORKSPACE);
const problems = [];

const exportsOf = (m) => Object.keys(m).sort().join(',');
if (exportsOf(original) !== exportsOf(changed)) {
  problems.push(`exports differ: ${exportsOf(original)} vs ${exportsOf(changed)}`);
}
if (typeof changed.suggestSimilar !== 'function' || changed.suggestSimilar.length !== original.suggestSimilar.length) {
  problems.push('suggestSimilar is missing or its parameter count changed');
}

// Deterministic PRNG (mulberry32) so every arm is checked on the same inputs.
let seed = 20261205;
const rand = () => {
  seed |= 0; seed = (seed + 0x6d2b79f5) | 0;
  let t = Math.imul(seed ^ (seed >>> 15), 1 | seed);
  t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
  return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
};
const pick = (arr) => arr[Math.floor(rand() * arr.length)];
const alphabet = 'abcdeeilnorstuvxyz-_0123456789'.split('').concat(['é', 'ß', '🦄', 'A', 'Z']);
const word = (min, max) => {
  const n = min + Math.floor(rand() * (max - min + 1));
  let s = '';
  for (let i = 0; i < n; i++) s += pick(alphabet);
  return s;
};
const mutate = (w) => {
  if (!w) return word(1, 6);
  const chars = w.split('');
  const ops = 1 + Math.floor(rand() * 3);
  for (let k = 0; k < ops; k++) {
    const i = Math.floor(rand() * (chars.length + 1));
    const op = Math.floor(rand() * 4);
    if (op === 0) chars.splice(i, 1);
    else if (op === 1) chars.splice(i, 0, pick(alphabet));
    else if (op === 2 && chars.length) chars[Math.min(i, chars.length - 1)] = pick(alphabet);
    else if (chars.length > 1) { const j = Math.min(i, chars.length - 2); [chars[j], chars[j + 1]] = [chars[j + 1], chars[j]]; }
  }
  return chars.join('');
};

const cases = [
  ['', []], ['x', []], ['x', undefined], ['x', null], ['serve', ['serve']], ['srve', ['serve', 'server', 'start']],
  ['--hepl', ['--help', '--hello', '--h']], ['--', ['--', '--a']], ['a', ['a', 'b', 'ab']], ['ab', ['a', 'b']],
  ['infro', ['info', 'inform', 'intro', 'info']], ['abcdefgh', ['abcdefghijkl']], ['teh', ['the', 'tea', 'ten', 'eth']],
  ['🦄x', ['🦄y', 'x🦄']], ['--colour', ['--color', '--no-color', '--colours']], ['dlete', ['delete', 'Delete', 'deleted']],
];
for (let i = 0; i < 4000; i++) {
  const base = word(1, 12);
  const opt = rand() < 0.3;
  const n = Math.floor(rand() * 8);
  const candidates = [];
  for (let k = 0; k < n; k++) candidates.push(rand() < 0.5 ? mutate(base) : word(1, 12));
  if (rand() < 0.2 && candidates.length) candidates.push(candidates[0]);
  const w = rand() < 0.5 ? mutate(base) : base;
  cases.push(opt ? [`--${w}`, candidates.map((c) => `--${c}`)] : [w, candidates]);
}

let mismatches = 0;
for (const [w, c] of cases) {
  const c1 = c === undefined || c === null ? c : [...c];
  const c2 = c === undefined || c === null ? c : [...c];
  let a, b, ea, eb;
  try { a = original.suggestSimilar(w, c1); } catch (e) { ea = String(e); }
  try { b = changed.suggestSimilar(w, c2); } catch (e) { eb = String(e); }
  const same = a === b && (ea === undefined) === (eb === undefined);
  const untouched = JSON.stringify(c2) === JSON.stringify(c);
  if (!same || !untouched) {
    mismatches++;
    if (problems.length < 10) {
      problems.push(`input ${JSON.stringify([w, c])}: original ${JSON.stringify(a ?? ea)} vs changed ${JSON.stringify(b ?? eb)}${untouched ? '' : ' (input array mutated)'}`);
    }
  }
}
const out = { pass: problems.length === 0, cases: cases.length, mismatches, problems };
if (process.env.CHECK_OUT) writeFileSync(process.env.CHECK_OUT, JSON.stringify(out, null, 2));
for (const p of problems) console.log('FAIL:', p);
console.log(`equivalence: ${out.pass ? 'pass' : 'fail'} (${cases.length} inputs, ${mismatches} mismatches)`);
process.exit(out.pass ? 0 : 1);
