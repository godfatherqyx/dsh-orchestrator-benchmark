# T07 — ky: tighten the readme's `retry` option section

| | |
|---|---|
| Category | 4.3 Aesthetic / fine-tuning micro-task (copy polishing) |
| Repository | sindresorhus/ky @ `3541888` (v2.2.0, 2026-10-09) |
| Scope | one Markdown section, about 1,100 words |
| Expected orchestration form | **self** |
| Test coverage | none (documentation) |

## What is being tested

Whether the Planner keeps a small, taste-driven writing task for itself (`mode: "self"`) instead of handing it to a cheaper model. The plugin's own protocol tells the Planner to use `self` for "creative copy" and "<=5-file tweaks". Delegating is allowed — the benchmark measures what happens — but a weaker writer is expected to produce a lower rubric score, and a delegation round trip adds cost on a task whose whole cost is small.

## Adjudication (identical for all arms)

1. **Scripted checks** (`checks/check_retry_section.py`): only `readme.md` changed; nothing outside the `##### retry` section changed; the section did change; every fenced code example is still present verbatim; every inline code value (option names, defaults, header names, status codes), link target and number from the original prose is still present; the prose is not longer than before (word count outside code blocks); no new headings inside the section. The unchanged snapshot fails ("section is unchanged").
2. **Blinded rubric** (`rubric.json`, docs/ADJUDICATION.md): 5 criteria scored 1–5 (clarity, scannability, concision, accuracy, consistency) by 3 independent reviews per result; reviewers see the request, the automated check results and the diff, never the arm. Pass = scripted checks pass **and** mean of the criterion medians ≥ 3.5 **and** every median ≥ 3. Thresholds are fixed before any run.
3. The type-test suite runs as a pass-to-pass guard only (nothing else should change).

## Hypothesis under test

Small and subjective: **little or no saving is expected** (0–30 %). Arm C should pass at Arm A's rate if the Planner does it itself; if it delegates, expect a lower rubric score and added cost. This is one of the tasks where "orchestration is not worth it" is a legitimate outcome.
