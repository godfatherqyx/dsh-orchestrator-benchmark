# T05 — ky: extending an object `retry` with a number drops the other options

| | |
|---|---|
| Category | 4.2 Bug fix with real unit tests |
| Language | TypeScript |
| Repository | sindresorhus/ky @ `0655b9d` (2026-09-07) + the upstream test changes |
| Upstream reference | `ee3dec1` (2026-09-07), a 12-line change in `source/utils/merge.ts` |
| Localization difficulty | **medium — cross-file reasoning**: the failing tests go through `ky.create`, `.extend`, per-request options and `init` hooks (`source/index.ts`, `source/core/Ky.ts`, `source/utils/normalize.ts`); the fault is in the root-level deep merge in `source/utils/merge.ts`, which already handles the opposite direction (object over number) |
| Expected orchestration form | inline |

## What is being tested

The agent must follow option resolution across modules to find where a numeric `retry` replaces an object. The fix must keep two neighbouring guarantees that the new tests also check: `replaceOption()` with a number still replaces the whole object, and a nested user value that happens to have a `retry` key (for example a `json` body) is never rewritten.

## Start snapshot and the failing tests

`setup/pre.patch` adds the 10 upstream regression tests to `test/retry.ts` (real upstream tests, visible to the agent; `test/` is restored before verification).

## Acceptance (automated)

- F2P: the new `test/retry.ts` tests that fail at the snapshot and pass with the upstream fix (computed by calibration). Some of the 10 may already pass at the snapshot (they guard neighbouring behaviour); calibration puts those in P2P.
- P2P: all other ava tests except the Playwright files, the type tests, the library build.

## Hypothesis under test

Bug fixes with a clear failing test: expected **50–70 % saving** if the Planner localizes the fault itself and hands over a precise one-file fix. Risk: if the Planner delegates the investigation, the cheap Executor may patch the symptom in `Ky.ts` and break the `replaceOption`/nested-data guarantees, costing rework rounds.
