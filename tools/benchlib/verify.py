"""Acceptance checking for one finished workspace (the task's verifyCommand).

Identical for all three arms. The agent's workspace is never modified: verification
runs on a scratch copy in which

  1. every path listed in task.protectedPaths is restored from the golden workspace
     (the agent cannot pass by editing or deleting existing tests),
  2. hidden files (task.hiddenFiles) are copied in,
  3. suites marked applyHidden=false run,
  4. the hidden test patch (task.hiddenPatch) is applied,
  5. the remaining suites run, then the task's check scripts.

The per-test outcomes are compared with the task's calibration (calibration.json):
  fail-to-pass (F2P) tests must all pass   -> the requested change works
  pass-to-pass (P2P) tests must all pass   -> nothing that worked before broke
"""
from __future__ import annotations

import difflib
import json
import os
import tempfile
import time
from pathlib import Path

from .common import (BenchError, copy_tree, golden_dir, iter_files, load_json, load_suite_config, load_task,
                     log, now_iso, remove_tree, run, write_json)
from .results_parse import FAIL, PASS, parse_suite
from .workspace import apply_patch


def changed_files(golden: Path, ws: Path) -> dict:
    g = set(iter_files(golden))
    w = set(iter_files(ws))
    added = sorted(w - g)
    removed = sorted(g - w)
    modified = sorted(p for p in g & w if (golden / p).read_bytes() != (ws / p).read_bytes())
    return {"added": added, "removed": removed, "modified": modified}


def unified_diff(golden: Path, ws: Path, changes: dict, max_bytes: int = 2_000_000) -> str:
    out = []
    for rel in changes["modified"] + changes["added"] + changes["removed"]:
        a = golden / rel
        b = ws / rel
        try:
            a_lines = a.read_text(encoding="utf-8").splitlines(keepends=True) if a.exists() else []
            b_lines = b.read_text(encoding="utf-8").splitlines(keepends=True) if b.exists() else []
        except UnicodeDecodeError:
            out.append(f"Binary file {rel} differs\n")
            continue
        out.extend(difflib.unified_diff(a_lines, b_lines, f"a/{rel}", f"b/{rel}"))
        if sum(len(x) for x in out) > max_bytes:
            out.append("\n[diff truncated]\n")
            break
    return "".join(out)


def _restore_protected(golden: Path, scratch: Path, paths: list[str]) -> None:
    for rel in paths:
        src = golden / rel
        dst = scratch / rel
        if dst.is_dir() and not dst.is_symlink():
            remove_tree(dst)
        elif dst.exists() or dst.is_symlink():
            dst.unlink()
        if src.is_dir():
            copy_tree(src, dst)
        elif src.exists():
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(src.read_bytes())


def _run_suite(suite: dict, scratch: Path, outdir: Path, env: dict, timeout_s: float) -> tuple[dict, dict]:
    sid = suite["id"]
    result_file = outdir / f"suite-{sid}.result"
    if result_file.exists():
        result_file.unlink()
    suite_env = {**env, **suite.get("env", {}), "RESULT_FILE": str(result_file), "WORKSPACE": str(scratch)}
    t0 = time.time()
    proc = run(suite["cmd"], cwd=scratch, env=suite_env, shell=True, timeout=suite.get("timeoutSeconds", timeout_s))
    (outdir / f"suite-{sid}.log").write_text(proc.stdout or "", encoding="utf-8")
    results = parse_suite(suite["kind"], sid, proc.stdout or "", proc.returncode, result_file, scratch)
    meta = {"id": sid, "exitCode": proc.returncode, "seconds": round(time.time() - t0, 1),
            "tests": len(results), "scoring": suite.get("scoring", "primary")}
    return results, meta


def _run_checks(task: dict, tdir: Path, scratch: Path, ws: Path, golden: Path, outdir: Path, env: dict,
                timeout_s: float) -> list[dict]:
    out = []
    for chk in task.get("checks", []):
        chk_env = {**env, "TASK_DIR": str(tdir), "WORKSPACE": str(scratch), "AGENT_WORKSPACE": str(ws),
                   "GOLDEN": str(golden), "CHANGES_JSON": str(outdir / "changes.json"),
                   "CHECK_OUT": str(outdir / f"check-{chk['id']}.json")}
        proc = run(chk["cmd"], cwd=scratch, env=chk_env, shell=True, timeout=chk.get("timeoutSeconds", timeout_s))
        (outdir / f"check-{chk['id']}.log").write_text(proc.stdout or "", encoding="utf-8")
        details = None
        detail_file = outdir / f"check-{chk['id']}.json"
        if detail_file.is_file():
            try:
                details = load_json(detail_file)
            except json.JSONDecodeError:
                details = None
        out.append({"id": chk["id"], "pass": proc.returncode == 0, "required": chk.get("required", True),
                    "scoring": chk.get("scoring", "primary"), "exitCode": proc.returncode,
                    "summary": (proc.stdout or "").strip().splitlines()[-1:] or [""], "details": details})
    return out


def run_acceptance(task_id: str, workspace: Path, outdir: Path, golden: Path | None = None,
                   keep_scratch: bool = False) -> dict:
    """Run suites and checks on a scratch copy of `workspace`. Returns raw per-test outcomes."""
    config = load_suite_config()
    task, tdir = load_task(task_id)
    golden = golden or golden_dir(task["id"], config)
    if not golden.exists():
        raise BenchError(f"No golden workspace for {task['id']} at {golden}")
    workspace = workspace.resolve()
    outdir.mkdir(parents=True, exist_ok=True)
    timeout_s = float(config.get("timeouts", {}).get("verifyMinutes", 20)) * 60

    changes = changed_files(golden, workspace)
    write_json(outdir / "changes.json", changes)
    (outdir / "agent.patch").write_text(unified_diff(golden, workspace, changes), encoding="utf-8")

    tmp_root = Path(tempfile.mkdtemp(prefix=f"bench-verify-{task['id']}-"))
    scratch = tmp_root / "ws"
    try:
        copy_tree(workspace, scratch)
        _restore_protected(golden, scratch, task.get("protectedPaths", []))
        for dest_rel, src_rel in task.get("hiddenFiles", {}).items():
            dst = scratch / dest_rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes((tdir / src_rel).read_bytes())
        env = {k: v for k, v in task.get("setup", {}).get("env", {}).items()}
        env["TASK_DIR"] = str(tdir)
        results: dict = {}
        suites_meta = []
        for phase_hidden in (False, True):
            if phase_hidden and task.get("hiddenPatch"):
                apply_patch(scratch, tdir / task["hiddenPatch"])
            for suite in task.get("suites", []):
                if bool(suite.get("applyHidden", True)) != phase_hidden:
                    continue
                res, meta = _run_suite(suite, scratch, outdir, env, timeout_s)
                results.update(res)
                suites_meta.append(meta)
        checks = _run_checks(task, tdir, scratch, workspace, golden, outdir, env, timeout_s)
    finally:
        if not keep_scratch:
            remove_tree(tmp_root)
    touched_protected = _match_protected_paths(changes, task.get("protectedPaths", []))
    return {"task": task["id"], "workspace": str(workspace), "finishedAt": now_iso(),
            "changes": {k: len(v) for k, v in changes.items()},
            "touchedProtectedFiles": touched_protected,
            "tests": results, "suites": suites_meta,
            "checks": checks}


def _match_protected_paths(changes: dict, protected_paths: list[str]) -> list[str]:
    prefixes = [p.strip().strip("/") for p in (protected_paths or []) if isinstance(p, str) and p.strip()]
    if not prefixes:
        return []
    all_changed = (changes.get("added") or []) + (changes.get("modified") or []) + (changes.get("removed") or [])
    matched = []
    for rel in sorted(set(all_changed)):
        norm = rel.strip("/")
        if any(norm == p or norm.startswith(p + "/") for p in prefixes):
            matched.append(rel)
    return matched


def _suite_scoring(task: dict) -> dict:
    return {s["id"]: s.get("scoring", "primary") for s in task.get("suites", [])}


def evaluate(task: dict, raw: dict, calibration: dict) -> dict:
    """Apply the calibrated F2P/P2P lists and check results to one raw acceptance run."""
    scoring = _suite_scoring(task)
    tests = raw["tests"]
    verdict: dict = {"primary": {}, "secondary": {}}
    for level in ("primary", "secondary"):
        f2p = [t for t in calibration.get("f2p", []) if scoring.get(t.split("::", 1)[0], "primary") == level]
        p2p = [t for t in calibration.get("p2p", []) if scoring.get(t.split("::", 1)[0], "primary") == level]
        f2p_failed = [t for t in f2p if tests.get(t) != PASS]
        p2p_broken = [t for t in p2p if tests.get(t) != PASS]
        verdict[level] = {"f2pTotal": len(f2p), "f2pPassed": len(f2p) - len(f2p_failed), "f2pFailed": f2p_failed,
                          "p2pTotal": len(p2p), "p2pBroken": p2p_broken}
    req = [c for c in raw["checks"] if c["required"] and c.get("scoring", "primary") == "primary"]
    failed_checks = [c["id"] for c in req if not c["pass"]]
    prim = verdict["primary"]
    reasons = []
    if prim["f2pFailed"]:
        reasons.append(f"{len(prim['f2pFailed'])} of {prim['f2pTotal']} fail-to-pass tests do not pass")
    if prim["p2pBroken"]:
        reasons.append(f"{len(prim['p2pBroken'])} previously passing tests now fail")
    if failed_checks:
        reasons.append("failed checks: " + ", ".join(failed_checks))
    needs_rubric = bool(task.get("rubric"))
    automated_pass = not reasons
    sec = verdict["secondary"]
    return {
        "task": task["id"],
        "automatedPass": automated_pass,
        # Polish tasks (4.3) are only adjudicated once the blinded rubric score exists; see docs/ADJUDICATION.md.
        "pass": automated_pass if not needs_rubric else None,
        "needsRubric": needs_rubric,
        "reasons": reasons,
        "primary": prim,
        "secondary": sec if (sec["f2pTotal"] or sec["p2pTotal"]) else None,
        "checks": raw["checks"],
        "sideEffects": {
            "brokenExistingTests": len(prim["p2pBroken"]),
            "brokenTestIds": prim["p2pBroken"][:200],
            "touchedProtectedCount": len(raw.get("touchedProtectedFiles") or []),
            "touchedProtectedFiles": (raw.get("touchedProtectedFiles") or [])[:200],
        },
        "changes": raw["changes"],
        "suites": raw["suites"],
    }


def _select_public_suites(task: dict) -> list[dict]:
    """Return non-hidden suites safe to run in a runtime-visible public gate."""
    if isinstance(task.get("publicGate"), list):
        return [dict(s) for s in task["publicGate"]]
    hidden_rels = set((task.get("hiddenFiles") or {}).keys())
    selected = []
    for suite in task.get("suites", []):
        sid = str(suite.get("id") or "")
        cmd = str(suite.get("cmd") or "")
        if sid in ("acceptance", "upstream-tests"):
            continue
        # Only exclude suites that actually run hidden files (not --ignore=... exclusions).
        runs_hidden = False
        for rel in hidden_rels:
            if rel in cmd and f"--ignore={rel}" not in cmd and f"--ignore={Path(rel).parent}" not in cmd:
                runs_hidden = True
                break
        if runs_hidden:
            continue
        selected.append(dict(suite))
    return selected


def run_public_gate(
    task_id: str,
    workspace: Path,
    outdir: Path,
    golden: Path | None = None,
    *,
    config: dict | None = None,
    total_deadline: float | None = None,
) -> dict:
    """Run only runtime-visible public checks on a clean scratch copy of `workspace`."""
    config = config or load_suite_config()
    task, tdir = load_task(task_id)
    golden = golden or golden_dir(task["id"], config)
    if not golden.exists():
        raise BenchError(f"No golden workspace for {task['id']} at {golden}")
    workspace = workspace.resolve()
    outdir.mkdir(parents=True, exist_ok=True)
    esc = config.get("escalation") or {}
    gate_timeout_s = float(esc.get("publicGateTimeoutMinutes") or 10) * 60

    t0 = time.monotonic()
    gate_deadline = t0 + gate_timeout_s
    effective_deadline = min(gate_deadline, total_deadline) if total_deadline is not None else gate_deadline

    changes = changed_files(golden, workspace)
    change_counts = {k: len(v) for k, v in changes.items()}
    write_json(outdir / "changes.json", changes)
    (outdir / "agent.patch").write_text(unified_diff(golden, workspace, changes), encoding="utf-8")
    if sum(change_counts.values()) == 0:
        res = {
            "task": task["id"],
            "verdict": "fail",
            "pass": False,
            "reasons": ["no workspace changes"],
            "suites": [],
            "changes": change_counts,
            "wallSeconds": round(time.monotonic() - t0, 1),
            "checkedAt": now_iso(),
        }
        write_json(outdir / "public-gate.json", res)
        return res

    public_suites = _select_public_suites(task)
    if not public_suites:
        res = {
            "task": task["id"],
            "verdict": "indeterminate",
            "pass": False,
            "reasons": ["no public suites configured"],
            "suites": [],
            "changes": change_counts,
            "wallSeconds": round(time.monotonic() - t0, 1),
            "checkedAt": now_iso(),
        }
        write_json(outdir / "public-gate.json", res)
        return res

    tmp_root = Path(tempfile.mkdtemp(prefix=f"bench-gate-{task['id']}-"))
    scratch = tmp_root / "ws"
    suites_meta = []
    reasons = []
    indeterminate = False
    try:
        copy_tree(workspace, scratch)
        _restore_protected(golden, scratch, task.get("protectedPaths", []))
        env = {k: v for k, v in task.get("setup", {}).get("env", {}).items()}
        env["TASK_DIR"] = str(tdir)
        for suite in public_suites:
            rem_s = effective_deadline - time.monotonic()
            if rem_s <= 0:
                indeterminate = True
                reasons.append("public gate time budget exhausted")
                break
            sid = suite["id"]
            result_file = outdir / f"gate-{sid}.result"
            if result_file.exists():
                result_file.unlink()
            suite_env = {**env, **suite.get("env", {}), "RESULT_FILE": str(result_file), "WORKSPACE": str(scratch)}
            suite_cap_s = min(float(suite.get("timeoutSeconds", gate_timeout_s)), rem_s)
            st0 = time.monotonic()
            proc = run(suite["cmd"], cwd=scratch, env=suite_env, shell=True, timeout=suite_cap_s)
            (outdir / f"gate-{sid}.log").write_text(proc.stdout or "", encoding="utf-8")
            parsed_fail = 0
            parse_err: str | None = None
            kind = suite.get("kind")
            if kind:
                if "$RESULT_FILE" in str(suite.get("cmd") or "") and not result_file.is_file():
                    parse_err = "missing result file"
                else:
                    try:
                        parsed = parse_suite(kind, sid, proc.stdout or "", proc.returncode, result_file, scratch)
                        if not parsed and kind in ("jest", "junit", "ava", "tap"):
                            parse_err = "empty parsed test results"
                        else:
                            parsed_fail = sum(1 for v in parsed.values() if v == FAIL)
                    except Exception as exc:  # noqa: BLE001
                        parse_err = f"parse error: {exc}"
            timed_out = (proc.returncode == 124) or ((time.monotonic() - effective_deadline) > 0 and proc.returncode != 0)
            ok = (proc.returncode == 0) and (parsed_fail == 0) and (parse_err is None)
            if timed_out or parse_err:
                indeterminate = True
            suites_meta.append({
                "id": sid,
                "exitCode": proc.returncode,
                "pass": ok,
                "parsedFail": parsed_fail,
                "parseError": parse_err,
                "timedOut": timed_out,
                "seconds": round(time.monotonic() - st0, 1),
            })
            if not ok:
                detail = parse_err or ("timeout" if timed_out else f"exit={proc.returncode}, fail={parsed_fail}")
                reasons.append(f"public suite '{sid}' failed ({detail})")
    finally:
        remove_tree(tmp_root)

    verdict = "pass" if not reasons else ("indeterminate" if indeterminate else "fail")
    res = {
        "task": task["id"],
        "verdict": verdict,
        "pass": verdict == "pass",
        "reasons": reasons,
        "suites": suites_meta,
        "changes": change_counts,
        "wallSeconds": round(time.monotonic() - t0, 1),
        "checkedAt": now_iso(),
    }
    write_json(outdir / "public-gate.json", res)
    return res


def verify(task_id: str, workspace: Path, outdir: Path, golden: Path | None = None) -> dict:
    task, tdir = load_task(task_id)
    cal_path = tdir / "calibration.json"
    if not cal_path.is_file():
        raise BenchError(f"{task['id']} has no calibration.json yet; run: bench.py calibrate {task['id']}")
    calibration = load_json(cal_path)
    if calibration.get("status") != "valid":
        raise BenchError(f"{task['id']} calibration status is '{calibration.get('status')}', not 'valid'")
    raw = run_acceptance(task["id"], workspace, outdir, golden)
    write_json(outdir / "raw.json", raw)
    result = evaluate(task, raw, calibration)
    result["verifiedAt"] = now_iso()
    write_json(outdir / "result.json", result)
    status = "PASS" if result["pass"] else ("needs rubric" if result["pass"] is None else "FAIL")
    log(f"{task['id']}: {status}" + ("" if not result["reasons"] else " - " + "; ".join(result["reasons"])))
    return result
