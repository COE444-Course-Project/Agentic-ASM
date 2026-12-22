from dataclasses import replace
import importlib.util
import json
from pathlib import Path
import random
import tempfile
import unittest

from evolve.matching.features import FEATURES, CachedEncoder
from evolve.names import is_identifier
from evolve.resources import build_resources
from evolve.spec_index import index_spec
from research.ml.corpus import SpecRef, assign_splits, comparable, find_specs, is_excluded, versions_by_api
from research.ml.train_matcher import collect, fit, one_sided
from research.ml.weak_labels import weak_examples
from tests.m0_fixtures import FakeEncoder


def shop(nouns):
    """An API where each resource embeds the next one and names it by id."""
    paths, schemas = {}, {}
    for noun, following in zip(nouns, nouns[1:] + nouns[:1]):
        schemas[noun.title()] = {"description": f"One {noun}", "properties": {
            "id": {"type": "string"}, f"{following}Id": {"type": "string", "description": f"The {following}"},
            "assignee": {"$ref": f"#/components/schemas/{following.title()}"}, "active": {"type": "boolean"}}}
        body = {"200": {"content": {"application/json": {"schema": {"$ref": f"#/components/schemas/{noun.title()}"}}}}}
        paths[f"/{noun}s/{{id}}"] = {"get": {"responses": body}}
        paths[f"/latest-{noun}"] = {"get": {"responses": body}}
    return {"openapi": "3.0.0", "info": {"title": "Shop", "version": "1"}, "paths": paths, "components": {"schemas": schemas}}


def write(root, api, version, doc):
    folder = root / "APIs" / api / version
    folder.mkdir(parents=True)
    (folder / "openapi.json").write_text(json.dumps(doc))


class TrainingDataTests(unittest.TestCase):
    def examples(self):
        index = index_spec(shop(["order", "parcel", "bed", "garage"]))
        return weak_examples("shop", index, build_resources(index), random.Random(1))

    def test_all_kinds_with_both_labels(self):
        found = {(e.kind, e.label) for e in self.examples()}
        for kind in ("same_object", "embedded_object", "hidden_name"):
            self.assertLessEqual({(kind, 0), (kind, 1)}, found)
        self.assertIn(("non_identifier", 0), found)

    def test_hidden_names_do_not_contain_the_answer(self):
        hidden = [e for e in self.examples() if e.kind == "hidden_name" and e.label]
        self.assertTrue(hidden)
        self.assertFalse([e.field.name for e in hidden if e.resource.id in e.field.name.lower()])

    def test_links_do_not_always_look_like_identifiers(self):
        # Otherwise the model learns "no id word, no link" and misses fields such as parentOrder or ordNum.
        for kind in ("embedded_object", "hidden_name"):
            looks = {is_identifier(e.field.name) for e in self.examples() if e.kind == kind and e.label}
            self.assertEqual(looks, {True, False}, kind)

    def test_embedded_links_do_not_carry_the_target_description(self):
        self.assertFalse([e for e in self.examples() if e.kind == "embedded_object" and e.field.description])

    def test_one_sided_features_are_reported(self):
        # A yes/no feature seen with only one label is a shortcut in how the labels were made.
        rows = [[0.0] * len(FEATURES) for _ in range(120)]
        for row in rows[:60]:
            row[FEATURES.index("is_identifier")] = 1.0
        self.assertEqual(one_sided(rows, [1] * 60 + [0, 1] * 30), ["is_identifier"])
        self.assertEqual(one_sided(rows, [0, 1] * 60), [])

    def test_known_links_are_never_negative(self):
        for e in self.examples():
            if e.label == 0 and e.kind != "non_identifier":
                self.assertNotIn(e.resource.id + "id", e.field.name.lower())

    def test_corpus_split_exclusion_and_version_order(self):
        single = [SpecRef(f"p{i}.com", f"p{i}.com", "1", Path("x")) for i in range(200)]
        history = [SpecRef(p, f"{p}/api", v, Path("x")) for p in ("azure.com", "h.com") for v in ("1", "2")]
        splits = assign_splits(single + history)
        self.assertEqual((splits["azure.com"], splits["h.com"]), ("train", "gold"))
        self.assertEqual({splits[r.provider] for r in single}, {"train", "validation"})
        # windows.net republishes Azure services, so it must never be gold while Azure trains the model.
        self.assertEqual(assign_splits([replace(r, provider="windows.net") for r in history])["windows.net"], "train")
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for api, version in (("a.com", "10.0"), ("a.com", "9.0"), ("a.com", "beta"), ("b.com/crapi", "1")):
                write(root, api, version, shop(["order", "parcel"]))
            refs, skipped = find_specs(root, ["crapi"])
            self.assertEqual(skipped["excluded"], 1)
            self.assertEqual([r.version for r in versions_by_api(comparable(refs))["a.com"]], ["9.0", "10.0"])

    def test_exclusion_matches_whole_words_only(self):
        self.assertTrue(is_excluded("OWASP crAPI", ["crapi"]))
        self.assertTrue(is_excluded("github.com/crapi-api", ["crapi"]))
        self.assertTrue(is_excluded("Genome Nexus API", ["genome-nexus"]))
        self.assertFalse(is_excluded("webscraping.ai", ["crapi"]))

    def test_gold_providers_are_never_collected(self):
        with tempfile.TemporaryDirectory() as folder:
            for version in ("1", "2"):
                write(Path(folder), "history.com", version, shop(["order", "parcel", "driver"]))
            data, counts = collect(Path(folder), 1)
            self.assertEqual((data, counts["gold_untouched"]), ({"train": [], "validation": []}, 1))

    @unittest.skipUnless(importlib.util.find_spec("sklearn"), "needs requirements-ml.txt")
    def test_fit_beats_chance_on_an_unseen_api(self):
        def examples(nouns, seed):
            index = index_spec(shop(nouns))
            return weak_examples("x", index, build_resources(index), random.Random(seed))
        train = examples(["order", "parcel", "driver", "garage"], 1) + examples(["patient", "clinic", "visit", "bed"], 2)
        validation = examples(["course", "tutor", "exam", "lesson"], 3)
        model, report = fit(train, validation, CachedEncoder(FakeEncoder()), 444)
        chance = sum(e.label for e in validation) / len(validation)
        self.assertGreater(report["validation_average_precision"], chance + .2)
        self.assertEqual(json.loads(json.dumps(model)), model)
        self.assertEqual(set(report["single_feature_average_precision"]), set(FEATURES))
        self.assertEqual(set(report["missed_by_rules"]), {"links", "model", "embedding", "untrained_sum"})
        self.assertEqual(report["validation_apis"], 1)


if __name__ == "__main__":
    unittest.main()
