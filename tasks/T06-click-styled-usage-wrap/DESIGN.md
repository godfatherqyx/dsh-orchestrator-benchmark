# T06 — click: a styled `Usage:` prefix pushes `[OPTIONS]` onto a second line

| | |
|---|---|
| Category | 4.2 Bug fix with real unit tests |
| Language | Python |
| Repository | pallets/click @ `fc6c7c4` (2026-05-08) + the upstream test changes |
| Upstream reference | `d946074` "Rewrite `_wrap_chunks` in `TextWrapper` to be ANSI-aware" (PR #3420, 2026-05-12): ~140 lines in `src/click/_textwrap.py`, docs in `formatting.py` |
| Localization difficulty | **hard — symptom separated from root cause** |
| Expected orchestration form | inline |

## What is being tested

The symptom appears in `HelpFormatter.write_usage` (which already sizes the prefix with `term_len`, so it looks correct). The cause is two layers down: `click._textwrap.TextWrapper` subclasses the standard library's `textwrap.TextWrapper`, whose private `_wrap_chunks` measures chunks and indents with `len()`, counting invisible escape bytes; and click's `_handle_long_word` cuts by raw index, which can split an escape sequence. A correct fix has to replace the width accounting of the stdlib internals (visible width for indents, chunks and long-word cuts) — not patch `write_usage`. Patching only the usage path makes the end-to-end test pass but leaves the three `wrap_text` property tests failing.

## Start snapshot and the failing tests

`setup/pre.patch` adds the upstream tests to `tests/test_formatting.py`: a parametrised property test (`wrap_text` of styled input has the same line layout as `wrap_text` of the stripped input — styled indent, styled body, styled long word) and an end-to-end `write_usage` test. The property formulation accepts any correct implementation, not just the upstream one.

## Acceptance (automated)

- F2P: the 4 new tests (calibration confirms which fail at the snapshot).
- P2P: every other pytest test, including the existing formatting and help-output tests, which pin down unstyled wrapping exactly.

## Hypothesis under test

Expected **30–60 % saving** with Arm A's pass rate, at the lower end because the hard part (understanding stdlib internals) is Planner work, and a delegated rewrite of `_wrap_chunks` by a cheap model is the most likely place for regressions in existing wrapping tests. Baseline B is expected to struggle here (symptom-level patches).
