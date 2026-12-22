"""Build the list of known resources from one version of an API."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
import re

from evolve.names import GENERIC, id_target, is_identifier, resource_key, tokens
from evolve.spec_index import SpecIndex

SKIP_SEGMENT = re.compile(r"v[0-9]+([a-z]+[0-9]*)?|api|rest", re.I)


@dataclass(frozen=True)
class Resource:
    id: str
    name: str
    identifier_fields: tuple[str, ...] = ()
    evidence_operations: tuple[str, ...] = ()
    operation_ids: tuple[str, ...] = ()
    field_names: tuple[str, ...] = ()
    schema_refs: frozenset[str] = frozenset()  # for rules and labels, never a model feature


@dataclass
class _Draft:
    name: str
    identifiers: dict = field(default_factory=dict)
    operations: dict = field(default_factory=dict)
    operation_ids: dict = field(default_factory=dict)
    fields: dict = field(default_factory=dict)
    refs: set = field(default_factory=set)


def path_resources(path: str) -> list[tuple[str, str]]:
    """'/orders/{orderId}/items/{id}' -> [('orders', 'orderId'), ('items', 'id')]."""
    found, literal = [], None
    for segment in path.strip("/").split("/"):
        match = re.match(r"\{\+?([^}]*)\}", segment)
        if match:
            if literal:
                found.append((literal, match[1]))
            literal = None
        elif not SKIP_SEGMENT.fullmatch(segment):
            literal = segment
    return found


def build_resources(index: SpecIndex) -> list[Resource]:
    drafts: dict[str, _Draft] = {}
    for op in index.operations:
        pairs = path_resources(op.path)
        for literal, parameter in pairs:
            key = resource_key(literal)
            if not key:
                continue
            draft = drafts.setdefault(key, _Draft(literal))
            draft.identifiers[parameter] = None
            draft.operations[op.key] = None
            if op.operation_id:
                draft.operation_ids[op.operation_id] = None
        if pairs and op.method == "GET" and op.path.rstrip("/").endswith("}"):
            draft = drafts.get(resource_key(pairs[-1][0]))
            if draft:
                top = [f for f in op.fields if f.location == "response" and "." not in f.json_path.removeprefix("[].")]
                draft.fields.update(dict.fromkeys(f.name for f in top))
                draft.refs.update(f.schema_ref for f in top if f.schema_ref)
    for component, names in index.components.items():
        key = resource_key(component)
        identifiers = [n for n in names if n.lower() in ("id", "uuid") or (is_identifier(n) and id_target(n) == key)]
        if not key or (key not in drafts and not identifiers):
            continue
        draft = drafts.setdefault(key, _Draft(component))
        draft.identifiers.update(dict.fromkeys(identifiers))
        draft.fields.update(dict.fromkeys(names))
        draft.refs.add(component)
    # A component returned for several resources is a response wrapper unless it is named after this one.
    uses = Counter(ref for d in drafts.values() for ref in d.refs)
    for key, draft in drafts.items():
        draft.refs = {ref for ref in draft.refs if uses[ref] == 1 or resource_key(ref) == key}
    return [Resource(key, d.name, tuple(d.identifiers), tuple(d.operations), tuple(d.operation_ids),
                     tuple(d.fields), frozenset(d.refs))
            for key, d in sorted(drafts.items())]


def specific_identifiers(resource: Resource) -> set[str]:
    """Identifier names that point at this resource on their own, so never a bare 'id' or 'name'."""
    return {"".join(tokens(n)) for n in resource.identifier_fields if "".join(tokens(n)) not in GENERIC}
