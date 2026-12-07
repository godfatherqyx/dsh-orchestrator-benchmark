"""Turn test-runner output into {test_id: "pass" | "fail" | "skip"}.

Supported formats:
  junit  JUnit XML written to $RESULT_FILE (pytest --junitxml, node --test junit reporter)
  jest   Jest JSON written to $RESULT_FILE (jest --json --outputFile)
  tap    TAP on stdout (ava --tap, tap/tape)
  exit   the whole command is one test, passing on exit code 0 (tsc, tsd, mypy, eslint)
"""
from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path

PASS, FAIL, SKIP = "pass", "fail", "skip"


def _merge(results: dict, key: str, status: str) -> None:
    # A duplicated id fails if any instance fails.
    prev = results.get(key)
    if prev == FAIL or status == FAIL:
        results[key] = FAIL
    elif prev == PASS or status == PASS:
        results[key] = PASS
    else:
        results[key] = status


def parse_junit(path: Path) -> dict:
    results: dict = {}
    if not path.is_file() or path.stat().st_size == 0:
        return results
    root = ET.parse(path).getroot()
    for case in root.iter("testcase"):
        classname = case.get("classname") or case.get("file") or ""
        name = case.get("name") or ""
        key = f"{classname}::{name}" if classname else name
        status = PASS
        for child in case:
            tag = child.tag.lower()
            if tag in ("failure", "error"):
                status = FAIL
                break
            if tag == "skipped":
                status = SKIP
        _merge(results, key, status)
    return results


def parse_jest(path: Path, workspace: Path | None = None) -> dict:
    results: dict = {}
    if not path.is_file() or path.stat().st_size == 0:
        return results
    data = json.loads(path.read_text(encoding="utf-8"))
    for file_result in data.get("testResults", []):
        fname = file_result.get("name") or file_result.get("testFilePath") or ""
        if workspace:
            try:
                fname = str(Path(fname).resolve().relative_to(workspace.resolve()))
            except ValueError:
                pass
        assertions = file_result.get("assertionResults") or file_result.get("testResults") or []
        if not assertions and file_result.get("status") == "failed":
            _merge(results, f"{fname}::<file>", FAIL)  # suite failed to load
        for a in assertions:
            title = " > ".join([*a.get("ancestorTitles", []), a.get("title", "")])
            st = a.get("status")
            status = PASS if st == "passed" else FAIL if st == "failed" else SKIP
            _merge(results, f"{fname}::{title}", status)
    return results


_TAP_LINE = re.compile(r"^(not ok|ok)\b\s*\d*\s*-?\s*(.*?)\s*$")


def _workspace_prefixes(workspace: Path | None) -> list[str]:
    if not workspace:
        return []
    prefixes: list[str] = []
    seen: set[str] = set()
    for base in (str(workspace), str(workspace.resolve())):
        for cand in (base, f"/private{base}" if base.startswith("/var/") else (base[len("/private"):] if base.startswith("/private/var/") else "")):
            if not cand:
                continue
            norm = cand.rstrip("/") + "/"
            if norm not in seen:
                seen.add(norm)
                prefixes.append(norm)
    prefixes.sort(key=len, reverse=True)
    return prefixes


def parse_tap(text: str, workspace: Path | None = None) -> dict:
    results: dict = {}
    prefixes = _workspace_prefixes(workspace)
    for raw in text.splitlines():
        line = raw.rstrip()
        m = _TAP_LINE.match(line)
        if not m:
            continue
        ok = m.group(1) == "ok"
        desc = m.group(2)
        directive = ""
        if " # " in desc:
            desc, directive = desc.split(" # ", 1)
        elif desc.startswith("# "):
            directive = desc[2:]
            desc = ""
        d = directive.strip().lower()
        if d.startswith("skip") or d.startswith("todo"):
            status = SKIP
        else:
            status = PASS if ok else FAIL
        if not desc:
            continue
        cleaned = desc.strip()
        for pref in prefixes:
            if pref in cleaned:
                cleaned = cleaned.replace(pref, "")
        _merge(results, cleaned, status)
    return results


def parse_suite(kind: str, suite_id: str, stdout: str, returncode: int, result_file: Path,
                workspace: Path | None = None) -> dict:
    if kind == "exit":
        return {suite_id: PASS if returncode == 0 else FAIL}
    if kind == "junit":
        res = parse_junit(result_file)
    elif kind == "jest":
        res = parse_jest(result_file, workspace)
    elif kind == "tap":
        res = parse_tap(stdout, workspace)
    else:
        raise ValueError(f"Unknown suite kind {kind}")
    prefixed = {f"{suite_id}::{k}": v for k, v in res.items()}
    # A runner that produced no per-test results at all (crash, syntax error, missing
    # dependency) is recorded as one failing pseudo-test so it can never pass silently.
    if not prefixed:
        prefixed[f"{suite_id}::<no results; exit {returncode}>"] = FAIL
    return prefixed
