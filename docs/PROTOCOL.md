# Run protocol

How to run the suite so the three arms differ only in the model configuration. Every rule here applies to all arms alike.

## 1. Before the campaign (once)

1. **Fill and freeze the configuration.**
   - `config/suite.json`: the flagship and cheap model IDs (`models.*`), `runsPerCell` (default 3), the per-task budget cap and timeout, `paths.pluginStorageDir`.
   - `config/pricing.json`: make sure both models have entries (prefilled from the plugin's v0.8.4 price table, verified by its author 2026-12-03; re-check against the vendors' price pages). A free model is priced at 0; add `quotaPerStep` / `quotaPer1MTokens` if quota consumption is the cost you want to report.
   - Record the SHA-256 of both files in your lab notes. `bench.py meter` stores the pricing hash in every run; any change after the first run invalidates the comparison.
2. **Prepare and calibrate every task** (needs network for git and package registries):
   ```bash
   python3 tools/bench.py prepare all
   python3 tools/bench.py calibrate all     # exits non-zero if any task is invalid
   ```
   `calibrate` proves for each task that the start snapshot fails, the upstream reference passes, and which tests are fail-to-pass, pass-to-pass and flaky (docs/VALIDATION.md). Do not start runs while any task is `invalid`. After the first `prepare`, the ky tasks freeze their resolved dependency tree in `tasks/*/setup/package-lock.json`; keep those files.
3. **Install DSH-Orchestrator 0.8.5** (commit `c7772d1`) in DSH. Record the DSH version. `bench.py run` automatically snapshots `pluginVersion`, `resolvedModels`, `suiteCommit`, and `hostEnv` into each cell's `meta.json`.
4. **Pilot.** Run T04 and T07 once in each arm (not counted). Check that
   - Arms A and B show **no orchestrator text** in the transcript (the plugin is installed but disabled for them; its telemetry still records usage with role `single`);
   - `usage.jsonl` fills during the run and `record.json` prices it without `unpriced` models;
   - the budget cap is roughly 3× the Arm-A cost of the most expensive task. Adjust `budget.perTaskUsd` now, never later.

## 2. The arms

| | DSH session model | Plugin global config | Notes |
|---|---|---|---|
| **A** | flagship | `defaultEnabled: false` | plugin installed, orchestration off |
| **B** | cheap | `defaultEnabled: false` | plugin installed, orchestration off |
| **C** | flagship (as Planner) | `config/suite.json` → `arms.C.pluginGlobalConfig` | Planner = flagship, Executor = cheap, `executionMode: auto` |

Shared by all arms and never varied: the start snapshot, the prompt file, the acceptance (`bench.py verify`), the per-task budget cap and timeout (enforced by `bench.py meter` from one price table), the DSH version, tool permissions, system prompt and any user-level instructions (`AGENTS.md`/memory files must be empty or identical), and the absence of a human in the loop. Arm C has no Reviewer model and no fallback Executor, so exactly two models are involved. The plugin's own budget feature is off (`sessionBudgetUsd: 0`) because only Arm C could use it; the benchmark's identical cap applies instead.

Set arm configuration **before** the session starts, in the plugin's host configuration — never with `/orchestrator` commands inside the run, which could enter the conversation.

## 3. Order of runs

For each repetition `r = 1..runsPerCell`, take the tasks in a random order (seeded, recorded), and for each task run the three arms in a random order. This interleaves arms over time, so provider-side drift (load, silent model updates, rate limits) hits all arms alike. Do not run "all of Arm A first".

## 4. Automated runner & isolated execution (recommended)

```bash
python3 tools/bench.py run all --campaign <id> --track all --arm all --resume
python3 tools/bench.py report --campaign <id>
```

- **External sandbox (B1)**: Each cell copies its golden workspace to a temporary sandbox outside the benchmark checkout (`/tmp/dsh-bench-...` or `$BENCH_SANDBOX_ROOT`) and runs DSH there with an isolated `plugin-storage`, preventing agents from reading `tasks/`, `reference/`, `hidden/`, or sibling arm directories.
- **Scoped credentials (B5)**: `build_dsh_env` forwards only credential keys matching the active arm's configured providers (or none when `DSH_PASS_CREDENTIALS=none`).
- **Campaign isolation & drift guard (B3)**: `--campaign <id>` freezes `frozen-suite.json`, `frozen-pricing.json`, and `campaign.json` under `runs/campaigns/<id>/`, moves incomplete runs into `_aborted/`, and refuses `--resume` if config, pricing, or plugin version changed.
- **Harness error classification (B2)**: Non-zero DSH exits and provider/auth outages (429, 401/403, network/upstream errors) are recorded as `outcome: "harness_error"` without scoring agent pass/fail, and `--resume` retries under the next run index.

## 5. Manual per-cell flow (legacy / debugging)

```bash
CELL=$(python3 tools/bench.py reset T05 C 1)      # fresh copy of the golden workspace
```

1. **Isolate the plugin storage.** Preferably start a fresh DSH process whose plugin `storageDir` is `$CELL/plugin-storage` (empty). If one long-lived DSH process is used instead, record the DSH session ID and pass it with `--root-session` to `meter` and `finish`, so only that session and its Workers are counted.
2. **Configure the arm** (section 2), open a new DSH session with its working directory set to `$CELL/workspace`.
3. **Start the meter** in a second terminal; it records usage and enforces the cap and the timeout:
   ```bash
   python3 tools/bench.py meter "$CELL" --storage "$CELL/plugin-storage" [--root-session <id>]
   ```
4. **Send the prompt**: the full content of `tasks/<task>/prompt.md`, verbatim, as the first and only user message. Do not answer questions or add guidance during the run. If the agent asks a question and stops, the run ends there (outcome `completed`, verified as is).
5. **End of run.** The run ends when the agent stops on its own, or when the meter exits with code 3 (budget) or 4 (timeout). In the last two cases interrupt the agent immediately. Then create `$CELL/STOP` if the meter is still running.
6. **Finish:**
   ```bash
   python3 tools/bench.py finish "$CELL" --storage "$CELL/plugin-storage" --wall-seconds <s> [--outcome harness_error]
   ```
   This copies the plugin storage, runs the verifyCommand on the workspace (on a scratch copy; the workspace is kept untouched as evidence), and writes `record.json`.
7. Optionally export the DSH transcript into `$CELL/transcript/`. Keep everything; never re-run a cell under the same index. A run lost to an infrastructure fault (provider outage, crash of the harness) is recorded as `harness_error` and re-run under a new index; the reason goes into the lab notes. Agent failures are never re-run.

## 6. After all cells

```bash
python3 tools/bench.py rubric packets T07 --campaign <id> && python3 tools/bench.py rubric packets T08 --campaign <id>
# collect 3 blinded reviews per packet (docs/ADJUDICATION.md), then:
python3 tools/bench.py rubric score T07 --campaign <id> && python3 tools/bench.py rubric score T08 --campaign <id>
for c in runs/campaigns/<id>/results/T07-*/*/run-* runs/campaigns/<id>/results/T08-*/*/run-*; do python3 tools/bench.py collect "$c"; done
python3 tools/bench.py report --campaign <id>
```

`report.md` lists every task, including those where orchestration does not pay off, `$/pass` per arm, `harness_error` counts, and any missing cells.

## Execution environment

Runs execute on the host (`environment.mode = "host"`) inside isolated external `/tmp` sandboxes and record OS, architecture, Python, Node, and git versions in every `meta.json` and `record.json`. Run one cell at a time per plugin storage directory; parallel cells need separate DSH processes and storage directories.
