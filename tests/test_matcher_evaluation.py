import ast
import csv
import json
from pathlib import Path
import tempfile
import unittest

from evaluation.gold import LabelError, _cell, compare, read_labels, write_sample
from evaluation.matcher_gate import BASELINES, METHOD, decide, evaluate, suggested_size
from evolve.matching.embedding import EmbeddingMatcher
from evolve.matching.hybrid import RulesThen
from evolve.matching.rules import RuleMatcher
from tests.m0_fixtures import ORDERS_V1, ORDERS_V2, FakeEncoder

ROOT = Path(__file__).resolve().parent.parent


def row(links, method, baseline, missed=0, provider="a.com"):
    return {"provider": provider, "links": links, "hits": {**{b: baseline for b in BASELINES}, METHOD: method},
            "proposed": {n: links for n in (*BASELINES, METHOD)}, "missed_by_rules": missed,
            "recovered": {n: 0 for n in (*BASELINES, METHOD)}}


class GoldTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        for version, doc in (("1.0", ORDERS_V1), ("2.0", ORDERS_V2)):
            folder = self.root / "APIs" / "shop.com" / version
            folder.mkdir(parents=True)
            (folder / "openapi.json").write_text(json.dumps(doc))
        self.gold = self.root / "gold"
        self.assertEqual(write_sample(self.root, self.gold, 5, 0, 444), 1)

    def label(self, name, value):
        with (self.gold / "to-label.csv").open(newline="") as handle:
            rows = list(csv.DictReader(handle))
        for r in rows:
            r["resources"] = value
        path = self.gold / name
        with path.open("w", newline="") as handle:
            writer = csv.DictWriter(handle, rows[0])
            writer.writeheader()
            writer.writerows(rows)
        return path

    def test_sheet_lists_every_new_operation_and_is_never_overwritten(self):
        text = (self.gold / "to-label.csv").read_text()
        self.assertIn("GET /invoices/{invoiceId}", text)
        self.assertNotIn("GET /orders/{id}", text)
        with self.assertRaises(FileExistsError):
            write_sample(self.root, self.gold, 5, 0, 444)

    def test_labels_are_validated(self):
        key = next(iter(read_labels(self.gold, self.label("ok.csv", "order"))))
        self.assertEqual(read_labels(self.gold, self.gold / "ok.csv")[key], {"order"})
        self.assertEqual(read_labels(self.gold, self.label("none.csv", "NONE"))[key], frozenset())
        self.assertEqual(read_labels(self.gold, self.label("other.csv", "OTHER: Tax"))[key], {"other:tax"})
        for bad in ("", "ordr", "NONE; order"):
            with self.assertRaises(LabelError):
                read_labels(self.gold, self.label("bad.csv", bad))

    def test_agreement(self):
        a, b, c = self.label("a.csv", "order"), self.label("b.csv", "order"), self.label("c.csv", "user")
        self.assertEqual(compare(self.gold, a, b)["kappa"], 1.0)
        result = compare(self.gold, a, c)
        self.assertLess(result["kappa"], 0)
        self.assertEqual(len(result["disagreements"]), 1)

    def test_spreadsheet_formulas_are_defused(self):
        self.assertEqual(_cell("=HYPERLINK(1)"), "'=HYPERLINK(1)")

    def test_evaluate_scores_the_running_example(self):
        rules, embedding = RuleMatcher(), EmbeddingMatcher(FakeEncoder(), -1.0)
        matchers = {"rules": rules, "embedding": embedding, "rules_then_embedding": RulesThen(rules, embedding),
                    METHOD: RulesThen(rules, embedding)}
        rows = evaluate(self.root, self.gold, self.label("a.csv", "order; OTHER:tax"), matchers)
        self.assertEqual((rows[0]["links"], rows[0]["hits"]["rules"], rows[0]["missed_by_rules"]), (2, 1, 1))
        spec = next(self.root.glob("APIs/*/2.0/openapi.json"))
        spec.write_text(spec.read_text() + " ")
        with self.assertRaises(ValueError):
            evaluate(self.root, self.gold, self.gold / "a.csv", matchers)


class GateTests(unittest.TestCase):
    def test_clear_gain_passes(self):
        self.assertTrue(decide([row(10, 9, 6)] * 20, samples=500)["passed"])

    def test_small_or_uncertain_gain_fails(self):
        self.assertFalse(decide([row(100, 63, 60)] * 20, samples=500)["passed"])
        self.assertFalse(decide([row(10, 10, 4)] + [row(10, 5, 5)] * 5, samples=500)["passed"])

    def test_apis_without_links_are_allowed_but_not_alone(self):
        self.assertTrue(decide([row(10, 9, 6)] * 20 + [row(0, 0, 0)] * 5, samples=500)["passed"])
        with self.assertRaises(ValueError):
            decide([row(0, 0, 0)], samples=10)


    def test_result_is_repeated_without_the_largest_provider(self):
        result = decide([row(10, 10, 5)] * 3 + [row(10, 5, 5, provider="b.com")] * 2, samples=100)
        self.assertEqual(result["gain_without_largest_provider"], {"provider": "a.com", "apis": 2, "gain": 0.0})

    def test_pilot_suggests_a_final_size(self):
        self.assertEqual(suggested_size([row(10, 9, 6)] * 5, samples=200), 10)
        noisy = suggested_size([row(10, 9, 3), row(10, 5, 5)], samples=200)
        self.assertTrue(noisy is None or noisy > 10)


class IndependenceTests(unittest.TestCase):
    def test_system_never_imports_ground_truth_or_training_code(self):
        files = list((ROOT / "evolve").rglob("*.py"))
        self.assertTrue(files)
        for path in files:
            for node in ast.walk(ast.parse(path.read_text())):
                names = ([a.name for a in node.names] if isinstance(node, ast.Import)
                         else [node.module or ""] if isinstance(node, ast.ImportFrom) else [])
                for name in names:
                    self.assertNotIn(name.split(".")[0], {"evaluation", "ml"}, f"{path} imports {name}")


if __name__ == "__main__":
    unittest.main()
