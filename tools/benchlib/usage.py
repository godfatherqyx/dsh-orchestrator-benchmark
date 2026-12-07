"""Reading DSH-Orchestrator's per-step usage records, and the live usage meter.

The plugin records one entry per model step for every DSH session, whether or not
orchestration is enabled (role "single" when it is off), in

  <storageDir>/telemetry.json            compacted store (max 1000 steps per session)
  <storageDir>/telemetry.json.wal.jsonl  append-only log, removed when compacted

The meter polls both files during a run, keeps every step it has seen in the cell's
usage.jsonl (so the 1000-step cap and WAL compaction cannot lose records), and
enforces the per-task budget identically for all arms. The plugin's own session
budget feature is NOT used, because only Arm C could use it.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

from .common import BenchError, log, now_iso, write_json
from .cost import price_steps


def _key(sid: str, e: dict) -> tuple:
    return (sid, e.get("turn"), e.get("step"), e.get("ts"), bool(e.get("isAttempt")), e.get("output"),
            e.get("uncachedInput"))


def read_store(storage: Path) -> tuple[dict, dict]:
    """Return ({(key): entry-with-sid}, {sid: {parentSessionId, workerKind}})."""
    entries: dict = {}
    sessions: dict = {}
    tel = storage / "telemetry.json"
    if tel.is_file():
        try:
            data = json.loads(tel.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            data = {}
        for sid, rec in (data.get("sessions") or {}).items():
            sessions.setdefault(sid, {})
            for k in ("parentSessionId", "workerKind"):
                if rec.get(k):
                    sessions[sid][k] = rec[k]
            for e in rec.get("steps", []):
                entries[_key(sid, e)] = {**e, "sid": sid}
    wal = storage / "telemetry.json.wal.jsonl"
    if wal.is_file():
        for line in wal.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                item = json.loads(line)
            except json.JSONDecodeError:
                continue  # a partially written last line
            sid = item.get("sid")
            e = item.get("entry") or {}
            if not sid:
                continue
            meta = item.get("meta") or {}
            sessions.setdefault(sid, {})
            for k in ("parentSessionId", "workerKind"):
                if meta.get(k):
                    sessions[sid][k] = meta[k]
            entries[_key(sid, e)] = {**e, "sid": sid}
    return entries, sessions


def select_sessions(sessions: dict, entries: dict, root_ids: list[str] | None) -> set:
    """The run's root session(s) plus all their child sessions (workers, subagents)."""
    all_sids = set(sessions) | {e["sid"] for e in entries.values()}
    if root_ids:
        roots = set(root_ids)
    else:
        roots = {s for s in all_sids if not sessions.get(s, {}).get("parentSessionId")}
    chosen = set(roots)
    changed = True
    while changed:
        changed = False
        for s in all_sids:
            if s not in chosen and sessions.get(s, {}).get("parentSessionId") in chosen:
                chosen.add(s)
                changed = True
    return chosen


def meter(storage: Path, cell: Path, pricing: dict, cap_usd: float, timeout_min: float,
          poll_s: float = 2.0, root_ids: list[str] | None = None, stop_file: Path | None = None) -> int:
    """Record usage until the cell's STOP file appears, the budget is exceeded, or time runs out.

    Exit codes: 0 stopped normally, 3 budget exceeded, 4 timeout.
    """
    usage_path = cell / "usage.jsonl"
    seen: set = set()
    if usage_path.exists():
        for line in usage_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                e = json.loads(line)
                seen.add(_key(e["sid"], e))
    stop_file = stop_file or (cell / "STOP")
    started = time.time()
    status = {"startedAt": now_iso(), "capUsd": cap_usd, "timeoutMinutes": timeout_min, "storage": str(storage)}
    code = 0
    with open(usage_path, "a", encoding="utf-8") as fh:
        while True:
            try:
                entries, sessions = read_store(storage)
                chosen = select_sessions(sessions, entries, root_ids)
                for k, e in entries.items():
                    if e["sid"] in chosen and k not in seen:
                        seen.add(k)
                        meta = sessions.get(e["sid"], {})
                        fh.write(json.dumps({**e, **{f"session_{m}": v for m, v in meta.items()}}) + "\n")
                fh.flush()
                steps = [json.loads(line) for line in usage_path.read_text(encoding="utf-8").splitlines() if line.strip()]
                cost = price_steps(steps, pricing, strict=False)
                status.update({"lastPoll": now_iso(), "usd": cost["usd"], "steps": cost["steps"],
                               "unpriced": cost["unpriced"]})
                if cost["unpriced"]:
                    status["warning"] = "unpriced models: budget enforcement is incomplete"
                if cap_usd > 0 and cost["usd"] >= cap_usd:
                    status["outcome"] = "budget_exceeded"
                    code = 3
                    break
                if timeout_min > 0 and time.time() - started >= timeout_min * 60:
                    status["outcome"] = "timeout"
                    code = 4
                    break
                if stop_file.exists():
                    status["outcome"] = "stopped"
                    break
                write_json(cell / "meter.json", status)
            except Exception as exc:  # noqa: BLE001
                log(f"warning: meter poll error (retrying): {exc}")
                status["lastError"] = str(exc)
                try:
                    write_json(cell / "meter.json", status)
                except OSError:
                    pass
                if timeout_min > 0 and time.time() - started >= timeout_min * 60:
                    status["outcome"] = "timeout"
                    code = 4
                    break
                if stop_file.exists():
                    status["outcome"] = "stopped"
                    break
            time.sleep(poll_s)
    status["endedAt"] = now_iso()
    write_json(cell / "meter.json", status)
    if code == 3:
        log(f"BUDGET EXCEEDED (${cost['usd']:.4f} >= ${cap_usd}): stop the agent now")
    elif code == 4:
        log("TIMEOUT: stop the agent now")
    return code
