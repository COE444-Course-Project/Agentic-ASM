"""The contract every matcher follows, so the loop and the gate can swap them freely."""
from dataclasses import dataclass
from typing import Protocol

from evolve.resources import Resource
from evolve.spec_index import Field, Operation


@dataclass(frozen=True)
class Match:
    operation: str
    resource: str
    via_field: str
    signal: str  # path | request | response | link
    score: float
    matcher_version: str


class Matcher(Protocol):
    def match(self, operations: list[Operation], resources: list[Resource]) -> list[Match]: ...


def signal_for(field: Field) -> str:
    return {"path": "path", "response": "response"}.get(field.location, "request")


def ranked(matches: list[Match]) -> list[Match]:
    """Best first, with a fixed order for ties so runs repeat exactly."""
    return sorted(matches, key=lambda m: (-m.score, m.operation, m.resource))
