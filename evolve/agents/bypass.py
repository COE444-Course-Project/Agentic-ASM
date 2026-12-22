"""Bypass hunter agent.

After a flaw is repaired, a language model names other endpoints in the current
version that might reach the same resource another way. Each suggestion becomes
a link that the ordinary attack path tries and the Judge decides, so a bypass is
reported only when another person's data really comes back through it.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from evolve.matching.base import Match
from evolve.spec_index import Operation


@dataclass(frozen=True)
class Route:
    """A proposed other way in: endpoint `operation`, whose field `field` holds an id of `resource`."""
    operation: str
    field: str
    resource: str


class RouteProposer(Protocol):
    def propose(self, resource: str, endpoints: list[dict]) -> list[Route]: ...


def routes(proposer: RouteProposer, resource: str, operations: list[Operation], score: float = 0.5,
           version: str = "agent-bypass-1") -> list[Match]:
    """Links to the given resource for endpoints that really exist and really have the named field."""
    by_key = {op.key: op for op in operations}
    described = [{"operation": op.key, "method": op.method, "path": op.path,
                  "fields": [f.json_path for f in op.fields if f.location in ("path", "query", "body")]}
                 for op in operations]
    found: list[Match] = []
    seen: set[tuple[str, str]] = set()
    for route in proposer.propose(resource, described):
        op = by_key.get(route.operation)
        fields = {f.json_path for f in op.fields if f.location in ("path", "query", "body")} if op else set()
        key = (route.operation, route.field)
        if op and route.field in fields and key not in seen:
            seen.add(key)
            found.append(Match(route.operation, resource, route.field, "request", score, version))
    return found
