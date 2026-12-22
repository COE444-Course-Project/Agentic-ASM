import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from gui import matcher_panel, server
from scripts import run_versions
from tests.m0_fixtures import FakeEncoder


class RunVersionsTests(unittest.TestCase):
    def test_run_saves_what_is_needed_to_check_it(self):
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root) / "run"
            run_versions.run(run_versions.practice_targets, "rules", folder, lambda text: None)
            saved = json.loads((folder / "summary.json").read_text())
            self.assertEqual((len(saved["versions"]), len(saved["spec_sha256"]), saved["matcher"]), (5, 5, "rules"))
            text = (folder / "SUMMARY.md").read_text()
            self.assertIn("| 2 | `GET /invoices/{invoiceId}` | another person's data came back | generic | owner_of |", text)
            self.assertIn("Not attacked", text)
            requests = [json.loads(line) for line in (folder / "requests.jsonl").read_text().splitlines()]
            self.assertTrue(any(r["through_guard"] and r["status"] == 403 for r in requests))
            self.assertTrue(json.loads((folder / "rules.json").read_text())["rules"])

    def test_rules_are_used_when_the_trained_model_is_missing(self):
        with patch.object(matcher_panel, "_encoder", side_effect=ImportError):
            matcher, used = run_versions.choose_matcher("trained")
        self.assertEqual(type(matcher).__name__, "RuleMatcher")
        self.assertIn("rules only", used)

    def test_dashboard_runs_the_practice_shop(self):
        client = server.app.test_client()
        with patch.object(matcher_panel, "_encoder", return_value=FakeEncoder()):
            result = client.post("/api/versions", json={"matcher": "trained"}).get_json()
        self.assertTrue(result["ok"])
        self.assertEqual([v["version"] for v in result["versions"]], ["1", "2", "3", "4", "5"])
        self.assertTrue(all(f["rule"] for v in result["versions"] for f in v["findings"]))
        for body in ({"matcher": "x"}, {"matcher": 1}, []):
            self.assertEqual(client.post("/api/versions", json=body).status_code, 400)
        with server.versions_lock:
            self.assertEqual(client.post("/api/versions", json={"matcher": "none"}).status_code, 409)
        self.assertIn('data-detail="versions"', client.get("/").get_data(as_text=True))


if __name__ == "__main__":
    unittest.main()
