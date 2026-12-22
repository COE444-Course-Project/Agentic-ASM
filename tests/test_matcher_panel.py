import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from gui import matcher_panel, server
from tests.m0_fixtures import ORDERS_V1, ORDERS_V2, FakeEncoder


class MatcherPanelTests(unittest.TestCase):
    def setUp(self):
        self.client = server.app.test_client()
        encoder = patch.object(matcher_panel, "_encoder", return_value=FakeEncoder())
        encoder.start()
        self.addCleanup(encoder.stop)

    def compare(self, old=ORDERS_V1, new=ORDERS_V2):
        return self.client.post("/api/matcher", json={"old": json.dumps(old), "new": json.dumps(new)})

    def test_new_endpoint_is_linked_to_the_data_it_reaches(self):
        result = self.compare().get_json()
        self.assertEqual([(e["method"], e["path"]) for e in result["endpoints"]], [("GET", "/invoices/{invoiceId}")])
        order = next(m for m in result["endpoints"][0]["matches"] if m["resource"] == "order")
        self.assertEqual((order["via"], order["signal"]), ("orderId", "response"))
        self.assertIn("rules", order["by"])
        self.assertEqual((result["old"]["version"], result["new"]["version"]), ("1", "2"))

    def test_built_in_example_and_yaml(self):
        result = self.client.post("/api/matcher", json={"example": True}).get_json()
        self.assertTrue(result["ok"] and result["example"])
        self.assertGreater(len(result["endpoints"]), 1)
        text = "openapi: 3.0.0\ninfo: {title: T, version: '1'}\npaths:\n  /a/{id}:\n    get: {responses: {}}\n"
        self.assertEqual(self.client.post("/api/matcher", json={"old": text, "new": text}).get_json()["endpoints"], [])

    def test_unusable_input_is_refused_with_a_reason(self):
        for body in ({}, {"old": "", "new": ""}, {"old": 1, "new": 2}, {"old": "[1]", "new": "[1]"}, [],
                     {"old": json.dumps(ORDERS_V1), "new": "{broken"}):
            response = self.client.post("/api/matcher", json=body)
            self.assertEqual(response.status_code, 400, body)
            self.assertTrue(response.get_json()["error"])
        self.assertIn("New version", self.client.post(
            "/api/matcher", json={"old": json.dumps(ORDERS_V1), "new": "{broken"}).get_json()["error"])

    def test_oversized_files_are_refused(self):
        with patch.object(matcher_panel, "MAX_BYTES", 10):
            self.assertEqual(self.compare().status_code, 413)

    def test_rules_still_work_without_the_trained_model(self):
        with patch.object(matcher_panel, "_encoder", side_effect=ImportError("no torch")):
            result = self.compare().get_json()
        self.assertEqual([m["by"] for m in result["endpoints"][0]["matches"]], [["rules"]])
        self.assertIn("rules only", result["note"])

    def test_earlier_model_is_used_when_the_tuned_text_model_is_absent(self):
        # Its weights are too large for git, so a fresh copy of the project does not have them.
        with tempfile.TemporaryDirectory() as empty, patch.object(matcher_panel, "TUNED_DIR", Path(empty)):
            result, facts = self.compare().get_json(), self.client.get("/api/matcher").get_json()
        self.assertIn("earlier trained model", result["note"])
        self.assertIn("model", [by for m in result["endpoints"][0]["matches"] for by in m["by"]])
        report = json.loads((matcher_panel.MODEL_DIR / "training-report.json").read_text())
        self.assertEqual(facts["model_score"], report["missed_by_rules"]["model"])

    def test_text_model_that_does_not_belong_to_the_matcher_is_refused(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(matcher_panel, "TUNED_DIR", Path(folder)):
            (Path(folder) / "text-model").mkdir()
            (Path(folder) / "text-model" / "model.safetensors").write_bytes(b"other weights")
            (Path(folder) / "model.json").write_text((matcher_panel.ROOT / "research/models/m1/model.json").read_text())
            result = self.compare().get_json()
        self.assertIn("rules only", result["note"])

    def test_model_facts_come_from_the_training_report(self):
        report = json.loads((matcher_panel._model_dir() / "training-report.json").read_text())
        facts = self.client.get("/api/matcher").get_json()
        missed = report["missed_by_rules"]
        self.assertEqual([facts[k] for k in ("model_score", "untrained_score", "similarity_score")],
                         [missed[k] for k in ("model", "untrained_sum", "embedding")])
        self.assertIsNone(facts["gate"])

    def test_page_has_the_tab(self):
        self.assertIn('data-detail="matcher"', self.client.get("/").get_data(as_text=True))


if __name__ == "__main__":
    unittest.main()
