"""Deterministic matcher: path, name, shared schema and OpenAPI links."""
from evolve.matching.base import Match, ranked, signal_for
from evolve.names import id_target, resource_key, tokens
from evolve.resources import Resource, path_resources, specific_identifiers
from evolve.spec_index import Operation

VERSION = "rules-2"


class RuleMatcher:
    def match(self, operations: list[Operation], resources: list[Resource]) -> list[Match]:
        known = [(r, specific_identifiers(r)) for r in resources]
        return ranked([m for op in operations for r, specific in known if (m := self._one(op, r, specific))])

    def _one(self, op: Operation, resource: Resource, specific: set[str]) -> Match | None:
        def hit(via, signal):
            return Match(op.key, resource.id, via, signal, 1.0, VERSION)

        for literal, parameter in path_resources(op.path):
            if resource_key(literal) == resource.id:
                return hit(parameter, "path")
        for segment in op.path.split("/"):  # /orders/export reaches orders without naming one
            if segment and not segment.startswith("{") and resource_key(segment) == resource.id:
                return hit(segment, "path")
        for f in op.fields:
            if id_target(f.name) == resource.id or "".join(tokens(f.name)) in specific:
                return hit(f.json_path, signal_for(f))
            if {f.schema_ref, f.object_ref} & resource.schema_refs:
                return hit(f.json_path, signal_for(f))
        for target in op.links:
            if target in resource.operation_ids:
                return hit(target, "link")
        return None
