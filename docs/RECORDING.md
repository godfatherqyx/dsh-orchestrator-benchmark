# Recording conventions

What is recorded for every cell, how it is converted into the metrics of the requirements (section 6), and why.

## Files per cell

`runs/results/<task>/<arm>/run-<n>/`

| File | Written by | Content |
|---|---|---|
| `meta.json` | `reset`, `meter`, `finish` | task, arm, run, times, outcome (`completed`, `budget_exceeded`, `timeout`, `harness_error`), wall time, pricing hash, cap, session IDs |
| `workspace/` | `reset`, then the agent | the agent's final working tree (kept as evidence) |
| `usage.jsonl` | `meter` | every model step seen during the run, one JSON object per line |
| `meter.json` | `meter` | running cost, last poll, why the meter stopped |
| `plugin-storage/` | `finish` | copy of the plugin's `state.json`, `telemetry.json`, `telemetry.json.wal.jsonl` |
| `verify/` | `finish` (verifyCommand) | `result.json`, `raw.json`, `agent.patch`, `changes.json`, suite and check logs |
| `rubric/scores.json` | `rubric score` | polish tasks only |
| `record.json` | `finish` / `collect` | the row used by the report |

## Cost

**Source.** DSH-Orchestrator records one usage entry per model step for every DSH session — including sessions with orchestration disabled (role `single`) — so all three arms are measured by the same code path. The meter polls the plugin's telemetry file and its write-ahead log every 2 s and appends new entries to `usage.jsonl`. This avoids two plugin limits that would otherwise lose data: telemetry keeps at most 1,000 steps per session and 100 sessions, and the log file is deleted when it is compacted. Steps of child sessions (isolated Workers, subagents) are included via their `parentSessionId`.

**Conversion.** One formula and one frozen price table (`config/pricing.json`) for all arms. Per step:

```
usd = (uncachedInput × input + cacheWrite × cacheWrite_rate + cacheRead × cacheRead_rate + output × output_rate) / 1,000,000
```

- `cacheWrite_rate` falls back to `input` when a model has none; tiered models use the tier whose `inputTokensAbove` is exceeded by the step's billed input (uncached + cache read + cache write). This is the same formula as the plugin's own `calculateStepCost`; only the table differs.
- Failed attempts that were retried (`isAttempt`) are included: the provider billed them.
- Reasoning tokens are counted inside `output`, as DSH reports them; `record.json` also lists them separately.
- A model missing from the table makes the run's cost incomplete; `record.json` then carries `costWarning`, and the report must not be published until the table is fixed and `collect` re-run.
- Quota: if the cheap model is billed by quota, set `quotaPerStep` / `quotaPer1MTokens` in its pricing entry. Quota is reported in `cost.quota`, never added to USD.

**Reported.** Per cell: total USD, USD by role (`planner`, `executor`, `single`; reviewer unused), USD by model, token totals, step count. Per task and arm: mean and median over runs. The report computes `saving C vs A = 1 − cost_C / cost_A` per task and overall.

**Budget cap.** `budget.perTaskUsd` is enforced by the meter from the same table, for every arm, and ends the run immediately (outcome `budget_exceeded`). The run is still verified: it passes only if the work was already complete.

## Pass rate

`pass` comes from the verifyCommand (`bench.py verify`), never from the agent's own statements or from a human looking at the result:

- tasks 4.1, 4.2, 4.4 — every calibrated fail-to-pass test passes, no calibrated pass-to-pass test fails, every required check passes;
- tasks 4.3 — the scripted checks pass **and** the blinded rubric passes (docs/ADJUDICATION.md).

Per arm: mean over tasks of each task's pass fraction across its runs. Each task weighs the same, whatever its number of tests. The report also gives, per task, `pass recovery C vs B = (pass_C − pass_B) / (pass_A − pass_B)` when Arm A beats Arm B.

## Rework rounds (Arm C)

Counted from the session history the plugin keeps in `state.json` for the run's root session, with timestamps:

| Event | History types |
|---|---|
| delegation, inline | `handoff` |
| delegation, isolated | `isolated_handoff` (one per Worker) |
| delegation, warm rework of a Worker | `isolated_resume` |
| self-execution (`mode: "self"`, not a delegation) | `planner_self_execute` |
| return of control to the Planner | `handback`, `final_review`, `isolated_complete`, `isolated_failed`, `isolated_stopped`, `worker_hard_cap` |

- **Round trips** = number of delegations; each one ends with a return of control to the Planner.
- **First-wave delegations** = delegations made before the first return in the run. Parallel Workers launched together count as first wave.
- **Rework rounds** = round trips − first-wave delegations: every delegation made after the Planner has seen delegated work come back. This is the orchestration tax the requirements ask to quantify.
- **Modes used** = the set of `inline`, `isolated`, `resume`, `self` that occurred, which shows whether Arm C exercised all three modes across the suite.

The plugin keeps at most 50 history entries per session. If a run reaches that, `historyTruncated` is set and a lower bound is computed from telemetry (Planner→Executor switches in the root session plus the number of isolated Worker sessions). The report shows truncated runs.

Arms A and B have no delegations; their rework fields are empty, not zero.

## Quality side effects

The verifyCommand runs the repository's own test suites on a scratch copy of the final workspace, with the existing tests restored from the start snapshot. A **broken existing test** is a calibrated pass-to-pass test (it passed at the start and with the upstream fix, in every calibration repeat) that fails. Recorded per cell as `sideEffects.brokenExistingTests` and the list of test IDs; the report counts runs with at least one. Type checks, builds, lint and format checks that are part of a task's suites count the same way. Flaky tests found by calibration are excluded from both lists, so they cannot create false side effects.

## Counterfactual calibration & provenance

For Arm C, `collect.py` computes `pluginCounterfactual` using the same formula as `dsh-orchestrator` v0.8.4 (`calculateOrchestratorSavings` in `src/pricing.js`):

- Steps are grouped by session (`sid`) so independent isolated Workers never interleave cache hits with the root Planner session.
- `plannerSteadyHitUsed` measures the Planner's own same-route steady cache hit rate and is used when estimating counterfactual Planner-only costs on switches and Executor steps; pure `self` / non-switch Planner steps preserve their exact recorded tokens (including cold-start `cacheWrite`), so pure `self` runs report `estSavedUsd = 0`.
- When at least 3 Planner steps have `output > 0`, counterfactual Executor output tokens are capped at `1.5×` the Planner's mean output (`executorCfOutputCap`) to prevent verbose small models from inflating estimated Planner-only cost.
- `switchTaxUsd` and `orchestrationTaxUsd` (`switchTax + reviewer + rework`) are recorded alongside `plannerOnlyUsd` (`formulaVersion: "0.8.4"`).
- `meta.json` and `record.json` store `pluginVersion`, `resolvedModels`, `suiteConfigSha256`, and `pricingSha256`; `report.py` checks these across cells and emits a warning if mixed versions or pricing hashes are detected.

## Wall time

`finish --wall-seconds` records the time from sending the prompt to the end of the run. Reported, not used in pass or cost.
