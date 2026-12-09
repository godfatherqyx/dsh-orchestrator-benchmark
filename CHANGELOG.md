# Changelog

## 1.3.2

- **Arm Subset Execution (`--arm A,C`)**: `bench.py run` now accepts comma-separated arm lists (e.g. `--arm A,C`), validating against configured arms while preserving randomized task/arm interleaving.
- **Zero-Copy Reused Baseline Reporting (`--reuse-arm`)**: `bench.py report` now supports `--reuse-arm ARM=CAMPAIGN_ID` to import an unchanged baseline arm from another compatible campaign without copying cell directories, verifying model/plugin/pricing consistency, recording `reusedArms` in `summary.json` and `reusedFrom` in `runs.csv`, and emitting an explicit non-contemporaneous provenance disclosure in `report.md`.
- **Group 3 Config (`g3-gpt62astra-gpt6luna.json`)**: Added frozen overlay for `openai-codex/gpt-6.2-astra` + `openai-codex/gpt-6-luna` (`perTaskUsd: 15.0`, `totalUsd: 150.0`, `perTaskMinutes: 25`).

## 1.3.1

- **Config Overlay Support (`--config`)**: Added `--config <overlay.json>` to `bench.py run`, `report`, and `rubric` (plus `BENCH_SUITE_CONFIG`) to deep-merge per-campaign model/budget/timeout settings onto `config/suite.json` without dirtying tracked suite files, freezing merged `frozen-suite.json` and verifying overlay SHA-256 on `--resume`.
- **Three Frozen Campaign Overlays (`config/campaigns/`)**: Added `g1-qwen4max-qwen38flash.json`, `g2-gpt62sol-gpt6luna.json`, and `g3-gpt6astra-dsv41flash.json`, and synced `suite.json` `pluginVersion` to `dsh-orchestrator 0.8.6 (deeeb1e)`.

## 1.3.0

- **External sandbox isolation (B1)**: `run_cell` now executes each cell inside a fresh temporary directory outside the benchmark checkout (`/tmp/dsh-bench-...` or `$BENCH_SANDBOX_ROOT`) with isolated `plugin-storage`, preventing cross-arm or `tasks/` reads.
- **Harness error classification & retry indexing (B2)**: Non-zero exits and provider/auth errors (HTTP 429, 401/403, network/upstream failures) are classified as `outcome: "harness_error"`, excluded from arm pass/cost averages, and retried under the next run index on `--resume`.
- **Per-campaign isolation & drift guard (B3)**: Added `--campaign <id>` to `run`, `report`, and `rubric`, freezing `campaign.json` / `frozen-suite.json` / `frozen-pricing.json`, moving incomplete runs to `_aborted/`, and refusing `--resume` on config/pricing/plugin drift.
- **Process-group cleanup & resilient meter (B4)**: `subprocess.Popen(..., start_new_session=True)` + `os.killpg` cleanup, driver-side timeout deadline, and `try/except` protection in `usage.meter`.
- **Scoped credentials & transcript audit (B5)**: `build_dsh_env` exports only keys matching active arm providers; `collect` scans transcripts for secret patterns and out-of-workspace path reads.
- **TAP temp-path normalization (B6)**: `parse_tap` strips temporary verification workspace prefixes before merging test IDs; re-calibrated `T10`.
- **Host environment provenance, report metrics & CI (B7, B8, B11)**: Updated `environment.mode` to `"host"`, recorded `hostEnv`/`suiteCommit`, added `$/pass` (`costPerPassUsd`) and `harnessErrors` to `report.md`, synced docs, and added GitHub Actions CI.

## 1.2.0

- Aligned `collect.py` counterfactual formula (`v0.8.4` parity), added `collect --all`, `o3` pricing parity, and provenance warnings.

## 1.1.0

- Added headless `bench.py run` driver, `E01`/`E02` extension track, `--resume`, `totalUsd` guard, and `T07`/`T08` hardened checks.

## 1.0.0

- Initial calibrated 10-task benchmark suite (`T01`–`T10`).
