"""T09 documentation check: the changelog and the upgrade guide describe the deprecation."""
from __future__ import annotations

import difflib
import json
import os
import re
import sys
from pathlib import Path

golden = Path(os.environ["GOLDEN"])
ws = Path(os.environ["WORKSPACE"])
problems = []


added = [l[1:] for l in difflib.unified_diff(
    (golden / "CHANGES.md").read_text(encoding="utf-8").splitlines(),
    (ws / "CHANGES.md").read_text(encoding="utf-8").splitlines(), lineterm="", n=0)
    if l.startswith("+") and not l.startswith("+++")]
if not any(re.search(r"deprecat", l, re.I) for l in added):
    problems.append("CHANGES.md: no new entry about the deprecation")
guide = "docs/upgrade-guides.md"
if (golden / guide).read_text(encoding="utf-8") == (ws / guide).read_text(encoding="utf-8"):
    problems.append(f"{guide} unchanged")
out = {"pass": not problems, "problems": problems}
if os.environ.get("CHECK_OUT"):
    Path(os.environ["CHECK_OUT"]).write_text(json.dumps(out, indent=2), encoding="utf-8")
for p in problems:
    print("FAIL:", p)
print("docs: " + ("pass" if not problems else "fail"))
sys.exit(0 if not problems else 1)
