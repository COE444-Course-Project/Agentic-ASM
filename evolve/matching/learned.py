"""Trained matcher. The model file is plain JSON, so loading it can never run code."""
from __future__ import annotations

import json
import math
from pathlib import Path

from evolve.matching.base import Match, ranked, signal_for
from evolve.matching.embedding import weights_hash
from evolve.matching.features import (FEATURES, TUNED_FEATURES, CachedEncoder, Encoder, field_text, link_text,
                                      operation_text, pair_features, resource_text)
from evolve.resources import Resource
from evolve.spec_index import Operation


class LearnedMatcher:
    def __init__(self, model: dict, encoder: Encoder, threshold: float | None = None, tuned: Encoder | None = None):
        if tuple(model["features"]) != (TUNED_FEATURES if tuned else FEATURES):
            raise ValueError("model was trained with different features; retrain it")
        self.tuned = CachedEncoder(tuned) if tuned else None
        self.model, self.encoder = model, CachedEncoder(encoder)
        self.threshold = model["threshold"] if threshold is None else threshold

    @classmethod
    def load(cls, path: Path, encoder_for, threshold: float | None = None) -> "LearnedMatcher":
        """encoder_for(revision, folder) opens a text model: the general one by revision, or a fine-tuned one by folder."""
        model = json.loads(Path(path).read_text())
        general, tuned = encoder_for(model["encoder_revision"], None), None
        if "text_model_sha256" in model:
            folder = Path(path).parent / "text-model"
            if weights_hash(folder) != model["text_model_sha256"]:
                raise ValueError("the text model is not the one this matcher was trained with")
            tuned = encoder_for(None, folder)
        return cls(model, general, threshold, tuned)

    def probability(self, values: list[float]) -> float:
        m = self.model
        z = m["intercept"] + sum(c * (v - mean) / scale for c, v, mean, scale
                                 in zip(m["coef"], values, m["mean"], m["scale"]))
        return 1 / (1 + math.exp(-max(-60.0, min(60.0, z))))

    def match(self, operations: list[Operation], resources: list[Resource]) -> list[Match]:
        self.encoder.warm([field_text(f) for op in operations for f in op.fields]
                          + [operation_text(op) for op in operations] + [resource_text(r) for r in resources])
        if self.tuned:
            self.tuned.warm([link_text(op, f) for op in operations for f in op.fields] + [resource_text(r) for r in resources])
        found = []
        for op in operations:
            for r in resources:
                scored = [(self.probability(pair_features(op, f, r, self.encoder, self.tuned)), f) for f in op.fields]
                if scored:
                    score, f = max(scored, key=lambda pair: pair[0])
                    if score >= self.threshold:
                        found.append(Match(op.key, r.id, f.json_path, signal_for(f), score, self.model["version"]))
        return ranked(found)
