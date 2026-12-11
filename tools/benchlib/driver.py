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
import signal
import socket
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from .collect import collect
from .common import (
    CONFIG_DIR,
    IGNORED_DIRS,
    SUITE_ROOT,
    BenchError,
    all_task_ids,
    campaign_root,
    copy_tree,
    detect_plugin_version,
    golden_dir,
    host_environment,
    load_json,
    load_suite_config,
    load_task,
    log,
    now_iso,
    remove_tree,
    resolve_config_path,
    results_root_for,
    runs_root,
    sha256_file,
    suite_config_sha256,
    suite_git_commit,
    write_json,
)
from .cost import load_pricing, price_steps
from .usage import meter, read_store, select_sessions
from .verify import changed_files, run_public_gate, unified_diff, verify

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


_PROVIDER_KEY_ALIASES: dict[str, tuple[str, ...]] = {
    "openai": ("OPENAI",),
    "workbuddy": ("WORKBUDDY",),
    "qwen": ("DASHSCOPE", "QWEN", "BAILIAN"),
    "bailian": ("DASHSCOPE", "QWEN", "BAILIAN"),
    "dashscope": ("DASHSCOPE", "QWEN", "BAILIAN"),
    "hunyuan": ("HUNYUAN", "TOKENHUB", "TENCENT"),
    "tokenhub": ("HUNYUAN", "TOKENHUB", "TENCENT"),
    "tencent": ("HUNYUAN", "TOKENHUB", "TENCENT"),
    "deepseek": ("DEEPSEEK",),
    "anthropic": ("ANTHROPIC", "CLAUDE"),
    "claude": ("ANTHROPIC", "CLAUDE"),
    "google": ("GEMINI", "GOOGLE"),
    "gemini": ("GEMINI", "GOOGLE"),
    "zhipu": ("ZHIPU", "GLM", "ZAI"),
    "glm": ("ZHIPU", "GLM", "ZAI"),
    "moonshot": ("MOONSHOT", "KIMI"),
    "kimi": ("MOONSHOT", "KIMI"),
    "minimax": ("MINIMAX",),
    "mimo": ("MIMO", "XIAOMI"),
    "xiaomi": ("MIMO", "XIAOMI"),
    "step": ("STEP",),
}


def _provider_key_prefixes(providers: set[str]) -> set[str]:
    prefixes: set[str] = set()
    for raw in providers:
        low = (raw or "").strip().lower()
        if not low:
            continue
        for k, vals in _PROVIDER_KEY_ALIASES.items():
            if k in low:
                prefixes.update(vals)
        for part in re.split(r"[-_/:]+", low):
            if len(part) >= 2:
                prefixes.add(part.upper())
    return prefixes


def build_dsh_env(providers: set[str] | None = None, extra_env_keys: set[str] | None = None) -> dict[str, str]:
    env = dict(os.environ)
    home = Path(env.get("DSH_HOME") or "~/.dsh").expanduser()
    env["DSH_HOME"] = str(home)
    if env.get("DSH_PASS_CREDENTIALS", "").strip().lower() != "none":
        all_keys = load_api_keys(home)
        if providers is None:
            for k, v in all_keys.items():
                env.setdefault(k, v)
        else:
            prefixes = _provider_key_prefixes(providers)
            allowed = extra_env_keys or set()
            for k, v in all_keys.items():
                ku = k.upper()
                if k in allowed or any(p in ku for p in prefixes):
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

    lines: list[str] = []
    uses_qwen_ds_flash = (
        (sm.get("provider") == "qwen-token-plan-cn" and sm.get("model") == "deepseek-v4.1-flash-1017")
        or (pc.get("executorProvider") == "qwen-token-plan-cn" and pc.get("executorModel") == "deepseek-v4.1-flash-1017")
        or (pc.get("plannerProvider") == "qwen-token-plan-cn" and pc.get("plannerModel") == "deepseek-v4.1-flash-1017")
    )
    if uses_qwen_ds_flash:
        lines += [
            "- id: llm-pi-ai",
            '  name: "@deepseek-ai/dsh-llm-pi-ai"',
            "  config:",
            "    providers:",
            "      qwen-token-plan-cn:",
            "        models:",
            "          - id: deepseek-v4.1-flash-1017",
            "            name: DeepSeek V4.1 Flash",
            "            contextWindow: 1000000",
            "            maxTokens: 384000",
            "            input:",
            "              - text",
            "              - image",
        ]

    lines += [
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


def _is_escalation_arm(arm_cfg: dict) -> bool:
    return arm_cfg.get("strategy") in ("escalate_clean", "escalate_patch")


def _escalation_stage_arms(arm_cfg: dict, config: dict) -> tuple[str, str]:
    esc = config.get("escalation") or {}
    return str(arm_cfg.get("stage1Arm") or esc.get("stage1Arm") or "B"), str(arm_cfg.get("stage2Arm") or esc.get("stage2Arm") or "A")


def _arm_providers(arm: str, config: dict) -> set[str]:
    arm_cfg = (config.get("arms") or {}).get(arm) or {}
    if _is_escalation_arm(arm_cfg):
        s1, s2 = _escalation_stage_arms(arm_cfg, config)
        return _arm_providers(s1, config) | _arm_providers(s2, config)
    resolved = resolve_arm_models(arm, config, allow_placeholder=True)
    provs: set[str] = set()
    sm = resolved.get("sessionModel") or {}
    if sm.get("provider"):
        provs.add(str(sm["provider"]))
    pc = resolved.get("pluginConfig") or {}
    for key in ("plannerProvider", "executorProvider", "fallbackExecutorProvider", "reviewerProvider"):
        if pc.get(key):
            provs.add(str(pc[key]))
    return provs


def _create_isolated_sandbox(task_id: str) -> Path:
    base_raw = os.environ.get("BENCH_SANDBOX_ROOT", "").strip()
    base = Path(base_raw).expanduser() if base_raw else Path(tempfile.gettempdir())
    base.mkdir(parents=True, exist_ok=True)
    base_res = base.resolve()
    suite_res = SUITE_ROOT.resolve()
    if base_res == suite_res or suite_res in base_res.parents:
        raise BenchError(f"Sandbox root {base_res} must live outside benchmark checkout {suite_res}")
    return Path(tempfile.mkdtemp(prefix=f"dsh-bench-{task_id}-", dir=str(base_res)))


def _terminate_process_group(proc: subprocess.Popen, grace_s: float = 5.0) -> None:
    if hasattr(os, "killpg"):
        try:
            pgid = os.getpgid(proc.pid)
            os.killpg(pgid, signal.SIGTERM)
        except ProcessLookupError:
            return
        except OSError:
            proc.terminate()
        try:
            proc.wait(timeout=grace_s)
            return
        except subprocess.TimeoutExpired:
            try:
                pgid = os.getpgid(proc.pid)
                os.killpg(pgid, signal.SIGKILL)
            except (ProcessLookupError, OSError):
                proc.kill()
            proc.wait()
            return
    proc.terminate()
    try:
        proc.wait(timeout=grace_s)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()


_HARNESS_ERR_RE = re.compile(
    r"\b(?:429|rate[_ ]?limit|too many requests|insufficient_quota|quota exceeded|"
    r"401|403|unauthorized|invalid_api_key|authentication failed|"
    r"ECONNREFUSED|ENOTFOUND|ETIMEDOUT|fetch failed|upstream error)\b",
    re.IGNORECASE,
)


def _detect_harness_error(exit_code: int, ndjson_path: Path) -> str | None:
    saw_success = False
    last_err = ""
    if ndjson_path.is_file():
        for raw in ndjson_path.read_text(encoding="utf-8", errors="replace").splitlines():
            raw = raw.strip()
            if not raw:
                continue
            try:
                obj = json.loads(raw)
            except json.JSONDecodeError:
                continue
            typ = str(obj.get("type") or "").lower()
            err_val = obj.get("error")
            msg = str(
                err_val.get("message") if isinstance(err_val, dict)
                else (err_val or obj.get("message") or obj.get("reason") or "")
            )
            if typ in ("final", "result", "done") and not err_val and str(obj.get("status") or "").lower() != "error":
                saw_success = True
            if typ == "error" or err_val or (msg and _HARNESS_ERR_RE.search(msg)):
                if msg:
                    last_err = msg
                elif typ == "error":
                    last_err = json.dumps(obj)[:200]
    if exit_code != 0:
        return f"dsh exited with code {exit_code}" + (f": {last_err[:200]}" if last_err else "")
    if last_err and not saw_success and _HARNESS_ERR_RE.search(last_err):
        return last_err[:240]
    return None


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


def _stage_cost_usd(stage_dir: Path, pricing: dict, root_ids: list[str] | None) -> float:
    usage = stage_dir / "usage.jsonl"
    storage = stage_dir / "plugin-storage"
    steps = []
    if usage.is_file():
        steps = [json.loads(ln) for ln in usage.read_text(encoding="utf-8").splitlines() if ln.strip()]
    if storage.is_dir():
        entries, sessions = read_store(storage)
        seen = {(s["sid"], s.get("turn"), s.get("step"), s.get("ts"), bool(s.get("isAttempt"))) for s in steps}
        chosen = select_sessions(sessions, entries, root_ids)
        for e in entries.values():
            k = (e["sid"], e.get("turn"), e.get("step"), e.get("ts"), bool(e.get("isAttempt")))
            if e["sid"] in chosen and k not in seen:
                steps.append(e)
    return float(price_steps(steps, pricing, strict=False).get("usd") or 0.0)


def _escalation_trigger_reason(s1_outcome: str, gate_res: dict) -> str:
    if s1_outcome == "harness_error":
        return "stage1_harness_error"
    if gate_res.get("pass"):
        return "none"
    reasons = gate_res.get("reasons") or []
    if any("no workspace changes" in str(r) for r in reasons):
        return "no_changes"
    if reasons:
        return "public_gate_failed"
    return "public_gate_error"


def _try_reuse_paired_stage1(
    *,
    arm: str,
    config: dict,
    results_dir: Path,
    task_id: str,
    pair_id: str | None,
    cell: Path,
    s1_ws_dst: Path,
) -> dict | None:
    """When running D2 in paired mode, require D1's atomic stage1-ready.json matching pairId & patchSha256."""
    arms_cfg = config.get("arms") or {}
    if arm != "D2" or not pair_id or "D1" not in arms_cfg:
        return None
    d1_root = results_dir / task_id / "D1"
    if not d1_root.is_dir():
        raise BenchError(f"Paired D2 requires completed D1 snapshot for pairId='{pair_id}', but {d1_root} does not exist")
    matched_cell: Path | None = None
    for cand in sorted(d1_root.glob("run-*")):
        mpath = cand / "meta.json"
        if not mpath.is_file():
            continue
        m = load_json(mpath)
        if (m.get("escalation") or {}).get("pairId") == pair_id and m.get("outcome") != "harness_error":
            matched_cell = cand
            break
    if matched_cell is None:
        raise BenchError(f"Paired D2 could not find a non-error D1 cell for pairId='{pair_id}'")

    ready_path = matched_cell / "stage1-ready.json"
    d1_ws = matched_cell / "stage1-workspace"
    d1_gate = matched_cell / "public-gate" / "public-gate.json"
    d1_patch = matched_cell / "public-gate" / "agent.patch"
    if not (ready_path.is_file() and d1_ws.is_dir() and d1_gate.is_file() and d1_patch.is_file()):
        raise BenchError(f"Paired D1 snapshot for pairId='{pair_id}' at {matched_cell} is incomplete (missing stage1-ready.json or workspace); refusing unpaired fallback")
    ready = load_json(ready_path)
    if ready.get("pairId") != pair_id:
        raise BenchError(f"Paired D1 stage1-ready.json pairId mismatch: {ready.get('pairId')} != {pair_id}")
    actual_patch_sha = sha256_file(d1_patch)
    if ready.get("patchSha256") != actual_patch_sha:
        raise BenchError(f"Paired D1 patchSha256 mismatch for pairId='{pair_id}': {ready.get('patchSha256')} != {actual_patch_sha}")

    copy_tree(d1_ws, s1_ws_dst)
    if (matched_cell / "stage1").is_dir():
        copy_tree(matched_cell / "stage1", cell / "stage1")
    copy_tree(matched_cell / "public-gate", cell / "public-gate")
    if (matched_cell / "stage1-verify").is_dir():
        copy_tree(matched_cell / "stage1-verify", cell / "stage1-verify")
    d1_meta = load_json(matched_cell / "meta.json")
    gate_res = load_json(d1_gate)
    s1_res = {
        "outcome": ready.get("stage1StopReason", "completed"),
        "harnessError": None,
        "sessionId": (d1_meta.get("rootSessionIds") or [None])[0],
        "turnsCompleted": d1_meta.get("turnsCompleted", 0),
        "turnWallSeconds": d1_meta.get("turnWallSeconds", []),
        "exitCode": d1_meta.get("exitCode", 0),
        "wallSeconds": float(ready.get("stage1WallSeconds") or 0.0),
        "costUsd": float(ready.get("stage1CostUsd") or 0.0),
        "overspendUsd": float(ready.get("stage1OverspendUsd") or 0.0),
    }
    return {"s1_res": s1_res, "gate_res": gate_res, "reused_from": f"D1/{matched_cell.name}", "patch_sha": actual_patch_sha}


def _merge_stage_usage(stage_dirs: list[Path], out_usage: Path) -> None:
    lines: list[str] = []
    for idx, sdir in enumerate(stage_dirs, 1):
        ufile = sdir / "usage.jsonl"
        if not ufile.is_file():
            continue
        for raw in ufile.read_text(encoding="utf-8").splitlines():
            if not raw.strip():
                continue
            obj = json.loads(raw)
            obj.setdefault("stage", idx)
            lines.append(json.dumps(obj, ensure_ascii=False))
    if lines:
        out_usage.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _build_escalation_handoff_prefix(
    golden: Path,
    stage1_ws: Path,
    gate: dict,
    stage1_outcome: str,
    *,
    include_patch: bool,
) -> str:
    gate_reasons = "; ".join(gate.get("reasons") or []) or f"stage1 outcome: {stage1_outcome}"
    suite_lines = [
        f"- {s['id']}: {'PASS' if s.get('pass') else 'FAIL (exit=' + str(s.get('exitCode')) + ')'}"
        for s in (gate.get("suites") or [])
    ]
    parts = [
        "## Prior Attempt Context (Escalated from Stage 1)",
        f"A smaller model attempted this task before escalation (stop reason: {stage1_outcome}).",
        f"Public check gate failed ({gate.get('verdict', 'fail')}): {gate_reasons}.",
    ]
    if suite_lines:
        parts.append("Public check results:\n" + "\n".join(suite_lines))
    if include_patch:
        changes = changed_files(golden, stage1_ws)
        diff_txt = unified_diff(golden, stage1_ws, changes, max_bytes=12000)
        parts.append(
            f"Workspace changes from Stage 1: +{len(changes['added'])} / ~{len(changes['modified'])} / -{len(changes['removed'])}."
        )
        if diff_txt.strip():
            parts.append("Diff against original snapshot:\n```diff\n" + diff_txt.strip() + "\n```")
        parts.append("Continue in this workspace, fix any issues, and complete the original request below.\n\n---\n")
    else:
        parts.append("You are starting from a clean original snapshot. Complete the original request below while avoiding the failure above.\n\n---\n")
    return "\n\n".join(parts)


def _run_dsh_stage(
    *,
    stage_arm: str,
    config: dict,
    task: dict,
    tdir: Path,
    turns: list[dict],
    sandbox_ws: Path,
    sandbox_storage: Path,
    stage_dir: Path,
    profile: str,
    providers_patch: Path | None,
    permission_mode: str,
    pricing: dict,
    budget_cap_usd: float,
    timeout_min: float,
    turn1_prefix: str = "",
) -> dict:
    stage_dir.mkdir(parents=True, exist_ok=True)
    sandbox_storage.mkdir(parents=True, exist_ok=True)
    patch_file = stage_dir / "arm-patch.yml"
    patch_file.write_text(build_arm_patch_yaml(stage_arm, config, sandbox_storage), encoding="utf-8")

    prefix, extra_env = resolve_dsh_cli()
    env = build_dsh_env(providers=_arm_providers(stage_arm, config))
    env.update(extra_env)
    base_argv = list(prefix) + ["--profile", profile]
    if providers_patch and providers_patch.is_file():
        base_argv += ["--patch", str(providers_patch)]
    base_argv += ["--patch", str(patch_file), "--json", "--permission-mode", permission_mode]

    stop_file = stage_dir / "STOP"
    if stop_file.exists():
        stop_file.unlink()
    meter_result = {"code": 0}

    def _run_meter():
        meter_result["code"] = meter(
            sandbox_storage,
            stage_dir,
            pricing,
            float(budget_cap_usd),
            float(timeout_min),
            stop_file=stop_file,
        )

    meter_thread = threading.Thread(target=_run_meter, daemon=True)
    meter_thread.start()

    transcript_dir = stage_dir / "transcript"
    transcript_dir.mkdir(parents=True, exist_ok=True)

    t0 = time.monotonic()
    timeout_s = timeout_min * 60 if timeout_min > 0 else 0.0
    outcome = "completed"
    harness_error: str | None = None
    session_id: str | None = None
    turns_completed = 0
    turn_wall_seconds: list[float] = []
    last_exit_code = 0

    try:
        for idx, turn_spec in enumerate(turns):
            if idx > 0 and budget_cap_usd > 0:
                if sandbox_storage.is_dir():
                    shutil.copytree(sandbox_storage, stage_dir / "plugin-storage", dirs_exist_ok=True)
                if _stage_cost_usd(stage_dir, pricing, [session_id] if session_id else None) >= budget_cap_usd:
                    outcome = "budget_exceeded"
                    break
            prompt_text = assemble_turn_prompt(tdir, sandbox_ws, turn_spec)
            if idx == 0 and turn1_prefix:
                prompt_text = turn1_prefix + prompt_text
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
                cwd=str(sandbox_ws),
                env=env,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                errors="replace",
                start_new_session=True,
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
                    _terminate_process_group(proc)
                    break
                if timeout_s > 0 and (time.monotonic() - t0) >= timeout_s:
                    outcome = "timeout"
                    _terminate_process_group(proc)
                    break
                time.sleep(0.5)

            drain_thread.join(timeout=5)
            turn_wall_seconds.append(round(time.monotonic() - turn_t0, 1))
            last_exit_code = proc.returncode or 0
            if outcome != "completed":
                break
            he = _detect_harness_error(last_exit_code, ndjson_path)
            if he:
                outcome = "harness_error"
                harness_error = he
                log(f"harness_error for {task['id']} {stage_arm} turn-{idx + 1}: {he}")
                break
            turns_completed += 1
            if not session_id:
                sids = _extract_session_ids_from_ndjson(ndjson_path)
                if sids:
                    session_id = sids[0]
    finally:
        stop_file.write_text(now_iso() + "\n", encoding="utf-8")
        meter_thread.join(timeout=5)

    if sandbox_storage.is_dir():
        shutil.copytree(sandbox_storage, stage_dir / "plugin-storage", dirs_exist_ok=True)
    root_ids = [session_id] if session_id else None
    usd_spent = _stage_cost_usd(stage_dir, pricing, root_ids)
    # Reconcile post-exit budget/timeout status so last-step overspend is never mislabelled 'completed'.
    if outcome == "completed":
        if meter_result["code"] == 3 or (budget_cap_usd > 0 and usd_spent >= budget_cap_usd):
            outcome = "budget_exceeded"
        elif meter_result["code"] == 4:
            outcome = "timeout"
    overspend_usd = round(max(0.0, usd_spent - budget_cap_usd), 6) if budget_cap_usd > 0 else 0.0
    return {
        "outcome": outcome,
        "harnessError": harness_error,
        "sessionId": session_id,
        "turnsCompleted": turns_completed,
        "turnWallSeconds": turn_wall_seconds,
        "exitCode": last_exit_code,
        "wallSeconds": round(time.monotonic() - t0, 1),
        "costUsd": round(usd_spent, 6),
        "overspendUsd": overspend_usd,
    }


def run_cell(
    task_id: str,
    arm: str,
    run_idx: int,
    *,
    campaign: str | None = None,
    profile: str = "headless",
    providers_patch: Path | None = None,
    permission_mode: str = "workspace-write",
    dry_run: bool = False,
    keep_workspace: bool = False,
    config_path: Path | None = None,
    pair_id: str | None = None,
    budget_cap_override: float | None = None,
) -> dict:
    """Execute one (task, arm, run) cell end-to-end via headless DSH CLI in an external sandbox."""
    config = load_suite_config(config_path) if config_path is not None else load_suite_config()
    task, tdir = load_task(task_id)
    turns = get_task_turns(task, tdir)
    plugin_info = detect_plugin_version(profile)
    arm_cfg = (config.get("arms") or {}).get(arm)
    if arm_cfg is None:
        raise BenchError(f"Unknown arm '{arm}'. Arms: {', '.join(config['arms'])}")

    if dry_run:
        preview_storage = Path(f"/tmp/dry-run-{task['id']}-{arm}-run-{run_idx}/plugin-storage")
        if _is_escalation_arm(arm_cfg):
            s1, s2 = _escalation_stage_arms(arm_cfg, config)
            patch_yaml = (
                f"# Stage 1 ({s1})\n"
                + build_arm_patch_yaml(s1, config, preview_storage / "stage1", allow_placeholder=True)
                + f"# Stage 2 ({s2})\n"
                + build_arm_patch_yaml(s2, config, preview_storage / "stage2", allow_placeholder=True)
            )
        else:
            patch_yaml = build_arm_patch_yaml(arm, config, preview_storage, allow_placeholder=True)
        gdir = golden_dir(task["id"], config)
        turn_sizes = [
            (t.get("id", idx + 1), len(assemble_turn_prompt(tdir, gdir if gdir.is_dir() else None, t).encode("utf-8")))
            for idx, t in enumerate(turns)
        ]
        plugin_label = plugin_info["label"] if plugin_info else "unknown"
        log(f"[dry-run] {task['id']} arm={arm} run={run_idx} campaign={campaign or 'default'} turns={turn_sizes} profile={profile} permission={permission_mode} plugin={plugin_label}")
        print(patch_yaml)
        return {"dryRun": True, "task": task["id"], "arm": arm, "run": run_idx, "campaign": campaign, "turns": turn_sizes, "patchYaml": patch_yaml, "pluginVersion": plugin_info}

    golden = golden_dir(task["id"], config)
    if not golden.exists():
        raise BenchError(f"No golden workspace for {task['id']}; run: bench.py prepare {task['id']}")

    results_dir = (runs_root(config) / "campaigns" / campaign / "results") if campaign else (runs_root(config) / "results")
    cell = results_dir / task["id"] / arm / f"run-{run_idx}"
    if (cell / "record.json").is_file() or (cell / "workspace").exists():
        raise BenchError(f"{cell} already exists; results are never overwritten. Use a new run index.")
    cell.mkdir(parents=True, exist_ok=True)

    sandbox_root = _create_isolated_sandbox(task["id"])
    pricing, pricing_sha = load_pricing()
    timeout_min = float(config["timeouts"]["perTaskMinutes"])
    budget_usd = float(config["budget"]["perTaskUsd"])
    if budget_cap_override is not None:
        budget_usd = min(budget_usd, float(budget_cap_override))
    meta = {
        "task": task["id"],
        "arm": arm,
        "run": run_idx,
        "campaignId": campaign,
        "workspace": str(sandbox_root / "workspace"),
        "isolatedSandbox": True,
        "createdAt": now_iso(),
        "status": "running",
        "startedAt": now_iso(),
        "pricingSha256": pricing_sha,
        "suiteConfigSha256": suite_config_sha256(config, config_path),
        "suiteCommit": suite_git_commit(),
        "hostEnv": host_environment(),
        "pluginVersion": plugin_info,
        "resolvedModels": _resolved_models_snapshot(config),
        "budgetCapUsd": budget_usd,
        "timeoutMinutes": timeout_min,
        "models": arm_cfg.get("models"),
        "turnsTotal": len(turns),
    }
    write_json(cell / "meta.json", meta)

    t0 = time.monotonic()
    try:
        if not _is_escalation_arm(arm_cfg):
            sandbox_ws = sandbox_root / "workspace"
            sandbox_storage = sandbox_root / "plugin-storage"
            copy_tree(golden, sandbox_ws)
            res = _run_dsh_stage(
                stage_arm=arm, config=config, task=task, tdir=tdir, turns=turns,
                sandbox_ws=sandbox_ws, sandbox_storage=sandbox_storage, stage_dir=cell,
                profile=profile, providers_patch=providers_patch, permission_mode=permission_mode,
                pricing=pricing, budget_cap_usd=budget_usd, timeout_min=timeout_min,
            )
            final_ws = sandbox_ws
            meta_update = {
                "status": "finished",
                "outcome": res["outcome"],
                "finishedAt": now_iso(),
                "wallSeconds": res["wallSeconds"],
                "turnsCompleted": res["turnsCompleted"],
                "turnWallSeconds": res["turnWallSeconds"],
                "exitCode": res["exitCode"],
            }
            if res["harnessError"]:
                meta_update["harnessError"] = res["harnessError"]
            if res["sessionId"]:
                meta_update["rootSessionIds"] = [res["sessionId"]]
            meta = load_json(cell / "meta.json")
            meta.update(meta_update)
            write_json(cell / "meta.json", meta)
            if res["outcome"] != "harness_error":
                verify(task["id"], final_ws, cell / "verify")
        else:
            s1_arm, s2_arm = _escalation_stage_arms(arm_cfg, config)
            esc_cfg = config.get("escalation") or {}
            s1_cap_usd = min(budget_usd, float(esc_cfg.get("stage1Usd", 1.0)))
            s1_cap_min = min(timeout_min, float(esc_cfg.get("stage1Minutes", 10.0)))

            s1_ws = sandbox_root / "stage1-workspace"
            s1_storage = sandbox_root / "stage1-storage"
            s1_dir = cell / "stage1"
            reused = _try_reuse_paired_stage1(
                arm=arm, config=config, results_dir=results_dir, task_id=task["id"],
                pair_id=pair_id, cell=cell, s1_ws_dst=s1_ws,
            )
            reused_from = reused["reused_from"] if reused else None
            archival_wall_s = 0.0
            patch_sha = reused["patch_sha"] if reused else None
            if reused:
                s1_res = reused["s1_res"]
                gate_res = reused["gate_res"]
                if (s1_dir / "plugin-storage").is_dir():
                    shutil.copytree(s1_dir / "plugin-storage", s1_storage, dirs_exist_ok=True)
                prior_elapsed_s = float(s1_res["wallSeconds"]) + float(gate_res.get("wallSeconds") or 0.0)
            else:
                copy_tree(golden, s1_ws)
                s1_res = _run_dsh_stage(
                    stage_arm=s1_arm, config=config, task=task, tdir=tdir, turns=turns,
                    sandbox_ws=s1_ws, sandbox_storage=s1_storage, stage_dir=s1_dir,
                    profile=profile, providers_patch=providers_patch, permission_mode=permission_mode,
                    pricing=pricing, budget_cap_usd=s1_cap_usd, timeout_min=s1_cap_min,
                )
                gate_res = {"verdict": "indeterminate", "pass": False, "reasons": ["stage1 harness_error"], "wallSeconds": 0.0, "suites": []}
                if s1_res["outcome"] != "harness_error":
                    total_deadline = t0 + (timeout_min * 60.0 if timeout_min > 0 else 86400.0)
                    gate_res = run_public_gate(
                        task["id"], s1_ws, cell / "public-gate", golden=golden, config=config, total_deadline=total_deadline,
                    )
                # Exclude archival copy time from Stage-2 clock so paired D1 and D2 share the exact same remaining time.
                prior_elapsed_s = round(float(s1_res["wallSeconds"]) + float(gate_res.get("wallSeconds") or 0.0), 2)
                if s1_res["outcome"] != "harness_error":
                    patch_file = cell / "public-gate" / "agent.patch"
                    patch_sha = sha256_file(patch_file) if patch_file.is_file() else None
                    if arm == "D1" and "D2" in (config.get("arms") or {}) and pair_id:
                        at0 = time.monotonic()
                        copy_tree(s1_ws, cell / "stage1-workspace")
                        ready_tmp = cell / ".stage1-ready.json.tmp"
                        write_json(ready_tmp, {
                            "pairId": pair_id,
                            "task": task["id"],
                            "suiteConfigSha256": meta["suiteConfigSha256"],
                            "patchSha256": patch_sha,
                            "stage1StopReason": s1_res["outcome"],
                            "stage1CostUsd": s1_res["costUsd"],
                            "stage1OverspendUsd": s1_res.get("overspendUsd", 0.0),
                            "stage1WallSeconds": s1_res["wallSeconds"],
                            "publicGatePass": bool(gate_res.get("pass")),
                            "publicGateVerdict": gate_res.get("verdict"),
                            "publicGateReasons": gate_res.get("reasons") or [],
                            "publicGateWallSeconds": gate_res.get("wallSeconds") or 0.0,
                        })
                        os.replace(ready_tmp, cell / "stage1-ready.json")
                        archival_wall_s = round(time.monotonic() - at0, 2)

            escalated = False
            skipped_reason: str | None = None
            handoff_wall_s = 0.0
            s2_res: dict | None = None
            final_ws = s1_ws
            final_outcome = s1_res["outcome"]
            final_storage = s1_storage
            trigger_reason = _escalation_trigger_reason(s1_res["outcome"], gate_res)

            if s1_res["outcome"] != "harness_error":
                # First-to-stop rule: even if Stage 1 hit timeout or $1 cap, deliver without escalating if public gate passes.
                if gate_res.get("pass"):
                    final_outcome = "completed"
                else:
                    rem_usd = round(budget_usd - s1_res["costUsd"], 6)
                    rem_min = round(timeout_min - (prior_elapsed_s / 60.0), 3)
                    if rem_usd <= 0.05:
                        skipped_reason = "budget_exhausted"
                    elif rem_min <= 0.25:
                        skipped_reason = "time_exhausted"
                    else:
                        ht0 = time.monotonic()
                        s2_ws = sandbox_root / "stage2-workspace"
                        s2_storage = sandbox_root / "stage2-storage"
                        is_patch = arm_cfg.get("strategy") == "escalate_patch"
                        if is_patch:
                            copy_tree(s1_ws, s2_ws)
                        else:
                            copy_tree(golden, s2_ws)
                        prefix_txt = _build_escalation_handoff_prefix(
                            golden, s1_ws, gate_res, s1_res["outcome"], include_patch=is_patch,
                        )
                        handoff_wall_s = round(time.monotonic() - ht0, 2)
                        rem_min_after_handoff = round(rem_min - (handoff_wall_s / 60.0), 3)
                        if rem_min_after_handoff <= 0.25:
                            skipped_reason = "time_exhausted"
                        else:
                            escalated = True
                            s2_dir = cell / "stage2"
                            s2_res = _run_dsh_stage(
                                stage_arm=s2_arm, config=config, task=task, tdir=tdir, turns=turns,
                                sandbox_ws=s2_ws, sandbox_storage=s2_storage, stage_dir=s2_dir,
                                profile=profile, providers_patch=providers_patch, permission_mode=permission_mode,
                                pricing=pricing, budget_cap_usd=rem_usd, timeout_min=rem_min_after_handoff,
                                turn1_prefix=prefix_txt,
                            )
                            final_ws = s2_ws
                            final_outcome = s2_res["outcome"]
                            final_storage = s2_storage

            stage_dirs = [s1_dir] + ([cell / "stage2"] if s2_res is not None else [])
            _merge_stage_usage(stage_dirs, cell / "usage.jsonl")
            if final_storage.is_dir():
                shutil.copytree(final_storage, cell / "plugin-storage", dirs_exist_ok=True)
            root_ids = [r["sessionId"] for r in ([s1_res] + ([s2_res] if s2_res else [])) if r.get("sessionId")]
            total_wall_s = round(prior_elapsed_s + handoff_wall_s + (s2_res["wallSeconds"] if s2_res else 0.0), 1)
            meta = load_json(cell / "meta.json")
            meta.update({
                "status": "finished",
                "outcome": final_outcome,
                "finishedAt": now_iso(),
                "wallSeconds": total_wall_s,
                "turnsCompleted": (s2_res or s1_res)["turnsCompleted"],
                "turnWallSeconds": (s2_res or s1_res)["turnWallSeconds"],
                "exitCode": (s2_res or s1_res)["exitCode"],
                "rootSessionIds": root_ids,
                "escalation": {
                    "strategy": arm_cfg.get("strategy"),
                    "pairId": pair_id,
                    "pairedMode": bool(pair_id and "D1" in (config.get("arms") or {}) and "D2" in (config.get("arms") or {})),
                    "stage1Arm": s1_arm,
                    "stage2Arm": s2_arm,
                    "stage1ReusedFrom": reused_from,
                    "patchSha256": patch_sha,
                    "escalated": escalated,
                    "skippedReason": skipped_reason,
                    "stage1StopReason": s1_res["outcome"],
                    "stage1Outcome": s1_res["outcome"],
                    "escalationTrigger": trigger_reason,
                    "stage1CostUsd": s1_res["costUsd"],
                    "stage1OverspendUsd": s1_res.get("overspendUsd", 0.0),
                    "stage1WallSeconds": s1_res["wallSeconds"],
                    "publicGatePass": bool(gate_res.get("pass")),
                    "publicGateVerdict": gate_res.get("verdict"),
                    "publicGateReasons": gate_res.get("reasons") or [],
                    "publicGateWallSeconds": gate_res.get("wallSeconds") or 0.0,
                    "archivalWallSeconds": archival_wall_s,
                    "handoffWallSeconds": handoff_wall_s,
                    "stage2Outcome": s2_res["outcome"] if s2_res else None,
                    "stage2CostUsd": s2_res["costUsd"] if s2_res else 0.0,
                    "stage2OverspendUsd": s2_res.get("overspendUsd", 0.0) if s2_res else 0.0,
                    "stage2WallSeconds": s2_res["wallSeconds"] if s2_res else 0.0,
                },
            })
            err_msg = (s2_res or s1_res).get("harnessError")
            if err_msg:
                meta["harnessError"] = err_msg
            write_json(cell / "meta.json", meta)
            if final_outcome != "harness_error":
                verify(task["id"], final_ws, cell / "verify")
                if escalated and s1_res["outcome"] != "harness_error" and not (cell / "stage1-verify" / "result.json").is_file():
                    verify(task["id"], s1_ws, cell / "stage1-verify")

        if keep_workspace:
            copy_tree(final_ws, cell / "workspace")
        return collect(cell, config=config)
    finally:
        remove_tree(sandbox_root)


def _total_recorded_usd(results_dir: Path) -> float:
    """Sum actual campaign cash spend across `record.json`, deduplicating shared paired Stage 1."""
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
            esc = rec.get("escalation") or {}
            if esc.get("stage1ReusedFrom"):
                s1_usd = float(esc.get("stage1CostUsd") or 0.0)
                total += max(0.0, float(usd) - s1_usd)
            else:
                total += float(usd)
    return round(total, 6)


def _prepare_campaign_manifest(campaign: str, config: dict, profile: str, config_path: Path | None = None) -> None:
    croot = runs_root(config) / "campaigns" / campaign
    manifest_path = croot / "campaign.json"
    overlay = resolve_config_path(config_path)
    cur_suite_sha = suite_config_sha256(config, config_path)
    _, cur_pricing_sha = load_pricing()
    cur_plugin = detect_plugin_version(profile)
    cur_plugin_label = cur_plugin["label"] if isinstance(cur_plugin, dict) else ""
    if manifest_path.is_file():
        manifest = load_json(manifest_path)
        if manifest.get("suiteConfigSha256") != cur_suite_sha:
            raise BenchError(f"Campaign '{campaign}' config drift: suite.json SHA changed ({manifest.get('suiteConfigSha256')} != {cur_suite_sha}). Refusing --resume.")
        if manifest.get("pricingSha256") != cur_pricing_sha:
            raise BenchError(f"Campaign '{campaign}' pricing drift: pricing.json SHA changed. Refusing --resume.")
        prev_plugin = (manifest.get("pluginVersion") or {}).get("label") if isinstance(manifest.get("pluginVersion"), dict) else ""
        if prev_plugin and cur_plugin_label and prev_plugin != cur_plugin_label:
            raise BenchError(f"Campaign '{campaign}' plugin drift: {prev_plugin} != {cur_plugin_label}. Refusing --resume.")
        return
    croot.mkdir(parents=True, exist_ok=True)
    if overlay is None:
        shutil.copy2(CONFIG_DIR / "suite.json", croot / "frozen-suite.json")
    else:
        write_json(croot / "frozen-suite.json", config)
    shutil.copy2(CONFIG_DIR / "pricing.json", croot / "frozen-pricing.json")
    manifest_data = {
        "campaignId": campaign,
        "createdAt": now_iso(),
        "suiteConfigSha256": cur_suite_sha,
        "pricingSha256": cur_pricing_sha,
        "suiteCommit": suite_git_commit(),
        "pluginVersion": cur_plugin,
        "resolvedModels": _resolved_models_snapshot(config),
    }
    if overlay is not None:
        manifest_data["configOverlay"] = str(overlay.relative_to(SUITE_ROOT)) if overlay.is_relative_to(SUITE_ROOT) else str(overlay)
    write_json(manifest_path, manifest_data)


def _scan_cell_runs(results_dir: Path, tid: str, arm: str) -> tuple[int, int]:
    """Clean up incomplete runs into `_aborted/` and return `(valid_count, next_run_index)`."""
    arm_dir = results_dir / tid / arm
    if not arm_dir.is_dir():
        return 0, 1
    valid = 0
    max_idx = 0
    aborted_dir = results_dir / "_aborted"
    for d in sorted(arm_dir.iterdir()):
        if not d.is_dir() or not d.name.startswith("run-"):
            continue
        try:
            idx = int(d.name.split("-", 1)[1])
        except ValueError:
            continue
        max_idx = max(max_idx, idx)
        rec_file = d / "record.json"
        if not rec_file.is_file():
            aborted_dir.mkdir(parents=True, exist_ok=True)
            dst = aborted_dir / f"{tid}__{arm}__{d.name}__{int(time.time())}"
            shutil.move(str(d), str(dst))
            log(f"[bench] moved interrupted cell to {dst}")
            continue
        try:
            rec = load_json(rec_file)
        except (OSError, json.JSONDecodeError):
            continue
        if rec.get("outcome") != "harness_error":
            valid += 1
    return valid, max_idx + 1


def _parse_arm_arg(arm_arg: str, available_arms: list[str]) -> list[str]:
    if arm_arg == "all":
        return list(available_arms)
    selected: list[str] = []
    for raw in arm_arg.split(","):
        a = raw.strip()
        if not a:
            continue
        if a not in available_arms:
            raise BenchError(f"Unknown arm '{a}'. Valid: {', '.join(available_arms)}, all")
        if a not in selected:
            selected.append(a)
    if not selected:
        raise BenchError(f"No valid arms in '{arm_arg}'. Valid: {', '.join(available_arms)}, all")
    return selected


def run_campaign(
    task_arg: str,
    arm_arg: str,
    run_idx: int | None,
    *,
    campaign: str | None = None,
    track: str = "all",
    profile: str = "headless",
    providers_patch: Path | None = None,
    permission_mode: str = "workspace-write",
    dry_run: bool = False,
    seed: int = 42,
    resume: bool = False,
    keep_workspace: bool = False,
    config_path: Path | None = None,
) -> list[dict]:
    config = load_suite_config(config_path) if config_path is not None else load_suite_config()
    tasks = all_task_ids(track=None if track == "all" else track) if task_arg == "all" else [load_task(task_arg)[0]["id"]]
    arms = _parse_arm_arg(arm_arg, list(config["arms"]))
    runs = [run_idx] if run_idx is not None else list(range(1, int(config["runsPerCell"]) + 1))

    results_dir = (runs_root(config) / "campaigns" / campaign / "results") if campaign else (runs_root(config) / "results")
    if campaign and not dry_run:
        _prepare_campaign_manifest(campaign, config, profile, config_path=config_path)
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
            if "D1" in a_order and "D2" in a_order and a_order.index("D2") < a_order.index("D1"):
                i1, i2 = a_order.index("D1"), a_order.index("D2")
                a_order[i1], a_order[i2] = a_order[i2], a_order[i1]
            for arm in a_order:
                actual_run_idx = r
                if not dry_run:
                    if resume:
                        valid_count, next_idx = _scan_cell_runs(results_dir, tid, arm)
                        if run_idx is None and valid_count >= r:
                            log(f"[bench] skipping completed cell: {tid} arm={arm} (valid={valid_count} >= {r})")
                            continue
                        if run_idx is not None and (results_dir / tid / arm / f"run-{r}" / "record.json").is_file():
                            prev_rec = load_json(results_dir / tid / arm / f"run-{r}" / "record.json")
                            if prev_rec.get("outcome") != "harness_error":
                                log(f"[bench] skipping completed cell: {tid} arm={arm} run-{r}")
                                continue
                            actual_run_idx = next_idx
                        elif (results_dir / tid / arm / f"run-{r}").exists() or next_idx > r:
                            actual_run_idx = max(r, next_idx)
                    cell_budget_override: float | None = None
                    if total_cap > 0:
                        spent = _total_recorded_usd(results_dir)
                        rem_campaign = round(total_cap - spent, 6)
                        if rem_campaign <= 0.05:
                            log(f"TOTAL BUDGET EXCEEDED (${spent:.4f} >= ${total_cap:.2f}): stopping campaign")
                            stop_campaign = True
                            break
                        cell_budget_override = rem_campaign
                records.append(run_cell(
                    tid, arm, actual_run_idx,
                    campaign=campaign,
                    profile=profile,
                    providers_patch=providers_patch,
                    permission_mode=permission_mode,
                    dry_run=dry_run,
                    keep_workspace=keep_workspace,
                    config_path=config_path,
                    pair_id=f"{tid}__rep-{r}",
                    budget_cap_override=None if dry_run else cell_budget_override,
                ))
            if stop_campaign:
                break
        if stop_campaign:
            break
    return records
