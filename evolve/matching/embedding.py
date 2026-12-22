"""Untrained baseline: plain text similarity from a general pretrained model."""
import hashlib
from pathlib import Path

from evolve.matching.base import Match, ranked, signal_for
from evolve.matching.features import CachedEncoder, Encoder, field_text, operation_text, resource_text
from evolve.resources import Resource
from evolve.spec_index import Operation

VERSION = "embedding-2"


TEXT_MODEL = "sentence-transformers/all-MiniLM-L6-v2"


def weights_hash(folder: Path) -> str:
    """One hash over every file that changes what the text model says: weights, vocabulary and settings."""
    total = hashlib.sha256()
    files = [p for p in Path(folder).rglob("*") if p.is_file() and p.suffix in (".safetensors", ".json", ".txt")]
    for path in sorted(files, key=lambda p: p.relative_to(folder).as_posix()):
        total.update(f"{path.relative_to(folder).as_posix()}:{hashlib.sha256(path.read_bytes()).hexdigest()}\n".encode())
    return total.hexdigest()


class SentenceEncoder:
    """all-MiniLM-L6-v2 at a fixed revision. Imported lazily so rules need no ML packages."""

    def __init__(self, revision: str | None, name: str = TEXT_MODEL,
                 local_only: bool = False):
        from sentence_transformers import SentenceTransformer
        self.model = SentenceTransformer(name, revision=revision, local_files_only=local_only)

    def encode(self, texts: list[str]) -> list[list[float]]:
        return self.model.encode(texts, normalize_embeddings=True, show_progress_bar=False).tolist()


class EmbeddingMatcher:
    def __init__(self, encoder: Encoder, threshold: float):
        self.encoder, self.threshold = CachedEncoder(encoder), threshold

    def match(self, operations: list[Operation], resources: list[Resource]) -> list[Match]:
        self.encoder.warm([field_text(f) for op in operations for f in op.fields]
                          + [operation_text(op) for op in operations] + [resource_text(r) for r in resources])
        found = []
        for op in operations:
            for r in resources:
                # Same text as the trained matcher reads: the field, and the operation's path and summary.
                about = self.encoder.similarity(operation_text(op), resource_text(r))
                scored = [((self.encoder.similarity(field_text(f), resource_text(r)) + about) / 2, f) for f in op.fields]
                if scored:
                    score, f = max(scored, key=lambda pair: pair[0])
                    if score >= self.threshold:
                        found.append(Match(op.key, r.id, f.json_path, signal_for(f), score, VERSION))
        return ranked(found)
