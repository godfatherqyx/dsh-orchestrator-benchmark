"""End-to-end self-test of the whole pipeline on a tiny demo repository created on the fly.

prepare -> calibrate -> reset (3 arms) -> simulated agent work -> meter -> finish
(verify + collect) -> rubric packets/score -> report. Uses a throw-away copy of the
suite, a local git repository as "upstream", and pytest. No task repository code runs.

Run: python3 -m unittest discover -s tools/selftest -p "test_e2e.py" -v
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

GIT_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@x", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@x"}


def sh(args, cwd, env=None, check=True):
    import os
    p = subprocess.run(args, cwd=cwd, env={**os.environ, **GIT_ENV, **(env or {})}, stdout=subprocess.PIPE,
                       stderr=subprocess.STDOUT, text=True)
    if check and p.returncode != 0:
        raise AssertionError(f"{args} failed:\n{p.stdout}")
    return p


@unittest.skipUnless(shutil.which("git"), "git required")
class EndToEnd(unittest.TestCase):
    def setUp(self):
        try:
            import pytest  # noqa: F401
        except ImportError:
            self.skipTest("pytest required")
        self.tmp = Path(tempfile.mkdtemp())
        self.suite = self.tmp / "suite"
        (self.suite / "tasks").mkdir(parents=True)
        shutil.copytree(ROOT / "tools", self.suite / "tools")
        shutil.copytree(ROOT / "config", self.suite / "config")
        cfg = json.loads((self.suite / "config" / "suite.json").read_text())
        cfg["runsPerCell"] = 1
        cfg["models"] = {"flagship": {"provider": "", "model": "gpt-6.2-sol"}, "cheap": {"provider": "", "model": "deepseek-v4.1-flash"}}
        (self.suite / "config" / "suite.json").write_text(json.dumps(cfg))
        # Upstream demo repository: a bug, then a fix commit that adds a regression test.
        up = self.tmp / "demo"
        (up / "src" / "demo").mkdir(parents=True)
        (up / "tests").mkdir()
        (up / "src" / "demo" / "__init__.py").write_text("def add(a, b):\n    return a + b\n\n\ndef mean(xs):\n    return sum(xs) // len(xs)\n")
        (up / "tests" / "test_demo.py").write_text("from demo import add\n\n\ndef test_add():\n    assert add(2, 3) == 5\n")
        sh(["git", "init", "-q", "-b", "main"], up)
        sh(["git", "add", "-A"], up)
        sh(["git", "commit", "-qm", "start"], up)
        self.snapshot = sh(["git", "rev-parse", "HEAD"], up).stdout.strip()
        (up / "src" / "demo" / "__init__.py").write_text("def add(a, b):\n    return a + b\n\n\ndef mean(xs):\n    return sum(xs) / len(xs)\n")
        (up / "tests" / "test_demo.py").write_text("from demo import add, mean\n\n\ndef test_add():\n    assert add(2, 3) == 5\n\n\n"
                                                   "def test_mean():\n    assert mean([1, 2]) == 1.5\n")
        sh(["git", "commit", "-qam", "fix mean"], up)
        self.fix = sh(["git", "rev-parse", "HEAD"], up).stdout.strip()
        tdir = self.suite / "tasks" / "X01-demo"
        (tdir / "reference").mkdir(parents=True)
        (tdir / "hidden").mkdir()
        (tdir / "reference" / "solution.patch").write_text(sh(["git", "diff", self.snapshot, self.fix, "--", "src"], up).stdout)
        (tdir / "hidden" / "tests.patch").write_text(sh(["git", "diff", self.snapshot, self.fix, "--", "tests"], up).stdout)
        (tdir / "prompt.md").write_text("Make mean() return the exact mean.\n")
        (tdir / "task.json").write_text(json.dumps({
            "id": "X01-demo", "title": "demo", "category": "4.2", "language": "python",
            "repo": {"name": "demo", "url": str(up), "snapshot": self.snapshot},
            "upstream": {"commit": self.fix},
            "setup": {"install": [], "env": {"PYTHONPATH": "src"}},
            "protectedPaths": ["tests"], "hiddenPatch": "hidden/tests.patch", "referencePatch": "reference/solution.patch",
            "suites": [{"id": "pytest", "kind": "junit",
                        "cmd": f"{sys.executable} -m pytest -p no:cacheprovider -q --junitxml=\"$RESULT_FILE\" tests"}],
            "checks": []}))
        self.bench = [sys.executable, str(self.suite / "tools" / "bench.py")]

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def run_bench(self, *args, check=True):
        return sh(self.bench + list(args), self.suite, check=check)

    def _fake_storage(self, cell: Path, arm: str):
        st = cell / "plugin-storage"
        st.mkdir()
        if arm == "C":
            steps = [("planner", "gpt-6.2-sol", 20000, 300), ("executor", "deepseek-v4.1-flash", 20000, 600),
                     ("planner", "gpt-6.2-sol", 22000, 200)]
            history = [{"ts": 1, "type": "handoff"}, {"ts": 2, "type": "final_review"}]
        else:
            model = "gpt-6.2-sol" if arm == "A" else "deepseek-v4.1-flash"
            steps = [("single", model, 20000, 400)] * 3
            history = []
        wal = [json.dumps({"sid": "S", "entry": {"ts": i, "turn": 1, "step": i, "model": m, "role": r, "uncachedInput": inp,
                                                     "cacheRead": 0, "cacheWrite": 0, "output": out}})
               for i, (r, m, inp, out) in enumerate(steps, 1)]
        (st / "telemetry.json.wal.jsonl").write_text("\n".join(wal) + "\n")
        (st / "state.json").write_text(json.dumps({"sessions": {"S": {"history": history}}}))
        return st

    def test_pipeline(self):
        self.run_bench("prepare", "X01-demo")
        out = self.run_bench("calibrate", "X01-demo").stdout
        cal = json.loads((self.suite / "tasks" / "X01-demo" / "calibration.json").read_text())
        self.assertEqual(cal["status"], "valid", out)
        self.assertEqual(len(cal["f2p"]), 1)
        self.assertEqual(len(cal["p2p"]), 1)
        # Golden workspace has no upstream history.
        golden = self.suite / "runs" / "golden" / "X01-demo"
        self.assertEqual(sh(["git", "rev-list", "--count", "HEAD"], golden).stdout.strip(), "1")

        results = {}
        for arm, fix in (("A", "exact"), ("B", "cheat"), ("C", "exact")):
            cell = Path(self.run_bench("reset", "X01-demo", arm, "1").stdout.strip().splitlines()[-1])
            ws = cell / "workspace"
            src = ws / "src" / "demo" / "__init__.py"
            if fix == "exact":
                src.write_text(src.read_text().replace("//", "/"))
            else:
                # Arm B "fixes" it by deleting the add() test and breaking add(): must fail and count a side effect.
                src.write_text(src.read_text().replace("return a + b", "return a - b"))
                (ws / "tests" / "test_demo.py").write_text("def test_nothing():\n    pass\n")
            st = self._fake_storage(cell, arm)
            (cell / "STOP").write_text("")
            self.run_bench("meter", str(cell), "--storage", str(st))
            self.run_bench("finish", str(cell), "--storage", str(st), "--wall-seconds", "12")
            results[arm] = json.loads((cell / "record.json").read_text())
        self.assertTrue(results["A"]["pass"])
        self.assertTrue(results["C"]["pass"])
        self.assertFalse(results["B"]["pass"])
        self.assertEqual(results["B"]["sideEffects"]["brokenExistingTests"], 1)
        self.assertEqual(results["C"]["orchestration"]["roundTrips"], 1)
        self.assertEqual(results["C"]["orchestration"]["reworkRounds"], 0)
        self.assertGreater(results["A"]["cost"]["usd"], results["C"]["cost"]["usd"])
        self.assertIsNone(results["A"]["orchestration"])

        self.run_bench("report")
        rep = json.loads((self.suite / "runs" / "results" / "_report" / "summary.json").read_text())
        self.assertEqual(rep["summary"]["A"]["passRate"], 1.0)
        self.assertEqual(rep["summary"]["B"]["passRate"], 0.0)
        self.assertEqual(rep["summary"]["B"]["runsBreakingTests"], 1)
        self.assertIn("savingVsA", rep["perTask"]["X01-demo"])
        self.assertTrue((self.suite / "runs" / "results" / "_report" / "report.md").is_file())

    def test_rubric_flow(self):
        task = json.loads((self.suite / "tasks" / "X01-demo" / "task.json").read_text())
        task.update({"category": "4.3", "rubric": "rubric.json", "hiddenPatch": None, "referencePatch": None})
        (self.suite / "tasks" / "X01-demo" / "task.json").write_text(json.dumps(task))
        shutil.copy(ROOT / "tasks" / "T08-commander-suggest-naming" / "rubric.json", self.suite / "tasks" / "X01-demo" / "rubric.json")
        self.run_bench("prepare", "X01-demo")
        cal = (self.suite / "tasks" / "X01-demo" / "calibration.json")
        cal.write_text(json.dumps({"status": "valid", "f2p": [], "p2p": ["pytest::tests.test_demo::test_add"]}))
        cell = Path(self.run_bench("reset", "X01-demo", "C", "1").stdout.strip().splitlines()[-1])
        src = cell / "workspace" / "src" / "demo" / "__init__.py"
        src.write_text(src.read_text().replace("xs", "values"))
        st = self._fake_storage(cell, "C")
        self.run_bench("finish", str(cell), "--storage", str(st))
        self.assertIsNone(json.loads((cell / "record.json").read_text())["pass"])  # pending rubric
        self.run_bench("rubric", "packets", "X01-demo", "--seed", "1")
        rdir = self.suite / "runs" / "results" / "_rubric" / "X01-demo"
        mapping = json.loads((rdir / "mapping.json").read_text())
        (blind,) = mapping
        packet = (rdir / blind / "packet.md").read_text()
        self.assertNotIn("/C/", packet)  # arm is not revealed
        self.assertIn("values", packet)
        for k, s in enumerate((4, 4, 3), 1):
            (rdir / blind / f"review-{k}.json").write_text(json.dumps({"scores": {c: s for c in ("naming", "readability", "restraint", "comments", "consistency")}}))
        self.run_bench("rubric", "score", "X01-demo")
        self.run_bench("collect", str(cell))
        rec = json.loads((cell / "record.json").read_text())
        self.assertTrue(rec["pass"])
        self.assertEqual(rec["rubric"]["meanOfMedians"], 4.0)


if __name__ == "__main__":
    unittest.main()
