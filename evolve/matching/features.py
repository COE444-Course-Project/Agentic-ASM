"""Numbers describing one (field, resource) pair. Schema component names are never read here."""
from __future__ import annotations

import math
from typing import Protocol

from evolve.names import GENERIC, is_identifier, tokens
from evolve.resources import Resource, specific_identifiers
from evolve.spec_index import Field, Operation

FEATURES = ("token_overlap", "trigram", "name_contains_resource", "is_identifier", "is_generic", "known_identifier",
            "sibling_overlap", "description_mentions", "in_path", "in_query", "in_body",
            "in_response", "field_similarity", "operation_similarity")
TUNED_FEATURES = (*FEATURES, "tuned_similarity")  # with a text model that was itself trained on links


class Encoder(Protocol):
    def encode(self, texts: list[str]) -> list[list[float]]:
        """Return one unit-length vector per text."""


class CachedEncoder:
    def __init__(self, encoder: Encoder):
        self.encoder, self.cache = encoder, {}

    def warm(self, texts) -> None:
        missing = sorted({t for t in texts if t not in self.cache})
        if missing:
            # A lone surrogate from a broken spec would crash the tokenizer.
            self.cache.update(zip(missing, self.encoder.encode([t.encode("utf-8", "replace").decode() for t in missing])))

    def similarity(self, a: str, b: str) -> float:
        self.warm((a, b))
        return float(math.sumprod(self.cache[a], self.cache[b]))


def field_text(f: Field) -> str:
    return f"{' '.join(tokens(f.name))}. {f.description[:200]}".strip()


def link_text(op: Operation, f: Field) -> str:
    """What the fine-tuned text model reads about a field: the field, its endpoint and its neighbours."""
    near = ", ".join(" ".join(tokens(s)) for s in f.siblings[:8])
    return f"{field_text(f)} | {operation_text(op)} | {near}"


def resource_text(r: Resource) -> str:
    return f"{' '.join(tokens(r.name))}: {', '.join(' '.join(tokens(n)) for n in r.field_names[:12])}"


def operation_text(op: Operation) -> str:
    return f"{' '.join(tokens(op.path))}. {op.summary[:200]}".strip()


def _jaccard(a: set, b: set) -> float:
    return len(a & b) / len(a | b) if a | b else 0.0


def _trigrams(text: str) -> set[str]:
    padded = f"  {text} "
    return {padded[i:i + 3] for i in range(len(padded) - 2)}


def pair_features(op: Operation, f: Field, r: Resource, encoder: CachedEncoder,
                  tuned: CachedEncoder | None = None) -> list[float]:
    name, target = tokens(f.name), tokens(r.name)
    joined = "".join(name)
    values = (
        _jaccard(set(name) - GENERIC, set(target)),
        _jaccard(_trigrams(joined), _trigrams("".join(target))),
        r.id in joined,
        is_identifier(f.name),
        joined in GENERIC,
        joined in specific_identifiers(r),
        _jaccard({"".join(tokens(s)) for s in f.siblings}, {"".join(tokens(s)) for s in r.field_names}),
        bool(target) and set(target) <= set(tokens(f.description)),
        f.location == "path", f.location == "query", f.location == "body", f.location == "response",
        encoder.similarity(field_text(f), resource_text(r)),
        encoder.similarity(operation_text(op), resource_text(r)),
        *(() if tuned is None else (tuned.similarity(link_text(op, f), resource_text(r)),)),
    )
    return [float(v) for v in values]
