# T03 — commander: allow `parse()` to be called more than once

| | |
|---|---|
| Category | 4.1 Multi-file refactoring / new feature |
| Language | JavaScript (+ TypeScript declarations) |
| Repository | tj/commander.js @ `497c11d` (2024-12-27) |
| Upstream reference | `49423a2` "Add save/restore state to allow multiple calls to parse" (#2299) |
| Files changed by the reference (non-test) | `lib/command.js`, `typings/index.d.ts`, `Readme.md` |
| Expected orchestration form | **inline** |
| Difficulty | medium |

## What is being tested

A cross-cutting change inside one large class (`Command`, ~2,500 lines) plus its public type declarations and docs. The difficulty is finding *all* the state a parse leaves behind (option values, value sources, `args`, `rawArgs`, `processedArgs`, the implied name, accumulators) and getting the lazy subcommand rule right. The work is sequential and shares one file, so a single inline delegation is the expected form.

## Acceptance (automated)

`tests/` and `typings/index.test-d.ts` are restored from the snapshot and the upstream test changes applied: 16 new jest tests in `tests/command.parse.test.js` (`.parse() called multiple times`) and the tsd assertions for the two new methods.

- F2P: the new jest tests and `tsd` (fails at the snapshot because the methods are missing from the typings).
- P2P: the rest of the jest suite (about 1,000 `test()` calls in 111 files, more once parameterised), `tsc -p tsconfig.js.json`, `tsc -p tsconfig.ts.json`.

## Side-effect check

The full jest suite is the regression net; single-parse behaviour is heavily tested.

## Hypothesis under test

Arm C reaches Arm A's pass rate at **50–70 % lower cost**. Rationale: the Planner's job (inventory of state, design of save/restore) is short; the edits are mechanical. Risk: missing one piece of state means another round trip.

## Threats

- **Contamination.** The upstream change shipped in Commander 13 (December 2024) and is widely distributed; current models may have seen it. This inflates pass rates in all arms equally but compresses differences between them. The report should show results with and without this task (sensitivity analysis), and the task should not be the only evidence for any conclusion. It is kept because it is the suite's cleanest single-class inline feature with a large regression suite.
- jest 29 at this snapshot; run on Node 22 as specified.
