"""Find specs in a local APIs.guru checkout and assign each provider to one split."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
from pathlib import Path
import re

SPEC_NAMES = ("openapi.yaml", "openapi.json", "swagger.yaml", "swagger.json")
VERSION = re.compile(r"v?[0-9]+([._-][0-9]+)*(-preview)?", re.I)
MAX_BYTES = 5_000_000
AZURE = {"azure.com", "windows.net"}  # both publish the same Azure services
EXCLUDED_FILE = Path(__file__).with_name("excluded_apis.txt")


@dataclass(frozen=True)
class SpecRef:
    provider: str
    api: str  # provider, or provider/service
    version: str
    path: Path


def assign_splits(refs: list[SpecRef]) -> dict[str, str]:
    """Give every provider one split.

    Gold needs version history, which is rare outside Azure, so every other provider with an API in two or more
    comparable versions is gold. Training needs no history: it gets Azure and the single-version providers.
    """
    gold = {r[0].provider for r in versions_by_api(comparable(refs)).values() if len(r) > 1} - AZURE
    splits = {}
    for provider in {r.provider for r in refs}:
        bucket = int(hashlib.sha256(f"m0:{provider}".encode()).hexdigest(), 16) % 100
        splits[provider] = ("gold" if provider in gold else
                            "train" if provider in AZURE or bucket < 85 else "validation")
    return splits


def excluded_names(path: Path = EXCLUDED_FILE) -> list[str]:
    lines = (line.strip().lower() for line in path.read_text().splitlines())
    return [line for line in lines if line and not line.startswith("#")]


def is_excluded(text: str, names: list[str]) -> bool:
    """Whole words only: 'crapi' must not match 'webscraping'."""
    def words(value: str) -> str:
        return f" {' '.join(re.findall('[a-z0-9]+', value.lower()))} "
    return any(words(name) in words(text) for name in names)


def find_specs(root: Path, excluded: list[str]) -> tuple[list[SpecRef], dict[str, int]]:
    """Return usable specs plus a count of everything skipped, so nothing disappears silently."""
    base = Path(root) / "APIs"
    if not base.is_dir():
        raise FileNotFoundError(f"{base} not found; is this an openapi-directory checkout?")
    refs, skipped = [], {"excluded": 0, "too_large": 0}
    for path in sorted(p for name in SPEC_NAMES for p in base.rglob(name)):
        parts = path.relative_to(base).parts[:-1]
        if len(parts) < 2:
            continue
        if is_excluded("/".join(parts), excluded):
            skipped["excluded"] += 1
        elif path.stat().st_size > MAX_BYTES:
            skipped["too_large"] += 1
        else:
            refs.append(SpecRef(parts[0], "/".join(parts[:-1]), parts[-1], path))
    return refs, skipped


def version_key(version: str) -> tuple[int, ...]:
    return tuple(int(n) for n in re.findall(r"[0-9]+", version))


def versions_by_api(refs: list[SpecRef]) -> dict[str, list[SpecRef]]:
    grouped: dict[str, list[SpecRef]] = {}
    for ref in refs:
        grouped.setdefault(ref.api, []).append(ref)
    return {api: sorted(items, key=lambda r: (version_key(r.version), r.version)) for api, items in grouped.items()}


def comparable(refs: list[SpecRef]) -> list[SpecRef]:
    return [r for r in refs if VERSION.fullmatch(r.version)]
