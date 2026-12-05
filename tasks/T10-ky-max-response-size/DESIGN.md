# T10 — ky: add a `maxResponseSize` option

| | |
|---|---|
| Category | 4.4 **High-difficulty** (technical difficulty well above the rest of the suite) |
| Language | TypeScript |
| Repository | sindresorhus/ky @ `071a9b9` (2026-09-14) |
| Upstream reference | `0d59458` "Add `maxResponseSize` option" (2026-09-14): 11 non-test files, 212 insertions and 24 deletions; tests: a new 452-line `test/response-size.ts` (44 tests once its loops expand), a new type test, stream test changes |
| Expected orchestration form | **isolated** (≥5 files; separable parts: error class/guards/exports/types, stream byte-limiting, error-data path, docs) |
| Difficulty | hard |

## Why this is the hard task

The feature looks like "count bytes and throw", but it has to be correct on every path a body can take through Ky: shortcut methods, `afterResponse` hooks that clone and read, responses returned by hooks, the internal error-body read that fills `HTTPError.data`, decompressed streams, download progress wrapping, cancellation in both directions, concurrent requests, and interplay with retry and `beforeError`. Many of these are interacting stream-lifecycle details where a plausible implementation fails a test (double-running `beforeError`, reporting `percent: 1` on an aborted download, swallowing a source error, buffering an oversized body via `clone()`). The specification in the prompt covers every behaviour the hidden tests check; the difficulty is in the implementation, not in guessing requirements.

## Acceptance (automated)

`test/` and `test-d/` restored from the snapshot; upstream test changes applied (the Playwright test in `test/browser.ts` excluded).

- F2P: `test/response-size.ts`, the new "canceling a download with progress ..." test in `test/stream.ts`, and the type-test suite (fails at the snapshot because `test-d/response-size.ts` imports the new exports).
- P2P: all other ava tests (Playwright files excluded) and the library build.

## Side-effect check

The full ava suite covers streaming, progress, hooks and retries; regressions there are P2P failures.

## Hypothesis under test

Possible outcomes range from a good saving to a loss. If the Planner splits the work well (types/errors/exports and docs in parallel with the stream logic), Arm C can save **30–50 %**. If the stream logic is delegated before its design is pinned down, expect many review/rework round trips, a saving of **~15 % or less**, or lower pass rate than Arm A. Baseline B is expected to fail on lifecycle edge cases. **This task stays in the final report regardless of outcome.**
