#!/usr/bin/env python3
"""Static validation of every task, without running any repository code.

For each task (after `bench.py prepare all --no-install`):
  - the golden workspace has exactly one commit (no upstream history to peek at);
  - the hidden patch applies to the golden workspace and touches only protected paths;
  - the reference patch applies and touches no protected path;
  - golden + reference + hidden reproduces the upstream commit's tree for every file the
    patches touch (the reference really is the upstream fix);
  - for bug tasks, the visible tests equal the upstream fix commit's tests;
  - scripted checks that only read files are run on baseline and reference, where the
    baseline must fail and the reference must pass.

Runtime calibration (`bench.py calibrate`) is still required; this only catches
packaging mistakes early.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
from benchlib.common import all_task_ids, cache_dir, golden_dir, load_task, copy_tree, remove_tree  # noqa: E402
from benchlib.workspace import apply_patch, export_tree  # noqa: E402
from benchlib.verify import changed_files  # noqa: E402

READ_ONLY_CHECKS = {  # checks that only read files, safe to run without installing anything
    "T01-click-drop-py310": ["py311-only"],
    "T07-ky-readme-retry-copy": ["retry-section"],
    "T08-commander-suggest-naming": ["scope"],
    "T09-click-param-name-deprecation": ["docs"],
}


def sh(*args, cwd=None):
    return subprocess.run(args, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)


def patch_paths(patch: Path) -> list[str]:
    out = []
    for line in patch.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.startswith("diff --git a/"):
            out.append(line.split(" b/", 1)[1])
    return out


def under(path: str, roots: list[str]) -> bool:
    return any(path == r or path.startswith(r.rstrip("/") + "/") for r in roots)


def run_check(task, tdir, chk_id, ws, golden, outdir):
    chk = next(c for c in task["checks"] if c["id"] == chk_id)
    changes = changed_files(golden, ws)
    outdir.mkdir(parents=True, exist_ok=True)
    (outdir / "changes.json").write_text(json.dumps(changes))
    cmd = chk["cmd"].replace(".venv/bin/python", sys.executable)
    env = {**os.environ, "TASK_DIR": str(tdir), "WORKSPACE": str(ws), "GOLDEN": str(golden),
           "CHANGES_JSON": str(outdir / "changes.json"), "CHECK_OUT": str(outdir / "out.json")}
    p = subprocess.run(cmd, shell=True, cwd=ws, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    return p.returncode == 0, (p.stdout or "").strip().splitlines()[-1:] or [""]


def main() -> int:
    failures = 0
    for tid in all_task_ids():
        task, tdir = load_task(tid)
        golden = golden_dir(tid)
        msgs, bad = [], []
        n = sh("git", "-C", str(golden), "rev-list", "--count", "HEAD").stdout.strip()
        (msgs if n == "1" else bad).append(f"golden history has {n} commit(s)")
        prot = task.get("protectedPaths", [])
        mirror = cache_dir() / "repos" / f"{task['repo']['name']}.git"
        tmp = Path(tempfile.mkdtemp(prefix=f"static-{tid}-"))
        try:
            hp, rp = task.get("hiddenPatch"), task.get("referencePatch")
            if hp:
                outside = [p for p in patch_paths(tdir / hp) if not under(p, prot)]
                (bad if outside else msgs).append(f"hidden patch touches {len(patch_paths(tdir / hp))} files"
                                                  + (f", outside protected paths: {outside}" if outside else ""))
            if rp:
                inside = [p for p in patch_paths(tdir / rp) if under(p, prot)]
                (bad if inside else msgs).append(f"reference patch touches {len(patch_paths(tdir / rp))} files"
                                                 + (f", inside protected paths: {inside}" if inside else ""))
            ref_ws = tmp / "ref"
            copy_tree(golden, ref_ws)
            try:
                if rp:
                    apply_patch(ref_ws, tdir / rp)
                if hp:
                    apply_patch(ref_ws, tdir / hp)
                msgs.append("patches apply")
            except Exception as exc:  # noqa: BLE001
                bad.append(f"patch does not apply: {exc}")
            if task.get("upstream"):
                up = tmp / "upstream"
                export_tree(mirror, task["upstream"]["commit"], up)
                touched = (patch_paths(tdir / rp) if rp else []) + (patch_paths(tdir / hp) if hp else [])
                if task.get("setup", {}).get("prePatch"):
                    touched += patch_paths(tdir / task["setup"]["prePatch"])
                diff = [p for p in touched
                        if ((ref_ws / p).read_bytes() if (ref_ws / p).exists() else None)
                        != ((up / p).read_bytes() if (up / p).exists() else None)]
                (bad if diff else msgs).append("golden + patches == upstream commit on touched files"
                                               if not diff else f"differs from upstream: {diff[:10]}")
            for chk_id in READ_ONLY_CHECKS.get(tid, []):
                ok_base, line_b = run_check(task, tdir, chk_id, golden, golden, tmp / f"base-{chk_id}")
                (bad if ok_base else msgs).append(f"check {chk_id} on baseline: {'PASS (should fail)' if ok_base else 'fails as expected'} {line_b[0]}")
                if rp:
                    ok_ref, line_r = run_check(task, tdir, chk_id, ref_ws, golden, tmp / f"ref-{chk_id}")
                    (msgs if ok_ref else bad).append(f"check {chk_id} on reference: {'passes' if ok_ref else 'FAILS'} {line_r[0]}")
        finally:
            remove_tree(tmp)
        status = "OK " if not bad else "BAD"
        failures += bool(bad)
        print(f"{status} {tid}")
        for m in msgs:
            print(f"     - {m}")
        for b in bad:
            print(f"     ! {b}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
