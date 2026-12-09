# DSH-Orchestrator three-arm benchmark suite

A controlled comparison of three ways to run the same coding tasks in DeepSeek Harness (DSH):

| Arm | Configuration |
|---|---|
| **A** | flagship model end to end |
| **B** | cheap/free model end to end |
| **C** | DSH-Orchestrator 0.8.5: flagship Planner + cheap/free Executor (`executionMode: auto`, so inline, isolated and self are all available) |

This folder contains the 12-task benchmark suite (10 Core + 2 Extension tasks) and the headless run, verification, and reporting machinery requested in `docs/requirements-brief.md`.

## Task suite

Twelve tasks taken from real changes in three actively maintained open-source repositories (10 Core + 2 Extension). Each task's start snapshot is a pinned upstream commit with its git history stripped. The reference solution is the actual upstream commit, used only for calibration.

| ID | Category | Repo (language) | Upstream change | Expected form | Difficulty |
|---|---|---|---|---|---|
| T01 | 4.1 feature/refactor | click (Python) | drop Python 3.10, 32 files (2026-11) | isolated | medium (breadth) |
| T02 | 4.1 feature/refactor | ky (TypeScript) | `beforeRetry` can change per-attempt options (2026-10) | inline | medium |
| T03 | 4.1 feature/refactor | commander.js (JavaScript) | `parse()` callable more than once (2024-12) | inline | medium |
| T04 | 4.2 bug fix | click (Python) | short help stops at "vs." (2026-09) | inline/self | easy: test names the faulty function |
| T05 | 4.2 bug fix | ky (TypeScript) | numeric `retry` drops object retry options (2026-09) | inline | medium: cross-file |
| T06 | 4.2 bug fix | click (Python) | styled `Usage:` prefix wraps early (2026-05) | inline | hard: symptom far from root cause |
| T07 | 4.3 polish | ky (Markdown) | tighten the readme's `retry` section | self | easy to do, hard to do well |
| T08 | 4.3 polish | commander.js (JavaScript) | naming/readability of `suggestSimilar.js` | self | easy to do, hard to do well |
| T09 | 4.4 ambiguous | click (Python) | deprecate names Click 9.0 refuses (2026-09; the first attempt was reverted) | inline, many round trips | hard: natural ambiguity |
| T10 | 4.4 hard | ky (TypeScript) | `maxResponseSize` option (2026-09) | isolated | hard: technical |

Every task folder has `task.json` (snapshot, setup, suites, checks), `prompt.md` (the one prompt for all arms), and `DESIGN.md` (what it tests, expected mode, the hypothesis and why). Depending on the task, it also has `setup/pre.patch` (the visible failing upstream tests for bug tasks), `hidden/` (the acceptance tests applied only at verification), `reference/solution.patch` (the upstream fix, used for calibration only), `checks/` (scripted acceptance) and `rubric.json` (polish tasks).

### Composition check against the brief (section 4)

| Category | Required | Here | Notes |
|---|---|---|---|
| 4.1 Multi-file refactoring / feature | 3–4 | **3** (T01–T03) | each ≥3 coordinated files; isolated (T01) and inline (T02, T03) both expected |
| 4.2 Bug fixes with real failing tests | 3 | **3** (T04–T06) | real upstream regression tests; localization easy / cross-file / symptom≠root cause |
| 4.3 Aesthetic micro-tasks | 2 | **2** (T07, T08) | copy polishing and naming cleanup; scripted checks + blinded rubric |
| 4.4 High-difficulty / ambiguous | 2 | **2** (T09, T10) | one naturally ambiguous, one technically hard; both stay in the report whatever the outcome |
| **Total** | 10–11 | **10** | |

**Languages:** Python 4 (T01, T04, T06, T09), TypeScript 4 (T02, T05, T07, T10), JavaScript 2 (T03, T08).
**Difficulty:** easy 1 (T04), medium 4 (T01, T02, T03, T05), hard 3 (T06, T09, T10), plus 2 polish tasks whose difficulty is in the quality bar.
**Modes expected:** isolated 2 (T01, T10), inline 6, self 2 (T07, T08). These are hypotheses about what Arm C will do, recorded so the report can compare them with what it actually did.
**Age of the upstream changes:** 9 of 10 are from May–November 2026. T03 is from December 2024 and is likely in the training data of current models; see its DESIGN.md for the sensitivity analysis to report.

Tasks were chosen for realism and for the brief's coverage requirements, never for how likely Arm C is to win. The expected savings in each DESIGN.md are hypotheses to test. Several tasks (T04, T07, T08, T09, T10) are expected to show small, zero or negative savings.

### Extension track (Multi-turn & High-Context, reported separately)

Kept separate from the 10-task core summary so the core table stays apples-to-apples against the brief:

| ID | Category | Repo (language) | Setup | Expected form |
|---|---|---|---|---|
| E01 | E1 multi-turn | ky (TypeScript) | `T02` split into 3 sequential user turns in one session (`--session-id`) | inline |
| E02 | E2 high-context | click (Python) | Turn 1 seeds ~420KB repo `contextPack` (>=100K tokens); Turn 2 runs `T06` fix | isolated (`high_context`) |

Automated runner: `python3 tools/bench.py run <task|all> --campaign <id> [--config config/campaigns/<group>.json] [--track core|extension|all] --arm <all|A|B|C|A,C> [--run N] [--resume] [--dry-run]`.

When reusing an unchanged baseline arm from another compatible campaign, pass `--reuse-arm ARM=CAMPAIGN_ID` to `bench.py report` (e.g. `--reuse-arm B=v0.8.6__g2_sol_luna`) so `report.md` and `summary.json` explicitly disclose the non-contemporaneous source and verify model/plugin/pricing parity.

Every `run_cell` executes in a fresh external sandbox directory outside this checkout (`$BENCH_SANDBOX_ROOT` or system temp dir), exports only credentials matching the active arm's providers, classifies provider/CLI outages as `harness_error` (preserving completed cells and retrying under the next index), and audits transcripts for out-of-workspace reads or secret patterns.

## How the brief's constraints are met

| Requirement | Where |
|---|---|
| Same snapshot, prompt, acceptance for all arms; neutral prompts | one `prompt.md` and one verifyCommand per task; prompts never mention models, planning or delegation (docs/PROTOCOL.md §2) |
| Resettable, no leakage | `bench.py prepare` builds a history-free golden snapshot once; `bench.py reset` gives every cell a fresh copy; per-cell plugin storage (PROTOCOL §4) |
| Automated pass/fail | `bench.py verify`: existing tests restored, hidden upstream tests applied, F2P/P2P lists frozen by calibration (docs/VALIDATION.md) |
| Alternative adjudication for 4.3 | scripted checks + 3 blinded reviews, frozen pass rule (docs/ADJUDICATION.md) |
| One cost convention | `config/pricing.json` + one formula for every step of every arm (docs/RECORDING.md) |
| Budget caps identical | `bench.py meter` enforces one per-task USD cap from the same table for all arms; the plugin's own budget is off |
| Rework rounds | from the plugin's session history: round trips, first-wave delegations, rework rounds, modes used (RECORDING) |
| Quality side effects | pass-to-pass tests broken, per run (RECORDING) |
| No dropping of unfavourable samples | the report lists every task and every missing cell; T09 and T10 are marked "stays in the report" |

## Quick start

Requirements: git, Python ≥ 3.11, Node 22, npm, network access to GitHub, PyPI and npm.

```bash
# 0. Fill config/suite.json (model IDs, budget cap) and check config/pricing.json.
python3 tools/bench.py list
python3 tools/bench.py prepare all          # build the frozen start snapshots (installs dependencies)
python3 tools/bench.py calibrate all        # must report every task as valid before any run
python3 -m unittest discover -s tools/selftest -v   # tooling self-tests (synthetic data)
```

Then run `bench.py run all --campaign <id> --arm all --resume` (or follow the manual flow in `docs/PROTOCOL.md`), use `bench.py collect <results> --all` if re-scoring, and finish with `bench.py report --campaign <id>`.

## Validation status

All 12 tasks (`T01`–`T10`, `E01`–`E02`) have been prepared and runtime-calibrated (`status: valid`; see `docs/VALIDATION.md` and `tasks/*/calibration.json`):

- all twelve golden snapshots build with a single commit and no upstream history;
- every pre/hidden/reference patch applies, hidden patches touch only protected test paths, and golden + patches reproduces the upstream commit byte-for-byte;
- `parse_tap` strips temporary verification workspace prefixes so `ava` failure IDs stay deterministic across runs;
- tooling self-tests cover parsers, cost, meter, counterfactual parity, external sandbox / campaign drift guards, transcript audit, and report generation.

## Layout

```
config/      suite.json (arms, models, budget, timeouts), pricing.json, price-table-reference.json
docs/        PROTOCOL.md, RECORDING.md, ADJUDICATION.md, VALIDATION.md, requirements-brief.md
tasks/       T01 … T10
tools/       bench.py and benchlib/ (standard library only), selftest/, maintainer/
```

## Licences

The task patches and acceptance tests in `tasks/*/setup`, `tasks/*/hidden` and `tasks/*/reference` are excerpts of the upstream projects: click (BSD-3-Clause, © Pallets), ky (MIT, © Sindre Sorhus), commander.js (MIT, © TJ Holowaychuk and contributors). They stay under those licences. The repositories themselves are fetched from GitHub at the pinned commits by `bench.py prepare`.
