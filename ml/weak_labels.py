"""Make noisy training examples from one spec. These train the model and never support a claim."""
from __future__ import annotations

from dataclasses import dataclass, replace
import random

from evolve.matching.rules import RuleMatcher
from evolve.names import id_target, is_identifier, resource_key, singular, tokens
from evolve.resources import Resource
from evolve.spec_index import Field, Operation, SpecIndex

IGNORED_COMPONENT = {"error", "problem", "status", "pagination", "page", "meta", "metadata", "link", "message"}
CERTAIN_NEGATIVE_TYPES = {"boolean", "number"}
CERTAIN_NEGATIVE_FORMATS = {"date", "date-time"}
NEGATIVES_PER_POSITIVE = 4
# Not all of these look like identifiers, so "no id word" cannot become a shortcut for "no link".
HIDDEN_SUFFIXES = ("Id", "Ref", "No", "Num", "Code")


@dataclass(frozen=True)
class Example:
    api: str
    kind: str  # same_object | embedded_object | hidden_name | non_identifier
    label: int
    operation: Operation
    field: Field
    resource: Resource


def _thin(names: tuple[str, ...], rng: random.Random) -> tuple[str, ...]:
    """Drop about half the names. Two uses of one schema would otherwise be trivially identical."""
    return tuple(n for n in names if rng.random() < .5)


def _hide(name: str, rng: random.Random) -> str:
    """'orderId' -> 'ordId', 'oNum', 'refCode'... Short names skip the 3-letter form, which would give them away."""
    target = id_target(name)
    return rng.choice([target[:1], "ref"] + ([target[:3]] if len(target) > 4 else [])) + rng.choice(HIDDEN_SUFFIXES)


def _usable(component: str | None, resource: Resource) -> bool:
    return (component in resource.schema_refs
            and not set(tokens(component)) & {singular(w) for w in IGNORED_COMPONENT})


def weak_examples(api: str, index: SpecIndex, resources: list[Resource], rng: random.Random,
                  limit: int = 300) -> list[Example]:
    if len(resources) < 2:
        return []  # no wrong answer to learn from
    rules, examples = RuleMatcher(), []

    def known_links(op: Operation, f: Field) -> set[str]:
        return {m.resource for m in rules.match([replace(op, fields=(f,), links=())], resources)}

    def add(kind: str, op: Operation, original: Field, shown: Field, positive: Resource):
        shown = replace(shown, siblings=_thin(shown.siblings, rng))
        examples.append(Example(api, kind, 1, op, shown, replace(positive, field_names=_thin(positive.field_names, rng))))
        avoid = known_links(op, original) | {positive.id}
        wrong = [r for r in resources if r.id not in avoid]
        for r in rng.sample(wrong, min(NEGATIVES_PER_POSITIVE, len(wrong))):
            examples.append(Example(api, kind, 0, op, shown, replace(r, field_names=_thin(r.field_names, rng))))

    operations = list(index.operations)
    rng.shuffle(operations)
    for op in operations:
        if len(examples) >= limit:
            break
        seen = set()
        for f in op.fields:
            for r in resources:
                elsewhere = any(key != op.key for key in r.evidence_operations)
                if (_usable(f.schema_ref, r) and is_identifier(f.name) and elsewhere
                        and ("same", f.schema_ref) not in seen):
                    seen.add(("same", f.schema_ref))
                    add("same_object", op, f, f, r)
                if _usable(f.object_ref, r) and ("embedded", f.name, r.id) not in seen:
                    seen.add(("embedded", f.name, r.id))
                    # Its description comes from the target component and would name the answer.
                    name = rng.choice([f.name, f"{f.name}Id"])
                    add("embedded_object", op, f, replace(f, name=name, type="string", description=""), r)
                if (id_target(f.name) == r.id and f.location != "path"
                        and ("hidden", f.name) not in seen):
                    seen.add(("hidden", f.name))
                    add("hidden_name", op, f, replace(f, name=_hide(f.name, rng)), r)
        certain = [f for f in op.fields if not is_identifier(f.name) and not f.object_ref
                   and (f.type in CERTAIN_NEGATIVE_TYPES or f.format in CERTAIN_NEGATIVE_FORMATS)]
        paths = {resource_key(part) for part in op.path.split("/") if part and not part.startswith("{")}
        others = [r for r in resources if r.id not in paths]
        if certain and others:
            examples.append(Example(api, "non_identifier", 0, op, rng.choice(certain), rng.choice(others)))
    return examples[:limit]
