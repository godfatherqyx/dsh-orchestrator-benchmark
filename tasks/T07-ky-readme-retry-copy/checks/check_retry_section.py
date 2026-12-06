"""Scripted acceptance for T07 (the rubric adds the human-judgement part).

Environment: GOLDEN, WORKSPACE, CHANGES_JSON, CHECK_OUT (set by bench.py verify).
"""
from __future__ import annotations

import json
import os
import re
import sys
from collections import Counter
from pathlib import Path

golden = Path(os.environ["GOLDEN"])
ws = Path(os.environ["WORKSPACE"])
changes = json.loads(Path(os.environ["CHANGES_JSON"]).read_text(encoding="utf-8"))
problems: list[str] = []
info: dict = {}

touched = set(changes["added"]) | set(changes["removed"]) | set(changes["modified"])
extra = sorted(touched - {"readme.md"})
if extra:
    problems.append("files other than readme.md changed: " + ", ".join(extra[:20]))

HEADING = re.compile(r"^#{1,6} ")


def split(text: str):
    lines = text.splitlines(keepends=True)
    try:
        start = next(i for i, l in enumerate(lines) if l.rstrip("\n") == "##### retry")
    except StopIteration:
        return None
    end = next((i for i in range(start + 1, len(lines)) if HEADING.match(lines[i]) and not lines[i].startswith("######")), len(lines))
    return "".join(lines[:start]), "".join(lines[start:end]), "".join(lines[end:])


old = split((golden / "readme.md").read_text(encoding="utf-8"))
new_text = (ws / "readme.md").read_text(encoding="utf-8")
new = split(new_text)
if new is None:
    problems.append("the '##### retry' heading is missing")
else:
    if new[0] != old[0] or new[2] != old[2]:
        problems.append("readme.md changed outside the retry section")
    o, n = old[1], new[1]
    if o == n:
        problems.append("the retry section is unchanged")
    fence = re.compile(r"```[^\n]*\n.*?```", re.S)
    o_code, n_code = fence.findall(o), fence.findall(n)
    missing_code = list((Counter(o_code) - Counter(n_code)).elements())
    if missing_code:
        problems.append(f"{len(missing_code)} original code example(s) missing or altered")
    o_prose, n_prose = fence.sub("", o), fence.sub("", n)
    span = re.compile(r"`([^`\n]+)`")
    new_spans = set(span.findall(n_prose))
    subheadings = {l.strip() for l in n.splitlines()[1:] if l.startswith("###### ")}

    def _inline_code_retained(val: str) -> bool:
        if val in new_spans:
            return True
        if any(val in s for s in new_spans):
            return True
        if val.startswith("retry."):
            short = val.split(".", 1)[1]
            if short in new_spans:
                return True
            if any(val in h for h in subheadings):
                return True
        return False

    lost_spans = sorted(v for v in set(span.findall(o_prose)) if not _inline_code_retained(v))
    if lost_spans:
        problems.append("inline code values dropped: " + ", ".join(lost_spans[:30]))
    link = re.compile(r"\]\(([^)\s]+)\)")
    lost_links = sorted(set(link.findall(o_prose)) - set(link.findall(n_prose)))
    if lost_links:
        problems.append("links dropped: " + ", ".join(lost_links[:20]))
    number = re.compile(r"(?<![\w.])\d+(?:[.,:-]\d+)*(?![\w])")
    strip_links = lambda s: link.sub("]( )", s)
    lost_numbers = sorted(set(number.findall(strip_links(o_prose))) - set(number.findall(strip_links(n_prose))))
    if lost_numbers:
        problems.append("numbers dropped from the prose: " + ", ".join(lost_numbers))
    words = lambda s: len(re.findall(r"\S+", s))
    info["wordsBefore"], info["wordsAfter"] = words(o_prose), words(n_prose)
    if words(n_prose) > words(o_prose):
        problems.append(f"section is longer than before ({words(n_prose)} > {words(o_prose)} words outside code)")
    new_headings = [l for l in n.splitlines()[1:] if re.match(r"^#{1,5} ", l)]
    if new_headings:
        problems.append("new level 1-5 headings inside the section: " + "; ".join(new_headings[:5]))

out = {"pass": not problems, "problems": problems, **info}
if os.environ.get("CHECK_OUT"):
    Path(os.environ["CHECK_OUT"]).write_text(json.dumps(out, indent=2), encoding="utf-8")
for p in problems:
    print("FAIL:", p)
print("retry-section: " + ("pass" if not problems else f"{len(problems)} problem(s)") + f" {info}")
sys.exit(0 if not problems else 1)
