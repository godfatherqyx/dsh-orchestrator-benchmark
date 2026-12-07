"""Automated headless DSH runner (`bench.py run`).

Launches DSH CLI in headless mode with per-cell isolated plugin storage
(`$CELL/plugin-storage`) and a generated `--patch` YAML so desktop settings
are never modified and every arm/run stays strictly isolated.
"""
from __future__ import annotations

import json
import os
import random
import re
import shlex
import shutil
import socket
import subprocess
import threading
import time
from pathlib import Path

from .collect import collect
from .common import (
    CONFIG_DIR,
    IGNORED_DIRS,
    BenchError,
    all_task_ids,
    detect_plugin_version,
    golden_dir,
    load_json,
    load_suite_config,
    load_task,
    log,
    now_iso,
    runs_root,
    sha256_file,
    write_json,
)
from .cost import load_pricing
from .usage import meter
from .verify import verify
from .workspace import reset_run

DEFAULT_APP = "/Applications/DeepSeek Harness.app"


def load_api_keys(dsh_home: Path | None = None) -> dict[str, str]:
    """Read plain API keys from `$DSH_HOME/.credentials.yaml` `refs:` block."""
    home = dsh_home or Path(os.environ.get("DSH_HOME") or "~/.dsh").expanduser()
    cred_path = home / ".credentials.yaml"
    keys: dict[str, str] = {}
    if not cred_path.is_file():
        return keys
    try:
        lines = cred_path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return keys
    in_refs = False
    for line in lines:
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if not line.startswith(" ") and line.rstrip().endswith(":"):
            in_refs = line.split(":", 1)[0].strip() == "refs"
            continue
        if in_refs and line.startswith("  "):
            key, _, value = line.strip().partition(":")
            if key and value.strip():
                keys[key.strip()] = value.strip().strip("'\"")
    return keys


def _drop_dead_local_proxy(env: dict[str, str]) -> None:
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        value = env.get(name)
        if not value:
            continue
        m = re.match(r"^https?://(127\.0\.0\.1|localhost):(\d+)/?$", value.strip())
        if not m:
            continue
        host, port = m.group(1), int(m.group(2))
        try:
            with socket.create_connection((host, port), timeout=0.3):
                continue
        except OSError:
            env.pop(name, None)


def build_dsh_env() -> dict[str, str]:
    env = dict(os.environ)
    home = Path(env.get("DSH_HOME") or "~/.dsh").expanduser()
    env["DSH_HOME"] = str(home)
    for k, v in load_api_keys(home).items():
        env.setdefault(k, v)
    env.pop("ELECTRON_RUN_AS_NODE", None)
    _drop_dead_local_proxy(env)
    return env


def resolve_dsh_cli() -> tuple[list[str], dict[str, str]]:
    """Return `(argv_prefix, extra_env)` for invoking DSH CLI."""
    override = os.environ.get("DSH_CLI_CMD", "").strip()
    if override:
        return shlex.split(override), {}
    found = shutil.which("dsh")
    if found:
        return [found], {}
    app = os.environ.get("DSH_APP", DEFAULT_APP)
    electron = os.path.join(app, "Contents", "MacOS", "DeepSeek Harness")
    binjs = os.path.join(app, "Contents/Resources/app.asar/dsh/node_modules/@deepseek-ai/dsh/lib/bin.js")
    if os.path.exists(electron):
        return [electron, binjs], {"ELECTRON_RUN_AS_NODE": "1"}
    raise BenchError(f"Cannot locate DSH CLI: no `dsh` on PATH and no app at {app}")


def _resolve_placeholder(val, models: dict):
    if isinstance(val, str) and val.startswith("<models.") and val.endswith(">"):
        parts = val[1:-1].split(".")
        if len(parts) == 3 and parts[0] == "models":
            return (models.get(parts[1]) or {}).get(parts[2], "")
    return val


def resolve_arm_models(arm: str, config: dict, *, allow_placeholder: bool = False) -> dict:
    arms = config.get("arms") or {}
    if arm not in arms:
        raise BenchError(f"Unknown arm '{arm}'. Expected one of: {', '.join(arms)}")
    models = config.get("models") or {}
    arm_cfg = arms[arm]
    session_role = arm_cfg.get("dshSessionModel") or "flagship"
    session_model = dict(models.get(session_role) or {})
    if not allow_placeholder:
        for role_name in ("flagship", "cheap"):
            m = models.get(role_name) or {}
            if m.get("provider") == "REPLACE_ME" or m.get("model") == "REPLACE_ME" or not m.get("model"):
                raise BenchError(f"config/suite.json models.{role_name} still contains REPLACE_ME / empty model")
    resolved_plugin = {}
    for k, v in (arm_cfg.get("pluginGlobalConfig") or {}).items():
        if k.startswith("_"):
            continue
        resolved_plugin[k] = _resolve_placeholder(v, models)
    return {"sessionModel": session_model, "pluginConfig": resolved_plugin}


def _yaml_scalar(val) -> str:
    if isinstance(val, bool):
        return "true" if val else "false"
    if isinstance(val, (int, float)):
        return str(val)
    return json.dumps("" if val is None else str(val))


def build_arm_patch_yaml(arm: str, config: dict, storage_dir: Path, *, allow_placeholder: bool = False) -> str:
    """Build a standalone Cordis patch YAML isolating model & plugin storageDir for this cell."""
    resolved = resolve_arm_models(arm, config, allow_placeholder=allow_placeholder)
    sm = resolved["sessionModel"]
    pc = resolved["pluginConfig"]

    lines = [
        "- id: agent-default-model",
        '  name: "@deepseek-ai/dsh-agent-default-model"',
        "  config:",
        f"    provider: {_yaml_scalar(sm.get('provider') or '')}",
        f"    model: {_yaml_scalar(sm.get('model') or '')}",
    ]
    if sm.get("reasoningEffort"):
        lines.append(f"    reasoningEffort: {_yaml_scalar(sm['reasoningEffort'])}")

    lines += [
        "- id: dsh-orchestrator",
        '  name: "dsh-orchestrator"',
        "  config:",
        f"    storageDir: {_yaml_scalar(str(storage_dir))}",
    ]
    for k, v in pc.items():
        if k == "storageDir":
            continue
        lines.append(f"    {k}: {_yaml_scalar(v)}")
    return "\n".join(lines) + "\n"


def get_task_turns(task: dict, tdir: Path) -> list[dict]:
    """Return ordered list of turn specs (`[{'id': 1, 'prompt': 'prompt.md'}]`)."""
    turns = task.get("turns")
    if isinstance(turns, list) and turns:
        return [dict(t) for t in turns]
    return [{"id": 1, "prompt": "prompt.md"}]


def assemble_turn_prompt(tdir: Path, workspace: Path | None, turn_spec: dict) -> str:
    """Read turn prompt and deterministically append `contextPack` files if configured."""
    base = (tdir / turn_spec["prompt"]).read_text(encoding="utf-8")
    pack = turn_spec.get("contextPack")
    if not pack or workspace is None or not workspace.is_dir():
        return base
    globs = pack.get("globs") or []
    target_bytes = int(pack.get("targetBytes") or 0)
    seen: set[str] = set()
    rel_paths: list[str] = []
    for pat in globs:
        for p in sorted(workspace.glob(pat)):
            if not p.is_file() or p.is_symlink():
                continue
            rel = p.relative_to(workspace).as_posix()
            if any(part in IGNORED_DIRS for part in rel.split("/")):
                continue
            if rel not in seen:
                seen.add(rel)
                rel_paths.append(rel)
    chunks = [base.rstrip(), "\n\n## Embedded Repository Context Snapshot\n"]
    used = sum(len(c.encode("utf-8")) for c in chunks)
    for rel in rel_paths:
        if target_bytes > 0 and used >= target_bytes:
            break
        txt = (workspace / rel).read_text(encoding="utf-8", errors="replace")
        header = f"\n--- File: {rel} ---\n"
        block = header + txt
        b_len = len(block.encode("utf-8"))
        if target_bytes > 0 and used + b_len > target_bytes:
            remain = max(0, target_bytes - used - len(header.encode("utf-8")))
            if remain < 200:
                break
            cut = txt.encode("utf-8")[:remain].decode("utf-8", errors="ignore")
            nl = cut.rfind("\n")
            if nl > 0:
                cut = cut[:nl + 1]
            block = header + cut + "\n[... truncated to targetBytes ...]\n"
            chunks.append(block)
            used += len(block.encode("utf-8"))
            break
        chunks.append(block)
        used += b_len
    return "".join(chunks)


def _resolved_models_snapshot(config: dict) -> dict:
    return {
        role: {k: v for k, v in (m or {}).items() if not k.startswith("_")}
        for role, m in (config.get("models") or {}).items()
    }


def _extract_session_ids_from_ndjson(ndjson_path: Path) -> list[str]:
    if not ndjson_path.is_file():
        return []
    sids: list[str] = []
    for raw in ndjson_path.read_text(encoding="utf-8", errors="replace").splitlines():
        raw = raw.strip()
        if not raw:
            continue
        try:
            obj = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if obj.get("type") in ("session", "final") and isinstance(obj.get("sessionId"), str) and obj.get("sessionId"):
            sid = obj["sessionId"]
            if sid not in sids:
                sids.append(sid)
            continue
        sid = (
            obj.get("sessionId")
            or (obj.get("session") or {}).get("id")
            or (obj.get("data") or {}).get("sessionId")
        )
        if isinstance(sid, str) and sid and sid not in sids:
            parent = (obj.get("session") or {}).get("header", {}).get("parentSessionId")
            if not parent:
                sids.append(sid)
    return sids[:1]


def run_cell(
    task_id: str,
    arm: str,
    run_idx: int,
    *,
    profile: str = "headless",
    providers_patch: Path | None = None,
    permission_mode: str = "workspace-write",
    dry_run: bool = False,
) -> dict:
    """Execute one (task, arm, run) cell end-to-end via headless DSH CLI."""
    config = load_suite_config()
    task, tdir = load_task(task_id)
    turns = get_task_turns(task, tdir)
    plugin_info = detect_plugin_version(profile)

    if dry_run:
        preview_storage = Path(f"/tmp/dry-run-{task['id']}-{arm}-run-{run_idx}/plugin-storage")
        patch_yaml = build_arm_patch_yaml(arm, config, preview_storage, allow_placeholder=True)
        gdir = golden_dir(task["id"], config)
        turn_sizes = [
            (t.get("id", idx + 1), len(assemble_turn_prompt(tdir, gdir if gdir.is_dir() else None, t).encode("utf-8")))
            for idx, t in enumerate(turns)
        ]
        plugin_label = plugin_info["label"] if plugin_info else "unknown"
        log(f"[dry-run] {task['id']} arm={arm} run={run_idx} turns={turn_sizes} profile={profile} permission={permission_mode} plugin={plugin_label}")
        print(patch_yaml)
        return {"dryRun": True, "task": task["id"], "arm": arm, "run": run_idx, "turns": turn_sizes, "patchYaml": patch_yaml, "pluginVersion": plugin_info}

    cell = reset_run(task["id"], arm, run_idx)
    storage_dir = cell / "plugin-storage"
    storage_dir.mkdir(parents=True, exist_ok=True)
    patch_file = cell / "arm-patch.yml"
    patch_file.write_text(build_arm_patch_yaml(arm, config, storage_dir), encoding="utf-8")

    prefix, extra_env = resolve_dsh_cli()
    env = build_dsh_env()
    env.update(extra_env)

    base_argv = list(prefix) + ["--profile", profile]
    if providers_patch and providers_patch.is_file():
        base_argv += ["--patch", str(providers_patch)]
    base_argv += ["--patch", str(patch_file), "--json", "--permission-mode", permission_mode]

    pricing, pricing_sha = load_pricing()
    meta = load_json(cell / "meta.json")
    meta.update({
        "status": "running",
        "startedAt": now_iso(),
        "pricingSha256": pricing_sha,
        "suiteConfigSha256": sha256_file(CONFIG_DIR / "suite.json"),
        "pluginVersion": plugin_info,
        "resolvedModels": _resolved_models_snapshot(config),
        "budgetCapUsd": config["budget"]["perTaskUsd"],
        "timeoutMinutes": config["timeouts"]["perTaskMinutes"],
        "models": config["arms"][arm].get("models"),
        "turnsTotal": len(turns),
    })
    write_json(cell / "meta.json", meta)

    stop_file = cell / "STOP"
    if stop_file.exists():
        stop_file.unlink()
    meter_result = {"code": 0}

    def _run_meter():
        meter_result["code"] = meter(
            storage_dir,
            cell,
            pricing,
            float(config["budget"]["perTaskUsd"]),
            float(config["timeouts"]["perTaskMinutes"]),
            stop_file=stop_file,
        )

    meter_thread = threading.Thread(target=_run_meter, daemon=True)
    meter_thread.start()

    transcript_dir = cell / "transcript"
    transcript_dir.mkdir(parents=True, exist_ok=True)

    t0 = time.monotonic()
    outcome = "completed"
    session_id: str | None = None
    turns_completed = 0
    turn_wall_seconds: list[float] = []
    last_exit_code = 0

    try:
        for idx, turn_spec in enumerate(turns):
            prompt_text = assemble_turn_prompt(tdir, cell / "workspace", turn_spec)
            turn_argv = list(base_argv)
            if session_id:
                turn_argv += ["--session-id", session_id]
            turn_argv.append("-")
            ndjson_path = transcript_dir / (
                "dsh-events.ndjson" if len(turns) == 1 else f"turn-{turn_spec.get('id', idx + 1)}-events.ndjson"
            )
            turn_t0 = time.monotonic()
            proc = subprocess.Popen(
                turn_argv,
                cwd=str(cell / "workspace"),
                env=env,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                errors="replace",
            )
            assert proc.stdin is not None
            proc.stdin.write(prompt_text)
            proc.stdin.close()

            def _drain_stdout(p=proc, out_p=ndjson_path):
                assert p.stdout is not None
                with open(out_p, "w", encoding="utf-8") as fh:
                    for line in p.stdout:
                        fh.write(line)
                        fh.flush()

            drain_thread = threading.Thread(target=_drain_stdout, daemon=True)
            drain_thread.start()

            while proc.poll() is None:
                if not meter_thread.is_alive() and meter_result["code"] in (3, 4):
                    outcome = "budget_exceeded" if meter_result["code"] == 3 else "timeout"
                    proc.terminate()
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait()
                    break
                time.sleep(0.5)

            drain_thread.join(timeout=5)
            turn_wall_seconds.append(round(time.monotonic() - turn_t0, 1))
            last_exit_code = proc.returncode or 0
            if outcome != "completed":
                break
            turns_completed += 1
            if last_exit_code != 0:
                log(f"warning: DSH exited with code {last_exit_code} for {task['id']} {arm} run-{run_idx} turn-{idx + 1}")
            if not session_id:
                sids = _extract_session_ids_from_ndjson(ndjson_path)
                if sids:
                    session_id = sids[0]
    finally:
        stop_file.write_text(now_iso() + "\n", encoding="utf-8")
        meter_thread.join(timeout=5)

    wall_seconds = round(time.monotonic() - t0, 1)
    meta = load_json(cell / "meta.json")
    meta.update({
        "status": "finished",
        "outcome": outcome,
        "finishedAt": now_iso(),
        "wallSeconds": wall_seconds,
        "turnsCompleted": turns_completed,
        "turnWallSeconds": turn_wall_seconds,
        "exitCode": last_exit_code,
    })
    if session_id:
        meta["rootSessionIds"] = [session_id]
    write_json(cell / "meta.json", meta)

    verify(task["id"], cell / "workspace", cell / "verify")
    return collect(cell)


def _total_recorded_usd(results_dir: Path) -> float:
    """Sum `cost.usd` across all existing `record.json` files under `results_dir`."""
    if not results_dir.is_dir():
        return 0.0
    total = 0.0
    for p in results_dir.glob("*/*/run-*/record.json"):
        try:
            rec = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        usd = (rec.get("cost") or {}).get("usd")
        if isinstance(usd, (int, float)):
            total += float(usd)
    return round(total, 6)


def run_campaign(
    task_arg: str,
    arm_arg: str,
    run_idx: int | None,
    *,
    track: str = "all",
    profile: str = "headless",
    providers_patch: Path | None = None,
    permission_mode: str = "workspace-write",
    dry_run: bool = False,
    seed: int = 42,
    resume: bool = False,
) -> list[dict]:
    config = load_suite_config()
    tasks = all_task_ids(track=None if track == "all" else track) if task_arg == "all" else [load_task(task_arg)[0]["id"]]
    arms = list(config["arms"]) if arm_arg == "all" else [arm_arg]
    runs = [run_idx] if run_idx is not None else list(range(1, int(config["runsPerCell"]) + 1))

    results_dir = runs_root(config) / "results"
    total_cap = float((config.get("budget") or {}).get("totalUsd") or 0)

    rng = random.Random(seed)
    records = []
    stop_campaign = False
    for r in runs:
        t_order = list(tasks)
        rng.shuffle(t_order)
        for tid in t_order:
            a_order = list(arms)
            rng.shuffle(a_order)
            for arm in a_order:
                if not dry_run:
                    if resume and (results_dir / tid / arm / f"run-{r}" / "record.json").is_file():
                        log(f"[bench] skipping completed cell: {tid} arm={arm} run-{r}")
                        continue
                    if total_cap > 0:
                        spent = _total_recorded_usd(results_dir)
                        if spent >= total_cap:
                            log(f"TOTAL BUDGET EXCEEDED (${spent:.4f} >= ${total_cap:.2f}): stopping campaign")
                            stop_campaign = True
                            break
                records.append(run_cell(
                    tid, arm, r,
                    profile=profile,
                    providers_patch=providers_patch,
                    permission_mode=permission_mode,
                    dry_run=dry_run,
                ))
            if stop_campaign:
                break
        if stop_campaign:
            break
    return records
