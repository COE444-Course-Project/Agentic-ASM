"""Data for the dashboard's Matcher tab: which known data do an API version's new endpoints reach?"""
from __future__ import annotations

import json
import logging
from pathlib import Path
import threading

from evolve.matching.learned import LearnedMatcher
from evolve.matching.rules import RuleMatcher
from evolve.resources import build_resources
from evolve.spec_index import SpecError, SpecIndex, index_spec, parse_spec
from evolve.version_diff import added_operations

ROOT = Path(__file__).resolve().parent.parent
MODEL_DIR = ROOT / "research" / "models" / "m0"
TUNED_DIR = ROOT / "research" / "models" / "m1"  # needs text-model/, which is too large for git; research/results/m0/README.md says how to make it
GATE_RESULT = ROOT / "research" / "results" / "m0" / "gate.json"
EARLIER = ("These links use the earlier trained model, because the better one is not on this computer. "
           "research/results/m0/README.md says how to build it.")
RULES_ONLY = "The trained model is not available here, so these links come from rules only. "
EXAMPLES = Path(__file__).resolve().parent / "examples"
MAX_BYTES = 2_000_000
MAX_COMPARISONS = 100_000  # field and resource combinations; with MAX_TEXTS, keeps the largest click near ten seconds
MAX_TEXTS = 6_000

_lock = threading.Lock()
_loaded = {}


class PanelError(ValueError):
    pass


def _model_dir() -> Path:
    return TUNED_DIR if (TUNED_DIR / "text-model" / "model.safetensors").is_file() else MODEL_DIR


def _encoder(revision: str | None, folder: Path | None = None):
    """Load the text model once, from this machine only: a click must not start a download."""
    with _lock:
        key = revision or str(folder)
        if key not in _loaded:
            from evolve.matching.embedding import TEXT_MODEL, SentenceEncoder
            _loaded[key] = SentenceEncoder(revision, str(folder or TEXT_MODEL), local_only=True)
        return _loaded[key]


def _read(text, label: str) -> SpecIndex:
    if not isinstance(text, str) or not text.strip():
        raise PanelError(f"{label}: choose an OpenAPI file.")
    if len(text) > MAX_BYTES:
        raise PanelError(f"{label}: this file is too large. The limit is 2 MB.")
    try:
        return index_spec(parse_spec(text, is_json=text.lstrip().startswith("{")))
    except SpecError:
        raise PanelError(f"{label}: this is not an OpenAPI file the Matcher can read.") from None


def trained_matcher() -> tuple[LearnedMatcher | None, str | None]:
    try:
        folder = _model_dir()
        return LearnedMatcher.load(folder / "model.json", _encoder), None if folder == TUNED_DIR else EARLIER
    except ImportError:
        return None, RULES_ONLY + "Install requirements-ml.txt to turn it on."
    except Exception:  # whatever is wrong with the model files, the rules still work
        logging.getLogger(__name__).exception("matcher model could not be loaded")
        return None, RULES_ONLY + "Its files could not be loaded; running the training command once downloads them."


def compare(old_text, new_text) -> dict:
    old, new = _read(old_text, "Old version"), _read(new_text, "New version")
    added, resources = added_operations(old, new), build_resources(old)
    fields = sum(len(op.fields) for op in added)
    if (fields + len(added)) * len(resources) > MAX_COMPARISONS or fields + len(added) + len(resources) > MAX_TEXTS:
        raise PanelError("These versions differ too much to compare here. Try two versions closer together.")
    learned, note = trained_matcher()
    links: dict[tuple[str, str], dict] = {}
    for name, matcher in (("rules", RuleMatcher()), ("model", learned)):
        for m in matcher.match(added, resources) if matcher else ():
            link = links.setdefault((m.operation, m.resource), {
                "resource": m.resource, "via": m.via_field, "signal": m.signal, "by": [], "score": None})
            link["by"].append(name)
            if name == "model":
                link["score"] = m.score
    return {
        "old": {"title": old.title, "version": old.version, "endpoints": len(old.operations)},
        "new": {"title": new.title, "version": new.version, "endpoints": len(new.operations)},
        "resources": [r.id for r in resources], "note": note,
        "endpoints": [{"method": op.method, "path": op.path, "summary": op.summary,
                       "matches": [link for (key, _), link in links.items() if key == op.key]} for op in added]}


def example() -> dict:
    texts = [(EXAMPLES / f"shop-v{n}.json").read_text(encoding="utf-8") for n in (1, 2)]
    return {**compare(*texts), "example": True}


def _json(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


def facts() -> dict:
    """What is known about the trained model, read from the saved reports and never typed in here."""
    missed = (_json(_model_dir() / "training-report.json") or {}).get("missed_by_rules") or {}
    return {"model_score": missed.get("model"), "untrained_score": missed.get("untrained_sum"),
            "similarity_score": missed.get("embedding"), "gate": _json(GATE_RESULT)}
