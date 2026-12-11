#!/usr/bin/env python3
"""Command-line entry point for the DSH-Orchestrator three-arm benchmark.

Run `python3 tools/bench.py --help`. Standard library only; Python 3.11+.

Typical flow (see docs/PROTOCOL.md):
  prepare T01            build the frozen start snapshot (once per task)
  calibrate T01          prove the task is valid; freeze F2P/P2P lists (once per task)
  reset T01 C 1          new cell results/T01.../C/run-1 with a fresh workspace
  meter <cell>           record usage and enforce budget/timeout while the agent runs
  finish <cell> ...      record outcome, copy the plugin storage, verify, collect
  report                 aggregate all cells
"""
from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from benchlib.common import (BenchError, all_task_ids, load_json, load_suite_config, load_task, log,  # noqa: E402
                             now_iso, results_root_for, runs_root, write_json)


def cmd_list(_args):
    for tid in all_task_ids():
        task, _ = load_task(tid)
        tr = task.get("track", "core")
        tag = "ext" if tr == "extension" else ("held" if tr == "heldout" else "core")
        print(f"[{tag:4s}] {tid:40s} {task['category']:4s} {task['language']:10s} {task['title']}")


def cmd_prepare(args):
    from benchlib.workspace import prepare
    track = None if args.track == "all" else args.track
    ids = all_task_ids(track=track) if args.task == "all" else [args.task]
    for tid in ids:
        prepare(tid, install=not args.no_install, force=args.force)


def cmd_calibrate(args):
    from benchlib.calibrate import calibrate
    track = None if args.track == "all" else args.track
    ids = all_task_ids(track=track) if args.task == "all" else [args.task]
    bad = []
    for tid in ids:
        res = calibrate(tid, repeats=args.repeats, keep=args.keep)
        if res["status"] != "valid":
            bad.append(tid)
    if bad:
        log("INVALID tasks: " + ", ".join(bad))
        sys.exit(1)


def cmd_reset(args):
    from benchlib.workspace import reset_run
    cell = reset_run(args.task, args.arm, args.run)
    print(cell)


def cmd_meter(args):
    from benchlib.cost import load_pricing
    from benchlib.usage import meter
    config = load_suite_config()
    cell = Path(args.cell).resolve()
    meta = load_json(cell / "meta.json")
    pricing, sha = load_pricing()
    meta.update({"status": "running", "startedAt": now_iso(), "pricingSha256": sha,
                 "budgetCapUsd": config["budget"]["perTaskUsd"], "timeoutMinutes": config["timeouts"]["perTaskMinutes"]})
    if args.root_session:
        meta["rootSessionIds"] = args.root_session
    write_json(cell / "meta.json", meta)
    storage = Path(args.storage or config["paths"]["pluginStorageDir"]).expanduser()
    code = meter(storage, cell, pricing, float(config["budget"]["perTaskUsd"]),
                 float(config["timeouts"]["perTaskMinutes"]), root_ids=args.root_session)
    sys.exit(code)


def cmd_finish(args):
    from benchlib.collect import collect
    from benchlib.verify import verify
    config = load_suite_config()
    cell = Path(args.cell).resolve()
    meta = load_json(cell / "meta.json")
    meter_state = load_json(cell / "meter.json") if (cell / "meter.json").is_file() else {}
    outcome = args.outcome or meter_state.get("outcome") or "completed"
    if outcome == "stopped":
        outcome = "completed"
    meta.update({"status": "finished", "outcome": outcome, "finishedAt": now_iso()})
    if args.wall_seconds is not None:
        meta["wallSeconds"] = args.wall_seconds
    if args.root_session:
        meta["rootSessionIds"] = args.root_session
    meta["models"] = config["arms"][meta["arm"]].get("models")
    write_json(cell / "meta.json", meta)
    storage = Path(args.storage or config["paths"]["pluginStorageDir"]).expanduser()
    snap = cell / "plugin-storage"
    if storage.is_dir() and not snap.exists():
        shutil.copytree(storage, snap)
    verify(meta["task"], cell / "workspace", cell / "verify")
    collect(cell)


def cmd_verify(args):
    from benchlib.verify import verify
    res = verify(args.task, Path(args.workspace), Path(args.out))
    sys.exit(0 if res["pass"] else (2 if res["pass"] is None else 1))


def cmd_collect(args):
    from benchlib.collect import collect
    target = Path(args.cell).expanduser()
    pricing = Path(args.pricing).expanduser() if args.pricing else None
    if args.all or (not (target / "meta.json").is_file() and any(target.glob("*/*/run-*/meta.json"))):
        cells = sorted(p.parent for p in target.glob("*/*/run-*/meta.json"))
        if not cells:
            raise BenchError(f"No cells found under {target}")
        for cell_dir in cells:
            collect(cell_dir, pricing_path=pricing)
        log(f"re-collected {len(cells)} cells under {target}")
    else:
        collect(target, pricing_path=pricing)


def cmd_report(args):
    from benchlib.report import build_report
    reuse_map: dict[str, str] = {}
    for spec in args.reuse_arm or []:
        if "=" not in spec:
            raise BenchError(f"Invalid --reuse-arm '{spec}'; expected ARM=CAMPAIGN_ID (e.g. B=v0.8.6__g2_sol_luna)")
        arm_name, src_camp = spec.split("=", 1)
        arm_name = arm_name.strip().upper()
        src_camp = src_camp.strip()
        if arm_name not in ("A", "B", "C") or not src_camp:
            raise BenchError(f"Invalid --reuse-arm '{spec}'; expected ARM=CAMPAIGN_ID with ARM in A, B, C")
        reuse_map[arm_name] = src_camp
    results = Path(args.results) if args.results else (results_root_for(load_suite_config(args.config), args.campaign) if args.campaign else None)
    build_report(results, reuse_arms=reuse_map or None, config_path=args.config, track=args.track)


def cmd_rubric(args):
    from benchlib import rubric
    results = results_root_for(load_suite_config(args.config), args.campaign) if args.campaign else None
    if args.action == "packets":
        rubric.make_packets(args.task, results=results, seed=args.seed)
    else:
        rubric.score(args.task, results=results)


def cmd_run(args):
    from benchlib.driver import run_campaign
    run_campaign(
        args.task,
        args.arm,
        args.run,
        campaign=args.campaign,
        track=args.track,
        profile=args.profile,
        providers_patch=Path(args.providers_patch).expanduser() if args.providers_patch else None,
        permission_mode=args.permission_mode,
        dry_run=args.dry_run,
        seed=args.seed,
        resume=args.resume,
        keep_workspace=args.keep_workspace,
        config_path=Path(args.config) if args.config else None,
    )


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list", help="list tasks").set_defaults(func=cmd_list)
    s = sub.add_parser("prepare", help="build the golden workspace of a task (or 'all')")
    s.add_argument("task")
    s.add_argument("--track", default="all", choices=["all", "core", "extension", "heldout"])
    s.add_argument("--no-install", action="store_true", help="skip dependency installation")
    s.add_argument("--force", action="store_true", help="rebuild an existing golden workspace")
    s.set_defaults(func=cmd_prepare)
    s = sub.add_parser("calibrate", help="validate a task and freeze its F2P/P2P lists (or 'all')")
    s.add_argument("task")
    s.add_argument("--track", default="all", choices=["all", "core", "extension", "heldout"])
    s.add_argument("--repeats", type=int, default=2)
    s.add_argument("--keep", action="store_true", help="keep the reference workspace for inspection")
    s.set_defaults(func=cmd_calibrate)
    s = sub.add_parser("reset", help="create a fresh cell workspace for task x arm x run")
    s.add_argument("task")
    s.add_argument("arm")
    s.add_argument("run", type=int)
    s.set_defaults(func=cmd_reset)
    s = sub.add_parser("meter", help="record usage and enforce budget/timeout during a run")
    s.add_argument("cell")
    s.add_argument("--storage", help="plugin storage dir (default: config paths.pluginStorageDir)")
    s.add_argument("--root-session", action="append", help="DSH session id of the run (repeatable)")
    s.set_defaults(func=cmd_meter)
    s = sub.add_parser("finish", help="after a run: snapshot storage, verify, collect")
    s.add_argument("cell")
    s.add_argument("--outcome", choices=["completed", "budget_exceeded", "timeout", "harness_error"])
    s.add_argument("--wall-seconds", type=float)
    s.add_argument("--storage")
    s.add_argument("--root-session", action="append")
    s.set_defaults(func=cmd_finish)
    s = sub.add_parser("verify", help="the verifyCommand: acceptance-check a workspace")
    s.add_argument("task")
    s.add_argument("workspace")
    s.add_argument("--out", default="verify-out")
    s.set_defaults(func=cmd_verify)
    s = sub.add_parser("collect", help="(re)build record.json for a cell or results directory")
    s.add_argument("cell", help="cell path, or results directory with --all")
    s.add_argument("--pricing", help="optional alternative pricing.json for re-costing")
    s.add_argument("--all", action="store_true", help="re-collect every cell under the given results directory")
    s.set_defaults(func=cmd_collect)
    s = sub.add_parser("report", help="aggregate all records")
    s.add_argument("--results")
    s.add_argument("--campaign", help="campaign id under runs/campaigns/<id>/results")
    s.add_argument("--config", help="optional JSON overlay merged onto config/suite.json")
    s.add_argument("--track", default="dev", choices=["dev", "heldout"])
    s.add_argument("--reuse-arm", action="append", default=[], help="reuse a baseline arm from another campaign, e.g. --reuse-arm B=v0.8.6__g2_sol_luna")
    s.set_defaults(func=cmd_report)
    s = sub.add_parser("rubric", help="blinded rubric adjudication for 4.3 tasks")
    s.add_argument("action", choices=["packets", "score"])
    s.add_argument("task")
    s.add_argument("--seed", type=int)
    s.add_argument("--campaign", help="campaign id under runs/campaigns/<id>/results")
    s.add_argument("--config", help="optional JSON overlay merged onto config/suite.json")
    s.set_defaults(func=cmd_rubric)
    s = sub.add_parser("run", help="run task(s) via headless DSH CLI with isolated external sandbox")
    s.add_argument("task", help="task id/prefix or 'all'")
    s.add_argument("--campaign", help="isolated campaign id (writes to runs/campaigns/<id>/results)")
    s.add_argument("--config", help="optional JSON overlay merged onto config/suite.json")
    s.add_argument("--track", default="dev", choices=["all", "dev", "core", "extension", "heldout"])
    s.add_argument("--arm", default="all", help="arm(s): 'all', single arm ('A'/'B'/'C'), or comma-separated subset (e.g. 'A,C')")
    s.add_argument("--run", type=int, default=None, help="run index (default: 1..runsPerCell)")
    s.add_argument("--profile", default="headless")
    s.add_argument("--providers-patch", help="optional DSH provider/model patch YAML")
    s.add_argument("--permission-mode", default="workspace-write")
    s.add_argument("--dry-run", action="store_true", help="print generated arm-patch.yml without invoking DSH")
    s.add_argument("--seed", type=int, default=42)
    s.add_argument("--resume", action="store_true", help="skip completed cells and retry harness_error cells")
    s.add_argument("--keep-workspace", action="store_true", help="copy final sandbox workspace back into the cell directory")
    s.set_defaults(func=cmd_run)
    args = p.parse_args(argv)
    try:
        args.func(args)
    except BenchError as exc:
        log(f"error: {exc}")
        sys.exit(1)


if __name__ == "__main__":
    main()
