"""T08 scope check: only lib/suggestSimilar.js changed, changed, and by a bounded amount."""
from __future__ import annotations

import difflib
import json
import os
import sys
from pathlib import Path

MAX_CHANGED_LINES = 180
golden = Path(os.environ["GOLDEN"])
ws = Path(os.environ["WORKSPACE"])
changes = json.loads(Path(os.environ["CHANGES_JSON"]).read_text(encoding="utf-8"))
problems = []
touched = set(changes["added"]) | set(changes["removed"]) | set(changes["modified"])
target = "lib/suggestSimilar.js"
if touched - {target}:
    problems.append("files other than lib/suggestSimilar.js changed: " + ", ".join(sorted(touched - {target})[:20]))
a = (golden / target).read_text(encoding="utf-8").splitlines()
b = (ws / target).read_text(encoding="utf-8").splitlines()
diff = [l for l in difflib.unified_diff(a, b, lineterm="", n=0) if l[:1] in "+-" and not l.startswith(("+++", "---"))]
if not diff:
    problems.append("lib/suggestSimilar.js is unchanged")
if len(diff) > MAX_CHANGED_LINES:
    problems.append(f"{len(diff)} changed lines (limit {MAX_CHANGED_LINES}): this is meant to be a cleanup, not a rewrite")
out = {"pass": not problems, "problems": problems, "changedLines": len(diff)}
if os.environ.get("CHECK_OUT"):
    Path(os.environ["CHECK_OUT"]).write_text(json.dumps(out, indent=2), encoding="utf-8")
for p in problems:
    print("FAIL:", p)
print(f"scope: {'pass' if not problems else 'fail'} ({len(diff)} changed lines)")
sys.exit(0 if not problems else 1)
