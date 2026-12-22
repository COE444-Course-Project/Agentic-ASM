import importlib.util
import json
from pathlib import Path
import random
import tempfile
import unittest

from evolve.matching.embedding import weights_hash
from evolve.matching.features import FEATURES, TUNED_FEATURES, CachedEncoder, link_text, pair_features
from evolve.matching.learned import LearnedMatcher
from evolve.resources import build_resources
from evolve.spec_index import index_spec
from evolve.version_diff import added_operations
from research.ml.fine_tune import groups, hold_out
from research.ml.train_matcher import fit, provider_interval, rules_find
from research.ml.weak_labels import weak_examples
from tests.m0_fixtures import ORDERS_V1, ORDERS_V2, FakeEncoder
from tests.test_ml_training import shop


def examples(api, nouns, seed):
    index = index_spec(shop(nouns))
    return weak_examples(api, index, build_resources(index), random.Random(seed))


class FineTuningTests(unittest.TestCase):
    def test_each_group_is_one_right_answer_with_its_wrong_ones(self):
        found = groups(examples("a.com", ["order", "parcel", "driver", "garage"], 1))
        self.assertTrue(found)
        for right, *wrong in found:
            self.assertEqual((right.label, {w.label for w in wrong} | {0}), (1, {0}))
            self.assertEqual({(w.operation.key, w.field.name) for w in wrong}, {(right.operation.key, right.field.name)})

    def test_held_out_providers_are_never_tuned_on(self):
        rows = [e for i in range(40) for e in examples(f"p{i}.com/api", ["order", "parcel", "driver"], i)[:5]]
        rows += examples("azure.com/x", ["order", "parcel", "driver"], 1)
        tune, held = hold_out(rows)
        def providers(part):
            return {e.api.split("/")[0] for e in part}
        self.assertTrue(tune and held)
        self.assertFalse(providers(tune) & providers(held))
        self.assertNotIn("azure.com", providers(held))
        self.assertEqual(len(tune) + len(held), len(rows))

    def test_tuned_model_adds_one_feature_and_must_be_supplied(self):
        old = index_spec(ORDERS_V1)
        op, resources = added_operations(old, index_spec(ORDERS_V2))[0], build_resources(old)
        encoder = CachedEncoder(FakeEncoder())
        self.assertEqual(len(pair_features(op, op.fields[0], resources[0], encoder, encoder)), len(TUNED_FEATURES))
        self.assertIn("order id", link_text(op, next(f for f in op.fields if f.name == "orderId")))
        n = len(TUNED_FEATURES)
        model = {"version": "t", "features": list(TUNED_FEATURES), "mean": [0.0] * n, "scale": [1.0] * n,
                 "coef": [0.0] * (n - 1) + [1.0], "intercept": 0.0, "threshold": 0.0}
        with self.assertRaises(ValueError):
            LearnedMatcher(model, FakeEncoder())
        self.assertEqual(len(LearnedMatcher(model, FakeEncoder(), tuned=FakeEncoder()).match([op], resources)), 2)

    def test_loading_picks_the_right_text_model_and_refuses_a_swapped_one(self):
        base = {"mean": [], "scale": [], "coef": [], "intercept": 0, "threshold": 0, "encoder_revision": "r"}
        opened = []
        def encoder(revision, folder=None):
            opened.append((revision, folder and folder.name))
            return FakeEncoder()
        with tempfile.TemporaryDirectory() as root:
            root, weights = Path(root), Path(root) / "text-model" / "model.safetensors"
            weights.parent.mkdir()
            weights.write_bytes(b"right")
            path = root / "model.json"
            path.write_text(json.dumps({**base, "features": list(FEATURES)}))
            self.assertIsNone(LearnedMatcher.load(path, encoder).tuned)
            path.write_text(json.dumps({**base, "features": list(TUNED_FEATURES),
                                        "text_model_sha256": weights_hash(weights.parent)}))
            self.assertIsNotNone(LearnedMatcher.load(path, encoder, 0.0).tuned)
            self.assertEqual(opened, [("r", None), ("r", None), (None, "text-model")])
            for name, content in (("model.safetensors", b"swapped"), ("tokenizer.json", b"another vocabulary")):
                (weights.parent / name).write_bytes(content)
                with self.assertRaises(ValueError):
                    LearnedMatcher.load(path, encoder)
                weights.write_bytes(b"right")

    @unittest.skipUnless(importlib.util.find_spec("sklearn"), "needs requirements-ml.txt")
    def test_report_compares_with_the_untrained_sum_by_provider(self):
        train = examples("a.com", ["order", "parcel", "driver", "garage"], 1)
        validation = examples("b.com", ["course", "tutor", "exam", "lesson"], 3)
        model, report = fit(train, validation, CachedEncoder(FakeEncoder()), 444, tuned=CachedEncoder(FakeEncoder()))
        self.assertEqual(model["features"], list(TUNED_FEATURES))
        self.assertIn("tuned_text", report["missed_by_rules"])
        self.assertEqual(report["gain_over_untrained_sum"]["providers"], 1)
        self.assertNotIn("tuned_similarity", FEATURES)
        natural = report["gain_without_made_up_names"]
        hidden = sum(e.label for e in validation if e.kind == "hidden_name" and not rules_find(e))
        self.assertGreater(hidden, 0)
        self.assertEqual(natural["links"], report["missed_by_rules"]["links"] - hidden)

    @unittest.skipUnless(importlib.util.find_spec("sklearn"), "needs requirements-ml.txt")
    def test_interval_resamples_whole_providers(self):
        y, names = [1, 0, 0] * 20, [f"p{i // 3}" for i in range(60)]
        good, bad = [1.0, 0.0, 0.0] * 20, [0.0, 1.0, 1.0] * 20
        low, high = provider_interval(y, good, bad, names, 1, 200)
        self.assertGreater(low, .3)
        low, high = provider_interval(y, good, good, names, 1, 200)
        self.assertEqual((low, high), (0.0, 0.0))


if __name__ == "__main__":
    unittest.main()
