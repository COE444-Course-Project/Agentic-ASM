import json
from pathlib import Path
import tempfile
import unittest

from evolve.matching.embedding import EmbeddingMatcher
from evolve.matching.features import FEATURES, CachedEncoder, pair_features
from evolve.matching.hybrid import RulesThen
from evolve.matching.learned import LearnedMatcher
from evolve.matching.rules import RuleMatcher
from evolve.resources import build_resources
from evolve.spec_index import index_spec
from evolve.version_diff import added_operations
from tests.m0_fixtures import ORDERS_V1, ORDERS_V2, FakeEncoder


def model(**weights):
    return {"version": "test", "features": list(FEATURES), "mean": [0.0] * len(FEATURES), "scale": [1.0] * len(FEATURES),
            "coef": [weights.get(name, 0.0) for name in FEATURES], "intercept": 0.0, "threshold": .6}


class LearnedMatcherTests(unittest.TestCase):
    def setUp(self):
        old = index_spec(ORDERS_V1)
        self.added, self.resources = added_operations(old, index_spec(ORDERS_V2)), build_resources(old)

    def test_features_never_read_component_names(self):
        from dataclasses import replace
        op, encoder = self.added[0], CachedEncoder(FakeEncoder())
        field, resource = op.fields[1], self.resources[0]
        plain = pair_features(op, field, resource, encoder)
        labelled = pair_features(op, replace(field, schema_ref="Order", object_ref="Order"),
                                 replace(resource, schema_refs=frozenset({"Order"})), encoder)
        self.assertEqual(plain, labelled)
        self.assertEqual(len(plain), len(FEATURES))

    def test_learned_matcher_applies_threshold(self):
        matches = LearnedMatcher(model(name_contains_resource=5.0), FakeEncoder()).match(self.added, self.resources)
        self.assertEqual([(m.resource, m.via_field) for m in matches], [("order", "orderId")])
        self.assertEqual(len(LearnedMatcher(model(), FakeEncoder(), threshold=0.0).match(self.added, self.resources)), 2)

    def test_model_round_trip_and_feature_check(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "model.json"
            path.write_text(json.dumps({**model(), "encoder_revision": "r"}))
            self.assertEqual(LearnedMatcher.load(path, lambda revision, folder: FakeEncoder()).threshold, .6)
        with self.assertRaises(ValueError):
            LearnedMatcher({**model(), "features": ["old"]}, FakeEncoder())

    def test_operation_without_fields_is_skipped(self):
        from dataclasses import replace
        empty = [replace(self.added[0], fields=())]
        for matcher in (EmbeddingMatcher(FakeEncoder(), -1.0), LearnedMatcher(model(), FakeEncoder(), 0.0)):
            self.assertEqual(matcher.match(empty, self.resources), [])

    def test_embedding_baseline_reads_the_path_and_summary_too(self):
        # The trained matcher does, so otherwise a win could come from extra input, not from training.
        from dataclasses import replace
        plain = replace(self.added[0], path="/x", summary="")
        scores = [EmbeddingMatcher(FakeEncoder(), -1.0).match([op], self.resources)[0].score
                  for op in (plain, replace(plain, summary="order order order"))]
        self.assertNotEqual(*scores)

    def test_rules_come_first_without_duplicates(self):
        matches = RulesThen(RuleMatcher(), EmbeddingMatcher(FakeEncoder(), -1.0)).match(self.added, self.resources)
        self.assertEqual([m.resource for m in matches], ["order", "user"])
        self.assertEqual(matches[0].matcher_version, "rules-2")


if __name__ == "__main__":
    unittest.main()
