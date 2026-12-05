"""Blinded rubric adjudication for the polish tasks (category 4.3).

`packets` copies each verified cell's diff into an anonymous packet, so reviewers
cannot tell which arm produced it. `score` reads the reviewers' JSON answers and
applies the pass rule frozen in the task's rubric.json. See docs/ADJUDICATION.md.
"""
from __future__ import annotations

import json
import random
import statistics
from pathlib import Path

from .common import BenchError, load_json, load_suite_config, load_task, log, now_iso, runs_root, write_json


def _cells(results: Path, task_id: str):
    tdir = results / task_id
    if not tdir.is_dir():
        return []
    return sorted(p for p in tdir.glob("*/run-*") if (p / "verify" / "result.json").is_file())


def make_packets(task_id: str, results: Path | None = None, seed: int | None = None) -> Path:
    config = load_suite_config()
    task, tdir = load_task(task_id)
    if not task.get("rubric"):
        raise BenchError(f"{task['id']} has no rubric")
    results = results or runs_root(config) / "results"
    rubric = load_json(tdir / task["rubric"])
    prompt = (tdir / "prompt.md").read_text(encoding="utf-8")
    out = results / "_rubric" / task["id"]
    mapping_path = out / "mapping.json"
    mapping = load_json(mapping_path) if mapping_path.is_file() else {}
    rng = random.Random(seed)
    used = set(mapping)
    for cell in _cells(results, task["id"]):
        rel = str(cell.relative_to(results))
        if rel in mapping.values():
            continue
        result = load_json(cell / "verify" / "result.json")
        while True:
            blind = f"P{rng.randrange(10**5, 10**6)}"
            if blind not in used:
                used.add(blind)
                break
        mapping[blind] = rel
        pdir = out / blind
        pdir.mkdir(parents=True, exist_ok=True)
        diff = (cell / "verify" / "agent.patch").read_text(encoding="utf-8")
        checks = "\n".join(f"- {c['id']}: {'pass' if c['pass'] else 'FAIL'}" for c in result.get("checks", []))
        criteria = "\n".join(f"- `{c['id']}` - {c['question']}\n  1 = {c['anchors']['1']}; 3 = {c['anchors']['3']}; 5 = {c['anchors']['5']}"
                             for c in rubric["criteria"])
        schema = {"packet": blind, "scores": {c["id"]: "<integer 1-5>" for c in rubric["criteria"]},
                  "rationale": {c["id"]: "<one or two sentences>" for c in rubric["criteria"]}}
        (pdir / "packet.md").write_text(
            f"# Review packet {blind}\n\n"
            "You are reviewing one change made to an open-source repository in response to the request below. "
            "Judge only the change shown. Do not guess who or what produced it.\n\n"
            f"## Request that was given\n\n{prompt}\n\n"
            f"## Automated checks (already run)\n\n{checks or '- none'}\n\n"
            f"## Criteria\n\nScore each criterion from 1 to 5.\n\n{criteria}\n\n"
            f"## Reviewer guidance\n\n{rubric.get('guidance', '')}\n\n"
            f"## The change (unified diff against the original)\n\n```diff\n{diff or '(no change)'}\n```\n\n"
            "## Answer format\n\nReply with JSON only, in exactly this shape:\n\n"
            f"```json\n{json.dumps(schema, indent=2)}\n```\n",
            encoding="utf-8")
    write_json(mapping_path, mapping)
    log(f"{len(mapping)} packets in {out}. Collect {rubric['passRule']['reviewsPerPacket']} reviews per packet "
        "as review-1.json, review-2.json, ... inside each packet folder.")
    return out


def score(task_id: str, results: Path | None = None) -> list[dict]:
    config = load_suite_config()
    task, tdir = load_task(task_id)
    results = results or runs_root(config) / "results"
    rubric = load_json(tdir / task["rubric"])
    rule = rubric["passRule"]
    out = results / "_rubric" / task["id"]
    mapping = load_json(out / "mapping.json")
    ids = [c["id"] for c in rubric["criteria"]]
    written = []
    for blind, rel in sorted(mapping.items()):
        reviews = []
        for f in sorted((out / blind).glob("review-*.json")):
            data = load_json(f)
            sc = data.get("scores", {})
            if not all(isinstance(sc.get(i), (int, float)) and 1 <= sc[i] <= 5 for i in ids):
                raise BenchError(f"{f}: every criterion needs a score from 1 to 5")
            reviews.append(sc)
        if len(reviews) < rule["reviewsPerPacket"]:
            log(f"{blind}: only {len(reviews)} of {rule['reviewsPerPacket']} reviews; skipped")
            continue
        med = {i: statistics.median(r[i] for r in reviews) for i in ids}
        mean = sum(med.values()) / len(med)
        ok = mean >= rule["minMeanOfMedians"] and min(med.values()) >= rule["minEachMedian"]
        cell = results / rel
        verdict = {"packet": blind, "reviews": len(reviews), "medians": med, "meanOfMedians": round(mean, 3),
                   "pass": ok, "rule": rule, "scoredAt": now_iso()}
        write_json(cell / "rubric" / "scores.json", verdict)
        written.append({"cell": rel, **verdict})
    log(f"scored {len(written)} cells for {task['id']}")
    return written
