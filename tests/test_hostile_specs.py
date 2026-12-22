"""Uploaded and downloaded specs are untrusted. Each case once crashed, hung or confused the reader."""
import json
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from evolve.names import tokens
from evolve.spec_index import MAX_SIBLINGS, SpecError, index_spec, parse_spec
from gui import matcher_panel, server
from tests.m0_fixtures import ORDERS_V1, ORDERS_V2, FakeEncoder

ROOT = Path(__file__).resolve().parent.parent


def returning(schema, **schemas):
    return {"paths": {"/a": {"get": {"responses": {"200": {"content": {"application/json": {"schema": schema}}}}}}},
            "components": {"schemas": schemas}}


class HostileSpecTests(unittest.TestCase):
    def timed(self, work, seconds=1.0):
        start = time.perf_counter()
        result = work()
        self.assertLess(time.perf_counter() - start, seconds)
        return result

    def test_deep_yaml_is_refused_without_killing_the_process(self):
        # In a child process, because the failure is a crash of the interpreter itself.
        for text in ("'[' * 100_000", "'- ' * 50_000", "'{a: ' * 60_000"):
            code = (f"from evolve.spec_index import parse_spec, SpecError\ntry:\n    parse_spec({text}, is_json=False)\n"
                    "except SpecError:\n    print('refused')")
            done = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=60)
            self.assertEqual((done.returncode, done.stdout.strip()), (0, "refused"), text)

    def test_yaml_merge_bomb_is_harmless(self):
        lines = ["a0: &a0 {" + ", ".join(f"k{i}: 1" for i in range(10)) + "}"]
        lines += [f"a{n}: &a{n} {{<<: [{', '.join([f'*a{n - 1}'] * 10)}]}}" for n in range(1, 9)]
        def load():
            try:
                return parse_spec("\n".join(lines), is_json=False)
            except SpecError:  # PyYAML up to 6.0.3 multiplies the keys, so our limit stops it
                return {"a8": {}}
        self.assertLessEqual(len(self.timed(load, 5)["a8"]), 10)  # newer versions keep each key once

    def test_self_listing_allof_is_quick(self):
        ref = {"$ref": "#/components/schemas/A"}
        spec = returning(ref, A={"properties": {"id": {"type": "string"}}, "allOf": [ref] * 300})
        self.assertEqual([f.name for f in self.timed(lambda: index_spec(spec)).operations[0].fields], ["id"])

    def test_wide_schema_keeps_few_siblings(self):
        spec = returning({"properties": {f"f{i}": {"type": "string"} for i in range(5000)}})
        self.assertLessEqual(max(len(f.siblings) for f in index_spec(spec).operations[0].fields), MAX_SIBLINGS)

    def test_too_many_fields_in_total_is_refused(self):
        with patch("evolve.spec_index.MAX_TOTAL_FIELDS", 3), self.assertRaises(SpecError):
            index_spec(returning({"properties": {c: {} for c in "abcde"}}))

    def test_long_names_are_quick(self):
        self.timed(lambda: tokens("A" * 200_000))

    def test_malformed_parts_are_ignored_or_refused_cleanly(self):
        looped = {"type": "array"}
        looped["items"] = looped
        deep = {"properties": {"id": {}}}
        for _ in range(5000):
            deep = {"items": deep}
        for schema in ({"allOf": 3}, looped, deep, {"type": [["x"]]}):
            try:
                index_spec(returning(schema))
            except SpecError:
                pass
        for parameters in (5, [{"name": ["x"], "in": "query"}], [{"name": "x", "in": ["query"]}], "abc"):
            spec = {"paths": {"/a": {"get": {"parameters": parameters}, "parameters": parameters}}}
            self.assertEqual(len(index_spec(spec).operations), 1)


class HostileUploadTests(unittest.TestCase):
    def setUp(self):
        self.client = server.app.test_client()

    def compare(self, old, new, encoder=FakeEncoder()):
        with patch.object(matcher_panel, "_encoder", return_value=encoder):
            return self.client.post("/api/matcher", json={"old": json.dumps(old), "new": json.dumps(new)})

    def test_many_empty_endpoints_are_refused(self):
        old = {"paths": {f"/r{i}x/{{id}}": {"get": {}} for i in range(2000)}}
        new = {"paths": {**old["paths"], **{f"/n{i}x": {"get": {}} for i in range(2000)}}}
        self.assertEqual(self.compare(old, new).status_code, 400)

    def test_many_fields_are_refused(self):
        new = json.loads(json.dumps(ORDERS_V2))
        with patch.object(matcher_panel, "MAX_TEXTS", 2):
            self.assertEqual(self.compare(ORDERS_V1, new).status_code, 400)

    def test_broken_unicode_reaches_the_encoder_clean(self):
        class Strict(FakeEncoder):
            def encode(self, texts):
                for text in texts:
                    text.encode("utf-8")
                return super().encode(texts)
        new = json.loads(json.dumps(ORDERS_V2))
        new["paths"]["/invoices/{invoiceId}"]["get"]["summary"] = "bad \ud800 text"
        self.assertEqual(self.compare(ORDERS_V1, new, Strict()).status_code, 200)

    def test_any_model_failure_falls_back_to_rules_and_says_which(self):
        for error, words in ((ImportError("x"), "requirements-ml.txt"), (RuntimeError("x"), "could not be loaded"),
                             (OSError("x"), "could not be loaded")):
            with patch.object(matcher_panel, "_encoder", side_effect=error):
                response = self.client.post("/api/matcher", json={"example": True})
            self.assertEqual(response.status_code, 200)
            self.assertIn(words, response.get_json()["note"])


if __name__ == "__main__":
    unittest.main()
