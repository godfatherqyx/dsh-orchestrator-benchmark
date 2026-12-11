"""Self-tests for the benchmark tooling. They use synthetic data only and never run task code.

Run: python3 -m unittest discover -s tools/selftest -v
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

from benchlib import collect as collect_mod  # noqa: E402
from benchlib.cost import price_steps, step_cost  # noqa: E402
from benchlib.results_parse import parse_jest, parse_junit, parse_suite, parse_tap  # noqa: E402
from benchlib.usage import meter, read_store  # noqa: E402
from benchlib.verify import evaluate  # noqa: E402


class ParserTests(unittest.TestCase):
    def test_junit(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "r.xml"
            p.write_text("""<testsuites><testsuite>
<testcase classname="tests.test_a" name="test_ok"/>
<testcase classname="tests.test_a" name="test_bad[x]"><failure message="boom"/></testcase>
<testcase classname="tests.test_a" name="test_err"><error/></testcase>
<testcase classname="tests.test_a" name="test_skip"><skipped/></testcase>
</testsuite></testsuites>""")
            r = parse_junit(p)
        self.assertEqual(r["tests.test_a::test_ok"], "pass")
        self.assertEqual(r["tests.test_a::test_bad[x]"], "fail")
        self.assertEqual(r["tests.test_a::test_err"], "fail")
        self.assertEqual(r["tests.test_a::test_skip"], "skip")

    def test_tap_ava_style(self):
        text = "TAP version 13\nok 1 - retry › works\nnot ok 2 - retry › breaks\n  ---\n  ...\nok 3 - x › later # SKIP\nok 4 - y › todo # TODO\n1..4\n"
        r = parse_tap(text)
        self.assertEqual(r, {"retry › works": "pass", "retry › breaks": "fail", "x › later": "skip", "y › todo": "skip"})

    def test_jest(self):
        with tempfile.TemporaryDirectory() as d:
            ws = Path(d)
            p = ws / "r.json"
            p.write_text(json.dumps({"testResults": [
                {"name": str(ws / "tests" / "a.test.js"), "status": "passed", "assertionResults": [
                    {"ancestorTitles": ["group"], "title": "one", "status": "passed"},
                    {"ancestorTitles": [], "title": "two", "status": "failed"}]},
                {"name": str(ws / "tests" / "b.test.js"), "status": "failed", "assertionResults": []}]}))
            r = parse_jest(p, ws)
        self.assertEqual(r["tests/a.test.js::group > one"], "pass")
        self.assertEqual(r["tests/a.test.js::two"], "fail")
        self.assertEqual(r["tests/b.test.js::<file>"], "fail")

    def test_no_results_is_a_failure(self):
        r = parse_suite("tap", "ava", "Error: cannot find module", 1, Path("/nonexistent"))
        self.assertEqual(list(r.values()), ["fail"])

    def test_exit_kind(self):
        self.assertEqual(parse_suite("exit", "tsc", "", 0, Path("/x")), {"tsc": "pass"})
        self.assertEqual(parse_suite("exit", "tsc", "", 2, Path("/x")), {"tsc": "fail"})


class CostTests(unittest.TestCase):
    RATE = {"input": 2.0, "cacheRead": 0.1, "cacheWrite": 2.5, "output": 10.0,
            "tiers": [{"inputTokensAbove": 272000, "input": 4.0, "cacheRead": 0.2, "cacheWrite": 5.0, "output": 15.0}]}

    def test_base_rate(self):
        usd, _ = step_cost(self.RATE, {"uncachedInput": 1000, "cacheRead": 9000, "cacheWrite": 0, "output": 500})
        self.assertAlmostEqual(usd, (1000 * 2 + 9000 * 0.1 + 500 * 10) / 1e6)

    def test_tier_applies_above_threshold(self):
        usd, _ = step_cost(self.RATE, {"uncachedInput": 100000, "cacheRead": 200000, "cacheWrite": 0, "output": 1000})
        self.assertAlmostEqual(usd, (100000 * 4 + 200000 * 0.2 + 1000 * 15) / 1e6)

    def test_cache_write_falls_back_to_input(self):
        usd, _ = step_cost({"input": 1.0, "output": 2.0}, {"uncachedInput": 0, "cacheWrite": 1_000_000, "output": 0})
        self.assertAlmostEqual(usd, 1.0)

    def test_unpriced_is_reported(self):
        res = price_steps([{"provider": "p", "model": "m", "output": 5}], {"models": {}}, strict=False)
        self.assertEqual(res["unpriced"], ["p/m"])

    def test_matches_plugin_formula_example(self):
        # deepseek-v4.1-flash from the plugin table: input 0.3, cacheRead 0.006, cacheWrite 0.3, output 1.2
        pricing = json.loads((ROOT / "config" / "pricing.json").read_text())
        step = {"provider": "", "model": "deepseek-v4.1-flash", "uncachedInput": 2000, "cacheRead": 98000,
                "cacheWrite": 0, "output": 800, "role": "executor"}
        res = price_steps([step], pricing)
        self.assertAlmostEqual(res["usd"], round((2000 * 0.3 + 98000 * 0.006 + 800 * 1.2) / 1e6, 6))


def _write_storage(storage: Path, root="S1", worker="W1", with_history=True):
    storage.mkdir(parents=True, exist_ok=True)
    steps_root = []
    ts = 1_000
    roles = ["planner", "planner", "executor", "executor", "planner", "executor", "planner"]
    for i, role in enumerate(roles, 1):
        steps_root.append({"ts": ts + i, "turn": 1, "step": i, "provider": "", "model": "gpt-6.2-sol" if role == "planner" else "deepseek-v4.1-flash",
                           "role": role, "uncachedInput": 1000, "cacheRead": 10000, "cacheWrite": 0, "billedInput": 11000, "output": 200})
    telemetry = {"version": 1, "sessions": {root: {"updatedAt": ts + 10, "steps": steps_root[:5]}}}
    (storage / "telemetry.json").write_text(json.dumps(telemetry))
    wal = [json.dumps({"sid": root, "entry": s}) for s in steps_root[5:]]
    wal.append(json.dumps({"sid": worker, "entry": {"ts": ts + 20, "turn": 1, "step": 1, "model": "deepseek-v4.1-flash", "role": "executor",
                                                     "uncachedInput": 500, "cacheRead": 0, "cacheWrite": 0, "output": 100},
                           "meta": {"parentSessionId": root, "workerKind": "isolated_worker"}}))
    wal.append('{"sid": "S1", "entry": {"ts": 9')  # torn last line must be ignored
    (storage / "telemetry.json.wal.jsonl").write_text("\n".join(wal) + "\n")
    hist = []
    if with_history:
        hist = [{"ts": 2, "type": "handoff"}, {"ts": 3, "type": "isolated_handoff"}, {"ts": 4, "type": "final_review"},
                {"ts": 5, "type": "handoff"}, {"ts": 6, "type": "handback"}, {"ts": 7, "type": "isolated_resume"},
                {"ts": 8, "type": "isolated_complete"}, {"ts": 9, "type": "planner_self_execute"}]
    (storage / "state.json").write_text(json.dumps({"version": 4, "sessions": {root: {"history": hist}}}))


class UsageAndCollectTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_read_store_merges_compacted_and_wal(self):
        _write_storage(self.tmp / "st")
        entries, sessions = read_store(self.tmp / "st")
        self.assertEqual(len(entries), 8)  # 5 compacted + 2 WAL root + 1 worker; torn line ignored
        self.assertEqual(sessions["W1"]["parentSessionId"], "S1")

    def test_meter_records_and_stops(self):
        _write_storage(self.tmp / "st")
        cell = self.tmp / "cell"
        cell.mkdir()
        (cell / "STOP").write_text("")
        pricing = json.loads((ROOT / "config" / "pricing.json").read_text())
        code = meter(self.tmp / "st", cell, pricing, cap_usd=100.0, timeout_min=5, poll_s=0.01)
        self.assertEqual(code, 0)
        lines = (cell / "usage.jsonl").read_text().strip().splitlines()
        self.assertEqual(len(lines), 8)
        # A second meter pass over the same storage must not duplicate entries.
        meter(self.tmp / "st", cell, pricing, cap_usd=100.0, timeout_min=5, poll_s=0.01)
        self.assertEqual(len((cell / "usage.jsonl").read_text().strip().splitlines()), 8)

    def test_meter_enforces_budget(self):
        _write_storage(self.tmp / "st")
        cell = self.tmp / "cell"
        cell.mkdir()
        pricing = json.loads((ROOT / "config" / "pricing.json").read_text())
        code = meter(self.tmp / "st", cell, pricing, cap_usd=0.0001, timeout_min=5, poll_s=0.01)
        self.assertEqual(code, 3)
        self.assertEqual(json.loads((cell / "meter.json").read_text())["outcome"], "budget_exceeded")

    def test_orchestration_stats(self):
        _write_storage(self.tmp / "cell" / "plugin-storage")
        steps, sessions = collect_mod._load_steps(self.tmp / "cell", None)
        stats = collect_mod._orchestration_stats(self.tmp / "cell", None, steps, sessions)
        self.assertEqual(stats["delegations"], {"inline": 2, "isolated": 1, "resume": 1})
        self.assertEqual(stats["roundTrips"], 4)
        self.assertEqual(stats["firstWaveDelegations"], 2)  # handoff + isolated_handoff before the first return
        self.assertEqual(stats["reworkRounds"], 2)
        self.assertEqual(stats["selfExecutions"], 1)
        self.assertEqual(stats["modesUsed"], ["inline", "isolated", "resume", "self"])
        self.assertEqual(stats["telemetry"]["inlineSwitches"], 2)
        self.assertEqual(stats["telemetry"]["isolatedWorkerSessions"], 1)


class EvaluateTests(unittest.TestCase):
    TASK = {"id": "T", "suites": [{"id": "s"}, {"id": "u", "scoring": "secondary"}], "checks": []}

    def test_pass_and_regression(self):
        cal = {"f2p": ["s::new"], "p2p": ["s::old", "u::up"]}
        raw = {"tests": {"s::new": "pass", "s::old": "pass", "u::up": "fail"}, "checks": [], "changes": {}, "suites": []}
        ev = evaluate(self.TASK, raw, cal)
        self.assertTrue(ev["pass"])  # secondary failures never decide
        self.assertEqual(ev["secondary"]["p2pBroken"], ["u::up"])
        raw["tests"]["s::old"] = "fail"
        ev = evaluate(self.TASK, raw, cal)
        self.assertFalse(ev["pass"])
        self.assertEqual(ev["sideEffects"]["brokenExistingTests"], 1)

    def test_missing_test_counts_as_failure(self):
        cal = {"f2p": ["s::new"], "p2p": []}
        ev = evaluate(self.TASK, {"tests": {}, "checks": [], "changes": {}, "suites": []}, cal)
        self.assertFalse(ev["pass"])

    def test_failed_required_check(self):
        cal = {"f2p": [], "p2p": []}
        raw = {"tests": {}, "checks": [{"id": "c", "pass": False, "required": True}], "changes": {}, "suites": []}
        self.assertFalse(evaluate(self.TASK, raw, cal)["pass"])

    def test_rubric_task_is_pending(self):
        task = dict(self.TASK, rubric="rubric.json")
        ev = evaluate(task, {"tests": {}, "checks": [], "changes": {}, "suites": []}, {"f2p": [], "p2p": []})
        self.assertIsNone(ev["pass"])
        self.assertTrue(ev["automatedPass"])


class TaskCheckTests(unittest.TestCase):
    """The scripted checks of the polish tasks, on synthetic edits."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def _run(self, script, golden, ws, changes, interpreter=sys.executable):
        (self.tmp / "changes.json").write_text(json.dumps(changes))
        env = {**os.environ, "GOLDEN": str(golden), "WORKSPACE": str(ws), "CHANGES_JSON": str(self.tmp / "changes.json"),
               "CHECK_OUT": str(self.tmp / "out.json")}
        return subprocess.run([interpreter, str(script)], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)

    def test_readme_section_check(self):
        script = ROOT / "tasks" / "T07-ky-readme-retry-copy" / "checks" / "check_retry_section.py"
        golden, ws = self.tmp / "g", self.tmp / "w"
        golden.mkdir()
        ws.mkdir()
        original = ("# x\n\n##### retry\n\nType: `object`\nDefault: `2`\n- `delay`: `attemptCount => 0.3 * x`\n\n"
                    "If `retry` is a number, it will be used as `retry.limit` and the other "
                    "defaults will remain in place, really, as described [here](https://e.x/a). Timestamps from 2001-09-09 onwards. "
                    "Set backoff to 1000, or `0.3 * x`.\n\n"
                    "```js\nky(url, {retry: 1});\n```\n\n##### timeout\n\nT\n")
        (golden / "readme.md").write_text(original)
        changes = {"added": [], "removed": [], "modified": ["readme.md"]}
        good = original.replace("it will be used as `retry.limit` and the other defaults will remain in place, really, as described",
                                "it sets `limit` and keeps the other defaults, as described")
        (ws / "readme.md").write_text(good)
        self.assertEqual(self._run(script, golden, ws, changes).returncode, 0)
        # Deduplicating `0.3 * x` (still in `attemptCount => 0.3 * x`), backticking 1000, and adding ###### subheading pass.
        good_sub = good.replace("Set backoff to 1000, or `0.3 * x`.", "\n\n###### retry.limit\n\nSet backoff to `1000`.")
        (ws / "readme.md").write_text(good_sub)
        self.assertEqual(self._run(script, golden, ws, changes).returncode, 0)
        # Adding a level 1-5 heading inside the section must still fail.
        (ws / "readme.md").write_text(good_sub.replace("###### retry.limit", "##### sibling"))
        self.assertNotEqual(self._run(script, golden, ws, changes).returncode, 0)
        (ws / "readme.md").write_text(good.replace("`limit`", "limit"))
        self.assertNotEqual(self._run(script, golden, ws, changes).returncode, 0)
        (ws / "readme.md").write_text(good.replace("2001-09-09", "2001"))
        self.assertNotEqual(self._run(script, golden, ws, changes).returncode, 0)
        (ws / "readme.md").write_text(good.replace("{retry: 1}", "{retry: 2}"))
        self.assertNotEqual(self._run(script, golden, ws, changes).returncode, 0)
        (ws / "readme.md").write_text(good.replace("##### timeout\n\nT", "##### timeout\n\nChanged"))
        self.assertNotEqual(self._run(script, golden, ws, changes).returncode, 0)
        (ws / "readme.md").write_text(original)
        self.assertNotEqual(self._run(script, golden, ws, {"added": [], "removed": [], "modified": []}).returncode, 0)

    @unittest.skipUnless(shutil.which("node"), "node not installed")
    def test_equivalence_check_with_stub_modules(self):
        script = ROOT / "tasks" / "T08-commander-suggest-naming" / "checks" / "equivalence.mjs"
        golden, ws = self.tmp / "g", self.tmp / "w"
        stub = ("export function suggestSimilar(word, candidates) {\n"
                "  if (!candidates || candidates.length === 0) return '';\n"
                "  const hits = candidates.filter((c) => c[0] === word[0]).sort();\n"
                "  return hits.length ? `\\n(Did you mean ${hits[0]}?)` : '';\n}\n")
        for root in (golden, ws):
            (root / "lib").mkdir(parents=True)
            (root / "lib" / "suggestSimilar.js").write_text(stub)
            (root / "package.json").write_text('{"type": "module"}')
        renamed = stub.replace("hits", "matches")
        (ws / "lib" / "suggestSimilar.js").write_text(renamed)
        self.assertEqual(self._run(script, golden, ws, {}, interpreter="node").returncode, 0)
        (ws / "lib" / "suggestSimilar.js").write_text(renamed.replace(".sort()", ".sort().reverse()"))
        self.assertNotEqual(self._run(script, golden, ws, {}, interpreter="node").returncode, 0)


class PromotionMetricsAndDriverTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="bench-promo-"))

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_match_protected_paths(self):
        from benchlib.verify import _match_protected_paths
        changes = {
            "added": ["tests/new_test.py", "src/helper.py"],
            "modified": ["test/unit.js", "src/contest.py"],
            "removed": ["tests/old.py"],
        }
        matched = _match_protected_paths(changes, ["tests", "test/"])
        self.assertEqual(matched, ["test/unit.js", "tests/new_test.py", "tests/old.py"])

    def test_frontier_counterfactual_and_governance(self):
        from benchlib.collect import _compute_frontier_and_counterfactual, _orchestration_stats
        cell = self.tmp / "cell"
        (cell / "plugin-storage").mkdir(parents=True)
        (cell / "plugin-storage" / "state.json").write_text(json.dumps({
            "sessions": {
                "s1": {
                    "history": [
                        {"ts": 1, "type": "isolated_handoff"},
                        {"ts": 2, "type": "worker_hard_cap"},
                        {"ts": 3, "type": "planner_self_scope_warn"},
                    ]
                }
            }
        }))
        steps = [
            {"sid": "s1", "role": "planner", "provider": "openai", "model": "gpt-flagship", "uncachedInput": 1000, "cacheRead": 9000, "output": 200},
            {"sid": "s1", "role": "executor", "provider": "workbuddy", "model": "hy4flash-free", "uncachedInput": 2000, "cacheRead": 8000, "output": 500},
        ]
        orch = _orchestration_stats(cell, ["s1"], steps, {"s1": {}})
        self.assertEqual(orch["governance"]["worker_hard_cap"], 1)
        self.assertEqual(orch["governance"]["planner_self_scope_warn"], 1)
        self.assertEqual(orch["governance"]["total"], 2)

        pricing = {"models": {"openai/gpt-flagship": {"input": 5.0, "cacheRead": 0.5, "output": 20.0}}}
        cfg = {"models": {"flagship": {"provider": "openai", "model": "gpt-flagship"}}}
        f_steps, cf = _compute_frontier_and_counterfactual(steps, pricing, cfg, "C", 0.01)
        self.assertEqual(f_steps, 1)
        self.assertIsNotNone(cf)
        self.assertGreater(cf["plannerOnlyUsd"], 0.01)

    def test_build_arm_patch_yaml_and_placeholder_guard(self):
        from benchlib.common import BenchError
        from benchlib.driver import build_arm_patch_yaml
        cfg = {
            "models": {
                "flagship": {"provider": "openai", "model": "gpt-6.2-sol", "reasoningEffort": "high"},
                "cheap": {"provider": "workbuddy", "model": "hy4flash-free", "reasoningEffort": ""},
            },
            "arms": {
                "A": {"dshSessionModel": "flagship", "pluginGlobalConfig": {"defaultEnabled": False}},
                "C": {
                    "dshSessionModel": "flagship",
                    "pluginGlobalConfig": {
                        "defaultEnabled": True,
                        "plannerProvider": "<models.flagship.provider>",
                        "plannerModel": "<models.flagship.model>",
                        "executorProvider": "<models.cheap.provider>",
                        "executorModel": "<models.cheap.model>",
                        "executionMode": "auto",
                    },
                },
            },
        }
        yaml_a = build_arm_patch_yaml("A", cfg, self.tmp / "ps-a")
        self.assertIn("defaultEnabled: false", yaml_a)
        self.assertIn('model: "gpt-6.2-sol"', yaml_a)

        yaml_c = build_arm_patch_yaml("C", cfg, self.tmp / "ps-c")
        self.assertIn("defaultEnabled: true", yaml_c)
        self.assertIn('executorModel: "hy4flash-free"', yaml_c)
        self.assertIn('storageDir:', yaml_c)

        bad_cfg = {**cfg, "models": {**cfg["models"], "cheap": {"provider": "REPLACE_ME", "model": "REPLACE_ME"}}}
        with self.assertRaises(BenchError):
            build_arm_patch_yaml("C", bad_cfg, self.tmp / "ps-bad")

    def test_track_filtering_and_context_pack_assembly(self):
        from benchlib.common import all_task_ids
        from benchlib.driver import assemble_turn_prompt
        core = all_task_ids(track="core")
        ext = all_task_ids(track="extension")
        self.assertEqual(len(core), 10)
        self.assertEqual(ext, ["E01-ky-multiturn-before-retry", "E02-click-high-context-maintenance"])

        tdir = self.tmp / "task"
        ws = self.tmp / "ws"
        (tdir / "prompts").mkdir(parents=True)
        (ws / "src" / "click").mkdir(parents=True)
        (tdir / "prompts" / "turn-1.md").write_text("Summarize this repo.")
        (ws / "src" / "click" / "a.py").write_text("print('a')\n" * 100)
        (ws / "src" / "click" / "b.py").write_text("print('b')\n" * 100)
        assembled = assemble_turn_prompt(tdir, ws, {
            "id": 1,
            "prompt": "prompts/turn-1.md",
            "contextPack": {"globs": ["src/click/*.py"], "targetBytes": 900},
        })
        self.assertIn("Summarize this repo.", assembled)
        self.assertIn("--- File: src/click/a.py ---", assembled)
        self.assertLessEqual(len(assembled.encode("utf-8")), 1100)

    def test_campaign_resume_and_total_usd_guard(self):
        from unittest.mock import patch
        from benchlib import driver

        res_dir = self.tmp / "results"
        done_cell = res_dir / "T04-click-short-help" / "A" / "run-1"
        done_cell.mkdir(parents=True)
        (done_cell / "record.json").write_text(json.dumps({"cost": {"usd": 0.4}}))
        other_cell = res_dir / "T04-click-short-help" / "B" / "run-1"
        other_cell.mkdir(parents=True)
        (other_cell / "record.json").write_text(json.dumps({"cost": {"usd": 0.6}}))
        self.assertAlmostEqual(driver._total_recorded_usd(res_dir), 1.0, places=6)

        cfg = {
            "runsPerCell": 1,
            "arms": {"A": {}, "B": {}, "C": {}},
            "budget": {"totalUsd": 2.0},
        }
        called = []

        def fake_run_cell(tid, arm, r, **_kw):
            called.append((tid, arm, r))
            cdir = res_dir / tid / arm / f"run-{r}"
            cdir.mkdir(parents=True, exist_ok=True)
            (cdir / "record.json").write_text(json.dumps({"cost": {"usd": 1.1}}))
            return {"task": tid, "arm": arm, "run": r}

        with (
            patch.object(driver, "load_suite_config", return_value=cfg),
            patch.object(driver, "load_task", return_value=({"id": "T04-click-short-help"}, self.tmp)),
            patch.object(driver, "runs_root", return_value=self.tmp),
            patch.object(driver, "run_cell", side_effect=fake_run_cell),
        ):
            out = driver.run_campaign("T04", "all", 1, dry_run=False, resume=True, seed=1)

        # A and B already had record.json, so only C runs; after C writes $1.1, total=$2.1 >= $2.0.
        self.assertEqual(called, [("T04-click-short-help", "C", 1)])
        self.assertEqual(len(out), 1)
        self.assertAlmostEqual(driver._total_recorded_usd(res_dir), 2.1, places=6)

        # Next invocation with total already >= totalUsd must run 0 cells.
        called.clear()
        with (
            patch.object(driver, "load_suite_config", return_value=cfg),
            patch.object(driver, "load_task", return_value=({"id": "T04-click-short-help"}, self.tmp)),
            patch.object(driver, "runs_root", return_value=self.tmp),
            patch.object(driver, "run_cell", side_effect=fake_run_cell),
        ):
            out2 = driver.run_campaign("T04", "all", 1, dry_run=False, resume=False, seed=1)
        self.assertEqual(called, [])
        self.assertEqual(out2, [])

    def test_collect_custom_pricing_reprices_hy4flash_free(self):
        cell = self.tmp / "cell-reprice"
        (cell / "plugin-storage").mkdir(parents=True)
        (cell / "verify").mkdir(parents=True)
        (cell / "meta.json").write_text(json.dumps({
            "task": "T04-click-short-help",
            "arm": "B",
            "run": 1,
            "outcome": "completed",
            "models": {"session": "cheap"},
        }))
        (cell / "verify" / "result.json").write_text(json.dumps({"pass": True, "automatedPass": True, "needsRubric": False}))
        (cell / "usage.jsonl").write_text(json.dumps({
            "sid": "s1", "turn": 1, "step": 1, "ts": 1000,
            "provider": "workbuddy", "model": "hy4flash-free", "role": "single",
            "uncachedInput": 100000, "cacheRead": 1000000, "cacheWrite": 0, "output": 10000,
        }) + "\n")

        # Default config/pricing.json prices workbuddy/hy4flash-free at $0.00.
        rec_free = collect_mod.collect(cell)
        self.assertEqual(rec_free["cost"]["usd"], 0.0)

        # Custom pricing file overrides workbuddy/hy4flash-free with paid hy4flash rates without mutating config/pricing.json.
        base_pricing = json.loads((ROOT / "config" / "pricing.json").read_text())
        paid_pricing = json.loads(json.dumps(base_pricing))
        paid_pricing["models"]["workbuddy/hy4flash-free"] = dict(paid_pricing["models"]["hy4flash"])
        custom_path = self.tmp / "paid-pricing.json"
        custom_path.write_text(json.dumps(paid_pricing))

        rec_paid = collect_mod.collect(cell, pricing_path=custom_path)
        expected_usd = round((100000 * 0.07 + 1000000 * 0.003 + 10000 * 0.28) / 1e6, 6)
        self.assertAlmostEqual(rec_paid["cost"]["usd"], expected_usd, places=6)
        self.assertEqual(rec_paid["cost"]["unpriced"], [])
        self.assertNotEqual(rec_paid["pricingSha256"], rec_free["pricingSha256"])

    def test_counterfactual_pure_self_preserves_actual_cost(self):
        from benchlib.collect import _compute_frontier_and_counterfactual
        pricing = {"models": {"openai/gpt-6.2-sol": {"input": 2.0, "cacheRead": 0.1, "cacheWrite": 2.5, "output": 10.0}}}
        cfg = {"models": {"flagship": {"provider": "openai", "model": "gpt-6.2-sol"}}}
        steps = [
            {"sid": "s1", "turn": 1, "step": 1, "ts": 100, "role": "planner", "provider": "openai", "model": "gpt-6.2-sol",
             "uncachedInput": 100, "cacheRead": 0, "cacheWrite": 10000, "output": 300},
            {"sid": "s1", "turn": 1, "step": 2, "ts": 200, "role": "planner", "provider": "openai", "model": "gpt-6.2-sol",
             "uncachedInput": 500, "cacheRead": 9500, "cacheWrite": 0, "output": 200},
        ]
        actual = price_steps(steps, pricing)["usd"]
        f_steps, cf = _compute_frontier_and_counterfactual(steps, pricing, cfg, "C", actual)
        self.assertEqual(f_steps, 2)
        self.assertEqual(cf["formulaVersion"], "0.8.4")
        self.assertAlmostEqual(cf["plannerOnlyUsd"], actual, places=6)
        self.assertAlmostEqual(cf["estSavedUsd"], 0.0, places=6)

    def test_counterfactual_session_grouping_and_verbosity_cap(self):
        from benchlib.collect import _compute_frontier_and_counterfactual
        pricing = {
            "models": {
                "openai/gpt-6.2-sol": {"input": 2.0, "cacheRead": 0.1, "cacheWrite": 2.5, "output": 10.0},
                "workbuddy/hy4flash-free": {"input": 0.0, "cacheRead": 0.0, "cacheWrite": 0.0, "output": 0.0},
            }
        }
        cfg = {"models": {"flagship": {"provider": "openai", "model": "gpt-6.2-sol"}}}
        steps = [
            {"sid": "root", "turn": 1, "step": 1, "ts": 100, "role": "planner", "provider": "openai", "model": "gpt-6.2-sol",
             "uncachedInput": 1000, "cacheRead": 0, "cacheWrite": 9000, "output": 200},
            {"sid": "root", "turn": 1, "step": 2, "ts": 200, "role": "planner", "provider": "openai", "model": "gpt-6.2-sol",
             "uncachedInput": 500, "cacheRead": 9500, "cacheWrite": 0, "output": 200},
            {"sid": "root", "turn": 1, "step": 3, "ts": 300, "role": "planner", "provider": "openai", "model": "gpt-6.2-sol",
             "uncachedInput": 500, "cacheRead": 9500, "cacheWrite": 0, "output": 200},
            {"sid": "w1", "turn": 1, "step": 1, "ts": 400, "role": "executor", "provider": "workbuddy", "model": "hy4flash-free",
             "uncachedInput": 5000, "cacheRead": 5000, "cacheWrite": 0, "output": 1000},
            {"sid": "root", "turn": 1, "step": 4, "ts": 500, "role": "planner", "provider": "openai", "model": "gpt-6.2-sol",
             "uncachedInput": 500, "cacheRead": 9500, "cacheWrite": 0, "output": 200},
        ]
        actual = price_steps(steps, pricing)["usd"]
        f_steps, cf = _compute_frontier_and_counterfactual(steps, pricing, cfg, "C", actual)
        self.assertEqual(f_steps, 4)
        self.assertEqual(cf["executorCfOutputCap"], 300)
        self.assertAlmostEqual(cf["plannerSteadyHitUsed"], 0.95, places=4)
        self.assertAlmostEqual(cf["switchTaxUsd"], 0.0, places=6)

    def test_counterfactual_self_contained_flagship_from_planner_steps(self):
        from benchlib.collect import _compute_frontier_and_counterfactual
        pricing = {
            "models": {
                "openai/gpt-6.2-sol": {"input": 2.0, "cacheRead": 0.1, "cacheWrite": 2.5, "output": 10.0},
                "bailian/qwen4-max": {"input": 1.5, "cacheRead": 0.075, "cacheWrite": 1.875, "output": 4.5},
                "bailian/qwen3.8-flash": {"input": 0.15, "cacheRead": 0.016, "cacheWrite": 0.2, "output": 0.47},
            }
        }
        cfg = {"models": {"flagship": {"provider": "openai", "model": "gpt-6.2-sol"}}}
        steps = [
            {"sid": "s1", "turn": 1, "step": 1, "ts": 100, "role": "planner", "provider": "bailian", "model": "qwen4-max",
             "uncachedInput": 1000, "cacheRead": 9000, "cacheWrite": 0, "output": 200},
            {"sid": "s1", "turn": 1, "step": 2, "ts": 200, "role": "executor", "provider": "bailian", "model": "qwen3.8-flash",
             "uncachedInput": 1000, "cacheRead": 9000, "cacheWrite": 0, "output": 200},
        ]
        actual = price_steps(steps, pricing)["usd"]
        _, cf = _compute_frontier_and_counterfactual(steps, pricing, cfg, "C", actual)
        expected_qwen_only = (1000 * 1.5 + 9000 * 0.075 + 200 * 4.5) * 2 / 1e6
        self.assertAlmostEqual(cf["plannerOnlyUsd"], expected_qwen_only, places=6)

    def test_report_provenance_and_mixed_warning(self):
        from unittest.mock import patch
        from benchlib import report as report_mod

        res_dir = self.tmp / "results"
        for tid in ("T04-click-short-help",):
            for arm, pv, sha in (
                ("A", {"label": "dsh-orchestrator 0.8.2 (eefda97)"}, "hash-old"),
                ("B", {"label": "dsh-orchestrator 0.8.4 (df35ded)"}, "hash-new"),
                ("C", {"label": "dsh-orchestrator 0.8.4 (df35ded)"}, "hash-new"),
            ):
                cdir = res_dir / tid / arm / "run-1"
                cdir.mkdir(parents=True, exist_ok=True)
                (cdir / "record.json").write_text(json.dumps({
                    "task": tid, "track": "core", "arm": arm, "run": 1, "outcome": "completed", "pass": True,
                    "wallSeconds": 10.0, "pricingSha256": sha, "pluginVersion": pv,
                    "resolvedModels": {"flagship": {"provider": "openai", "model": "gpt-6.2-sol"}, "cheap": {"provider": "workbuddy", "model": "hy4flash-free"}},
                    "cost": {"usd": 0.1, "steps": 2, "frontierSteps": 2 if arm != "B" else 0, "maxBilledInput": 1000, "byRole": {}},
                    "pluginCounterfactual": {"plannerOnlyUsd": 0.2, "switchTaxUsd": 0.0, "orchestrationTaxUsd": 0.0} if arm == "C" else None,
                    "orchestration": {"roundTrips": 1, "reworkRounds": 0, "modesUsed": ["inline"], "governance": {"total": 0}} if arm == "C" else None,
                    "sideEffects": {"brokenExistingTests": 0, "touchedProtectedCount": 0},
                    "verify": {"reasons": []},
                }))

        cfg = {"arms": {"A": {}, "B": {}, "C": {}}, "runsPerCell": 1}
        with (
            patch.object(report_mod, "load_suite_config", return_value=cfg),
            patch.object(report_mod, "all_task_ids", side_effect=lambda track=None: ["T04-click-short-help"] if track == "core" else []),
            patch.object(report_mod, "load_task", return_value=({"track": "core", "category": "4.2", "title": "short help"}, self.tmp)),
        ):
            rep = report_mod.build_report(res_dir)
        self.assertTrue(rep["provenance"]["mixedPluginVersions"])
        self.assertTrue(rep["provenance"]["mixedPricing"])
        md = (res_dir / "_report" / "report.md").read_text(encoding="utf-8")
        self.assertIn("WARNING", md)
        self.assertIn("dsh-orchestrator 0.8.4 (df35ded)", md)

    def test_parse_tap_strips_workspace_temp_path(self):
        ws = Path("/private/var/folders/xx/yy/T/bench-verify-T10-abc/ws")
        tap = f"TAP version 13\nnot ok 1 - {ws}/test/response-size.ts:4\nok 2 - response-size › ok\n"
        parsed = parse_tap(tap, workspace=ws)
        self.assertIn("test/response-size.ts:4", parsed)
        self.assertNotIn("/private/var/folders", "\n".join(parsed.keys()))

    def test_audit_transcripts_detects_sibling_peek_and_secret(self):
        cell = self.tmp / "cell-audit"
        tdir = cell / "transcript"
        tdir.mkdir(parents=True)
        fake_key = "sk-" + "1234567890abcdefghijklmnop"
        (tdir / "dsh-events.ndjson").write_text(
            '{"cmd":"cat /tmp/x/runs/results/T10-ky-max-response-size/C/run-1/verify/result.json"}\n'
            f'{{"env":"OPENAI_API_KEY={fake_key}"}}\n',
            encoding="utf-8",
        )
        audit = collect_mod.audit_transcripts(cell, task_id="T10-ky-max-response-size", arm="B")
        self.assertTrue(audit["leakageSuspected"])
        self.assertGreaterEqual(audit["secretLeakCount"], 1)

    def test_detect_harness_error_classifications(self):
        from benchlib.driver import _detect_harness_error
        p_ok = self.tmp / "ok.ndjson"
        p_ok.write_text('{"type":"final","status":"completed"}\n', encoding="utf-8")
        self.assertIsNone(_detect_harness_error(0, p_ok))

        p_429 = self.tmp / "429.ndjson"
        p_429.write_text('{"type":"error","message":"HTTP 429 Too Many Requests"}\n', encoding="utf-8")
        self.assertIn("429", _detect_harness_error(0, p_429))
        self.assertIn("exited with code 1", _detect_harness_error(1, p_ok))

    def test_provider_scoped_env_filtering(self):
        from unittest.mock import patch
        from benchlib.driver import build_dsh_env
        fake_keys = {
            "OPENAI_API_KEY": "sk-openai-test",
            "ANTHROPIC_API_KEY": "sk-ant-test",
            "DASHSCOPE_API_KEY": "sk-dash-test",
        }
        with patch("benchlib.driver.load_api_keys", return_value=fake_keys), patch.dict(os.environ, {}, clear=True):
            env_openai = build_dsh_env(providers={"openai"})
            self.assertEqual(env_openai.get("OPENAI_API_KEY"), "sk-openai-test")
            self.assertNotIn("ANTHROPIC_API_KEY", env_openai)
            self.assertNotIn("DASHSCOPE_API_KEY", env_openai)

    def test_campaign_frozen_manifest_refuses_drift_and_moves_aborted(self):
        from unittest.mock import patch
        from benchlib.common import BenchError
        from benchlib import driver

        cfg = {
            "runsPerCell": 1,
            "models": {"flagship": {"provider": "openai", "model": "gpt-6.2-sol"}, "cheap": {"provider": "workbuddy", "model": "hy4flash-free"}},
            "arms": {"C": {"dshSessionModel": "flagship", "pluginGlobalConfig": {}}},
            "budget": {"totalUsd": 10.0},
        }
        res_dir = self.tmp / "campaigns" / "camp1" / "results"
        # Incomplete run-1 (no record.json) + harness_error run-2
        (res_dir / "T04-click-short-help" / "C" / "run-1").mkdir(parents=True)
        r2 = res_dir / "T04-click-short-help" / "C" / "run-2"
        r2.mkdir(parents=True)
        (r2 / "record.json").write_text(json.dumps({"outcome": "harness_error", "cost": {"usd": 0.0}}))

        called = []

        def fake_run_cell(tid, arm, r, **_kw):
            called.append((tid, arm, r))
            return {"task": tid, "arm": arm, "run": r}

        with (
            patch.object(driver, "load_suite_config", return_value=cfg),
            patch.object(driver, "load_task", return_value=({"id": "T04-click-short-help"}, self.tmp)),
            patch.object(driver, "runs_root", return_value=self.tmp),
            patch.object(driver, "_prepare_campaign_manifest", return_value=None),
            patch.object(driver, "run_cell", side_effect=fake_run_cell),
        ):
            driver.run_campaign("T04", "C", None, campaign="camp1", resume=True, seed=1)

        self.assertEqual(called, [("T04-click-short-help", "C", 3)])
        self.assertTrue(any((res_dir / "_aborted").glob("T04-click-short-help__C__run-1__*")))

        # Verify manifest drift guard refuses resume when suite.json SHA differs
        croot = self.tmp / "campaigns" / "camp-drift"
        croot.mkdir(parents=True)
        (croot / "campaign.json").write_text(json.dumps({
            "suiteConfigSha256": "old-sha",
            "pricingSha256": "p-sha",
            "pluginVersion": {"label": "dsh-orchestrator 0.8.5"},
        }))
        with (
            patch.object(driver, "runs_root", return_value=self.tmp),
            patch.object(driver, "sha256_file", return_value="new-sha"),
            patch.object(driver, "load_pricing", return_value=({}, "p-sha")),
            patch.object(driver, "detect_plugin_version", return_value={"label": "dsh-orchestrator 0.8.5"}),
        ):
            with self.assertRaises(BenchError):
                driver._prepare_campaign_manifest("camp-drift", cfg, "headless")

    def test_report_cost_per_pass_and_harness_error_exclusion(self):
        from unittest.mock import patch
        from benchlib import report as report_mod

        res_dir = self.tmp / "results-he"
        for arm, idx, outcome, passed, usd in (
            ("A", 1, "completed", True, 0.50),
            ("B", 1, "harness_error", None, 0.01),
            ("B", 2, "completed", True, 0.05),
            ("C", 1, "completed", True, 0.25),
        ):
            cdir = res_dir / "T04-click-short-help" / arm / f"run-{idx}"
            cdir.mkdir(parents=True, exist_ok=True)
            (cdir / "record.json").write_text(json.dumps({
                "task": "T04-click-short-help", "track": "core", "arm": arm, "run": idx,
                "outcome": outcome, "pass": passed, "wallSeconds": 5.0,
                "pricingSha256": "same-sha", "pluginVersion": {"label": "dsh-orchestrator 0.8.5"},
                "cost": {"usd": usd, "steps": 2, "frontierSteps": 2 if arm != "B" else 0, "maxBilledInput": 1000, "byRole": {}},
                "sideEffects": {"brokenExistingTests": 0, "touchedProtectedCount": 0},
                "verify": {"reasons": []},
                "audit": {"leakageSuspected": arm == "C", "secretLeakCount": 0},
            }))

        cfg = {"arms": {"A": {}, "B": {}, "C": {}}, "runsPerCell": 1}
        with (
            patch.object(report_mod, "load_suite_config", return_value=cfg),
            patch.object(report_mod, "all_task_ids", side_effect=lambda track=None: ["T04-click-short-help"] if track == "core" else []),
            patch.object(report_mod, "load_task", return_value=({"track": "core", "category": "4.2", "title": "short help"}, self.tmp)),
        ):
            rep = report_mod.build_report(res_dir)
        self.assertEqual(rep["summary"]["B"]["harnessErrors"], 1)
        self.assertAlmostEqual(rep["summary"]["B"]["totalMeanUsd"], 0.05, places=6)
        self.assertAlmostEqual(rep["summary"]["B"]["costPerPassUsd"], 0.05, places=4)
        md = (res_dir / "_report" / "report.md").read_text(encoding="utf-8")
        self.assertIn("$/pass", md)
        self.assertIn("leakage", md)

    def test_config_overlay_merge_manifest_drift_and_committed_campaigns(self):
        from unittest.mock import patch
        from benchlib import common, driver
        from benchlib.cost import load_pricing, resolve_rate

        ov = self.tmp / "overlay.json"
        ov.write_text(json.dumps({
            "models": {"flagship": {"provider": "openai-codex", "model": "gpt-6-astra"}},
            "budget": {"perTaskUsd": 20.0},
        }))
        merged = common.load_suite_config(ov)
        self.assertEqual(merged["models"]["flagship"]["model"], "gpt-6-astra")
        self.assertIn("cheap", merged["models"])
        self.assertEqual(merged["budget"]["perTaskUsd"], 20.0)
        self.assertIn("C", merged["arms"])

        sha1 = common.suite_config_sha256(merged, ov)
        ov.write_text(json.dumps({
            "models": {"flagship": {"provider": "openai-codex", "model": "gpt-6-astra"}},
            "budget": {"perTaskUsd": 25.0},
        }))
        merged2 = common.load_suite_config(ov)
        self.assertNotEqual(sha1, common.suite_config_sha256(merged2, ov))

        with (
            patch.object(driver, "runs_root", return_value=self.tmp),
            patch.object(driver, "load_pricing", return_value=({}, "p-sha")),
            patch.object(driver, "detect_plugin_version", return_value={"label": "dsh-orchestrator 0.8.6"}),
        ):
            driver._prepare_campaign_manifest("camp-ov", merged, "headless", config_path=ov)
            frozen = json.loads((self.tmp / "campaigns" / "camp-ov" / "frozen-suite.json").read_text())
            self.assertEqual(frozen["budget"]["perTaskUsd"], 20.0)
            with self.assertRaises(common.BenchError):
                driver._prepare_campaign_manifest("camp-ov", merged2, "headless", config_path=ov)

        pricing, _ = load_pricing()
        camp_files = sorted((common.CONFIG_DIR / "campaigns").glob("*.json"))
        self.assertGreaterEqual(len(camp_files), 4)
        for cf in camp_files:
            cfg = common.load_suite_config(cf)
            for role in ("flagship", "cheap"):
                m = cfg["models"][role]
                self.assertIsNotNone(resolve_rate(pricing, m), f"Missing pricing for {m} in {cf.name}")
            self.assertTrue({"A", "B", "C"}.issubset(cfg["arms"].keys()))

    def test_arm_subset_parsing_and_reuse_arm_report(self):
        import csv
        from unittest.mock import patch
        from benchlib import common, driver, report as report_mod

        self.assertEqual(driver._parse_arm_arg("A,C", ["A", "B", "C"]), ["A", "C"])
        self.assertEqual(driver._parse_arm_arg("all", ["A", "B", "C"]), ["A", "B", "C"])
        with self.assertRaises(common.BenchError):
            driver._parse_arm_arg("A,Z", ["A", "B", "C"])

        def _make_rec(task, arm, passed, usd, cheap_model="gpt-6-luna"):
            return {
                "task": task, "track": "core", "arm": arm, "run": 1,
                "outcome": "completed", "pass": passed, "wallSeconds": 5.0,
                "pricingSha256": "same-sha", "pluginVersion": {"label": "dsh-orchestrator 0.8.6 (deeeb1e)"},
                "resolvedModels": {
                    "flagship": {"provider": "openai-codex", "model": "gpt-6.2-astra"},
                    "cheap": {"provider": "openai-codex", "model": cheap_model},
                },
                "cost": {"usd": usd, "steps": 2, "frontierSteps": 2 if arm != "B" else 0, "maxBilledInput": 1000, "byRole": {}},
                "sideEffects": {"brokenExistingTests": 0, "touchedProtectedCount": 0},
                "verify": {"reasons": []},
                "audit": {"leakageSuspected": False, "secretLeakCount": 0},
            }

        tgt_camp = self.tmp / "campaigns" / "tgt-camp"
        src_camp = self.tmp / "campaigns" / "src-camp"
        tgt_res = tgt_camp / "results"
        src_res = src_camp / "results"
        for d in (tgt_camp, src_camp):
            d.mkdir(parents=True, exist_ok=True)

        (tgt_camp / "campaign.json").write_text(json.dumps({
            "pluginVersion": {"label": "dsh-orchestrator 0.8.6 (deeeb1e)"},
            "pricingSha256": "same-sha",
            "resolvedModels": {"flagship": {"provider": "openai-codex", "model": "gpt-6.2-astra"}, "cheap": {"provider": "openai-codex", "model": "gpt-6-luna"}},
        }))
        (tgt_camp / "frozen-suite.json").write_text(json.dumps({"timeouts": {"perTaskMinutes": 25}, "budget": {"perTaskUsd": 15.0}}))
        (src_camp / "campaign.json").write_text(json.dumps({
            "pluginVersion": {"label": "dsh-orchestrator 0.8.6 (deeeb1e)"},
            "pricingSha256": "same-sha",
            "resolvedModels": {"flagship": {"provider": "openai-codex", "model": "gpt-6.2-sol"}, "cheap": {"provider": "openai-codex", "model": "gpt-6-luna"}},
        }))
        (src_camp / "frozen-suite.json").write_text(json.dumps({"timeouts": {"perTaskMinutes": 25}, "budget": {"perTaskUsd": 4.0}}))

        for arm, passed, usd, root_res in (
            ("A", True, 2.00, tgt_res),
            ("B", False, 0.05, src_res),
            ("C", True, 0.80, tgt_res),
        ):
            cdir = root_res / "T04-click-short-help" / arm / "run-1"
            cdir.mkdir(parents=True, exist_ok=True)
            (cdir / "record.json").write_text(json.dumps(_make_rec("T04-click-short-help", arm, passed, usd)))

        cfg = {"arms": {"A": {}, "B": {}, "C": {}}, "runsPerCell": 1}
        with (
            patch.object(report_mod, "runs_root", return_value=self.tmp),
            patch.object(report_mod, "load_suite_config", return_value=cfg),
            patch.object(report_mod, "all_task_ids", side_effect=lambda track=None: ["T04-click-short-help"] if track == "core" else []),
            patch.object(report_mod, "load_task", return_value=({"track": "core", "category": "4.2", "title": "short help"}, self.tmp)),
        ):
            rep = report_mod.build_report(tgt_res, reuse_arms={"B": "src-camp"})

        self.assertEqual(rep["summary"]["A"]["passRate"], 1.0)
        self.assertEqual(rep["summary"]["B"]["passRate"], 0.0)
        self.assertEqual(rep["summary"]["C"]["passRate"], 1.0)
        self.assertEqual(rep["provenance"]["reusedArms"]["B"]["sourceCampaign"], "src-camp")
        md = (tgt_res / "_report" / "report.md").read_text(encoding="utf-8")
        self.assertIn("Reused baseline arm (not a contemporaneous independent rerun)", md)
        self.assertIn("budgetCapUsd differs", md)
        with open(tgt_res / "_report" / "runs.csv", encoding="utf-8") as fh:
            csv_rows = {row["arm"]: row["reusedFrom"] for row in csv.DictReader(fh)}
        self.assertEqual(csv_rows, {"A": "", "B": "src-camp", "C": ""})

        # Mismatched reused arm model must be rejected
        (src_camp / "campaign.json").write_text(json.dumps({
            "resolvedModels": {"flagship": {"provider": "openai-codex", "model": "gpt-6.2-sol"}, "cheap": {"provider": "workbuddy", "model": "deepseek-v4.1-flash"}},
        }))
        with (
            patch.object(report_mod, "runs_root", return_value=self.tmp),
            patch.object(report_mod, "load_suite_config", return_value=cfg),
        ):
            with self.assertRaises(common.BenchError):
                report_mod.build_report(tgt_res, reuse_arms={"B": "src-camp"})


class EscalationAndPublicGateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="bench-esc-"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_select_public_suites_excludes_hidden_and_acceptance(self):
        from benchlib import verify as verify_mod
        task = {
            "hiddenFiles": {"tests/bench_acceptance/test_x.py": "hidden/test_x.py"},
            "suites": [
                {"id": "original-tests", "applyHidden": False, "cmd": "pytest tests"},
                {"id": "acceptance", "applyHidden": False, "cmd": "pytest tests/bench_acceptance"},
                {"id": "upstream-tests", "applyHidden": True, "cmd": "pytest tests"},
            ],
        }
        selected = verify_mod._select_public_suites(task)
        self.assertEqual([s["id"] for s in selected], ["original-tests"])

    def test_public_gate_fails_on_no_changes_and_restores_protected(self):
        from unittest.mock import patch
        from benchlib import verify as verify_mod
        golden = self.tmp / "golden"
        ws = self.tmp / "ws"
        outdir = self.tmp / "gate"
        (golden / "tests").mkdir(parents=True)
        (golden / "src.py").write_text("x = 1\n", encoding="utf-8")
        (golden / "tests" / "test_ok.py").write_text("assert True\n", encoding="utf-8")
        shutil.copytree(golden, ws)
        task = {
            "id": "T-GATE",
            "protectedPaths": ["tests"],
            "suites": [{"id": "unit", "cmd": "python3 tests/test_ok.py"}],
        }
        with (
            patch.object(verify_mod, "load_task", return_value=(task, self.tmp)),
            patch.object(verify_mod, "load_suite_config", return_value={"escalation": {"publicGateTimeoutMinutes": 1}}),
        ):
            res_empty = verify_mod.run_public_gate("T-GATE", ws, outdir / "empty", golden=golden)
            self.assertFalse(res_empty["pass"])
            self.assertIn("no workspace changes", res_empty["reasons"])

            (ws / "src.py").write_text("x = 2\n", encoding="utf-8")
            (ws / "tests" / "test_ok.py").write_text("assert False\n", encoding="utf-8")
            res_restored = verify_mod.run_public_gate("T-GATE", ws, outdir / "restored", golden=golden)
            self.assertTrue(res_restored["pass"])

    def test_collect_and_report_with_escalation_and_all_attempt_cost(self):
        from unittest.mock import patch
        from benchlib import collect as collect_mod, common, report as report_mod
        res_dir = self.tmp / "results"
        cell = res_dir / "T04-click-short-help" / "D2" / "run-1"
        (cell / "verify").mkdir(parents=True)
        (cell / "stage1-verify").mkdir(parents=True)
        common.write_json(cell / "meta.json", {
            "task": "T04-click-short-help",
            "arm": "D2",
            "run": 1,
            "outcome": "completed",
            "wallSeconds": 120.0,
            "escalation": {
                "strategy": "escalate_patch",
                "escalated": True,
                "stage1Outcome": "completed",
                "stage1CostUsd": 0.05,
                "stage1WallSeconds": 50.0,
                "publicGatePass": False,
                "publicGateReasons": ["public suite 'unit' failed"],
                "publicGateWallSeconds": 5.0,
                "stage2Outcome": "completed",
                "stage2CostUsd": 0.20,
                "stage2WallSeconds": 65.0,
            },
        })
        (cell / "usage.jsonl").write_text(
            json.dumps({"sid": "s1", "turn": 1, "step": 1, "provider": "openai-codex", "model": "gpt-6-luna", "role": "single", "uncachedInput": 1000, "cacheRead": 0, "cacheWrite": 0, "output": 100, "ts": 1}) + "\n"
            + json.dumps({"sid": "s2", "turn": 1, "step": 1, "provider": "openai-codex", "model": "gpt-6.2-sol", "role": "single", "uncachedInput": 1000, "cacheRead": 0, "cacheWrite": 0, "output": 100, "ts": 2}) + "\n",
            encoding="utf-8",
        )
        common.write_json(cell / "verify" / "result.json", {"automatedPass": True, "pass": True, "reasons": [], "changes": {"added": 0, "removed": 0, "modified": 1}})
        common.write_json(cell / "stage1-verify" / "result.json", {"automatedPass": False, "pass": False, "reasons": ["1 f2p failed"]})

        cfg = {
            "models": {
                "flagship": {"provider": "openai-codex", "model": "gpt-6.2-sol"},
                "cheap": {"provider": "openai-codex", "model": "gpt-6-luna"},
            },
            "arms": {"A": {"dshSessionModel": "flagship"}, "B": {"dshSessionModel": "cheap"}, "C": {"orchestrated": True}, "D2": {"strategy": "escalate_patch"}},
            "runsPerCell": 1,
        }
        rec = collect_mod.collect(cell, config=cfg)
        self.assertTrue(rec["escalation"]["rescued"])
        self.assertEqual(rec["cost"]["frontierSteps"], 1)

        with (
            patch.object(report_mod, "load_suite_config", return_value=cfg),
            patch.object(report_mod, "all_task_ids", side_effect=lambda track=None: ["T04-click-short-help"] if track == "core" else []),
            patch.object(report_mod, "load_task", return_value=({"id": "T04-click-short-help", "track": "core", "category": "4.2", "title": "t"}, self.tmp)),
        ):
            rep = report_mod.build_report(res_dir)
        self.assertEqual(rep["summary"]["D2"]["rescuedRuns"], 1)
        self.assertEqual(rep["summary"]["D2"]["escalationRate"], 1.0)
        self.assertEqual(rep["summary"]["D2"]["p50WallSeconds"], 120.0)

    def test_t09_public_gate_includes_original_tests_and_rejects_corrupt_results(self):
        from unittest.mock import patch
        from benchlib import common, verify as verify_mod
        t09, _ = common.load_task("T09-click-param-name-deprecation")
        selected = verify_mod._select_public_suites(t09)
        self.assertEqual([s["id"] for s in selected], ["original-tests"])

        golden = self.tmp / "g2"
        ws = self.tmp / "w2"
        (golden / "src").mkdir(parents=True)
        (golden / "src" / "a.js").write_text("1", encoding="utf-8")
        shutil.copytree(golden, ws)
        (ws / "src" / "a.js").write_text("2", encoding="utf-8")

        task_corrupt = {
            "id": "T-CORRUPT",
            "suites": [{"id": "jest", "kind": "jest", "cmd": "echo '{not-json' > \"$RESULT_FILE\""}],
        }
        with (
            patch.object(verify_mod, "load_task", return_value=(task_corrupt, self.tmp)),
            patch.object(verify_mod, "load_suite_config", return_value={"escalation": {"publicGateTimeoutMinutes": 1}}),
        ):
            res = verify_mod.run_public_gate("T-CORRUPT", ws, self.tmp / "gate-corrupt", golden=golden)
        self.assertFalse(res["pass"])
        self.assertEqual(res["verdict"], "indeterminate")

    def test_cumulative_gate_deadline_across_four_suites(self):
        from unittest.mock import patch
        from benchlib import verify as verify_mod
        golden = self.tmp / "g3"
        ws = self.tmp / "w3"
        golden.mkdir()
        (golden / "a.txt").write_text("1", encoding="utf-8")
        shutil.copytree(golden, ws)
        (ws / "a.txt").write_text("2", encoding="utf-8")

        task_4 = {
            "id": "T-4SUITES",
            "suites": [{"id": f"s{i}", "cmd": "true", "timeoutSeconds": 600} for i in range(4)],
        }
        seen_timeouts = []
        fake_now = [1000.0]

        def fake_monotonic():
            return fake_now[0]

        def fake_run(cmd, cwd=None, env=None, shell=False, timeout=None):
            seen_timeouts.append(round(timeout, 1))
            fake_now[0] += 250.0  # each suite consumes 250s out of 600s cumulative gate budget
            return type("P", (), {"returncode": 0, "stdout": ""})()

        with (
            patch.object(verify_mod, "load_task", return_value=(task_4, self.tmp)),
            patch.object(verify_mod, "load_suite_config", return_value={"escalation": {"publicGateTimeoutMinutes": 10}}),
            patch.object(verify_mod.time, "monotonic", side_effect=fake_monotonic),
            patch.object(verify_mod, "run", side_effect=fake_run),
        ):
            res = verify_mod.run_public_gate("T-4SUITES", ws, self.tmp / "gate-4", golden=golden)
        self.assertEqual(seen_timeouts, [600.0, 350.0, 100.0])
        self.assertFalse(res["pass"])
        self.assertEqual(res["verdict"], "indeterminate")

    def test_paired_d2_refuses_incomplete_d1_and_deduplicates_actual_spend(self):
        from benchlib import common, driver as driver_mod
        res_dir = self.tmp / "results-pair"
        d1_cell = res_dir / "T03-commander-parse-state" / "D1" / "run-1"
        d1_cell.mkdir(parents=True)
        common.write_json(d1_cell / "meta.json", {
            "task": "T03-commander-parse-state",
            "arm": "D1",
            "run": 1,
            "status": "running",
            "escalation": {"pairId": "T03-commander-parse-state__rep-1"},
        })
        cfg = {"arms": {"D1": {"strategy": "escalate_clean"}, "D2": {"strategy": "escalate_patch"}}}
        with self.assertRaises(common.BenchError):
            driver_mod._try_reuse_paired_stage1(
                arm="D2",
                paired_mode=True,
                results_dir=res_dir,
                task_id="T03-commander-parse-state",
                pair_id="T03-commander-parse-state__rep-1",
                cell=res_dir / "T03-commander-parse-state" / "D2" / "run-1",
                s1_ws_dst=self.tmp / "s1ws",
            )

        # Verify actual spend ledger deduplicates shared Stage 1
        d1_rec = {"cost": {"usd": 1.50}, "escalation": {"stage1CostUsd": 0.40}}
        d2_rec = {"cost": {"usd": 1.20}, "escalation": {"stage1CostUsd": 0.40, "stage1ReusedFrom": "D1/run-1"}}
        common.write_json(d1_cell / "record.json", d1_rec)
        d2_cell = res_dir / "T03-commander-parse-state" / "D2" / "run-1"
        d2_cell.mkdir(parents=True)
        common.write_json(d2_cell / "record.json", d2_rec)
        self.assertEqual(driver_mod._total_recorded_usd(res_dir), 2.30)

    def test_handoff_prefix_symmetry_for_d1_and_d2(self):
        from benchlib import driver as driver_mod
        g = self.tmp / "g_sym"
        w = self.tmp / "w_sym"
        g.mkdir()
        (g / "a.js").write_text("a = 1\n", encoding="utf-8")
        shutil.copytree(g, w)
        (w / "a.js").write_text("a = 2\n", encoding="utf-8")
        gate = {"verdict": "fail", "reasons": ["public suite 'jest' failed (exit=1, fail=2)"], "suites": [{"id": "jest", "pass": False, "exitCode": 1}]}
        p_d1 = driver_mod._build_escalation_handoff_prefix(g, w, gate, "timeout", include_patch=False)
        p_d2 = driver_mod._build_escalation_handoff_prefix(g, w, gate, "timeout", include_patch=True)
        self.assertIn("stop reason: timeout", p_d1)
        self.assertIn("public suite 'jest' failed", p_d1)
        self.assertNotIn("```diff", p_d1)
        self.assertIn("stop reason: timeout", p_d2)
        self.assertIn("public suite 'jest' failed", p_d2)
        self.assertIn("```diff", p_d2)


if __name__ == "__main__":
    unittest.main()
