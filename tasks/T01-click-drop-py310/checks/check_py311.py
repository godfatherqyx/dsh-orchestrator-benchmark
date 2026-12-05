"""Acceptance check for T01: no Python 3.10 support left behind.

Usage: python check_py311.py <workspace>
Exit 0 when every rule holds. Writes details to $CHECK_OUT when set.
Rules are derived from the task prompt, and the upstream reference commit passes them.
"""
from __future__ import annotations

import ast
import json
import os
import re
import sys
import tomllib
from pathlib import Path

# Names that typing_extensions provides but which the standard typing module already
# has in Python 3.11. Importing any of these from typing_extensions only served 3.10.
TYPING_311 = {
    "Self", "ParamSpec", "ParamSpecArgs", "ParamSpecKwargs", "Concatenate", "TypeAlias", "TypeGuard",
    "Never", "LiteralString", "assert_type", "assert_never", "reveal_type", "Required", "NotRequired",
    "Unpack", "TypeVarTuple", "dataclass_transform", "get_overloads", "clear_overloads", "is_typeddict",
}
# Note: TypeVar (PEP 696 defaults, 3.13), Buffer (3.12), override (3.12), TypeIs (3.13) stay allowed.

ws = Path(sys.argv[1])
problems: list[str] = []


def ver_tuple(node) -> tuple | None:
    if isinstance(node, ast.Tuple) and all(isinstance(e, ast.Constant) and isinstance(e.value, int) for e in node.elts):
        return tuple(e.value for e in node.elts)
    return None


def is_version_info(node) -> bool:
    return (isinstance(node, ast.Attribute) and node.attr == "version_info") or (
        isinstance(node, ast.Subscript) and isinstance(node.value, ast.Attribute) and node.value.attr == "version_info")


# 1. Packaging and tool configuration.
pp = tomllib.loads((ws / "pyproject.toml").read_text(encoding="utf-8"))
req = pp.get("project", {}).get("requires-python", "")
if not re.fullmatch(r"\s*>=\s*3\.11(\.0)?\s*", req):
    problems.append(f"pyproject.toml requires-python is {req!r}, expected '>=3.11'")
for cls in pp.get("project", {}).get("classifiers", []):
    if cls.strip().endswith(":: 3.10"):
        problems.append(f"pyproject.toml still lists classifier {cls!r}")
mypy_ver = str(pp.get("tool", {}).get("mypy", {}).get("python_version", ""))
if mypy_ver and mypy_ver != "3.11":
    problems.append(f"[tool.mypy] python_version is {mypy_ver!r}, expected '3.11'")
pyright_ver = str(pp.get("tool", {}).get("pyright", {}).get("pythonVersion", ""))
if pyright_ver and pyright_ver != "3.11":
    problems.append(f"[tool.pyright] pythonVersion is {pyright_ver!r}, expected '3.11'")
tox = pp.get("tool", {}).get("tox", {})
for env in tox.get("env_list", []):
    if re.search(r"3\.10\b|py310\b", str(env)):
        problems.append(f"[tool.tox] env_list still contains {env!r}")
for wf in sorted((ws / ".github" / "workflows").glob("*.y*ml")):
    for i, line in enumerate(wf.read_text(encoding="utf-8").splitlines(), 1):
        if re.search(r"python:\s*['\"]?3\.10['\"]?", line) or re.search(r"['\"]3\.10['\"]", line):
            problems.append(f"{wf.relative_to(ws)}:{i} still targets Python 3.10")
for ex in sorted((ws / "examples").glob("*/pyproject.toml")):
    data = tomllib.loads(ex.read_text(encoding="utf-8"))
    r = data.get("project", {}).get("requires-python")
    if r is not None and re.search(r"3\.10\b", r):
        problems.append(f"{ex.relative_to(ws)} requires-python is {r!r}")

# 2. Source code under src/click.
for py in sorted((ws / "src" / "click").rglob("*.py")):
    rel = py.relative_to(ws)
    text = py.read_text(encoding="utf-8")
    if re.search(r"python\s*3\.10", text, re.I):
        problems.append(f"{rel} still mentions Python 3.10")
    tree = ast.parse(text)
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module == "typing_extensions":
            for alias in node.names:
                if alias.name in TYPING_311:
                    problems.append(f"{rel}:{node.lineno} imports {alias.name} from typing_extensions")
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.attr in TYPING_311:
            # `te.Self` style access where `te` is typing_extensions.
            for imp in ast.walk(tree):
                if isinstance(imp, ast.Import):
                    for alias in imp.names:
                        if alias.name == "typing_extensions" and (alias.asname or alias.name) == node.value.id:
                            problems.append(f"{rel}:{node.lineno} uses typing_extensions.{node.attr}")
        if isinstance(node, ast.Compare) and is_version_info(node.left):
            for comp in node.comparators:
                v = ver_tuple(comp)
                if v is not None and v[:2] <= (3, 11) and len(v) >= 2:
                    problems.append(f"{rel}:{node.lineno} compares sys.version_info with {v}, constant on 3.11+")

# 3. Changelog: a line added to CHANGES.md mentions 3.10 (compared with the start snapshot).
import difflib  # noqa: E402

golden = Path(os.environ.get("GOLDEN", ws))
added = [l[1:] for l in difflib.unified_diff(
    (golden / "CHANGES.md").read_text(encoding="utf-8").splitlines(),
    (ws / "CHANGES.md").read_text(encoding="utf-8").splitlines(), lineterm="", n=0)
    if l.startswith("+") and not l.startswith("+++")]
if not any(re.search(r"3\.10", l) for l in added):
    problems.append("CHANGES.md has no new entry about dropping Python 3.10")

out = {"pass": not problems, "problems": problems}
if os.environ.get("CHECK_OUT"):
    Path(os.environ["CHECK_OUT"]).write_text(json.dumps(out, indent=2), encoding="utf-8")
for p in problems:
    print("FAIL:", p)
print("py311-only: " + ("pass" if not problems else f"{len(problems)} problem(s)"))
sys.exit(0 if not problems else 1)
