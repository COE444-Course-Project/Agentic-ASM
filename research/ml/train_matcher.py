"""Train the first learned matcher on weak labels.

  python -m research.ml.train_matcher --corpus DIR --corpus-commit SHA --encoder-revision SHA --output research/models/m0
"""
from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import replace
import json
from pathlib import Path
import random

from evolve.matching.embedding import TEXT_MODEL, SentenceEncoder, weights_hash
from evolve.matching.features import (FEATURES, TUNED_FEATURES, CachedEncoder, field_text, link_text, operation_text,
                                      pair_features, resource_text)
from evolve.matching.rules import RuleMatcher
from evolve.resources import build_resources
from evolve.spec_index import SpecError, index_spec, load_spec
from research.ml.corpus import assign_splits, excluded_names, find_specs, is_excluded, versions_by_api
from research.ml.fine_tune import hold_out, tune
from research.ml.weak_labels import Example, weak_examples

PROVIDER_LIMIT = 2000
EPOCHS, RATE = 3, 3e-5  # chosen on held-out training providers
# Every graded signal of likeness, added with equal weight: what combining them gives without any training.
SIMILARITIES = ("token_overlap", "trigram", "sibling_overlap", "description_mentions", "field_similarity",
                "operation_similarity")


def collect(root: Path, seed: int) -> tuple[dict[str, list[Example]], dict]:
    refs, skipped = find_specs(root, excluded_names())
    names, splits = excluded_names(), assign_splits(refs)
    counts, per_provider = Counter(skipped), Counter()
    providers: dict[str, set] = {"train": set(), "validation": set()}
    data: dict[str, list[Example]] = {"train": [], "validation": []}
    apis = list(versions_by_api(refs).items())
    random.Random(seed).shuffle(apis)  # so a provider's limit is not filled alphabetically
    for api, versions in apis:
        ref = versions[-1]
        split = splits[ref.provider]
        if split == "gold":
            counts["gold_untouched"] += 1
            continue
        room = PROVIDER_LIMIT - per_provider[ref.provider]
        if room <= 0:
            counts["provider_limit"] += 1
            continue
        try:
            index = index_spec(load_spec(ref.path))
        except SpecError:
            counts["unusable"] += 1
            continue
        if is_excluded(index.title, names):
            counts["excluded"] += 1
            continue
        found = weak_examples(api, index, build_resources(index), random.Random(f"{seed}:{api}"), min(300, room))
        per_provider[ref.provider] += len(found)
        data[split].extend(found)
        if found:
            providers[split].add(ref.provider)
        counts["used"] += 1
    return data, {**counts, "providers_with_examples": {split: len(names) for split, names in providers.items()}}


def to_matrix(examples: list[Example], encoder: CachedEncoder,
              tuned: CachedEncoder | None = None) -> tuple[list[list[float]], list[int]]:
    if tuned:
        tuned.warm(t for e in examples for t in (link_text(e.operation, e.field), resource_text(e.resource)))
    encoder.warm(t for e in examples for t in (field_text(e.field), operation_text(e.operation), resource_text(e.resource)))
    return [pair_features(e.operation, e.field, e.resource, encoder, tuned) for e in examples], [e.label for e in examples]


def fit(train: list[Example], validation: list[Example], encoder: CachedEncoder, seed: int,
        tuned: CachedEncoder | None = None) -> tuple[dict, dict]:
    """With a tuned text model, `train` must be providers it was not tuned on, or its scores look better than they are."""
    names = TUNED_FEATURES if tuned else FEATURES
    from sklearn.linear_model import LogisticRegression
    from sklearn.metrics import average_precision_score, precision_recall_curve
    from sklearn.preprocessing import StandardScaler

    x, y = to_matrix(train, encoder, tuned)
    vx, vy = to_matrix(validation, encoder, tuned)
    if len(set(y)) < 2 or len(set(vy)) < 2:
        raise ValueError("training and validation data both need positive and negative examples")
    scaler = StandardScaler().fit(x)
    classifier = LogisticRegression(class_weight="balanced", max_iter=1000, random_state=seed)
    classifier.fit(scaler.transform(x), y)
    scores = classifier.predict_proba(scaler.transform(vx))[:, 1].tolist()
    precision, recall, thresholds = precision_recall_curve(vy, scores)
    f1 = [2 * p * r / (p + r) if p + r else 0 for p, r in zip(precision[:-1], recall[:-1])]
    model = {"version": "learned-2" if tuned else "learned-1", "features": list(names), "mean": scaler.mean_.tolist(),
             "scale": scaler.scale_.tolist(), "coef": classifier.coef_[0].tolist(),
             "intercept": float(classifier.intercept_[0]),
             "threshold": float(thresholds[max(range(len(f1)), key=f1.__getitem__)])}
    column = {name: [row[i] for row in vx] for i, name in enumerate(names)}
    compared = {"model": scores, "embedding": [a + b for a, b in zip(column["field_similarity"], column["operation_similarity"])],
                "untrained_sum": [sum(row) for row in zip(*(column[name] for name in SIMILARITIES))]}
    if tuned:
        compared["tuned_text"] = column["tuned_similarity"]
    kept = [i for i, e in enumerate(validation) if not (e.label and rules_find(e))]
    missed = {"links": sum(vy[i] for i in kept)}
    missed.update({name: float(average_precision_score([vy[i] for i in kept], [values[i] for i in kept]))
                   for name, values in compared.items()} if missed["links"] else dict.fromkeys(compared))
    single = {name: float(average_precision_score(vy, [row[i] for row in vx])) for i, name in enumerate(names)}
    report = {"validation_average_precision": float(average_precision_score(vy, scores)),
              "embedding_only_average_precision": float(average_precision_score(vy, compared["embedding"])),
              "untrained_sum_average_precision": float(average_precision_score(vy, compared["untrained_sum"])),
              "missed_by_rules": missed,  # the number that matters: links the rules would not find by name or path
              "validation_apis": len({e.api for e in validation}), "one_sided_features": one_sided(x, y),
              "single_feature_average_precision": single,  # shows whether training beats one simple signal
              "validation_by_kind": {}}
    report["gain_over_untrained_sum"] = gain(validation, scores, compared["untrained_sum"], kept, seed)
    # The hidden_name examples use abbreviations this project invented, so the gain must not depend on them.
    report["gain_without_made_up_names"] = gain(validation, scores, compared["untrained_sum"],
                                                [i for i in kept if validation[i].kind != "hidden_name"], seed)
    for kind in sorted({e.kind for e in validation}):
        rows = [i for i, e in enumerate(validation) if e.kind == kind]
        if len({vy[i] for i in rows}) == 2:
            report["validation_by_kind"][kind] = float(
                average_precision_score([vy[i] for i in rows], [scores[i] for i in rows]))
    return model, report


def gain(examples: list[Example], scores: list[float], untrained: list[float], rows: list[int], seed: int) -> dict:
    from sklearn.metrics import average_precision_score

    y, a, b = ([values[i] for i in rows] for values in ([e.label for e in examples], scores, untrained))
    providers = [examples[i].api.split("/")[0] for i in rows]
    result = {"links": sum(y), "providers": len(set(providers))}
    if not result["links"]:
        return result
    model, baseline = float(average_precision_score(y, a)), float(average_precision_score(y, b))
    low, high = provider_interval(y, a, b, providers, seed)
    return {**result, "model": model, "untrained_sum": baseline, "difference": model - baseline, "low": low, "high": high}


def provider_interval(y: list[int], a: list[float], b: list[float], providers: list[str], seed: int,
                      rounds: int = 1000) -> tuple[float, float]:
    """95% interval for how much better a ranks than b. Whole providers are drawn, as links in one API are alike."""
    import numpy as np
    from sklearn.metrics import average_precision_score

    y, a, b = np.array(y), np.array(a), np.array(b)
    rows: dict[str, list[int]] = {}
    for i, name in enumerate(providers):
        rows.setdefault(name, []).append(i)
    blocks, draw, gains = [np.array(r) for r in rows.values()], np.random.default_rng(seed), []
    for _ in range(rounds):
        at = np.concatenate([blocks[i] for i in draw.integers(len(blocks), size=len(blocks))])
        if y[at].any():
            gains.append(average_precision_score(y[at], a[at]) - average_precision_score(y[at], b[at]))
    return tuple(float(v) for v in np.percentile(gains, [2.5, 97.5]))


def one_sided(x: list[list[float]], y: list[int], least: int = 50) -> list[str]:
    """Yes/no features that only ever appear with one label: a shortcut in the labels, not something to learn."""
    found = []
    for i, name in enumerate(FEATURES):
        if {row[i] for row in x} <= {0.0, 1.0}:
            labels = [label for row, label in zip(x, y) if row[i]]
            if len(labels) >= least and len(set(labels)) == 1:
                found.append(name)
    return found


def rules_find(e: Example) -> bool:
    """Would the rules link this from names and paths? Schema references made the label, so they are hidden here."""
    bare = replace(e.field, schema_ref=None, object_ref=None)
    return bool(RuleMatcher().match([replace(e.operation, fields=(bare,), links=())], [e.resource]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--corpus", type=Path, required=True)
    parser.add_argument("--corpus-commit", required=True)
    parser.add_argument("--encoder-revision", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--seed", type=int, default=444)
    parser.add_argument("--fine-tune", action="store_true", help="also train the text model (about 7 minutes on an M2 Pro)")
    parser.add_argument("--text-model", type=Path, help="use this fine-tuned text model instead of training one")
    args = parser.parse_args()
    data, counts = collect(args.corpus, args.seed)
    encoder = CachedEncoder(SentenceEncoder(args.encoder_revision))
    args.output.mkdir(parents=True, exist_ok=True)
    train, tuned, extra = data["train"], None, {}
    if args.fine_tune or args.text_model:
        folder = args.text_model or args.output / "text-model"
        rest, train = hold_out(train)
        if args.fine_tune:
            tune(rest, TEXT_MODEL, args.encoder_revision, args.seed, EPOCHS, RATE,
                 lambda number, _: print(f"epoch {number} of {EPOCHS} done", flush=True)).save_pretrained(str(folder))
        tuned = CachedEncoder(SentenceEncoder(None, str(folder), local_only=True))
        extra = {"text_model_sha256": weights_hash(folder)}
    model, report = fit(train, data["validation"], encoder, args.seed, tuned)
    model.update(extra)
    model.update(encoder_revision=args.encoder_revision, corpus_commit=args.corpus_commit, seed=args.seed)
    report.update(specs=counts, examples={split: dict(Counter(f"{e.kind}:{e.label}" for e in rows))
                                          for split, rows in data.items()})
    (args.output / "model.json").write_text(json.dumps(model, indent=2))
    (args.output / "training-report.json").write_text(json.dumps(report, indent=2))
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
