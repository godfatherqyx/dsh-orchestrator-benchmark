"""Building the frozen start snapshot ("golden workspace") of a task and per-run copies.

The golden workspace is built once per task. Every run of every arm starts from a
fresh copy of it, so all three arms see byte-identical files and dependencies.
Upstream git history is NOT included: the workspace is a new repository with one
commit, so no arm can read the upstream fix (or a later or reverted commit) from
history.
"""
from __future__ import annotations

import io
import os
import tarfile
from pathlib import Path

from .common import (_ensure_python3_path, BenchError, cache_dir, copy_tree, golden_dir, load_suite_config, load_task, log,
                     remove_tree, run, runs_root, write_json, now_iso)

START_MESSAGE = "benchmark: start snapshot"
GIT_IDENTITY = {
    "GIT_AUTHOR_NAME": "benchmark", "GIT_AUTHOR_EMAIL": "benchmark@example.invalid",
    "GIT_COMMITTER_NAME": "benchmark", "GIT_COMMITTER_EMAIL": "benchmark@example.invalid",
    "GIT_AUTHOR_DATE": "2026-01-01T00:00:00Z", "GIT_COMMITTER_DATE": "2026-01-01T00:00:00Z",
}


def mirror_repo(url: str, name: str, config: dict) -> Path:
    """Keep one bare mirror per upstream repository in the cache."""
    target = cache_dir(config) / "repos" / f"{name}.git"
    if not target.exists():
        target.parent.mkdir(parents=True, exist_ok=True)
        log(f"cloning mirror of {url}")
        run(["git", "clone", "--mirror", "--quiet", url, str(target)], check=True)
    return target


def ensure_commit(mirror: Path, commit: str) -> None:
    if run(["git", "-C", str(mirror), "cat-file", "-e", f"{commit}^{{commit}}"]).returncode != 0:
        log(f"fetching {commit[:12]} into mirror")
        run(["git", "-C", str(mirror), "fetch", "--quiet", "origin"], check=True)
        if run(["git", "-C", str(mirror), "cat-file", "-e", f"{commit}^{{commit}}"]).returncode != 0:
            raise BenchError(f"Commit {commit} not found in {mirror}")


def export_tree(mirror: Path, commit: str, dest: Path) -> None:
    """Write the tree of `commit` into `dest` without any git history."""
    import subprocess
    env = os.environ.copy()
    _ensure_python3_path(env)
    data = subprocess.run(["git", "-C", str(mirror), "archive", "--format=tar", commit],
                          stdout=subprocess.PIPE, check=True, env=env).stdout
    dest.mkdir(parents=True, exist_ok=False)
    with tarfile.open(fileobj=io.BytesIO(data)) as tar:
        tar.extractall(dest, filter="data")


def apply_patch(workspace: Path, patch: Path, reverse: bool = False) -> None:
    args = ["git", "-C", str(workspace), "apply", "--whitespace=nowarn"]
    if reverse:
        args.append("-R")
    proc = run(args + [str(patch)], env={"GIT_CEILING_DIRECTORIES": str(workspace.resolve().parent)})
    if proc.returncode != 0:
        raise BenchError(f"Patch {patch} does not apply in {workspace}:\n{proc.stdout}")


def init_repo(workspace: Path, ignore: list[str]) -> str:
    env = dict(GIT_IDENTITY)
    run(["git", "init", "--quiet", "-b", "main", str(workspace)], check=True)
    exclude = workspace / ".git" / "info" / "exclude"
    exclude.parent.mkdir(parents=True, exist_ok=True)
    with open(exclude, "a", encoding="utf-8") as fh:
        for pattern in ignore:
            fh.write(pattern + "\n")
    run(["git", "-C", str(workspace), "add", "-A"], check=True, env=env)
    run(["git", "-C", str(workspace), "commit", "--quiet", "--no-verify", "-m", START_MESSAGE], check=True, env=env)
    return run(["git", "-C", str(workspace), "rev-parse", "HEAD"], check=True).stdout.strip()


def prepare(task_id: str, install: bool = True, force: bool = False, out: Path | None = None) -> Path:
    """Build the golden workspace for a task."""
    config = load_suite_config()
    task, tdir = load_task(task_id)
    dest = out or golden_dir(task["id"], config)
    if dest.exists():
        if not force:
            log(f"golden workspace already exists: {dest} (use --force to rebuild)")
            return dest
        remove_tree(dest)
    repo = task["repo"]
    mirror = mirror_repo(repo["url"], repo["name"], config)
    ensure_commit(mirror, repo["snapshot"])
    export_tree(mirror, repo["snapshot"], dest)
    setup = task.get("setup", {})
    if setup.get("prePatch"):
        apply_patch(dest, tdir / setup["prePatch"])
    lock = setup.get("lockfile")
    if lock and (tdir / lock).is_file():
        target = dest / Path(lock).name
        target.write_bytes((tdir / lock).read_bytes())
    ignore = setup.get("gitIgnore", [".venv/", "node_modules/", "__pycache__/", ".pytest_cache/"])
    start = init_repo(dest, ignore)
    if install:
        env = {**setup.get("env", {})}
        for cmd in setup.get("install", []):
            log(f"[{task['id']}] {cmd}")
            proc = run(cmd, cwd=dest, env=env, shell=True, timeout=1800)
            if proc.returncode != 0:
                raise BenchError(f"Install step failed: {cmd}\n{proc.stdout[-4000:]}")
        # Installing must not change tracked files (a lockfile created by npm is ignored via gitIgnore).
        dirty = run(["git", "-C", str(dest), "status", "--porcelain"], check=True).stdout.strip()
        if dirty:
            log(f"warning: install changed tracked files in the golden workspace:\n{dirty}")
        # Repositories without a committed lockfile: freeze the resolved dependency tree the
        # first time, so later rebuilds (other machines, re-runs) install the same versions.
        if lock and not (tdir / lock).is_file() and (dest / Path(lock).name).is_file():
            (tdir / lock).parent.mkdir(parents=True, exist_ok=True)
            (tdir / lock).write_bytes((dest / Path(lock).name).read_bytes())
            log(f"froze resolved dependencies into {tdir / lock}; later prepares install exactly these")
    write_json(dest.parent / f"{task['id']}.golden.json", {
        "task": task["id"], "snapshot": repo["snapshot"], "startCommit": start,
        "installed": install, "preparedAt": now_iso(),
    })
    log(f"golden workspace ready: {dest}")
    return dest


def reset_run(task_id: str, arm: str, run_index: int, results_root: Path | None = None) -> Path:
    """Create a fresh workspace for one cell (task x arm x run) from the golden copy."""
    config = load_suite_config()
    task, _ = load_task(task_id)
    if arm not in config["arms"]:
        raise BenchError(f"Unknown arm '{arm}'. Arms: {', '.join(config['arms'])}")
    golden = golden_dir(task["id"], config)
    if not golden.exists():
        raise BenchError(f"No golden workspace for {task['id']}; run: bench.py prepare {task['id']}")
    cell = (results_root or runs_root(config) / "results") / task["id"] / arm / f"run-{run_index}"
    ws = cell / "workspace"
    if ws.exists():
        raise BenchError(f"{ws} already exists; results are never overwritten. Use a new run index.")
    copy_tree(golden, ws)
    write_json(cell / "meta.json", {
        "task": task["id"], "arm": arm, "run": run_index, "workspace": str(ws),
        "createdAt": now_iso(), "status": "prepared",
    })
    log(f"cell ready: {cell}")
    return cell
