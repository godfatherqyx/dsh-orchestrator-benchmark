# E01 — ky: 3-turn iterative `beforeRetry` per-attempt options

| | |
|---|---|
| Track | Extension (`E1` — Multi-turn iterative development) |
| Language | TypeScript |
| Base task | `T02-ky-before-retry-options` (`sindresorhus/ky` @ `d9ddb03`) |
| Upstream reference | `242c327` |
| Turns | 3 sequential user turns in one DSH session (`--session-id`) |
| Expected orchestration form | **inline** across all 3 turns |

## What is being tested

Real engineering sessions rarely finish in a single prompt: developers iterate across 2–4 turns in the same session. `E01` takes the exact same feature and acceptance suite as `T02`, split into 3 natural turns:

1. Turn 1: Core runtime `{options}` override + `undefined` default restoration + validation.
2. Turn 2: Multi-hook propagation, `Response` short-circuit, isolation, and request body preservation.
3. Turn 3: Exported TypeScript `BeforeRetryUpdate` / `BeforeRetryHook` types + `readme.md` docs.

Comparing `E01` directly against `T02` measures:
- Multi-turn **KV-cache hit rate** and cumulative **Switch Tax** across repeated Planner ↔ Executor round trips;
- Whether Arm C keeps Arm A's pass rate across multi-turn follow-ups without context drift.
