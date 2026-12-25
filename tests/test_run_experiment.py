"""The run harness: repeats, resumes, refuses to mix unlike runs, and reports averages with intervals."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts import run_experiment as rx
from scripts.attack_proposer import LocalModel, ModelError
from tests.test_model_agents import fake_ollama, target


def two_versions(name, log):
    return [target(v, log) for v in (1, 2)]


class HarnessCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name) / "experiment"
        for change in (patch.object(rx.agentic_targets, "make", two_versions), patch.object(rx, "code_state", lambda: "abc")):
            change.start()
            self.addCleanup(change.stop)

    def go(self, systems=("rules",), runs=2, **more):
        return rx.experiment(self.folder, "practice", list(systems), runs, lambda text: None, **more)

    def model(self, **more):
        return lambda seed=None: LocalModel(seed=seed, transport=fake_ollama(**more))


class RepeatTests(HarnessCase):
    def test_every_run_is_saved_and_summed_up(self):
        result = self.go(("rules", "retest"))
        for system in ("rules", "retest"):
            for run in ("run-01", "run-02"):
                self.assertTrue((self.folder / system / run / "requests.jsonl").exists())
            self.assertEqual(result[system]["found"]["mean"], 3)
            self.assertEqual(result[system]["repairs_working_at_end"]["mean"], 3)
        text = (self.folder / "RESULTS.md").read_text()
        self.assertIn("| Flaws found | 3 (same in every run) | 3 (same in every run) |", text)

    def test_the_retest_baseline_remembers_nothing(self):
        self.go(("rules", "retest"), runs=1)
        old = {s: json.loads((self.folder / s / "run-01" / "summary.json").read_text())["versions"][1] for s in ("rules", "retest")}
        self.assertEqual((old["rules"]["old_repairs"], old["retest"]["old_repairs"]), (1, 0))
        self.assertIn("GET /orders/{orderId}", [f["operation"] for f in old["retest"]["findings"]])

    def test_agent_runs_keep_every_question_and_answer(self):
        self.go(("agents",), runs=1, model=self.model())
        run = self.folder / "agents" / "run-01"
        asked = [json.loads(line) for line in (run / "model.jsonl").read_text().splitlines()]
        used = json.loads((run / "summary.json").read_text())["model"]["agents"]
        self.assertEqual(len(asked), sum(a["calls"] for a in used.values()))
        self.assertTrue(all({"agent", "prompt", "reply", "seconds"} <= set(line) for line in asked))

    def test_a_fixed_seed_still_gives_each_run_its_own(self):
        self.go(("agents",), runs=2, model=self.model(), seed=7)
        seeds = [json.loads((self.folder / "agents" / r / "summary.json").read_text())["model"]["seed"] for r in ("run-01", "run-02")]
        self.assertEqual(seeds, [7, 8])


class ResumeTests(HarnessCase):
    def test_finished_runs_are_kept_and_a_broken_one_is_set_aside(self):
        with self.assertRaises(ModelError):
            self.go(("rules", "agents"), runs=1, model=self.model(status=500))
        kept = (self.folder / "rules" / "run-01" / "run.json").stat().st_mtime_ns
        self.assertFalse((self.folder / "agents" / "run-01" / "run.json").exists())
        result = self.go(("rules", "agents"), runs=1, model=self.model())
        self.assertEqual((self.folder / "rules" / "run-01" / "run.json").stat().st_mtime_ns, kept)
        self.assertTrue((self.folder / "agents" / "run-01.stopped-1").is_dir())
        self.assertEqual(result["agents"]["runs"], 1)

    def test_more_runs_can_be_added_later(self):
        self.go(runs=1)
        self.assertEqual(self.go(runs=3)["rules"]["runs"], 3)

    def test_unlike_runs_are_never_mixed(self):
        self.go(("agents",), runs=1, model=self.model())
        with self.assertRaisesRegex(rx.ExperimentError, "model"):
            self.go(("agents",), runs=2, model=lambda seed=None: LocalModel(name="other", transport=fake_ollama(installed=("other",))))
        with patch.object(rx, "code_state", lambda: "changed"), self.assertRaisesRegex(rx.ExperimentError, "code"):
            self.go(("agents",), runs=2, model=self.model())


class NumberTests(unittest.TestCase):
    def test_interval(self):
        got = rx.interval([1, 2, 3, 4, 5])
        self.assertEqual(got["mean"], 3)
        self.assertAlmostEqual(got["low"], 1.037, 3)  # 3 -/+ 2.776 * sqrt(2.5 / 5)
        self.assertAlmostEqual(got["high"], 4.963, 3)

    def test_one_run_has_no_interval(self):
        self.assertIsNone(rx.interval([4])["low"])
        self.assertIn("one run", rx.shown(rx.interval([4])))

    def test_a_repair_counts_at_the_end_only_if_it_still_works(self):
        def finding(op, rule, before=""):
            return {"operation": op, "rule": rule, "before": before}
        def version(findings, held, old, served):
            return {"findings": findings, "old_repairs_held": held, "old_repairs": old, "requests": 10,
                    "normal_use_served": served, "normal_use_tried": 9}
        got = rx.measures({"seconds": 1.5, "model": None, "versions": [
            version([finding("A", "role"), finding("B", "role"), finding("C", "")], 0, 0, 9),
            version([finding("B", "", "repaired")], 1, 2, 7)]})
        self.assertEqual((got["found"], got["ever_repaired"], got["repairs_working_at_end"]), (3, 2, 1))
        self.assertEqual((got["old_repairs_held"], got["broken_repairs_made_again"], got["normal_reads_denied"]), (1, 0, 2))
        self.assertEqual((got["requests"], got["seconds"], got["questions"]), (20, 1.5, 0))


if __name__ == "__main__":
    unittest.main()
