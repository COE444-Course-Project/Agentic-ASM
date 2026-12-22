"""Attacker agent, first slice.

A language model proposes which field of a new endpoint reaches which existing
resource. The existing attack code turns each proposal into a real cross-user
request and judges it, so a leak is reported only when the request truly returns
another person's data. The model only suggests; a wrong suggestion costs a few
requests and nothing else.

This stays inside the one rule the whole loop follows: the model proposes, and
plain code decides. AgentMatcher is shaped as a Matcher so the loop attacks and
verifies its guesses exactly like any other, which keeps the comparison with the
rule-only baseline honest.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from evolve.matching.base import Match, ranked
from evolve.resources import Resource
from evolve.spec_index import Operation


@dataclass(frozen=True)
class Pick:
    """One suggestion: put an id of `resource` into the request field `field`."""
    field: str      # the field's json_path, e.g. "ordNum" or a path parameter name
    resource: str   # the resource whose id to place there, e.g. "order"


class Proposer(Protocol):
    """Anything that can read an endpoint and name field-to-resource guesses.

    Kept abstract on purpose: the tests pass a fake that returns canned picks, and
    the live version (scripts/attack_proposer.py) asks a local model. Nothing here
    imports a model, so evolve/ carries no model dependency.
    """
    def propose(self, op: Operation, resources: list[str]) -> list[Pick]: ...


class AgentMatcher:
    """Wrap a Proposer as a Matcher. Every guess is kept only if the field really
    exists on the endpoint and the resource really exists, so a hallucinated name
    is dropped before it reaches the attack."""

    version = "agent-attacker-1"

    def __init__(self, proposer: Proposer, score: float = 0.5):
        self.proposer = proposer
        self.score = score

    def match(self, operations: list[Operation], resources: list[Resource]) -> list[Match]:
        known = {r.id for r in resources}
        ids = sorted(known)
        found: list[Match] = []
        for op in operations:
            fields = {f.json_path for f in op.fields if f.location in ("path", "query", "body")}
            seen: set[tuple[str, str]] = set()
            for pick in self.proposer.propose(op, ids):
                key = (pick.field, pick.resource)
                if pick.field in fields and pick.resource in known and key not in seen:
                    seen.add(key)
                    found.append(Match(op.key, pick.resource, pick.field, "request", self.score, self.version))
        return ranked(found)


class AgentAttacker:
    """The attacker proper: given an endpoint and the mapper's links, the model proposes
    the requests to try. Each proposal is one more field-to-resource link, grounded and
    judged exactly like the mapper's, so it can only ever find a leak, never claim one."""

    version = "agent-attacker-requests-1"

    def __init__(self, proposer: Proposer, score: float = 0.4):
        self.proposer = proposer
        self.score = score

    def links(self, op: Operation, resources: list[Resource]) -> list[Match]:
        known = {r.id for r in resources}
        fields = {f.json_path for f in op.fields if f.location in ("path", "query", "body")}
        found, seen = [], set()
        for pick in self.proposer.propose(op, sorted(known)):
            key = (pick.field, pick.resource)
            if pick.field in fields and pick.resource in known and key not in seen:
                seen.add(key)
                found.append(Match(op.key, pick.resource, pick.field, "request", self.score, self.version))
        return ranked(found)
