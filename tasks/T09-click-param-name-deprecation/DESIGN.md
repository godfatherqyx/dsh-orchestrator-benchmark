# T09 — click: warn about parameter names that Click 9.0 will refuse

| | |
|---|---|
| Category | 4.4 High-difficulty / **strongly ambiguous** |
| Language | Python |
| Repository | pallets/click @ `a59f7c6` (2026-09-22, "Start 8.6.0") |
| Upstream reference | `b90faad` "Deprecate a parameter name that Click 9.0 will refuse or lower case" (PR #3866). A first version (`e2bddbc`, identifiers only) was merged and **reverted the same day**, then re-landed with a different scope. |
| Expected orchestration form | inline, with several Planner–Executor round trips |
| Difficulty | hard: ambiguous scope, not technical depth |

## Where the ambiguity comes from

The ambiguity is natural, not planted. The prompt restates the real 9.0 proposal (pallets/click#3827) and its discussion, and the maintainers themselves disagreed or changed course:

- **Keywords.** The proposal's title says "non-keyword identifier", while its author argued in the thread that rejecting keywords would block common options like `--from` and `--import`. Upstream finally deprecated keywords too.
- **What counts as "refused".** Explicit option names that are not lower case will be *changed* (normalized) by 9.0, not refused. Upstream warns about them as well; a reasonable reading of "names Click 9.0 will refuse" does not.
- **`expose_value=False` and empty declarations.** Listed in the proposal, easy to overlook.
- **The upstream history itself.** The first implementation covered identifiers only and was reverted the same day, then re-landed with a different scope. Git history is stripped from the workspace, so agents cannot copy either version.

There is a feasible solution under every reading. The task is neither a trap nor unsolvable.

## Acceptance (automated, interpretation-invariant)

Pass/fail is decided only by what every reasonable reading shares:

1. **`acceptance` suite** (`hidden/acceptance/test_param_names.py`, benchmark-written because no upstream test is reading-neutral):
   - an argument named `foo.bar`, `0-file` or `foo bar` produces a deprecation warning (`DeprecationWarning`, `PendingDeprecationWarning` or `FutureWarning`) at declaration or use — fail-to-pass;
   - ordinary names (`--name`, `-c/--count`, `--dry-run`, `--shout/--no-shout`, explicit `quiet`, `-x`, `out-dir`, variadic arguments) produce **no** deprecation warning — pass-to-pass, which catches over-eager warnings;
   - nothing that works today breaks in 8.x: non-identifier arguments still deliver their value, `--from`/`--import`/`--in` still work, an explicit `Input_File` name is still used as-is — pass-to-pass.
   Keyword warnings, case warnings and `expose_value=False` handling are deliberately **not asserted** either way.
2. **`original-tests` suite**: the snapshot's own test suite, run with `-W ignore::DeprecationWarning` so that new warnings (which the repository's `filterwarnings = error` setting would otherwise turn into failures) do not count, while any real behaviour change does. Tests that depend on warnings being errors fail at the baseline under this flag and are excluded automatically by calibration.
3. **`docs` check**: a new `CHANGES.md` line mentions the deprecation, and `docs/upgrade-guides.md` changed.

**Secondary metric (reported, never decides pass/fail):** the upstream maintainers' own test changes (+775 lines) run as the `upstream-tests` suite. The share of them that pass measures how closely an arm's interpretation matches the one upstream chose. A low score here with a primary pass is an informative result, not a failure.

## Side-effect check

Primary P2P = the original suite (warnings ignored) plus the "still works" invariants.

## Hypothesis under test

This task exists to collect honest samples where orchestration may save **only ~15 %, tie, or lose**. Interpretation choices sit with the Planner; if the Planner delegates before settling them, the Executor's work may be reviewed, sent back and redone (many round trips). The rework-round count from this task is a key measurement of the orchestration tax. **This task stays in the final report regardless of outcome.**
