# `dsh-orchestrator v0.8.6` Empirical Benchmark Summary (Dev + Held-out)

- **Plugin Version**: `dsh-orchestrator 0.8.6 (deeeb1e)`
- **Benchmark Scope**: `dsh-benchmark` (Dev: 10 core + 2 extension tasks; Held-out: 6 unseen tasks, `n = 3` runs per cell, including 3-reviewer blinded rubrics on `T07`/`T08`)
- **Completed Campaigns**: 5 campaigns (Dev G2 / G3 / G4 + Held-out G2 / G4; 396 valid adjudicated cell records total, excluding aborted exploratory & diagnostic smoke runs; G1 Qwen replication cancelled)

> **Provenance & Comparability Disclosures**:
> 1. **Dev G3 (`v0.8.6__g3_astra62_luna`)** reuses Arm B (`gpt-6-luna`) from Dev G2 (source cap `$4` vs target `$15`; source did not hit budget) and includes 1 retried `harness_error` (`T03/C`).
> 2. **Dev G4 (`v0.8.6__g4_sol_ds`)** reuses Arm A (`gpt-6.2-sol`) from Dev G2 (matching `$4 / 25m` caps). Due to `workbuddy` CN quota exhaustion (`code 14018`) and rate limits (`code 6004`), cheap cells ran across `workbuddy` (48 cells), `workbuddy-global` (17 cells), and `workbuddy-global/deepseek-v4.1-flash-sg` (7 cells) under identical DeepSeek Official Peak pricing, with 31 additional unjudged `harness_error` attempts (25 Core, 6 Extension).
> 3. **Held-out G4 (`heldout_v086__g4`)** locks a single DS route (`qwen-token-plan-cn/deepseek-v4.1-flash-1017`, `0` harness errors), reuses contemporaneous Arm A from Held-out G2 (matching `$4 / 25m` caps), and runs `D2` unpaired.
> 4. All USD figures are computed from frozen `config/pricing.json` rates rather than provider invoices.

---

## 1. Dev Suite Results (10 Core + 2 Extension Tasks, `n = 3`)

### 1.1 Core Track (10 tasks × 3 runs = 30 cells per arm)

| Campaign | Model Pair (Flagship + Cheap) | Pass Rate A / B / C | 10-Task Mean Sum A / B / C (USD) | \$/pass A / B / C | Cost Saving C vs A | Frontier Steps A → C (Saved) | Mean Rework C |
|---|---|---:|---:|---:|---:|---:|---:|
| **Dev G2** | `gpt-6.2-sol` + `gpt-6-luna` | **80% / 53% / 80%** | `$3.95 / $0.16 / $2.34` | `$0.493 / $0.030 / $0.292` | **41%** | `534.0 → 171.3` (**-68%**) | `0.33` |
| **Dev G3** | `gpt-6.2-astra` + `gpt-6-luna` | **80% / 53%*(reused)* / 70%** | `$9.09 / $0.16* / $7.26` | `$1.136 / $0.030* / $1.038` | **20%** | `474.3 → 100.7` (**-79%**) | `0.03` |
| **Dev G4** | `gpt-6.2-sol` + `deepseek-v4.1-flash` (`workbuddy`) | **80%*(reused)* / 93% / 80%** | `$3.95* / $1.25 / $2.95` | `$0.493* / $0.134 / $0.368` | **25%** | `534.0 → 161.3` (**-70%**) | `0.10` |

> Note: Including the 13 (Arm B) and 12 (Arm C) `harness_error` retry spend in Dev G4 Core yields all-attempt `$/pass` of **`$0.138`** (B) and **`$0.427`** (C), narrowing C's effective saving vs shared A from `25.3%` to `~13.5%`.

### 1.2 Blinded Quality Rubrics (`T07` Docs Rewrite & `T08` Readability, 3 Independent Reviewers, 5.0 Scale)

| Campaign | `T07` Mean A / B / C | `T08` Mean A / B / C | Notes |
|---|---:|---:|---|
| **Dev G2 (`Sol + Luna`)** | `4.33 / 3.47 / 4.33` | `5.00 / 4.20 / 4.67` | C passed `3/3` on both, clearly outperforming B (`1/3` on `T07`, `2/3` on `T08`) |
| **Dev G3 (`Astra6.2 + Luna`)** | `4.27 / 3.47* / 4.40` | `4.73 / 4.20* / 4.33` | All `3/3` pass |
| **Dev G4 (`Sol + DS Flash`)** | `4.33* / 4.07 / 4.80` | `5.00* / 4.53 / 4.87` | All `3/3` pass; flagship-planned C scored notably higher in quality than solo DS Flash B |

### 1.3 Extension Track (`E01` Multi-Turn & `E02` High-Context, 2 tasks × 3 runs = 6 cells per arm)

| Campaign | Pass Rate A / B / C | Total Cost A / B / C (USD) | Frontier Steps A → C | Key Observation |
|---|---|---:|---:|---|
| **Dev G2 (`Sol + Luna`)** | `50% / 50% / 50%` | `$1.57 / $0.08 / $1.24` | `117.3 → 68.7` | `E01` `0/3`, `E02` `3/3` across all arms |
| **Dev G3 (`Astra6.2 + Luna`)** | `50% / 50%* / 50%` | `$5.36 / $0.08* / $2.93` | `168.7 → 42.0` | Same pattern |
| **Dev G4 (`Sol + DS Flash`)** | `50%* / 100% / 50%` | `$1.57* / $0.39 / $1.59` | `117.3 → 69.0` | On `E01`, B passed `3/3` (with 2 timeouts after 0–1 turns), while C inherited Sol's `0/3` blind spot |

---

## 2. Held-out Blind Suite Results (6 Unseen MIT Repos, `n = 3`, Pre-Registered)

Tasks span `pallets-eco/blinker` (`H01` `has_signal`, `H04` `muted_all`), `lukeed/clsx` (`H02` `join-strings`, `H05` `lite/joinClasses` compat + runnable docs), and `chalk/supports-color` (`H03` `options.env` isolation, `H06` `options.maxLevel` clamp).

### 2.1 Held-out G2 (`Sol + Luna`, 5 Paired Arms `A/B/C/D1/D2`, 90 cells, `0` errors, actual spend `$3.68`)
- Stage-1 stop threshold (first-to-stop): **`10 min / $1.0`**; Strategy cap: **`25 min / $4.0`**; `D1/D2` share identical Stage-1 snapshots & public gate outcomes via `pairId`.

| Arm | Pass Rate (18 runs) | 6-Task Mean Sum | \$/pass | All-att \$/pass | P50 / P90 Wall | Frontier Steps | Escalation / Gate False-Pass |
|---|---:|---:|---:|---:|---:|---:|---|
| **A (`gpt-6.2-sol`)** | **94%** (17/18) | `$0.65` | `$0.115` | `$0.115` | `162s / 235s` | `98.7` | – |
| **B (`gpt-6-luna`)** | **83%** (15/18) | **`$0.03`** | **`$0.007`** | **`$0.007`** | `200s / 257s` | `0.0` | – |
| **C (`Sol + Luna`)** | **94%** (17/18) | `$0.50` | `$0.089` | `$0.089` | `208s / 411s` | `55.3` | **23%** cheaper & **44%** fewer frontier steps vs A; **100%** recovery on `H05` |
| **D1 (`Luna→Sol` clean)** | **83%** (15/18) | `$0.04` | `$0.007` | `$0.007` | `213s / 281s` | `0.0` | `Escalated: 0/18`, **`False-pass: 3`** (`H05`) |
| **D2 (`Luna→Sol` patch)** | **83%** (15/18) | `$0.04` | `$0.007` | `$0.007` | `213s / 281s` | `0.0` | `Escalated: 0/18`, **`False-pass: 3`** (`H05`) |

### 2.2 Held-out G4 (`Sol + qwen-token-plan-cn/deepseek-v4.1-flash-1017`, `B/C/D2` 54 cells + Reused G2 Arm A, `0` errors, actual spend `$2.59`)
- Stage-1 stop threshold (first-to-stop): **`14 min / $1.0`**; Strategy cap: **`25 min / $4.0`**.

| Arm | Pass Rate (18 runs) | 6-Task Mean Sum | \$/pass | All-att \$/pass | P50 / P90 Wall | Frontier Steps | Escalation / Gate False-Pass |
|---|---:|---:|---:|---:|---:|---:|---|
| **A (`gpt-6.2-sol`)*** | **94%** (17/18) | `$0.65` | `$0.115` | `$0.115` | `162s / 235s` | `98.7` | Reused from Held-out G2 |
| **B (`ds-v4.1-flash-1017`)** | **100%** (18/18) | **`$0.14`** | **`$0.024`** | **`$0.024`** | `83s / 132s` | `0.0` | `3/3` on all 6 tasks |
| **C (`Sol + DS Flash`)** | **100%** (18/18) | `$0.57` | `$0.095` | `$0.095` | `89s / 172s` | `49.0` | **4×** more expensive & `40s` slower P90 than B |
| **D2 (`DS Flash→Sol`)** | **100%** (18/18) | `$0.15` | `$0.025` | `$0.025` | **`76s` / 137s** | `0.0` | `Escalated: 0/18`, `False-pass: 0` |

---

## 3. Cross-Experiment Conclusions & Policy Guidance

1. **Upfront Orchestration (`Arm C`) Depends on Capability Gap & Gate Completeness**:
   - **Weaker cheap model + incomplete public gate (`Sol + Luna`)**: `Arm C` delivers clear standalone value — lifting Dev pass rate from `53% → 80%` (**41%** cheaper than A) and Held-out from `83% → 94%` (**23%** cheaper than A, rescuing `H05` where `publicGateFalsePass = 3` prevented `D1/D2` from escalating).
   - **Strong cheap model + low-latency route (`DS Flash` via `qwen-token-plan-cn`)**: `B / D2` achieves **100%** on Held-out (`$0.024–$0.025/pass`, P90 `132–137s`) and **93%** on Dev Core; upfront `Sol` planning adds `~4×` cost on Held-out and propagates `Sol`'s task-specific blind spots (`T02`/`E01`/`T09`) on Dev.
2. **Upgrading the Planner Alone (`Sol → Astra6.2`, Dev G3)** further reduced frontier steps (`-68% → -79%`) and rework (`0.33 → 0.03`), but lowered Core pass (`80% → 70%`) and raised cost per pass (`$0.292 → $1.038`).
3. **Provider Latency Matters**: Moving `DS Flash` from `workbuddy` (Dev G4: `~551s` mean wall, 31 harness errors) to `qwen-token-plan-cn` (Held-out G4: **`76–83s` P50, `132–137s` P90, `0` errors**) eliminated timeout/transport bottlenecks.

---

## 4. Source Reports & Protocol Links
- Dev G2: [report.md](../runs/campaigns/v0.8.6__g2_sol_luna/results/_report/report.md)
- Dev G3: [report.md](../runs/campaigns/v0.8.6__g3_astra62_luna/results/_report/report.md)
- Dev G4: [report.md](../runs/campaigns/v0.8.6__g4_sol_ds/results/_report/report.md)
- Held-out G2: [report.md](../runs/campaigns/heldout_v086__g2/results/_report/report.md)
- Held-out G4: [report.md](../runs/campaigns/heldout_v086__g4/results/_report/report.md)
- Held-out Pre-Registration & Hashes: [heldout-v086-protocol-freeze.md](heldout-v086-protocol-freeze.md)
