# Validation

## Status at delivery

| Check | Status |
|---|---|
| Golden snapshots build for all 10 tasks (git only), one commit each, no upstream history | ✅ verified |
| Every `setup/pre.patch`, `hidden/tests.patch` and `reference/solution.patch` applies to its snapshot | ✅ verified |
| Hidden patches touch only protected (test) paths; reference patches touch none | ✅ verified |
| Golden + patches reproduces the upstream commit byte-for-byte on every touched file | ✅ verified |
| T01 `check_py311.py`: fails on the snapshot (27 findings), passes on the upstream commit | ✅ verified |
| T09 `check_docs.py`: fails on the snapshot, passes on the upstream commit | ✅ verified |
| T07 and T08 scripted checks fail on the unchanged snapshot; T07 check accepts a faithful edit and rejects dropped code values, numbers, altered examples and edits outside the section (synthetic tests) | ✅ verified |
| T08 equivalence harness: passes a pure rename, rejects a behaviour change (stub modules) | ✅ verified |
| Tooling self-tests (parsers, cost, meter, rework counting, evaluation, end-to-end pipeline on a demo repo, rubric flow) | ✅ 22/22 pass |
| **Runtime calibration**: suites run, snapshot fails, reference passes, F2P/P2P frozen | ⏳ **to run on your machine** — the build environment did not allow executing the task repositories' code |

Re-run the static part at any time:

```bash
python3 tools/bench.py prepare all --no-install
python3 tools/maintainer/static_check.py
python3 -m unittest discover -s tools/selftest -v
```

## Runtime calibration (required before the first run)

```bash
python3 tools/bench.py prepare all          # with dependency installation
python3 tools/bench.py calibrate all        # 2 repeats each of baseline and reference
```

For each task, calibration runs the full acceptance twice on the untouched snapshot and twice on snapshot + upstream fix, then writes `tasks/<id>/calibration.json`:

- **F2P** = fails in both baseline runs, passes in both reference runs;
- **P2P** = passes in all four runs;
- **flaky** = differs between repeats of the same workspace (excluded from both lists);
- **brokenByReference** = passes at baseline but fails with the upstream fix (excluded; inspect if non-empty);
- `status: valid` only if there is at least one primary F2P test (or a failing required check), the reference passes acceptance, the baseline does not, and P2P is non-empty.

`verify` refuses to run on a task whose calibration is missing or invalid. Commit `calibration.json` and the generated `setup/package-lock.json` files. Their hashes are part of the frozen experiment, together with `config/suite.json` and `config/pricing.json`.

Use `--repeats 3` or more if your machine is noisy. Run calibration in the same container images used for the arms.

## What to look at if a task comes out invalid

| Task | Most likely cause | Fix |
|---|---|---|
| T01 | `mypy` fails at the snapshot under the pinned 1.20.0 | check `calibration-logs/baseline-1/suite-mypy.log`; if the snapshot itself is not mypy-clean, remove the `mypy` suite or pin the version upstream CI used |
| T02, T05, T07, T10 | ava cannot start (TypeScript loader) or some tests need network beyond localhost | look at `suite-ava.log`; tests using a local HTTP server need loopback networking in the container |
| T02, T05, T10 | a test file other than `browser.ts` needs Playwright | it is excluded automatically if it imports `playwright` or `with-page`; otherwise add it to the `grep -L` pattern |
| T03 | jest 29 at the 2024 snapshot on Node 22 | expected to work; if not, use Node 20 for this task only and record it |
| T06, T04 | a new test already passes at the snapshot | fine: calibration moves it to P2P; the task stays valid as long as one F2P remains |
| T09 | `original-tests` has many failures at baseline under `-W ignore::DeprecationWarning` | these are tests that rely on warnings being errors; they are excluded automatically; check that P2P is still large |
| T09 | the acceptance warning tests pass at baseline | would mean click already warns at the snapshot; then the task is invalid and must be re-pinned |
| any | `brokenByReference` non-empty | the upstream fix changed behaviour an old test pinned; such tests are excluded from P2P. Review the list |

## Freezing

After all tasks are valid, record in your lab notes: the suite folder's git commit (if you version it), the SHA-256 of `config/suite.json` and `config/pricing.json`, and every `calibration.json`. Do not change the prompts, checks, rubric thresholds, budget cap or price table after the first counted run. If something must change, discard all runs and restart the campaign.
