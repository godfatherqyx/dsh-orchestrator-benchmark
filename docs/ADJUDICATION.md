# Adjudication of the polish tasks (4.3)

T07 (readme copy) and T08 (naming/cleanup) involve taste, so tests alone cannot judge them. Each result is adjudicated in two stages, with one procedure for all arms.

## Stage 1 — scripted checks (part of the verifyCommand)

Deterministic and automatic, written down in each task's `checks/`. They make the objective parts of the request mechanical:

- **T07** — only the `retry` section of `readme.md` changed, and it did change; every original code example verbatim; every inline code value, link target and number of the original prose still present; not longer than before; no new headings.
- **T08** — only `lib/suggestSimilar.js` changed, by 1–120 lines; identical outputs to the original on 4,016 inputs (fixed seed), same exports and parameter count, inputs not mutated; tests, ESLint, Prettier and the type check still pass.

A result that fails stage 1 fails the task; it is not sent to reviewers.

## Stage 2 — blinded rubric

1. **Packets.** `bench.py rubric packets <task>` writes one folder per verified cell under `runs/results/_rubric/<task>/P<random>/` with `packet.md`: the original request, the automated check results, the criteria with anchors, and the diff. Packet IDs are random; the mapping to cells is kept in `mapping.json` and must not be shown to reviewers. Packets are created only after all runs of the task are finished, so reviewers see them in one batch.
2. **Reviewers.** Each packet gets **3 independent reviews**, each in a fresh session that has seen nothing else. Use one fixed reviewer model for the whole campaign. It should not be either model under test, because a model may favour text written by itself. If only the two tested models are available, use the flagship and report this as a limitation. The reviewer receives `packet.md` as its only input, and returns the JSON answer format given at the end of the packet. Save the answers as `review-1.json`, `review-2.json` and `review-3.json` in the packet folder. Human reviewers can replace or supplement the model; they must also work from the packet alone.
3. **Scoring.** `bench.py rubric score <task>` takes the median of the 3 reviews for each criterion. A result passes when the mean of the five medians is at least 3.5 and no median is below 3. These thresholds are fixed in each task's `rubric.json` and must not change once runs have started.
4. **Audit.** Before running `report`, a human checks 20 % of the packets (at least 4 per task, chosen at random) against the reviewers' scores, and records any disagreement. If the human and the median verdict disagree on more than one packet in five, report this as a limitation. Do not change the scores.

`collect` then writes `pass` for the cell as stage 1 **and** stage 2.

## Why this scheme

- The same request, checks, criteria, reviewers and thresholds apply to every arm. Reviewers cannot see which arm produced a diff.
- Stage 1 removes the cases a reviewer could misjudge (silent behaviour changes, edits outside the scope, lost facts). Reviewers then judge only quality.
- Medians of 3 reviews damp the noise of a single review. The pass rule needs a real improvement (mean ≥ 3.5), not just "no harm" (3 = "about the same as before" in every anchor).
