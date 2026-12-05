"""One cost convention for all arms: tokens x unit price from config/pricing.json.

The formula matches DSH-Orchestrator's own calculateStepCost so numbers are comparable
with its Impact panel, but the price table is the benchmark's frozen pricing.json,
never the plugin's built-in table:

    usd = (uncachedInput * input + cacheWrite * cacheWrite_rate
           + cacheRead * cacheRead_rate + output * output_rate) / 1e6

cacheWrite_rate falls back to the input rate when a model has none. When a model has
tiers, the tier with the highest `inputTokensAbove` below the step's billed input
(uncached + cacheRead + cacheWrite) applies to the whole step. Failed attempts
(isAttempt) are included, because the provider billed them. Reasoning tokens are
assumed to be included in `output`, as DSH reports them.

Quota billing: a model entry may instead give `quotaPerStep` and/or
`quotaPer1MTokens` (a tokens-equivalent quota unit). Both are reported in the
`quota` field; USD and quota totals are never added together.
"""
from __future__ import annotations

from pathlib import Path

from .common import BenchError, CONFIG_DIR, load_json, sha256_file


def load_pricing(path: Path | None = None) -> tuple[dict, str]:
    p = path or CONFIG_DIR / "pricing.json"
    data = load_json(p)
    return data, sha256_file(p)


def _model_key(step: dict) -> str:
    prov = (step.get("provider") or "").strip()
    model = (step.get("model") or "").strip()
    return f"{prov}/{model}" if prov and model else (model or prov or "unknown")


def resolve_rate(pricing: dict, step: dict) -> dict | None:
    models = pricing.get("models", {})
    key = _model_key(step)
    if key in models:
        return models[key]
    model = (step.get("model") or "").strip()
    if model in models:
        return models[model]
    return None


def step_cost(rate: dict, step: dict) -> tuple[float, float]:
    unc = float(step.get("uncachedInput") or 0)
    cr = float(step.get("cacheRead") or 0)
    cw = float(step.get("cacheWrite") or 0)
    out = float(step.get("output") or 0)
    billed = float(step.get("billedInput") or (unc + cr + cw))
    active = rate
    for tier in sorted(rate.get("tiers", []), key=lambda t: t.get("inputTokensAbove", 0)):
        if billed > float(tier.get("inputTokensAbove", 0)):
            active = {**rate, **tier}
    inp = float(active.get("input", 0))
    usd = (unc * inp + cw * float(active.get("cacheWrite", inp)) + cr * float(active.get("cacheRead", 0))
           + out * float(active.get("output", 0))) / 1_000_000
    quota = float(rate.get("quotaPerStep", 0)) + (unc + cr + cw + out) * float(rate.get("quotaPer1MTokens", 0)) / 1_000_000
    return usd, quota


def price_steps(steps: list[dict], pricing: dict, strict: bool = True) -> dict:
    total = 0.0
    quota = 0.0
    by_role: dict = {}
    by_model: dict = {}
    unpriced = set()
    tokens = {"uncachedInput": 0, "cacheRead": 0, "cacheWrite": 0, "output": 0, "reasoning": 0}
    for st in steps:
        rate = resolve_rate(pricing, st)
        key = _model_key(st)
        for k_src, k_dst in (("uncachedInput", "uncachedInput"), ("cacheRead", "cacheRead"),
                             ("cacheWrite", "cacheWrite"), ("output", "output"), ("reasoningTokens", "reasoning")):
            tokens[k_dst] += int(st.get(k_src) or 0)
        if rate is None:
            unpriced.add(key)
            continue
        usd, q = step_cost(rate, st)
        total += usd
        quota += q
        role = st.get("role") or "single"
        by_role[role] = by_role.get(role, 0.0) + usd
        m = by_model.setdefault(key, {"usd": 0.0, "steps": 0})
        m["usd"] += usd
        m["steps"] += 1
    if unpriced and strict:
        raise BenchError("Unpriced models in this run: " + ", ".join(sorted(unpriced))
                         + ". Add them to config/pricing.json (all arms must use one table).")
    return {"usd": round(total, 6), "quota": round(quota, 6) if quota else None,
            "byRole": {k: round(v, 6) for k, v in by_role.items()},
            "byModel": {k: {"usd": round(v["usd"], 6), "steps": v["steps"]} for k, v in by_model.items()},
            "tokens": tokens, "unpriced": sorted(unpriced), "steps": len(steps)}
