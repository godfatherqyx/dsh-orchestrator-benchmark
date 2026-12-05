# E02 — click: high-context (`>=100K`) maintenance bug fix

| | |
|---|---|
| Track | Extension (`E2` — High-context `>=100K` maintenance) |
| Language | Python |
| Base task | `T06-click-styled-usage-wrap` (`pallets/click` @ `fc6c7c4`) |
| Upstream reference | `d946074` |
| Turns | 2 turns (`Turn 1`: ~420KB real repo `contextPack` orientation; `Turn 2`: `T06` bug fix) |
| Expected orchestration form | **isolated** (triggered automatically by `high_context` `>=100K` in `resolveExecutionMode`) |

## What is being tested

In `T06` (fresh `0K` session), the same 3-file bug routes `inline`. In `E02`, Turn 1 seeds ~105K–115K tokens of real Click source and documentation into the conversation before Turn 2 asks for the fix:

- **Arm A (flagship end-to-end)** must pay `>=100K` billed input tokens on every debugging/editing/testing step in Turn 2.
- **Arm C (DSH-Orchestrator)** sees `lastBilledInput >= 100K` and automatically escalates `mode: "auto"` to a clean **Isolated Worker** (`reason: high_context`), keeping execution steps in a fresh context with zero parent switch tax.

Comparing `E02` against `T06` isolates the exact cost & quality impact of context-aware auto-isolation under long sessions.
