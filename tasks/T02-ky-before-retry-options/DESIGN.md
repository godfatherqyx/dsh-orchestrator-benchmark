# T02 — ky: let a `beforeRetry` hook change per-attempt options

| | |
|---|---|
| Category | 4.1 Multi-file refactoring / new feature |
| Language | TypeScript |
| Repository | sindresorhus/ky @ `d9ddb03` (2026-10-09) |
| Upstream reference | `242c327` "Let a `beforeRetry` hook change per-attempt options" (fixes #885) |
| Files changed by the reference (non-test) | `source/core/Ky.ts`, `source/core/constants.ts`, `source/index.ts`, `source/types/hooks.ts`, `source/types/options.ts`, `readme.md` |
| Expected orchestration form | **inline** |
| Difficulty | medium |

## What is being tested

A feature whose pieces are tightly coupled: the runtime retry loop in `Ky.ts`, a constant listing the allowed keys, the public types, the export and the docs must agree. The pieces are sequential, not parallel, so the expected form is a single inline delegation (≤4 source files, shared context) rather than isolated Workers.

The prompt is the upstream readme contract restated as a request. Every behaviour the hidden tests check is stated in it: the five option names, `undefined` restoring Ky's default, errors for other keys and invalid values, later hooks seeing new callbacks, no leakage between requests, retry limit not reset, body still sent, and the exported `BeforeRetryUpdate` type with its constraints.

## Acceptance (automated)

`test/` and `test-d/` are restored from the snapshot; the upstream test changes are applied: the new `test/retry-options.ts` (11 runtime tests) and the additions to `test-d/hooks.ts`. The Playwright test added to `test/browser.ts` is excluded (no browsers in the benchmark environment).

- F2P: `test/retry-options.ts` and the type-test suite (`tsc --project tsconfig.test.json`).
- P2P: all other ava tests (files importing Playwright excluded) and the library build (`tsc --project tsconfig.dist.json --noEmit`).

## Side-effect check

The whole ava suite runs, so breaking retry, hooks or progress behaviour elsewhere shows up as a P2P failure.

## Hypothesis under test

Arm C reaches Arm A's pass rate at **50–70 % lower cost**. Rationale: once the Planner has fixed the design (where the update is applied, how defaults are restored, the key whitelist), the edits are routine. Risk to the hypothesis: the "undefined restores Ky's default, not the instance value" and "options a hook receives never include timeout/fetch/throwHttpErrors" rules are easy to get subtly wrong, which may cost round trips.
