# High-context (>=100K) maintenance task overview (2 turns)

This extension task pairs a realistic `>=100K`-token session history (assembled deterministically from Click's own `src/click/*.py` and `docs/*.md` in Turn 1) with the `T06` ANSI-aware `TextWrapper` bug fix in Turn 2:

1. **Turn 1 (`prompts/turn-1.md` + `contextPack` ~420 KB)**: Read-only architectural orientation over Click's source & documentation (~105K–115K tokens).
2. **Turn 2 (`prompts/turn-2.md`)**: Identical bug-fix prompt to `T06-click-styled-usage-wrap`.
