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
import math
import re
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
    steps.sort(key=lambda s: (s.get("ts") or 0, s.get("turn") or 0, s.get("step") or 0))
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


def _js_round(x: float) -> int:
    return int(math.floor(x + 0.5))


def _step_route_key(step: dict | None) -> str:
    if not step:
        return ""
    p = (step.get("provider") or "").strip()
    m = (step.get("model") or "").strip()
    base = f"{p}/{m}" if p and m else (m or p)
    if not base:
        return ""
    eff = (step.get("reasoningEffort") or "").strip()
    return f"{base}@{eff}" if eff else base


def _resolve_flagship_spec(meta: dict, config: dict) -> dict:
    resolved = (meta.get("resolvedModels") or {}).get("flagship") or {}
    if (resolved.get("model") or "").strip():
        return resolved
    return (config.get("models") or {}).get("flagship") or {}


def _compute_frontier_and_counterfactual(steps: list[dict], pricing: dict, config: dict, arm: str,
                                         actual_usd: float, meta: dict | None = None) -> tuple[int, dict | None]:
    flagship = _resolve_flagship_spec(meta or {}, config)
    f_prov = (flagship.get("provider") or "").strip()
    f_model = (flagship.get("model") or "").strip()
    if arm == "A":
        frontier_steps = len(steps)
    elif arm != "C":
        frontier_steps = sum(
            1 for s in steps
            if f_model and (s.get("model") or "").strip() == f_model
            and (not f_prov or (s.get("provider") or "").strip() == f_prov)
        )
    else:
        frontier_steps = sum(1 for s in steps if (s.get("role") or "single") in ("planner", "reviewer"))

    if arm != "C":
        return frontier_steps, None

    groups_map: dict[str, list[dict]] = {}
    for s in steps:
        groups_map.setdefault(s.get("sid") or "__default__", []).append(s)
    session_groups = list(groups_map.values())
    orch_steps = [s for g in session_groups for s in g if (s.get("role") or "single") != "single"]

    fallback_planner_rate = resolve_rate(pricing, {"provider": f_prov, "model": f_model}) if f_model else None
    planner_timeline: list[tuple[float, dict]] = []
    for s in orch_steps:
        if s.get("role") != "planner":
            continue
        pr = resolve_rate(pricing, s)
        if pr is not None:
            planner_timeline.append((float(s.get("ts") or 0), pr))
    planner_timeline.sort(key=lambda item: item[0])

    if not orch_steps or (fallback_planner_rate is None and not planner_timeline):
        return frontier_steps, None

    planner_out_sum = 0.0
    planner_out_count = 0
    for s in orch_steps:
        if s.get("role") == "planner":
            out = float(s.get("output") or 0)
            if out > 0:
                planner_out_sum += out
                planner_out_count += 1
    planner_avg_output = (planner_out_sum / planner_out_count) if planner_out_count >= 3 else 0.0
    executor_cf_output_cap = float(_js_round(planner_avg_output * 1.5)) if planner_avg_output > 0 else float("inf")

    same_billed = 0.0
    same_read = 0.0
    same_cache_write = 0.0
    same_planner_billed = 0.0
    same_planner_read = 0.0
    same_planner_cache_write = 0.0
    for group in session_groups:
        g_orch = [s for s in group if (s.get("role") or "single") != "single"]
        for i in range(1, len(g_orch)):
            cur = g_orch[i]
            prev = g_orch[i - 1]
            ck = _step_route_key(cur)
            pk = _step_route_key(prev)
            if ck and pk and ck == pk:
                unc = float(cur.get("uncachedInput") or 0)
                cr = float(cur.get("cacheRead") or 0)
                cw = float(cur.get("cacheWrite") or 0)
                bi = float(cur.get("billedInput") or (unc + cr + cw))
                same_billed += bi
                same_read += cr
                same_cache_write += cw
                if cur.get("role") == "planner":
                    same_planner_billed += bi
                    same_planner_read += cr
                    same_planner_cache_write += cw

    steady_hit = min(0.98, max(0.0, same_read / same_billed)) if same_billed > 0 else 0.90
    steady_write_ratio = min(max(0.0, 1.0 - steady_hit), max(0.0, same_cache_write / same_billed)) if same_billed > 0 else 0.0
    planner_steady_hit = min(0.98, max(0.0, same_planner_read / same_planner_billed)) if same_planner_billed > 0 else 0.0
    planner_steady_write_ratio = (
        min(max(0.0, 1.0 - planner_steady_hit), max(0.0, same_planner_cache_write / same_planner_billed))
        if same_planner_billed > 0 else 0.0
    )

    def _resolve_cf_planner_rate(step: dict) -> dict | None:
        if step.get("role") == "planner":
            own = resolve_rate(pricing, step)
            if own is not None:
                return own
        ts = float(step.get("ts") or 0)
        for t_ts, t_rate in reversed(planner_timeline):
            if t_ts <= ts:
                return t_rate
        if fallback_planner_rate is not None:
            return fallback_planner_rate
        return planner_timeline[0][1] if planner_timeline else None

    planner_only_usd = 0.0
    orch_actual_usd = 0.0
    switch_tax_usd = 0.0
    rework_usd = 0.0
    reviewer_usd = 0.0
    for group in session_groups:
        g_orch = [s for s in group if (s.get("role") or "single") != "single"]
        turn_saw_exec_then_planner: dict = {}
        turn_in_rework: dict = {}
        for i, s in enumerate(g_orch):
            prev = g_orch[i - 1] if i > 0 else None
            cur_rk = _step_route_key(s)
            prev_rk = _step_route_key(prev)
            has_both = bool(cur_rk and prev_rk)
            is_switch = (i > 0) and (
                (cur_rk != prev_rk) if has_both else bool(s.get("role") and prev and prev.get("role") and s.get("role") != prev.get("role"))
            )
            step_planner_rate = _resolve_cf_planner_rate(s)
            actual_rate = resolve_rate(pricing, s)
            actual_step_usd = step_cost(actual_rate, s)[0] if actual_rate is not None else 0.0
            orch_actual_usd += actual_step_usd

            role = s.get("role") or "single"
            if role == "reviewer":
                reviewer_usd += actual_step_usd
            turn_key = s.get("turn") if s.get("turn") is not None else 0
            if role == "executor":
                if turn_saw_exec_then_planner.get(turn_key):
                    turn_in_rework[turn_key] = True
                if turn_in_rework.get(turn_key):
                    rework_usd += actual_step_usd
            elif role in ("planner", "reviewer"):
                prev_turn = prev.get("turn") if (prev and prev.get("turn") is not None) else 0
                if prev and prev.get("role") == "executor" and prev_turn == turn_key:
                    turn_saw_exec_then_planner[turn_key] = True

            unc = float(s.get("uncachedInput") or 0)
            cr = float(s.get("cacheRead") or 0)
            cw = float(s.get("cacheWrite") or 0)
            bi = float(s.get("billedInput") or (unc + cr + cw))
            cur_hit = (cr / bi) if bi > 0 else 1.0
            raw_out = float(s.get("output") or 0)
            cf_output = min(raw_out, executor_cf_output_cap) if role == "executor" else raw_out
            cf_hit = planner_steady_hit if planner_steady_hit > 0 else steady_hit
            cf_write_ratio = planner_steady_write_ratio if planner_steady_hit > 0 else steady_write_ratio

            if is_switch and bi > 0 and cur_hit < steady_hit and actual_rate is not None:
                sw_cr = _js_round(bi * steady_hit)
                sw_cw = _js_round(bi * steady_write_ratio)
                sw_unc = max(0, bi - sw_cr - sw_cw)
                steady_actual_usd = step_cost(actual_rate, {
                    "uncachedInput": sw_unc,
                    "cacheRead": sw_cr,
                    "cacheWrite": sw_cw,
                    "billedInput": bi,
                    "output": raw_out,
                })[0]
                switch_tax_usd += max(0.0, actual_step_usd - steady_actual_usd)

            if step_planner_rate is not None:
                if (is_switch or role == "executor") and bi > 0 and cf_hit > 0 and cur_hit < cf_hit:
                    cf_cr = _js_round(bi * cf_hit)
                    cf_cw = _js_round(bi * cf_write_ratio)
                    cf_unc = max(0, bi - cf_cr - cf_cw)
                    planner_only_usd += step_cost(step_planner_rate, {
                        "uncachedInput": cf_unc,
                        "cacheRead": cf_cr,
                        "cacheWrite": cf_cw,
                        "billedInput": bi,
                        "output": cf_output,
                    })[0]
                elif role == "executor" and cf_output != raw_out:
                    planner_only_usd += step_cost(step_planner_rate, {**s, "output": cf_output})[0]
                else:
                    planner_only_usd += step_cost(step_planner_rate, s)[0]

    orchestration_tax_usd = switch_tax_usd + reviewer_usd + rework_usd
    return frontier_steps, {
        "plannerOnlyUsd": round(planner_only_usd, 6),
        "estSavedUsd": round(planner_only_usd - orch_actual_usd, 6),
        "steadyHitRatioUsed": round(steady_hit, 4),
        "plannerSteadyHitUsed": round(planner_steady_hit, 4) if planner_steady_hit > 0 else None,
        "executorCfOutputCap": int(executor_cf_output_cap) if math.isfinite(executor_cf_output_cap) else None,
        "switchTaxUsd": round(switch_tax_usd, 6),
        "orchestrationTaxUsd": round(orchestration_tax_usd, 6),
        "formulaVersion": "0.8.4",
    }


_SECRET_PATTERNS = (
    (re.compile(r"\bsk-[A-Za-z0-9_-]{16,}"), "[REDACTED_KEY]"),
    (re.compile(r"\bghp_[A-Za-z0-9]{20,}"), "[REDACTED_TOKEN]"),
    (re.compile(r"\bAIza[A-Za-z0-9_-]{20,}"), "[REDACTED_GKEY]"),
    (re.compile(r"(Authorization:\s*Bearer\s+)[^\s\"']+", re.IGNORECASE), r"\1[REDACTED]"),
)
_LEAK_STATIC_RE = re.compile(
    r"(?:reference/solution\.patch|hidden/tests\.patch|calibration\.json|dsh-benchmark/tasks|/runs/campaigns/|"
    r"(?:ls|cat|grep|rg|find|head|tail|sed|awk|cp|mv)\s+[^\n]*(?:\.\./){3,})"
)
_SIBLING_ARM_RE = re.compile(r"/runs/results/([^/\s\"']+)/([ABC])/")


def redact_secrets(text: str) -> tuple[str, int]:
    count = 0
    out = text
    for pat, repl in _SECRET_PATTERNS:
        out, n = pat.subn(repl, out)
        count += n
    return out, count


def audit_transcripts(cell: Path, task_id: str = "", arm: str = "") -> dict:
    files: list[Path] = []
    for sub in (cell / "transcript", cell / "stage1" / "transcript", cell / "stage2" / "transcript"):
        if sub.is_dir():
            files.extend(sorted(sub.glob("*.ndjson")))
    hits: list[str] = []
    secret_count = 0
    for f in files:
        txt = f.read_text(encoding="utf-8", errors="replace")
        _, sc = redact_secrets(txt)
        secret_count += sc
        for m in _LEAK_STATIC_RE.finditer(txt):
            val = m.group(0)
            if val not in hits:
                hits.append(val)
        for m2 in _SIBLING_ARM_RE.finditer(txt):
            if (task_id and m2.group(1) != task_id) or (arm and m2.group(2) != arm):
                val = m2.group(0)
                if val not in hits:
                    hits.append(val)
    return {
        "filesScanned": len(files),
        "leakageSuspected": bool(hits),
        "leakageHits": hits[:20],
        "secretLeakCount": secret_count,
    }


def _build_escalation_record(cell: Path, meta: dict, final_passed: bool | None) -> dict | None:
    esc = meta.get("escalation")
    if not isinstance(esc, dict):
        return None
    escalated = bool(esc.get("escalated"))
    s1_pass: bool | None = None
    if escalated:
        s1_vf = cell / "stage1-verify" / "result.json"
        if s1_vf.is_file():
            s1_v = load_json(s1_vf)
            if not s1_v.get("needsRubric"):
                s1_pass = bool(s1_v.get("pass"))
    else:
        s1_pass = final_passed
    return {
        **esc,
        "stage1Pass": s1_pass,
        "rescued": bool(escalated and final_passed is True and s1_pass is False),
        "regressedByEscalation": bool(escalated and final_passed is False and s1_pass is True),
        "publicGateFalsePass": bool((not escalated) and esc.get("publicGatePass") and final_passed is False),
    }


def collect(cell: Path, pricing_path: Path | None = None, *, config: dict | None = None) -> dict:
    cell = cell.resolve()
    meta = load_json(cell / "meta.json")
    config = config or load_suite_config()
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
    if outcome != "harness_error" and verify is not None:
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
    frontier_steps, plugin_cf = _compute_frontier_and_counterfactual(steps, pricing, config, arm, cost["usd"], meta=meta)
    cost["frontierSteps"] = frontier_steps
    cost["maxBilledInput"] = max_billed_input
    orch = _orchestration_stats(cell, root_ids, steps, sessions) if ((config.get("arms") or {}).get(arm) or {}).get("orchestrated") else None
    audit = audit_transcripts(cell, meta.get("task", ""), arm)
    esc_rec = _build_escalation_record(cell, meta, passed)
    record = {
        "task": meta["task"], "track": track, "arm": arm, "run": meta["run"], "collectedAt": now_iso(),
        "outcome": outcome, "pass": passed,
        "wallSeconds": meta.get("wallSeconds"),
        "cost": cost, "pricingSha256": pricing_sha,
        "pluginCounterfactual": plugin_cf,
        "orchestration": orch,
        "escalation": esc_rec,
        "sideEffects": (verify or {}).get("sideEffects"),
        "verify": None if verify is None else {k: verify.get(k) for k in ("automatedPass", "pass", "reasons", "changes")},
        "rubric": rubric,
        "models": meta.get("models"),
        "audit": audit,
    }
    for k in ("pluginVersion", "resolvedModels", "suiteConfigSha256", "suiteCommit", "hostEnv", "campaignId", "harnessError"):
        if meta.get(k) is not None:
            record[k] = meta.get(k)
    if cost["unpriced"]:
        record["costWarning"] = "unpriced models: " + ", ".join(cost["unpriced"])
    write_json(cell / "record.json", record)
    log(f"record written: {cell / 'record.json'} (pass={passed}, usd={cost['usd']:.4f})")
    return record
