"""Decide whether the learned matcher earns its place.

  python -m research.evaluation.matcher_gate --corpus DIR --gold gold/final --labels gold/final/agreed.csv \\
      --model research/models/m1/model.json --output reports/m0-gate.json
"""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import random

from research.evaluation.gold import known_resources, read_labels
from evolve.matching.base import Matcher
from evolve.matching.embedding import EmbeddingMatcher, SentenceEncoder
from evolve.matching.hybrid import RulesThen
from evolve.matching.learned import LearnedMatcher
from evolve.matching.rules import RuleMatcher
from evolve.resources import build_resources
from evolve.spec_index import index_spec, load_spec
from evolve.version_diff import added_operations

BUDGET = 3  # average matches allowed per new operation, the same for every matcher
MARGIN = .05
BASELINES = ("rules", "embedding", "rules_then_embedding")
METHOD = "rules_then_learned"


def score_pair(added, resources, truth: dict[str, frozenset[str]], matchers: dict[str, Matcher]) -> dict:
    """Count true links found by each matcher within one shared budget."""
    links = {(op, r) for op, found in truth.items() for r in found}
    results = {name: [(m.operation, m.resource) for m in matcher.match(added, resources)]
               for name, matcher in matchers.items()}
    budget = max(BUDGET * len(added), len(results["rules"]))
    kept = {name: set(found[:budget]) for name, found in results.items()}
    missed = links - kept["rules"]
    return {"links": len(links), "hits": {n: len(k & links) for n, k in kept.items()},
            "proposed": {n: len(k) for n, k in kept.items()}, "missed_by_rules": len(missed),
            "recovered": {n: len(k & missed) for n, k in kept.items()}}


def _recall(rows: list[dict], name: str) -> float:
    total = sum(r["links"] for r in rows)
    return sum(r["hits"][name] for r in rows) / total if total else 0.0


def _gain(rows: list[dict]) -> float:
    return _recall(rows, METHOD) - max(_recall(rows, name) for name in BASELINES)


def _interval(rows: list[dict], size: int, seed: int, samples: int) -> tuple[float, float]:
    rng = random.Random(seed)
    gains = sorted(_gain([rng.choice(rows) for _ in range(size)]) for _ in range(samples))
    return gains[int(.025 * samples)], gains[int(.975 * samples) - 1]


def suggested_size(rows: list[dict], seed: int = 444, samples: int = 2000) -> int | None:
    """Smallest number of APIs whose interval is narrower than the margin on each side, judged from the pilot."""
    for size in range(10, 201, 10):
        low, high = _interval(rows, size, seed, samples)
        if (high - low) / 2 <= MARGIN:
            return size
    return None


def decide(rows: list[dict], seed: int = 444, samples: int = 10_000) -> dict:
    if not sum(r["links"] for r in rows):
        raise ValueError("the gold set holds no true links, so recall is undefined")
    low, high = _interval(rows, len(rows), seed, samples)
    gain = _gain(rows)
    missed = sum(r["missed_by_rules"] for r in rows)
    names = (*BASELINES, METHOD)
    largest = Counter(r["provider"] for r in rows).most_common(1)[0][0]
    others = [r for r in rows if r["provider"] != largest]
    return {"apis": len(rows), "links": sum(r["links"] for r in rows), "budget_per_operation": BUDGET,
            "recall": {n: _recall(rows, n) for n in names},
            "precision": {n: sum(r["hits"][n] for r in rows) / max(1, sum(r["proposed"][n] for r in rows)) for n in names},
            "links_missed_by_rules": missed,
            "recovered_from_missed": {n: sum(r["recovered"][n] for r in rows) / missed if missed else None for n in names},
            "gain_without_largest_provider": {"provider": largest, "apis": len(others),
                                              "gain": _gain(others) if others else None},
            "gain": gain, "gain_ci95": [low, high], "margin": MARGIN,
            "passed": gain >= MARGIN - 1e-9 and low > 0}


def evaluate(corpus: Path, gold: Path, labels: Path, matchers: dict[str, Matcher]) -> list[dict]:
    truth, listed = read_labels(gold, labels), known_resources(gold)
    rows = []
    for pair in json.loads((gold / "pairs.json").read_text())["pairs"]:
        for side in ("old", "new"):
            actual = hashlib.sha256((corpus / pair[side]["path"]).read_bytes()).hexdigest()
            if actual != pair[side]["sha256"]:
                raise ValueError(f"{pair['pair']} {side}: spec changed since it was labelled")
        old, new = (index_spec(load_spec(corpus / pair[side]["path"])) for side in ("old", "new"))
        mine = {op: found for (name, op), found in truth.items() if name == pair["pair"]}
        added, resources = added_operations(old, new), build_resources(old)
        if {op.key for op in added} != set(mine) or {r.id for r in resources} != listed.get(pair["pair"], set()):
            raise ValueError(f"{pair['pair']}: the code now lists other endpoints or resources than were labelled")
        rows.append({"pair": pair["pair"], "api": pair["api"], "provider": pair["provider"],
                     **score_pair(added, resources, mine, matchers)})
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--corpus", type=Path, required=True)
    parser.add_argument("--gold", type=Path, required=True)
    parser.add_argument("--labels", type=Path, required=True)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--pilot", action="store_true", help="exploratory run: reports numbers, never a decision")
    args = parser.parse_args()
    if args.output.exists():
        raise SystemExit(f"{args.output} exists; a gate result is never overwritten")
    model = json.loads(args.model.read_text())
    encoder = SentenceEncoder(model["encoder_revision"])

    def encoder_for(revision, folder):
        return SentenceEncoder(None, str(folder), local_only=True) if folder else encoder
    rules, embedding = RuleMatcher(), EmbeddingMatcher(encoder, -1.0)
    learned = LearnedMatcher.load(args.model, encoder_for, threshold=0.0)
    rows = evaluate(args.corpus, args.gold, args.labels, {
        "rules": rules, "embedding": embedding, "rules_then_embedding": RulesThen(rules, embedding),
        METHOD: RulesThen(rules, learned)})
    report = {"model": {k: model[k] for k in ("version", "corpus_commit", "encoder_revision", "seed", "text_model_sha256") if k in model},
              "labels_sha256": hashlib.sha256(args.labels.read_bytes()).hexdigest(), **decide(rows), "per_api": rows}
    if args.pilot:
        report.update(passed=None, suggested_final_apis=suggested_size(rows))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2))
    print(json.dumps({k: v for k, v in report.items() if k != "per_api"}, indent=2))


if __name__ == "__main__":
    main()
