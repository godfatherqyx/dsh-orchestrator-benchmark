"""Aggregate record.json files into the per-arm metrics of the requirements (section 6).

Every task stays in every table, including tasks where orchestration loses. Missing
cells are listed, never silently dropped.
"""
from __future__ import annotations

import csv
import statistics
from pathlib import Path

from .common import BenchError, all_task_ids, load_json, load_suite_config, load_task, log, now_iso, runs_root, write_json


def _mean(xs):
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else None


def _fmt(x, nd=3, pct=False):
    if x is None:
        return "–"
    return f"{x * 100:.0f}%" if pct else f"{x:.{nd}f}"


def _quantile(xs: list[float], q: float) -> float | None:
    vals = sorted(x for x in xs if x is not None)
    if not vals:
        return None
    if len(vals) == 1:
        return float(vals[0])
    idx = (len(vals) - 1) * q
    lo = int(idx)
    hi = min(lo + 1, len(vals) - 1)
    frac = idx - lo
    return float(vals[lo] * (1 - frac) + vals[hi] * frac)


def _summarize_track(task_ids: list[str], per_task: dict, arms: list[str]) -> dict:
    summary = {}
    for arm in arms:
        cells = [per_task[t]["arms"][arm] for t in task_ids]
        pass_rate = _mean([x["passRate"] for x in cells])
        total_usd = sum(x["meanUsd"] or 0 for x in cells)
        all_attempt_usd = sum(x.get("allAttemptMeanUsd") or 0 for x in cells)
        expected_passes = (pass_rate * len(task_ids)) if (pass_rate is not None and task_ids) else 0.0
        wall_all = [w for x in cells for w in (x.get("wallSecondsList") or [])]
        esc_runs = sum(x.get("escalatedRuns", 0) for x in cells)
        esc_total = sum(x.get("escalationTotalRuns", 0) for x in cells)
        summary[arm] = {
            "passRate": pass_rate,
            "totalMeanUsd": total_usd,
            "allAttemptTotalMeanUsd": all_attempt_usd,
            "costPerPassUsd": round(total_usd / expected_passes, 4) if expected_passes > 0 else None,
            "allAttemptCostPerPassUsd": round(all_attempt_usd / expected_passes, 4) if expected_passes > 0 else None,
            "p50WallSeconds": round(_quantile(wall_all, 0.50), 1) if wall_all else None,
            "p90WallSeconds": round(_quantile(wall_all, 0.90), 1) if wall_all else None,
            "totalMeanFrontierSteps": sum(x["meanFrontierSteps"] or 0 for x in cells),
            "meanReworkRounds": _mean([x["meanReworkRounds"] for x in cells]),
            "governanceEvents": sum(x["governanceEvents"] for x in cells),
            "runsBreakingTests": sum(x["runsBreakingTests"] for x in cells),
            "runsTouchingProtectedTests": sum(x["runsTouchingProtectedTests"] for x in cells),
            "stoppedByBudget": sum(x["stoppedByBudget"] for x in cells),
            "stoppedByTimeout": sum(x["stoppedByTimeout"] for x in cells),
            "harnessErrors": sum(x["harnessErrors"] for x in cells),
            "leakageSuspectedRuns": sum(x["leakageSuspectedRuns"] for x in cells),
            "secretLeakRuns": sum(x["secretLeakRuns"] for x in cells),
            "escalationRate": (esc_runs / esc_total) if esc_total > 0 else None,
            "escalatedRuns": esc_runs,
            "escalationTotalRuns": esc_total,
            "rescuedRuns": sum(x.get("rescuedRuns", 0) for x in cells),
            "publicGateFalsePassRuns": sum(x.get("publicGateFalsePassRuns", 0) for x in cells),
            "regressedByEscalationRuns": sum(x.get("regressedByEscalationRuns", 0) for x in cells),
        }
    if summary.get("A", {}).get("totalMeanUsd"):
        summary["savingCvsA"] = 1 - summary["C"]["totalMeanUsd"] / summary["A"]["totalMeanUsd"]
    if summary.get("A", {}).get("totalMeanFrontierSteps"):
        summary["frontierStepsSavedCvsA"] = 1 - summary["C"]["totalMeanFrontierSteps"] / summary["A"]["totalMeanFrontierSteps"]
    c_est_total = sum(per_task[t]["arms"].get("C", {}).get("meanEstPlannerOnlyUsd") or 0 for t in task_ids)
    a_actual_total = summary.get("A", {}).get("totalMeanUsd") or 0
    if c_est_total > 0 and a_actual_total > 0:
        summary["counterfactualCalibration"] = {
            "armCEstPlannerOnlyUsd": round(c_est_total, 6),
            "armAActualUsd": round(a_actual_total, 6),
            "deltaUsd": round(c_est_total - a_actual_total, 6),
            "errorPct": round((c_est_total - a_actual_total) / a_actual_total, 4),
        }
    else:
        summary["counterfactualCalibration"] = None
    return summary


def _plugin_label(pv) -> str:
    if isinstance(pv, dict):
        return str(pv.get("label") or pv.get("version") or "").strip()
    return str(pv or "").strip()


def _model_pair_label(rm) -> str:
    if not isinstance(rm, dict):
        return ""
    f = rm.get("flagship") or {}
    c = rm.get("cheap") or {}
    fm = (f.get("model") or "").strip()
    cm = (c.get("model") or "").strip()
    if not fm and not cm:
        return ""
    fp = (f.get("provider") or "").strip()
    cp = (c.get("provider") or "").strip()
    fs = f"{fp}/{fm}" if fp and fm else fm
    cs = f"{cp}/{cm}" if cp and cm else cm
    return f"{fs} + {cs}".strip(" +")


def _suite_commit_label(sc) -> str:
    if isinstance(sc, dict):
        c = str(sc.get("commit") or "").strip()
        if not c:
            return ""
        return f"{c}{'-dirty' if sc.get('dirty') else ''}"
    return str(sc or "").strip()


def _iter_arm_records(results: Path, tid: str, arm: str) -> list[dict]:
    arm_dir = results / tid / arm
    if not arm_dir.is_dir():
        return []
    indexed: list[tuple[int, dict]] = []
    for d in arm_dir.iterdir():
        if not d.is_dir() or not d.name.startswith("run-"):
            continue
        f = d / "record.json"
        if not f.is_file():
            continue
        try:
            idx = int(d.name.split("-", 1)[1])
        except ValueError:
            idx = 999999
        indexed.append((idx, load_json(f)))
    indexed.sort(key=lambda pair: pair[0])
    return [r for _, r in indexed]


def _arm_model_label(models: dict | None, arm: str) -> str:
    if not isinstance(models, dict):
        return ""
    if arm == "A":
        f = models.get("flagship") or {}
        return f"{f.get('provider', '')}/{f.get('model', '')}".strip("/")
    if arm == "B":
        c = models.get("cheap") or {}
        return f"{c.get('provider', '')}/{c.get('model', '')}".strip("/")
    return _model_pair_label(models)


def _prepare_reused_arms(
    results: Path,
    config: dict,
    reuse_arms: dict[str, str] | None,
) -> tuple[dict[str, Path], dict[str, dict]]:
    if not reuse_arms:
        return {}, {}
    target_root = results.parent
    target_manifest = load_json(target_root / "campaign.json") if (target_root / "campaign.json").is_file() else {}
    target_suite = load_json(target_root / "frozen-suite.json") if (target_root / "frozen-suite.json").is_file() else config
    target_models = target_manifest.get("resolvedModels") or target_suite.get("models") or {}
    target_timeout = (target_suite.get("timeouts") or {}).get("perTaskMinutes")
    target_budget = (target_suite.get("budget") or {}).get("perTaskUsd")

    reused_dirs: dict[str, Path] = {}
    reused_meta: dict[str, dict] = {}
    for arm, src_id in reuse_arms.items():
        if arm not in ("A", "B", "C"):
            raise BenchError(f"Invalid --reuse-arm arm '{arm}'; expected A, B, or C")
        src_root = runs_root(config) / "campaigns" / src_id
        src_res = src_root / "results"
        if not src_res.is_dir():
            raise BenchError(f"Reused campaign results directory not found: {src_res}")
        src_manifest = load_json(src_root / "campaign.json") if (src_root / "campaign.json").is_file() else {}
        src_suite = load_json(src_root / "frozen-suite.json") if (src_root / "frozen-suite.json").is_file() else {}
        src_models = src_manifest.get("resolvedModels") or src_suite.get("models") or {}
        src_model = _arm_model_label(src_models, arm)
        tgt_model = _arm_model_label(target_models, arm)
        if src_model and tgt_model and src_model != tgt_model:
            raise BenchError(f"Cannot reuse Arm {arm} from '{src_id}': model mismatch ({src_model} != {tgt_model})")

        src_timeout = (src_suite.get("timeouts") or {}).get("perTaskMinutes")
        src_budget = (src_suite.get("budget") or {}).get("perTaskUsd")
        notes: list[str] = []
        if src_timeout is not None and target_timeout is not None and src_timeout != target_timeout:
            notes.append(f"timeout differs (source {src_timeout}m vs target {target_timeout}m)")
        if src_budget is not None and target_budget is not None and src_budget != target_budget:
            notes.append(f"budgetCapUsd differs (source ${src_budget} vs target ${target_budget})")

        reused_dirs[arm] = src_res
        reused_meta[arm] = {
            "sourceCampaign": src_id,
            "model": src_model or tgt_model,
            "pluginVersion": _plugin_label(src_manifest.get("pluginVersion")),
            "pricingSha256": src_manifest.get("pricingSha256"),
            "timeoutMinutes": src_timeout,
            "targetTimeoutMinutes": target_timeout,
            "budgetCapUsd": src_budget,
            "targetBudgetCapUsd": target_budget,
            "notes": notes,
        }
    return reused_dirs, reused_meta


def build_report(
    results: Path | None = None,
    *,
    reuse_arms: dict[str, str] | None = None,
    config_path: Path | str | None = None,
    track: str = "dev",
) -> dict:
    config = load_suite_config(config_path) if config_path is not None else load_suite_config()
    results = results or runs_root(config) / "results"
    reused_dirs, reused_meta = _prepare_reused_arms(results, config, reuse_arms)
    arms = list(config["arms"])
    runs_per_cell = config["runsPerCell"]
    rows = []
    missing = []
    per_task = {}
    plugin_versions: set[str] = set()
    pricing_hashes: set[str] = set()
    model_pairs: set[str] = set()
    suite_commits: set[str] = set()
    if track == "heldout":
        core_ids = all_task_ids(track="heldout")
        ext_ids = []
    else:
        core_ids = all_task_ids(track="core")
        ext_ids = all_task_ids(track="extension")
    for tid in core_ids + ext_ids:
        task, _ = load_task(tid)
        track = task.get("track", "core")
        per_task[tid] = {"track": track, "category": task["category"], "title": task["title"], "arms": {}}
        for arm in arms:
            arm_results_root = reused_dirs.get(arm, results)
            reused_from = reused_meta[arm]["sourceCampaign"] if arm in reused_meta else ""
            recs = _iter_arm_records(arm_results_root, tid, arm)
            valid_recs = [r for r in recs if r.get("outcome") != "harness_error"]
            harness_errs = [r for r in recs if r.get("outcome") == "harness_error"]
            for i in range(len(valid_recs) + 1, runs_per_cell + 1):
                missing.append(f"{tid}/{arm}/run-{i}")
            for r in recs:
                orch = r.get("orchestration") or {}
                gov = orch.get("governance") or {}
                se = r.get("sideEffects") or {}
                cf = r.get("pluginCounterfactual") or {}
                pv = _plugin_label(r.get("pluginVersion"))
                if pv:
                    plugin_versions.add(pv)
                psha = str(r.get("pricingSha256") or "").strip()
                if psha:
                    pricing_hashes.add(psha)
                mp = _model_pair_label(r.get("resolvedModels"))
                if mp and not reused_from:
                    model_pairs.add(mp)
                scl = _suite_commit_label(r.get("suiteCommit"))
                if scl:
                    suite_commits.add(scl)
                rows.append({
                    "task": tid, "track": track, "category": task["category"], "arm": arm, "run": r["run"], "outcome": r["outcome"],
                    "pass": r["pass"], "usd": r["cost"]["usd"], "steps": r["cost"]["steps"],
                    "frontierSteps": r["cost"].get("frontierSteps"),
                    "maxBilledInput": r["cost"].get("maxBilledInput"),
                    "plannerUsd": r["cost"]["byRole"].get("planner"), "executorUsd": r["cost"]["byRole"].get("executor"),
                    "estPlannerOnlyUsd": cf.get("plannerOnlyUsd"),
                    "switchTaxUsd": cf.get("switchTaxUsd"),
                    "orchestrationTaxUsd": cf.get("orchestrationTaxUsd"),
                    "roundTrips": orch.get("roundTrips"), "reworkRounds": orch.get("reworkRounds"),
                    "governanceEvents": gov.get("total") if orch else None,
                    "modesUsed": "+".join(orch.get("modesUsed", [])) if orch else "",
                    "brokenExistingTests": se.get("brokenExistingTests"),
                    "touchedProtectedTests": se.get("touchedProtectedCount"),
                    "wallSeconds": r.get("wallSeconds"),
                    "pluginVersion": pv,
                    "failureReasons": "; ".join((r.get("verify") or {}).get("reasons") or []),
                    "reusedFrom": reused_from,
                    "stage1ReusedFrom": (r.get("escalation") or {}).get("stage1ReusedFrom") or "",
                    "stage1CostUsd": (r.get("escalation") or {}).get("stage1CostUsd"),
                })
            judged = [r for r in valid_recs if r["pass"] is not None]
            cf_vals = [r["pluginCounterfactual"]["plannerOnlyUsd"] for r in valid_recs if r.get("pluginCounterfactual")]
            esc_recs = [r["escalation"] for r in valid_recs if isinstance(r.get("escalation"), dict)]
            valid_mean_usd = _mean([r["cost"]["usd"] for r in valid_recs])
            all_err_usd = sum((r.get("cost") or {}).get("usd") or 0 for r in harness_errs)
            all_attempt_mean_usd = (
                (sum((r.get("cost") or {}).get("usd") or 0 for r in valid_recs) + all_err_usd) / len(valid_recs)
                if valid_recs else None
            )
            per_task[tid]["arms"][arm] = {
                "runs": len(valid_recs),
                "passRate": _mean([1.0 if r["pass"] else 0.0 for r in judged]) if judged else None,
                "unjudged": len(valid_recs) - len(judged),
                "meanUsd": valid_mean_usd,
                "allAttemptMeanUsd": all_attempt_mean_usd,
                "medianUsd": statistics.median([r["cost"]["usd"] for r in valid_recs]) if valid_recs else None,
                "wallSecondsList": [float(r["wallSeconds"]) for r in valid_recs if r.get("wallSeconds") is not None],
                "meanFrontierSteps": _mean([r["cost"].get("frontierSteps") for r in valid_recs]),
                "peakContextTokens": max((r["cost"].get("maxBilledInput") or 0 for r in valid_recs), default=0) if valid_recs else None,
                "meanEstPlannerOnlyUsd": _mean(cf_vals),
                "meanReworkRounds": _mean([(r.get("orchestration") or {}).get("reworkRounds") for r in valid_recs]),
                "meanRoundTrips": _mean([(r.get("orchestration") or {}).get("roundTrips") for r in valid_recs]),
                "governanceEvents": sum((((r.get("orchestration") or {}).get("governance") or {}).get("total") or 0) for r in valid_recs),
                "runsBreakingTests": sum(1 for r in valid_recs if ((r.get("sideEffects") or {}).get("brokenExistingTests") or 0) > 0),
                "runsTouchingProtectedTests": sum(1 for r in valid_recs if ((r.get("sideEffects") or {}).get("touchedProtectedCount") or 0) > 0),
                "stoppedByBudget": sum(1 for r in valid_recs if r["outcome"] == "budget_exceeded"),
                "stoppedByTimeout": sum(1 for r in valid_recs if r["outcome"] == "timeout"),
                "harnessErrors": len(harness_errs),
                "leakageSuspectedRuns": sum(1 for r in valid_recs if (r.get("audit") or {}).get("leakageSuspected")),
                "secretLeakRuns": sum(1 for r in valid_recs if ((r.get("audit") or {}).get("secretLeakCount") or 0) > 0),
                "escalationTotalRuns": len(esc_recs),
                "escalatedRuns": sum(1 for e in esc_recs if e.get("escalated")),
                "rescuedRuns": sum(1 for e in esc_recs if e.get("rescued")),
                "publicGateFalsePassRuns": sum(1 for e in esc_recs if e.get("publicGateFalsePass")),
                "regressedByEscalationRuns": sum(1 for e in esc_recs if e.get("regressedByEscalation")),
            }
        a, b, c = (per_task[tid]["arms"].get(x, {}) for x in ("A", "B", "C"))
        if a.get("meanUsd") and c.get("meanUsd") is not None:
            per_task[tid]["savingVsA"] = 1 - c["meanUsd"] / a["meanUsd"]
        if a.get("meanFrontierSteps") and c.get("meanFrontierSteps") is not None:
            per_task[tid]["frontierStepsSavedVsA"] = 1 - c["meanFrontierSteps"] / a["meanFrontierSteps"]
        if a.get("meanUsd") and c.get("meanEstPlannerOnlyUsd") is not None:
            per_task[tid]["counterfactualDeltaUsd"] = round(c["meanEstPlannerOnlyUsd"] - a["meanUsd"], 6)
        if None not in (a.get("passRate"), b.get("passRate"), c.get("passRate")):
            gap = a["passRate"] - b["passRate"]
            per_task[tid]["passRecoveryVsB"] = (c["passRate"] - b["passRate"]) / gap if gap > 0 else None

    summary = _summarize_track(core_ids, per_task, arms)
    extension_summary = _summarize_track(ext_ids, per_task, arms) if ext_ids else None
    modes_c = {m for r in rows if r["arm"] == "C" for m in (r["modesUsed"] or "").split("+") if m}
    provenance = {
        "pluginVersions": sorted(plugin_versions),
        "pricingSha256s": sorted(pricing_hashes),
        "modelPairs": sorted(model_pairs),
        "suiteCommits": sorted(suite_commits),
        "mixedPluginVersions": len(plugin_versions) > 1,
        "mixedPricing": len(pricing_hashes) > 1,
        "reusedArms": reused_meta,
    }
    leak_runs = sum(summary[a]["leakageSuspectedRuns"] for a in arms) + (
        sum(extension_summary[a]["leakageSuspectedRuns"] for a in arms) if extension_summary else 0
    )
    secret_runs = sum(summary[a]["secretLeakRuns"] for a in arms) + (
        sum(extension_summary[a]["secretLeakRuns"] for a in arms) if extension_summary else 0
    )
    actual_spend_usd = round(sum(
        max(0.0, float(r.get("usd") or 0.0) - (float(r.get("stage1CostUsd") or 0.0) if r.get("stage1ReusedFrom") else 0.0))
        for r in rows if not r.get("reusedFrom")
    ), 6)
    report = {"generatedAt": now_iso(), "runsPerCell": runs_per_cell, "provenance": provenance,
              "actualCampaignSpendUsd": actual_spend_usd,
              "summary": summary, "extensionSummary": extension_summary, "perTask": per_task,
              "modesExercisedInArmC": sorted(modes_c), "missingCells": missing}

    out = results / "_report"
    out.mkdir(parents=True, exist_ok=True)
    write_json(out / "summary.json", report)
    if rows:
        with open(out / "runs.csv", "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
            w.writeheader()
            w.writerows(rows)
    lines = [f"# Three-arm benchmark report", "", f"Generated {report['generatedAt']}; {runs_per_cell} runs per cell.", ""]
    if provenance["pluginVersions"]:
        lines.append(f"Plugin: {', '.join(provenance['pluginVersions'])}")
    if provenance["modelPairs"]:
        lines.append(f"Models: {', '.join(provenance['modelPairs'])}")
    if provenance["suiteCommits"]:
        lines.append(f"Suite commit: {', '.join(provenance['suiteCommits'])}")
    if provenance["pricingSha256s"]:
        short_hashes = [h[:12] for h in provenance["pricingSha256s"]]
        lines.append(f"Pricing SHA-256: {', '.join(short_hashes)}")
    if provenance["mixedPluginVersions"] or provenance["mixedPricing"]:
        lines.append("")
        lines.append("> **WARNING**: Mixed plugin versions or pricing hashes detected across cells; do not publish combined numbers without verifying comparability.")
    if leak_runs > 0 or secret_runs > 0:
        lines.append("")
        lines.append(f"> **WARNING**: Transcript audit flagged {leak_runs} suspected out-of-workspace leakage run(s) and {secret_runs} secret-pattern run(s). Inspect `audit` in `record.json` before publishing.")
    for arm, rm in sorted(reused_meta.items()):
        lines.append("")
        extra_warn = (" " + "; ".join(rm["notes"]) + ".") if rm.get("notes") else ""
        t_src = f"{rm['timeoutMinutes']}m" if rm.get("timeoutMinutes") is not None else "unknown"
        b_src = f"${rm['budgetCapUsd']}" if rm.get("budgetCapUsd") is not None else "unknown"
        b_tgt = f"${rm['targetBudgetCapUsd']}" if rm.get("targetBudgetCapUsd") is not None else "unknown"
        lines.append(
            f"> **Reused baseline arm (not a contemporaneous independent rerun)**: Arm {arm} imported from campaign `{rm['sourceCampaign']}` "
            f"(model `{rm['model'] or 'unknown'}`, plugin `{rm['pluginVersion'] or 'unknown'}`, timeout `{t_src}`, budget cap `{b_src}` vs target `{b_tgt}`).{extra_warn}"
        )
    if provenance["pluginVersions"] or provenance["modelPairs"] or provenance["pricingSha256s"] or provenance["suiteCommits"]:
        lines.append("")
    lines += ["## Per arm (Core track)", "", "| Arm | Pass rate | Total cost (mean/task, USD) | $/pass | All-att $/pass | P50s | P90s | Frontier steps | Mean rework | Gov events | Protected | Broken tests | Budget | Timeout | Harness err |",
              "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for arm in arms:
        s = summary[arm]
        lines.append(f"| {arm} | {_fmt(s['passRate'], pct=True)} | {_fmt(s['totalMeanUsd'], 2)} | {_fmt(s.get('costPerPassUsd'), 3)} | {_fmt(s.get('allAttemptCostPerPassUsd'), 3)} | {_fmt(s.get('p50WallSeconds'), 0)} | {_fmt(s.get('p90WallSeconds'), 0)} | {_fmt(s['totalMeanFrontierSteps'], 1)} | {_fmt(s['meanReworkRounds'], 2)} | "
                     f"{s['governanceEvents']} | {s['runsTouchingProtectedTests']} | {s['runsBreakingTests']} | {s['stoppedByBudget']} | {s['stoppedByTimeout']} | {s['harnessErrors']} |")
    esc_arms = [a for a in arms if summary[a].get("escalationTotalRuns", 0) > 0]
    if esc_arms:
        lines += ["", "### Escalation diagnostics (Core track)", "",
                  "| Arm | Escalated | Escalation rate | Rescued | Public gate false-pass | Regressed by escalation |",
                  "|---|---|---|---|---|---|"]
        for arm in esc_arms:
            s = summary[arm]
            lines.append(f"| {arm} | {s['escalatedRuns']}/{s['escalationTotalRuns']} | {_fmt(s.get('escalationRate'), pct=True)} | {s['rescuedRuns']} | {s['publicGateFalsePassRuns']} | {s['regressedByEscalationRuns']} |")
        lines.append(f"\nActual campaign cash spend (deduplicated across paired Stage 1): `${actual_spend_usd:.2f}`")
    lines += ["", f"Saving of C vs A (total cost): {_fmt(summary.get('savingCvsA'), pct=True)}",
              f"Frontier steps saved C vs A: {_fmt(summary.get('frontierStepsSavedCvsA'), pct=True)}",
              f"Modes exercised in Arm C: {', '.join(report['modesExercisedInArmC']) or 'none recorded'}"]
    cal = summary.get("counterfactualCalibration")
    if cal:
        lines.append(
            f"Counterfactual calibration (Plugin Est. Planner-only `${cal['armCEstPlannerOnlyUsd']:.2f}` vs Arm A Actual `${cal['armAActualUsd']:.2f}`): "
            f"delta `${cal['deltaUsd']:+.2f}` ({cal['errorPct'] * 100:+.1f}%)"
        )
    lines += ["",
              "## Per task — Core track (all tasks, including those where orchestration does not pay off)", "",
              "| Task | Cat. | Pass A | Pass B | Pass C | USD A | USD B | USD C | Saving C vs A | Frontier steps saved | Pass recovery C vs B | Rework C |",
              "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for tid in core_ids:
        t = per_task[tid]
        A, B, C = (t["arms"].get(x, {}) for x in ("A", "B", "C"))
        lines.append(f"| {tid} | {t['category']} | {_fmt(A.get('passRate'), pct=True)} | {_fmt(B.get('passRate'), pct=True)} | "
                     f"{_fmt(C.get('passRate'), pct=True)} | {_fmt(A.get('meanUsd'), 2)} | {_fmt(B.get('meanUsd'), 2)} | "
                     f"{_fmt(C.get('meanUsd'), 2)} | {_fmt(t.get('savingVsA'), pct=True)} | {_fmt(t.get('frontierStepsSavedVsA'), pct=True)} | {_fmt(t.get('passRecoveryVsB'), pct=True)} | "
                     f"{_fmt(C.get('meanReworkRounds'), 1)} |")
    if ext_ids and extension_summary:
        lines += ["", "## Extension track (Multi-turn & High-Context)", "",
                  "| Arm | Pass rate | Total cost (mean, USD) | Frontier steps | Mean rework | Governance events |",
                  "|---|---|---|---|---|---|"]
        for arm in arms:
            s = extension_summary[arm]
            lines.append(f"| {arm} | {_fmt(s['passRate'], pct=True)} | {_fmt(s['totalMeanUsd'], 2)} | {_fmt(s['totalMeanFrontierSteps'], 1)} | {_fmt(s['meanReworkRounds'], 2)} | {s['governanceEvents']} |")
        lines += ["", "| Task | Cat. | Pass A | Pass B | Pass C | USD A | USD B | USD C | Saving C vs A | Frontier steps saved | Peak ctx A (K) | Peak ctx C (K) |",
                  "|---|---|---|---|---|---|---|---|---|---|---|---|"]
        for tid in ext_ids:
            t = per_task[tid]
            A, B, C = (t["arms"].get(x, {}) for x in ("A", "B", "C"))
            pk_a = f"{round((A.get('peakContextTokens') or 0) / 1000)}K" if A.get('peakContextTokens') else "–"
            pk_c = f"{round((C.get('peakContextTokens') or 0) / 1000)}K" if C.get('peakContextTokens') else "–"
            lines.append(f"| {tid} | {t['category']} | {_fmt(A.get('passRate'), pct=True)} | {_fmt(B.get('passRate'), pct=True)} | "
                         f"{_fmt(C.get('passRate'), pct=True)} | {_fmt(A.get('meanUsd'), 2)} | {_fmt(B.get('meanUsd'), 2)} | "
                         f"{_fmt(C.get('meanUsd'), 2)} | {_fmt(t.get('savingVsA'), pct=True)} | {_fmt(t.get('frontierStepsSavedVsA'), pct=True)} | {pk_a} | {pk_c} |")
    if missing:
        lines += ["", f"## Missing cells ({len(missing)})", ""] + [f"- {m}" for m in missing]
    (out / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    log(f"report written to {out}")
    return report
