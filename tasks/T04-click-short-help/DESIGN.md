# T04 — click: command short help stops at abbreviations

| | |
|---|---|
| Category | 4.2 Bug fix with real unit tests |
| Language | Python |
| Repository | pallets/click @ `6d5bac5` (2026-09-10) + the upstream test changes |
| Upstream reference | `f67c2bb` "Fix short help abbreviation" (PR #3865, 2026-09-11) |
| Localization difficulty | **easy** — the failing test (`tests/test_utils/test_make_default_short_help.py`) calls the faulty function `click.utils.make_default_short_help` directly |
| Expected orchestration form | inline (or self: small change in one function) |

## What is being tested

The shortest full loop: run tests, read an assertion diff that names the function, rewrite one function in `src/click/utils.py` (the reference replaces a character loop with a word-based scan: a period ends the sentence only at the end of the text or before a word that does not start in lowercase, never split a word, always return the `...` suffix when nothing fits).

## Start snapshot and the failing test

The snapshot is the parent commit with the upstream commit's test changes already applied (`setup/pre.patch`): one changed and 11 new parameter sets for `test_make_default_short_help`, multiplied by its second parametrisation. These are real upstream regression tests, not benchmark-written tests. They are visible to the agent, and `tests/` is restored before verification, so editing them does not help.

## Acceptance (automated)

- F2P: the parameter sets of `test_make_default_short_help` that fail at the snapshot and pass with the upstream fix (computed by calibration).
- P2P: every other pytest test (stress tests excluded).

## Hypothesis under test

Small task: orchestration overhead is a larger share of the total, so the saving is expected to be **at the low end or below 50 %**, with pass rates equal across arms A and C. Baseline B is expected to pass too; this is the task where the cheap model has the best chance, and a gain for Arm C here is not expected.
