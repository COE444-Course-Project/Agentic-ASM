"""Sample version pairs for hand labelling, check the sheets and measure agreement.

  python -m evaluation.gold count --corpus DIR
  python -m evaluation.gold sample --corpus DIR --output gold/pilot --count 10
  python -m evaluation.gold sample --corpus DIR --output gold/final --count N --skip 10
  python -m evaluation.gold compare gold/pilot annotator-a.csv annotator-b.csv
"""
from __future__ import annotations

import argparse
from collections import Counter
import csv
import hashlib
import json
from pathlib import Path
import random

from evolve.resources import build_resources
from evolve.spec_index import SpecError, SpecIndex, index_spec, load_spec
from evolve.version_diff import added_operations
from ml.corpus import assign_splits, comparable, excluded_names, find_specs, versions_by_api

MAX_ADDED = 40  # every new operation is labelled, so a pair must stay small enough to finish
PER_PROVIDER = 5  # Google holds most non-Azure histories; do not let it dominate
COLUMNS = ("pair", "operation", "summary", "fields", "resources", "via_field", "notes")


class LabelError(ValueError):
    pass


def _cell(text: str) -> str:
    """Spec text is untrusted; stop spreadsheets from running it as a formula."""
    text = " ".join(str(text).split())
    return "'" + text if text[:1] in "=+-@" else text


def candidate_pairs(root: Path, seed: int):
    names = excluded_names()
    refs, _ = find_specs(root, names)
    splits = assign_splits(refs)
    grouped = versions_by_api(comparable([r for r in refs if splits[r.provider] == "gold"]))
    apis = sorted(grouped)
    random.Random(seed).shuffle(apis)
    per_provider = Counter()
    for api in apis:
        versions = grouped[api]
        if per_provider[versions[0].provider] >= PER_PROVIDER:
            continue
        steps = list(zip(versions, versions[1:]))
        random.Random(f"{seed}:{api}").shuffle(steps)
        for old_ref, new_ref in steps:
            try:
                old, new = index_spec(load_spec(old_ref.path)), index_spec(load_spec(new_ref.path))
            except SpecError:
                continue
            if any(name in new.title.lower() for name in names):
                continue
            added = added_operations(old, new)
            if 1 <= len(added) <= MAX_ADDED and build_resources(old):
                per_provider[old_ref.provider] += 1
                yield api, old_ref, new_ref, old, added
                break  # one pair per API


def write_sample(root: Path, output: Path, count: int, skip: int, seed: int) -> int:
    if (output / "pairs.json").exists():
        raise FileExistsError(f"{output} already holds a sample; labels must not be overwritten")
    output.mkdir(parents=True, exist_ok=True)
    pairs, rows, known = [], [], []
    for number, (api, old_ref, new_ref, old, added) in enumerate(candidate_pairs(root, seed)):
        if number < skip:
            continue
        if len(pairs) == count:
            break
        pair = f"P{number:03d}"
        pairs.append({"pair": pair, "api": api, "provider": old_ref.provider,
                      **{side: {"version": ref.version, "path": str(ref.path.relative_to(root)),
                                "sha256": hashlib.sha256(ref.path.read_bytes()).hexdigest()}
                         for side, ref in (("old", old_ref), ("new", new_ref))}})
        for r in build_resources(old):
            known.append({"pair": pair, "resource": r.id, "name": _cell(r.name),
                          "example_operations": _cell("; ".join(r.evidence_operations[:3])),
                          "fields": _cell(", ".join(r.field_names[:15]))})
        for op in added:
            fields = "; ".join(f"{f.location}:{f.json_path}" for f in op.fields[:60])
            rows.append({"pair": pair, "operation": op.key, "summary": _cell(op.summary), "fields": _cell(fields),
                         "resources": "", "via_field": "", "notes": ""})
    (output / "pairs.json").write_text(json.dumps({"seed": seed, "skip": skip, "pairs": pairs}, indent=2))
    for name, columns, data in (("to-label.csv", COLUMNS, rows),
                                ("known-resources.csv", ("pair", "resource", "name", "example_operations", "fields"), known)):
        with (output / name).open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, columns)
            writer.writeheader()
            writer.writerows(data)
    return len(pairs)


def _read(path: Path) -> list[dict]:
    with Path(path).open(newline="", encoding="utf-8-sig") as handle:
        return list(csv.DictReader(handle))


def read_labels(folder: Path, sheet: Path) -> dict[tuple[str, str], frozenset[str]]:
    """Resources are ids separated by ';', NONE, or OTHER:<name> for one missing from the list."""
    known: dict[str, set[str]] = {}
    for row in _read(folder / "known-resources.csv"):
        known.setdefault(row["pair"], set()).add(row["resource"])
    expected = {(r["pair"], r["operation"]) for r in _read(folder / "to-label.csv")}
    labels = {}
    for line, row in enumerate(_read(sheet), start=2):
        key = (row["pair"], row["operation"])
        values = [v.strip() for v in row["resources"].split(";") if v.strip()]
        if key not in expected or key in labels:
            raise LabelError(f"{sheet} line {line}: unexpected or repeated operation {key}")
        if not values:
            raise LabelError(f"{sheet} line {line}: not labelled; write NONE if it reaches no resource")
        if "NONE" in values and len(values) > 1:
            raise LabelError(f"{sheet} line {line}: NONE cannot be combined with a resource")
        chosen = {("other:" + v[6:].strip().lower()) if v.upper().startswith("OTHER:") else v for v in values} - {"NONE"}
        unknown = {v for v in chosen if not v.startswith("other:")} - known.get(row["pair"], set())
        if unknown:
            raise LabelError(f"{sheet} line {line}: unknown resource {sorted(unknown)}")
        labels[key] = frozenset(chosen)
    if missing := expected - set(labels):
        raise LabelError(f"{sheet}: {len(missing)} operation(s) missing, first {sorted(missing)[0]}")
    return labels


def compare(folder: Path, a: Path, b: Path) -> dict:
    """Cohen's kappa over every (new operation, known resource) decision."""
    first, second = read_labels(folder, a), read_labels(folder, b)
    known: dict[str, set[str]] = {}
    for row in _read(folder / "known-resources.csv"):
        known.setdefault(row["pair"], set()).add(row["resource"])
    both = only_a = only_b = neither = 0
    for key in first:
        for r in known[key[0]] | first[key] | second[key]:
            in_a, in_b = r in first[key], r in second[key]
            both += in_a and in_b
            only_a += in_a and not in_b
            only_b += in_b and not in_a
            neither += not in_a and not in_b
    total = both + only_a + only_b + neither
    observed = (both + neither) / total
    chance = ((both + only_a) * (both + only_b) + (neither + only_b) * (neither + only_a)) / total ** 2
    return {"decisions": total, "kappa": 1.0 if chance == 1 else (observed - chance) / (1 - chance),
            "disagreements": [{"pair": k[0], "operation": k[1], "a": sorted(first[k]), "b": sorted(second[k])}
                              for k in sorted(first) if first[k] != second[k]]}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    count = commands.add_parser("count", help="how many pairs exist, and how many operations they hold")
    count.add_argument("--corpus", type=Path, required=True)
    count.add_argument("--seed", type=int, default=444)
    sample = commands.add_parser("sample")
    sample.add_argument("--corpus", type=Path, required=True)
    sample.add_argument("--output", type=Path, required=True)
    sample.add_argument("--count", type=int, required=True)
    sample.add_argument("--skip", type=int, default=0)
    sample.add_argument("--seed", type=int, default=444)
    check = commands.add_parser("compare")
    check.add_argument("folder", type=Path)
    check.add_argument("a", type=Path)
    check.add_argument("b", type=Path)
    args = parser.parse_args()
    if args.command == "count":
        found = [(old_ref.provider, len(added)) for _, old_ref, _, _, added in candidate_pairs(args.corpus, args.seed)]
        print(json.dumps({"pairs": len(found), "new_operations": sum(n for _, n in found),
                          "pairs_by_provider": dict(Counter(p for p, _ in found).most_common())}, indent=2))
    elif args.command == "sample":
        made = write_sample(args.corpus, args.output, args.count, args.skip, args.seed)
        print(f"wrote {made} pair(s) to {args.output}")
        if made < args.count:
            raise SystemExit(f"only {made} of {args.count} requested pairs are available")
    else:
        print(json.dumps(compare(args.folder, args.a, args.b), indent=2))


if __name__ == "__main__":
    main()
