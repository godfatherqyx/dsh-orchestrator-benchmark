"""Build record.json for one finished cell (task x arm x run).

Inputs in the cell directory:
  meta.json                 written by `reset`, completed by `finish`
  usage.jsonl               written by `meter` (falls back to plugin-storage/ if absent)
  plugin-storage/           copy of the plugin's storage dir taken after the run
  verify/result.json        written by `verify`
  rubric/scores.json        polish tasks only, see docs/ADJUDICATION.md

Round trips and rework (Arm C only) come from the session history the plugin keeps
in state.json. Definitions (docs/RECORDING.md):

  delegation       one hand-over of work from the Planner:
                     inline   history type "handoff"
                     isolated history type "isolated_handoff" (one per Worker)
                     resume   history type "isolated_resume" (warm rework of a Worker)
  self-execution   history type "planner_self_execute" (mode "self"; not a delegation)
  return           control coming back to the Planner: "handback", "final_review",
                   "isolated_complete", "isolated_failed", "isolated_stopped", "worker_hard_cap"
  round trip       a delegation; each one ends with a return
  first wave       delegations made before the first return of the task
  rework rounds    round trips - first-wave delegations, i.e. every delegation made after
                   the Planner has seen some delegated work come back
"""
from __future__ import annotations

import json
from pathlib import Path

from .common import BenchError, load_json, load_suite_config, load_task, log, now_iso, write_json
from .cost import load_pricing, price_steps, resolve_rate, step_cost
from .usage import read_store, select_sessions

DELEGATIONS = {"handoff": "inline", "isolated_handoff": "isolated", "isolated_resume": "resume"}
RETURNS = {"handback", "final_review", "isolated_complete", "isolated_failed", "isolated_stopped", "worker_hard_cap"}
GOVERNANCE_EVENTS = ("worker_hard_cap", "planner_self_scope_warn", "auto_failover", "efficiency_review", "direct_failover")
HISTORY_CAP = 50  # DEFAULT_MAX_HISTORY in dsh-orchestrator src/storage.js


def _load_steps(cell: Path, root_ids: list[str] | None) -> tuple[list[dict], dict]:
    usage = cell / "usage.jsonl"
    storage = cell / "plugin-storage"
    entries: dict = {}
    sessions: dict = {}
    if storage.is_dir():
        entries, sessions = read_store(storage)
    steps = []
    if usage.is_file():
        steps = [json.loads(line) for line in usage.read_text(encoding="utf-8").splitlines() if line.strip()]
        seen = {(s["sid"], s.get("turn"), s.get("step"), s.get("ts"), bool(s.get("isAttempt"))) for s in steps}
        # Add anything the meter missed (e.g. steps after the last poll) from the storage snapshot.
        chosen = select_sessions(sessions, entries, root_ids)
        for e in entries.values():
            k = (e["sid"], e.get("turn"), e.get("step"), e.get("ts"), bool(e.get("isAttempt")))
            if e["sid"] in chosen and k not in seen:
                steps.append(e)
    else:
        chosen = select_sessions(sessions, entries, root_ids)
        steps = [e for e in entries.values() if e["sid"] in chosen]
    steps.sort(key=lambda s: (s.get("ts") or 0))
    return steps, sessions


def _orchestration_stats(cell: Path, root_ids: list[str] | None, steps: list[dict], sessions: dict) -> dict:
    state_file = cell / "plugin-storage" / "state.json"
    roots = root_ids or sorted({s["sid"] for s in steps if not sessions.get(s["sid"], {}).get("parentSessionId")})
    stats = {"rootSessions": roots, "delegations": {"inline": 0, "isolated": 0, "resume": 0}, "selfExecutions": 0,
             "returns": 0, "roundTrips": 0, "firstWaveDelegations": 0, "reworkRounds": 0,
             "governance": {k: 0 for k in GOVERNANCE_EVENTS} | {"total": 0},
             "historyEntries": 0, "historyTruncated": False, "source": "none"}
    history = []
    if state_file.is_file():
        state = load_json(state_file)
        for sid in roots:
            sess = (state.get("sessions") or {}).get(sid) or {}
            h = sess.get("history") or []
            history.extend(h)
            if len(h) >= HISTORY_CAP:
                stats["historyTruncated"] = True
    history.sort(key=lambda e: e.get("ts") or 0)
    stats["historyEntries"] = len(history)
    seen_return = False
    for e in history:
        typ = e.get("type")
        if typ in DELEGATIONS:
            stats["delegations"][DELEGATIONS[typ]] += 1
            stats["roundTrips"] += 1
            if not seen_return:
                stats["firstWaveDelegations"] += 1
        elif typ == "planner_self_execute":
            stats["selfExecutions"] += 1
        elif typ in RETURNS:
            stats["returns"] += 1
            seen_return = True
        if typ in GOVERNANCE_EVENTS:
            stats["governance"][typ] += 1
            stats["governance"]["total"] += 1
    stats["reworkRounds"] = stats["roundTrips"] - stats["firstWaveDelegations"]
    if history:
        stats["source"] = "state.json history"
    # Cross-check from telemetry: Planner->Executor switches in the root session and
    # the number of isolated Worker sessions. Used when the history was truncated.
    switches = 0
    prev = None
    for s in steps:
        if s["sid"] not in roots or s.get("isAttempt"):
            continue
        role = s.get("role")
        if prev in ("planner", "reviewer") and role == "executor":
            switches += 1
        prev = role
    workers = sorted({s["sid"] for s in steps if sessions.get(s["sid"], {}).get("workerKind") == "isolated_worker"})
    stats["telemetry"] = {"inlineSwitches": switches, "isolatedWorkerSessions": len(workers)}
    if stats["historyTruncated"]:
        stats["roundTripsLowerBound"] = max(stats["roundTrips"], switches + len(workers))
    stats["modesUsed"] = sorted([m for m, n in stats["delegations"].items() if n] + (["self"] if stats["selfExecutions"] else []))
    return stats


def _compute_frontier_and_counterfactual(steps: list[dict], pricing: dict, config: dict, arm: str,
                                         actual_usd: float) -> tuple[int, dict | None]:
    flagship = (config.get("models") or {}).get("flagship") or {}
    f_prov = (flagship.get("provider") or "").strip()
    f_model = (flagship.get("model") or "").strip()
    if arm == "A":
        frontier_steps = len(steps)
    elif arm == "B":
        frontier_steps = sum(
            1 for s in steps
            if f_model and (s.get("model") or "").strip() == f_model
            and (not f_prov or (s.get("provider") or "").strip() == f_prov)
        )
    else:
        frontier_steps = sum(1 for s in steps if (s.get("role") or "single") in ("planner", "reviewer"))

    if arm != "C" or not f_model:
        return frontier_steps, None

    f_rate = resolve_rate(pricing, {"provider": f_prov, "model": f_model})
    if f_rate is None:
        return frontier_steps, None

    # Replicate DSH-Orchestrator's steady-state counterfactual Planner-only baseline
    steady_billed = 0
    steady_read = 0
    for s in steps:
        role = s.get("role") or "single"
        if role == "single":
            continue
        if (s.get("model") or "").strip() == f_model and (not f_prov or (s.get("provider") or "").strip() == f_prov):
            unc = float(s.get("uncachedInput") or 0)
            cr = float(s.get("cacheRead") or 0)
            cw = float(s.get("cacheWrite") or 0)
            b = unc + cr + cw
            if b > 0 and cr > 0:
                steady_billed += b
                steady_read += cr
    hit_ratio = min(0.98, steady_read / steady_billed) if steady_billed > 0 else 0.90

    planner_only_usd = 0.0
    for s in steps:
        if (s.get("role") or "single") == "single":
            continue
        unc = float(s.get("uncachedInput") or 0)
        cr = float(s.get("cacheRead") or 0)
        cw = float(s.get("cacheWrite") or 0)
        billed = float(s.get("billedInput") or (unc + cr + cw))
        out = float(s.get("output") or 0)
        est_cr = billed * hit_ratio
        est_unc = max(0.0, billed - est_cr)
        usd, _ = step_cost(f_rate, {
            "uncachedInput": est_unc,
            "cacheRead": est_cr,
            "cacheWrite": 0,
            "output": out,
            "billedInput": billed,
        })
        planner_only_usd += usd

    planner_only_usd = round(planner_only_usd, 6)
    return frontier_steps, {
        "plannerOnlyUsd": planner_only_usd,
        "estSavedUsd": round(planner_only_usd - actual_usd, 6),
        "steadyHitRatioUsed": round(hit_ratio, 4),
    }


def collect(cell: Path, pricing_path: Path | None = None) -> dict:
    cell = cell.resolve()
    meta = load_json(cell / "meta.json")
    config = load_suite_config()
    pricing, pricing_sha = load_pricing(pricing_path)
    root_ids = meta.get("rootSessionIds") or None
    steps, sessions = _load_steps(cell, root_ids)
    if not steps:
        log(f"warning: no usage records found for {cell}")
    cost = price_steps(steps, pricing, strict=False)
    verify_file = cell / "verify" / "result.json"
    verify = load_json(verify_file) if verify_file.is_file() else None
    rubric_file = cell / "rubric" / "scores.json"
    rubric = load_json(rubric_file) if rubric_file.is_file() else None
    outcome = meta.get("outcome", "unknown")
    passed = None
    if verify is not None:
        if verify.get("needsRubric"):
            passed = bool(verify["automatedPass"] and rubric and rubric.get("pass")) if rubric else None
        else:
            passed = bool(verify["pass"])
    # A run stopped by the budget cap or the clock is verified as it was left: it passes
    # only if the work was already complete. The outcome field records why it stopped.
    arm = meta["arm"]
    task_meta, _ = load_task(meta["task"])
    track = task_meta.get("track", "core")
    max_billed_input = max(
        (int(s.get("billedInput") or ((s.get("uncachedInput") or 0) + (s.get("cacheRead") or 0) + (s.get("cacheWrite") or 0))) for s in steps),
        default=0,
    )
    frontier_steps, plugin_cf = _compute_frontier_and_counterfactual(steps, pricing, config, arm, cost["usd"])
    cost["frontierSteps"] = frontier_steps
    cost["maxBilledInput"] = max_billed_input
    orch = _orchestration_stats(cell, root_ids, steps, sessions) if config["arms"][arm].get("orchestrated") else None
    record = {
        "task": meta["task"], "track": track, "arm": arm, "run": meta["run"], "collectedAt": now_iso(),
        "outcome": outcome, "pass": passed,
        "wallSeconds": meta.get("wallSeconds"),
        "cost": cost, "pricingSha256": pricing_sha,
        "pluginCounterfactual": plugin_cf,
        "orchestration": orch,
        "sideEffects": (verify or {}).get("sideEffects"),
        "verify": None if verify is None else {k: verify.get(k) for k in ("automatedPass", "pass", "reasons", "changes")},
        "rubric": rubric,
        "models": meta.get("models"),
    }
    if cost["unpriced"]:
        record["costWarning"] = "unpriced models: " + ", ".join(cost["unpriced"])
    write_json(cell / "record.json", record)
    log(f"record written: {cell / 'record.json'} (pass={passed}, usd={cost['usd']:.4f})")
    return record
