"""Calibrate a task once, before any arm runs, and prove that it is valid.

  baseline  = the untouched golden workspace          (run `repeats` times)
  reference = golden + the upstream fix (reference/)  (run `repeats` times)

  F2P = tests that fail in every baseline run and pass in every reference run
  P2P = tests that pass in every baseline run and every reference run
  flaky = tests whose outcome differs between repeats of the same workspace

A test-based task is valid only if F2P is non-empty, the reference passes every
required check, and the baseline does not already pass. A polish task (4.3) has no
reference: it is valid if its suites run and the unchanged baseline fails the
"something was changed" check. The result is written to calibration.json and is
then frozen for the whole experiment (verify refuses to run without it).
"""
from __future__ import annotations

import tempfile
from pathlib import Path

from .common import (BenchError, copy_tree, golden_dir, load_suite_config, load_task, log, now_iso, remove_tree,
                     run, sha256_file, write_json)
from .results_parse import FAIL, PASS
from .verify import evaluate, run_acceptance
from .workspace import apply_patch


def _tool_versions(task: dict, golden: Path) -> dict:
    out = {}
    for name, cmd in (("node", "node --version"), ("python", "python3 --version"), ("git", "git --version")):
        proc = run(cmd, shell=True)
        out[name] = (proc.stdout or "").strip() if proc.returncode == 0 else None
    venv_py = golden / ".venv" / "bin" / "python"
    if venv_py.exists():
        out["venvPython"] = (run([str(venv_py), "--version"]).stdout or "").strip()
    return out


def calibrate(task_id: str, repeats: int = 2, keep: bool = False) -> dict:
    config = load_suite_config()
    task, tdir = load_task(task_id)
    golden = golden_dir(task["id"], config)
    if not golden.exists():
        raise BenchError(f"No golden workspace for {task['id']}; run: bench.py prepare {task['id']}")
    work = Path(tempfile.mkdtemp(prefix=f"bench-cal-{task['id']}-"))
    out_root = tdir / "calibration-logs"
    remove_tree(out_root)
    runs = {"baseline": [], "reference": []}
    try:
        for i in range(repeats):
            log(f"{task['id']}: baseline run {i + 1}/{repeats}")
            runs["baseline"].append(run_acceptance(task["id"], golden, out_root / f"baseline-{i + 1}", golden))
        ref_patch = task.get("referencePatch")
        if ref_patch:
            ref_ws = work / "reference"
            copy_tree(golden, ref_ws)
            apply_patch(ref_ws, tdir / ref_patch)
            for i in range(repeats):
                log(f"{task['id']}: reference run {i + 1}/{repeats}")
                runs["reference"].append(run_acceptance(task["id"], ref_ws, out_root / f"reference-{i + 1}", golden))
    finally:
        if not keep:
            remove_tree(work)

    def outcomes(kind):
        return [r["tests"] for r in runs[kind]]

    base, ref = outcomes("baseline"), outcomes("reference")
    all_ids = set().union(*base, *ref) if (base or ref) else set()

    def consistent(lst, tid):
        vals = {r.get(tid, "missing") for r in lst}
        return vals.pop() if len(vals) == 1 else None

    f2p, p2p, flaky, broken_by_ref, still_failing = [], [], [], [], []
    for tid in sorted(all_ids):
        b = consistent(base, tid) if base else None
        r = consistent(ref, tid) if ref else None
        if (base and b is None) or (ref and r is None):
            flaky.append(tid)
            continue
        if ref:
            if b in (FAIL, "missing") and r == PASS:
                f2p.append(tid)
            elif b == PASS and r == PASS:
                p2p.append(tid)
            elif b == PASS and r in (FAIL, "missing"):
                broken_by_ref.append(tid)
            elif r in (FAIL, "missing"):
                still_failing.append(tid)
        else:
            if b == PASS:
                p2p.append(tid)
            elif b in (FAIL, "missing"):
                still_failing.append(tid)

    excluded = set(task.get("excludeTests", []))
    f2p = [t for t in f2p if t not in excluded]
    p2p = [t for t in p2p if t not in excluded]

    problems = []
    cal = {"task": task["id"], "f2p": f2p, "p2p": p2p}
    base_eval = evaluate(task, runs["baseline"][-1], cal) if runs["baseline"] else None
    ref_eval = evaluate(task, runs["reference"][-1], cal) if runs["reference"] else None
    is_polish = task["category"] == "4.3"
    if not is_polish:
        primary_scoring = {s["id"]: s.get("scoring", "primary") for s in task.get("suites", [])}
        primary_f2p = [t for t in f2p if primary_scoring.get(t.split("::", 1)[0], "primary") == "primary"]
        if not primary_f2p and not any(not c["pass"] for c in (base_eval or {}).get("checks", [])
                                       if c["required"] and c.get("scoring", "primary") == "primary"):
            problems.append("no primary fail-to-pass test and no failing required check at baseline: the task would already pass")
        if ref_eval and not ref_eval["automatedPass"]:
            problems.append("the reference solution does not pass acceptance: " + "; ".join(ref_eval["reasons"]))
        if base_eval and base_eval["automatedPass"]:
            problems.append("the untouched baseline passes acceptance")
    else:
        if base_eval and base_eval["automatedPass"]:
            problems.append("the untouched baseline passes the scripted checks; the 'changed' check is missing or broken")
    if len(p2p) == 0:
        problems.append("no pass-to-pass tests: regression checking would be empty (do the suites run at all?)")

    result = {
        "task": task["id"],
        "status": "valid" if not problems else "invalid",
        "problems": problems,
        "calibratedAt": now_iso(),
        "repeats": repeats,
        "f2p": f2p,
        "p2p": p2p,
        "flaky": flaky,
        "brokenByReference": broken_by_ref,
        "failingInBoth": still_failing,
        "excluded": sorted(excluded),
        "baselineChecks": [{"id": c["id"], "pass": c["pass"]} for c in (base_eval or {}).get("checks", [])],
        "referenceChecks": [{"id": c["id"], "pass": c["pass"]} for c in (ref_eval or {}).get("checks", [])],
        "hashes": {name: sha256_file(tdir / task[name]) for name in ("hiddenPatch", "referencePatch")
                   if task.get(name)} | ({"prePatch": sha256_file(tdir / task["setup"]["prePatch"])}
                                         if task.get("setup", {}).get("prePatch") else {}),
        "toolVersions": _tool_versions(task, golden),
    }
    write_json(tdir / "calibration.json", result)
    log(f"{task['id']}: calibration {result['status']} (F2P {len(f2p)}, P2P {len(p2p)}, flaky {len(flaky)})"
        + ("" if not problems else "\n  - " + "\n  - ".join(problems)))
    return result
