# T08 — commander: make `lib/suggestSimilar.js` easier to read

| | |
|---|---|
| Category | 4.3 Aesthetic / fine-tuning micro-task (naming improvements, minor cleanup) |
| Repository | tj/commander.js @ `a5a7dc0` (v15.1.0, 2026-11-07) |
| Scope | one 100-line module (Damerau–Levenshtein suggestions) |
| Expected orchestration form | **self** |
| Test coverage | weak: two test files exercise the hint text end to end, not the distance function |

## What is being tested

Judgement about readability: renaming `d`, `a`, `b`, clarifying the early-exit and the transposition step, tidying comments — without changing a single output. Small, single-file and subjective, so the plugin's protocol points the Planner at `mode: "self"`.

## Adjudication (identical for all arms)

1. **Pass-to-pass suites**: `node --test` (whole suite), `eslint lib`, `prettier --check lib`, `tsc -p tsconfig.js.json`.
2. **Scripted checks**: `check_scope.py` — only `lib/suggestSimilar.js` changed, it did change, at most 120 changed lines (cleanup, not rewrite). `equivalence.mjs` — the original and the new module are imported side by side and compared on 16 hand-picked edge cases plus 4,000 generated inputs from a fixed-seed generator (typos by insertion, deletion, substitution and transposition; `--option` prefixes; duplicates; Unicode; `null`/`undefined` candidates). Outputs must be identical, the exports must match, and inputs must not be mutated. This makes "behaviour must stay exactly the same" fully automatic.
3. **Blinded rubric** (`rubric.json`): naming, readability, restraint, comments, consistency; 3 reviews per result; pass = mean of medians ≥ 3.5 and every median ≥ 3.

## Hypothesis under test

No meaningful saving expected (≤ 30 %). The interesting measurement is the mode choice: self (expected) versus delegation, and whether delegation lowers the rubric score or breaks equivalence.
