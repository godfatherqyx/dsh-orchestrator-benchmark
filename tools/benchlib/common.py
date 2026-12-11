"""Shared helpers for the DSH-Orchestrator three-arm benchmark tools.

Standard library only (Python 3.11+), so the tools run on any machine that can
run the task repositories.
"""
from __future__ import annotations

import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import time
from pathlib import Path

SUITE_ROOT = Path(__file__).resolve().parents[2]
TASKS_DIR = SUITE_ROOT / "tasks"
CONFIG_DIR = SUITE_ROOT / "config"

# Directories that hold installed dependencies or VCS data. They are copied with
# a workspace but never diffed, reviewed or counted as changes.
IGNORED_DIRS = {".git", ".venv", "node_modules", "__pycache__", ".pytest_cache", ".mypy_cache", "distribution", ".tox"}


class BenchError(RuntimeError):
    """A problem the operator must fix (bad config, missing file, invalid task)."""


def log(msg: str) -> None:
    print(f"[bench] {msg}", file=sys.stderr, flush=True)


def load_json(path: Path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2, sort_keys=False)
        fh.write("\n")
    os.replace(tmp, path)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load_suite_config(config_path: Path | str | None = None) -> dict:
    base = load_json(CONFIG_DIR / "suite.json")
    overlay = resolve_config_path(config_path)
    if overlay is None:
        return base
    return _deep_merge(base, load_json(overlay))


def _deep_merge(base: dict, override: dict) -> dict:
    merged = dict(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(merged.get(k), dict):
            merged[k] = _deep_merge(merged[k], v)
        else:
            merged[k] = v
    return merged


def canonical_json_sha256(data: dict) -> str:
    payload = json.dumps(data, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def resolve_config_path(config_path: Path | str | None = None) -> Path | None:
    raw = str(config_path) if config_path is not None else os.environ.get("BENCH_SUITE_CONFIG", "")
    raw = raw.strip()
    if not raw:
        return None
    p = Path(raw).expanduser()
    if not p.is_file() and not p.is_absolute():
        cand = SUITE_ROOT / p
        if cand.is_file():
            p = cand
    if not p.is_file():
        raise BenchError(f"Config overlay not found: {raw}")
    return p


def suite_config_sha256(config: dict, config_path: Path | str | None = None) -> str:
    if resolve_config_path(config_path) is None:
        return sha256_file(CONFIG_DIR / "suite.json")
    return canonical_json_sha256(config)


def task_dir(task_id: str) -> Path:
    """Resolve a task by full id (T03-commander-parse-state) or prefix (T03)."""
    direct = TASKS_DIR / task_id
    if direct.is_dir():
        return direct
    matches = sorted(p for p in TASKS_DIR.iterdir() if p.is_dir() and p.name.split("-", 1)[0] == task_id)
    if len(matches) == 1:
        return matches[0]
    raise BenchError(f"Unknown task '{task_id}'. Known: {', '.join(p.name for p in sorted(TASKS_DIR.iterdir()) if p.is_dir())}")


def load_task(task_id: str) -> tuple[dict, Path]:
    tdir = task_dir(task_id)
    task = load_json(tdir / "task.json")
    return task, tdir


def all_task_ids(track: str | None = None) -> list[str]:
    ids = sorted(
        (p.name for p in TASKS_DIR.iterdir() if (p / "task.json").is_file()),
        key=lambda name: (0 if name.startswith("T") else (1 if name.startswith("E") else 2), name),
    )
    if track in ("core", "extension", "heldout"):
        filtered = []
        for tid in ids:
            t = load_json(TASKS_DIR / tid / "task.json")
            if t.get("track", "core") == track:
                filtered.append(tid)
        return filtered
    if track == "dev":
        return [
            tid for tid in ids
            if load_json(TASKS_DIR / tid / "task.json").get("track", "core") in ("core", "extension")
        ]
    return ids


def _ensure_python3_path(full_env: dict) -> None:
    """When invoked via Python 3.11+, ensure `python3` in subprocess PATH resolves to it."""
    if sys.version_info < (3, 11):
        return
    shim_dir = SUITE_ROOT / "runs" / ".bin"
    shim_bin = shim_dir / "python3"
    try:
        shim_dir.mkdir(parents=True, exist_ok=True)
        target = Path(sys.executable)
        if not shim_bin.is_symlink() or shim_bin.resolve() != target.resolve():
            if shim_bin.exists() or shim_bin.is_symlink():
                shim_bin.unlink()
            shim_bin.symlink_to(target)
        clt_git = Path("/Library/Developer/CommandLineTools/usr/bin/git")
        clt_exec = Path("/Library/Developer/CommandLineTools/usr/libexec/git-core")
        if clt_git.is_file() and clt_exec.is_dir():
            git_shim = shim_dir / "git"
            if not git_shim.is_symlink() or git_shim.resolve() != clt_git:
                if git_shim.exists() or git_shim.is_symlink():
                    git_shim.unlink()
                git_shim.symlink_to(clt_git)
            full_env.setdefault("GIT_EXEC_PATH", str(clt_exec))
        cur_path = full_env.get("PATH", "")
        parts = cur_path.split(os.pathsep) if cur_path else []
        shim_str = str(shim_dir)
        if not parts or parts[0] != shim_str:
            full_env["PATH"] = f"{shim_str}{os.pathsep}{cur_path}" if cur_path else shim_str
    except OSError:
        pass


def run(cmd, cwd: Path | None = None, env: dict | None = None, timeout: float | None = None,
        capture: bool = True, check: bool = False, shell: bool = False) -> subprocess.CompletedProcess:
    full_env = os.environ.copy()
    if env:
        full_env.update(env)
    _ensure_python3_path(full_env)
    try:
        proc = subprocess.run(
            cmd, cwd=str(cwd) if cwd else None, env=full_env, timeout=timeout, shell=shell,
            stdout=subprocess.PIPE if capture else None, stderr=subprocess.STDOUT if capture else None,
            text=True, errors="replace",
        )
    except subprocess.TimeoutExpired as exc:
        out = exc.stdout if isinstance(exc.stdout, str) else (exc.stdout or b"").decode("utf-8", "replace")
        proc = subprocess.CompletedProcess(cmd, returncode=124, stdout=(out or "") + "\n[bench] TIMEOUT\n")
    if check and proc.returncode != 0:
        raise BenchError(f"Command failed ({proc.returncode}): {cmd}\n{(proc.stdout or '')[-4000:]}")
    return proc


def copy_tree(src: Path, dst: Path) -> None:
    """Copy a workspace, preserving symlinks. Uses copy-on-write when the filesystem supports it."""
    if dst.exists():
        raise BenchError(f"Refusing to overwrite existing directory {dst}")
    dst.parent.mkdir(parents=True, exist_ok=True)
    if shutil.which("cp"):
        proc = run(["cp", "-a", "--reflink=auto", str(src), str(dst)])
        if proc.returncode == 0:
            return
        proc = run(["cp", "-a", str(src), str(dst)])  # macOS cp has no --reflink
        if proc.returncode == 0:
            return
    shutil.copytree(src, dst, symlinks=True)


def remove_tree(path: Path) -> None:
    if path.exists():
        shutil.rmtree(path, ignore_errors=False)


def iter_files(root: Path):
    """Yield workspace-relative POSIX paths of regular files, skipping dependency/VCS dirs."""
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in IGNORED_DIRS]
        for name in filenames:
            full = Path(dirpath) / name
            if full.is_symlink() or not full.is_file():
                continue
            yield full.relative_to(root).as_posix()


def now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def detect_plugin_version(profile: str = "headless") -> dict | None:
    """Detect installed dsh-orchestrator version and git commit for provenance."""
    dsh_home = Path(os.environ.get("DSH_HOME") or "~/.dsh").expanduser()
    candidates = [
        dsh_home / "profiles" / profile / "node_modules" / "dsh-orchestrator",
        dsh_home / "profiles" / "desktop" / "node_modules" / "dsh-orchestrator",
    ]
    for p in candidates:
        pkg_path = p / "package.json"
        if not pkg_path.is_file():
            continue
        try:
            real_dir = p.resolve()
            version = load_json(real_dir / "package.json").get("version")
        except (OSError, ValueError):
            continue
        commit = ""
        dirty = False
        rev_proc = run(["git", "-C", str(real_dir), "rev-parse", "--short", "HEAD"])
        if rev_proc.returncode == 0:
            commit = (rev_proc.stdout or "").strip()
        status_proc = run(["git", "-C", str(real_dir), "status", "--porcelain"])
        if status_proc.returncode == 0:
            dirty = bool((status_proc.stdout or "").strip())
        label = f"dsh-orchestrator {version}" + (f" ({commit}{'-dirty' if dirty else ''})" if commit else "")
        return {"version": version, "commit": commit or None, "dirty": dirty, "label": label}
    return None


def runs_root(config: dict | None = None) -> Path:
    cfg = config or load_suite_config()
    root = Path(os.environ.get("BENCH_RUNS_ROOT") or cfg.get("paths", {}).get("runsRoot", "runs"))
    return root if root.is_absolute() else SUITE_ROOT / root


def golden_dir(task_id: str, config: dict | None = None) -> Path:
    return runs_root(config) / "golden" / task_id


def cache_dir(config: dict | None = None) -> Path:
    return runs_root(config) / "cache"


def campaign_root(campaign: str, config: dict | None = None) -> Path:
    return runs_root(config) / "campaigns" / campaign


def results_root_for(config: dict | None = None, campaign: str | None = None) -> Path:
    return (campaign_root(campaign, config) / "results") if campaign else (runs_root(config) / "results")


def suite_git_commit() -> dict:
    rev = run(["git", "-C", str(SUITE_ROOT), "rev-parse", "--short", "HEAD"])
    st = run(["git", "-C", str(SUITE_ROOT), "status", "--porcelain"])
    commit = (rev.stdout or "").strip() if rev.returncode == 0 else None
    dirty = bool((st.stdout or "").strip()) if st.returncode == 0 else False
    return {"commit": commit or None, "dirty": dirty}


def host_environment() -> dict:
    out = {
        "os": platform.system(),
        "release": platform.release(),
        "arch": platform.machine(),
        "python": platform.python_version(),
    }
    for key, cmd in (("node", ["node", "--version"]), ("git", ["git", "--version"])):
        proc = run(cmd)
        if proc.returncode == 0:
            out[key] = (proc.stdout or "").strip()
    return out
