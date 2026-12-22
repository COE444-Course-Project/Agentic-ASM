"""Train the first learned matcher on weak labels.

  python -m ml.train_matcher --corpus DIR --corpus-commit SHA --encoder-revision SHA --output models/m0
"""
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import random

from evolve.matching.embedding import SentenceEncoder
from evolve.matching.features import (FEATURES, CachedEncoder, field_text, operation_text, pair_features,
                                      resource_text)
from evolve.resources import build_resources
from evolve.spec_index import SpecError, index_spec, load_spec
from ml.corpus import assign_splits, excluded_names, find_specs, is_excluded, versions_by_api
from ml.weak_labels import Example, weak_examples

PROVIDER_LIMIT = 2000


def collect(root: Path, seed: int) -> tuple[dict[str, list[Example]], dict]:
    refs, skipped = find_specs(root, excluded_names())
    names, splits = excluded_names(), assign_splits(refs)
    counts, per_provider = Counter(skipped), Counter()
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
        counts["used"] += 1
    return data, dict(counts)


def to_matrix(examples: list[Example], encoder: CachedEncoder) -> tuple[list[list[float]], list[int]]:
    encoder.warm(t for e in examples for t in (field_text(e.field), operation_text(e.operation), resource_text(e.resource)))
    return [pair_features(e.operation, e.field, e.resource, encoder) for e in examples], [e.label for e in examples]


def fit(train: list[Example], validation: list[Example], encoder: CachedEncoder, seed: int) -> tuple[dict, dict]:
    from sklearn.linear_model import LogisticRegression
    from sklearn.metrics import average_precision_score, precision_recall_curve
    from sklearn.preprocessing import StandardScaler

    x, y = to_matrix(train, encoder)
    vx, vy = to_matrix(validation, encoder)
    if len(set(y)) < 2 or len(set(vy)) < 2:
        raise ValueError("training and validation data both need positive and negative examples")
    scaler = StandardScaler().fit(x)
    classifier = LogisticRegression(class_weight="balanced", max_iter=1000, random_state=seed)
    classifier.fit(scaler.transform(x), y)
    scores = classifier.predict_proba(scaler.transform(vx))[:, 1].tolist()
    precision, recall, thresholds = precision_recall_curve(vy, scores)
    f1 = [2 * p * r / (p + r) if p + r else 0 for p, r in zip(precision[:-1], recall[:-1])]
    model = {"version": "learned-1", "features": list(FEATURES), "mean": scaler.mean_.tolist(),
             "scale": scaler.scale_.tolist(), "coef": classifier.coef_[0].tolist(),
             "intercept": float(classifier.intercept_[0]),
             "threshold": float(thresholds[max(range(len(f1)), key=f1.__getitem__)])}
    single = {name: float(average_precision_score(vy, [row[i] for row in vx])) for i, name in enumerate(FEATURES)}
    report = {"validation_average_precision": float(average_precision_score(vy, scores)),
              "embedding_only_average_precision": single["field_similarity"],
              "single_feature_average_precision": single,  # shows whether training beats one simple signal
              "validation_by_kind": {}}
    for kind in sorted({e.kind for e in validation}):
        rows = [i for i, e in enumerate(validation) if e.kind == kind]
        if len({vy[i] for i in rows}) == 2:
            report["validation_by_kind"][kind] = float(
                average_precision_score([vy[i] for i in rows], [scores[i] for i in rows]))
    return model, report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--corpus", type=Path, required=True)
    parser.add_argument("--corpus-commit", required=True)
    parser.add_argument("--encoder-revision", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--seed", type=int, default=444)
    args = parser.parse_args()
    data, counts = collect(args.corpus, args.seed)
    encoder = CachedEncoder(SentenceEncoder(args.encoder_revision))
    model, report = fit(data["train"], data["validation"], encoder, args.seed)
    model.update(encoder_revision=args.encoder_revision, corpus_commit=args.corpus_commit, seed=args.seed)
    report.update(specs=counts, examples={split: dict(Counter(f"{e.kind}:{e.label}" for e in rows))
                                          for split, rows in data.items()})
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / "model.json").write_text(json.dumps(model, indent=2))
    (args.output / "training-report.json").write_text(json.dumps(report, indent=2))
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
