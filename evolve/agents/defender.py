"""Defender agent.

A language model proposes the guard rule for a proven flaw. The existing
Responder writes each candidate, replays the attack and replays normal use, and
keeps the rule only if the attack now fails and no legitimate request is lost.
A malformed or wrong rule is dropped or rolled back, so the model can suggest
freely without any risk to what the loop reports.

describe() gathers the plain facts the model needs. It decides nothing.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Protocol

from evolve.attack import Attempt, Explorer, leaves, parameters
from evolve.guard import Rule
from evolve.repair import owner_sources


def _shape(endpoint: str) -> str:
    return re.sub(r"\{[^{}]*\}", "{}", endpoint.strip())


def _real_source(spec: "RuleSpec", operations: dict) -> str | None:
    """owner_of and in_own_list make the guard send a request of its own, owner_of even as staff. So their
    source must be a read this API really offers: with one {parameter} for the object's id, or for a list
    with none. The model may call the parameter anything. Returns the endpoint's real name, or None."""
    wanted = 1 if spec.check == "owner_of" else 0
    return next((key for key, op in operations.items() if op.method == "GET" and len(parameters(op.path)) == wanted
                 and _shape(key) == _shape(spec.source)), None)


@dataclass(frozen=True)
class RuleSpec:
    """One proposed rule, as the model names it. Built into a real Rule only if it is valid."""
    check: str
    where: str = ""
    field: str = ""
    source: str = ""
    result: str = ""


class RuleProposer(Protocol):
    def propose(self, context: dict) -> list[RuleSpec]: ...


def describe(explorer: Explorer, attempt: Attempt, owner_reply, resource: str | None) -> dict:
    """Facts for the model: what the attack sent, what the owner's reply holds, and where owners can be looked up."""
    op = attempt.operation
    sent = [{"where": s.where, "field": s.field} for s in attempt.sent]
    reply_fields = (sorted({p for p, _ in leaves(owner_reply.data)})
                    if op.method == "GET" and owner_reply and owner_reply.ok else [])
    sources = [{"resource": r, "endpoint": key, "owner_field": where}
               for r, key, where, _ in owner_sources(explorer, attempt.owner)]
    return {"operation": op.key, "method": op.method, "resource": resource,
            "sent": sent, "reply_fields": reply_fields, "sources": sources,
            "checks": ["caller_is", "owner_in_reply", "owner_of", "in_own_list"]}


def candidates(proposer: RuleProposer, explorer: Explorer, attempt: Attempt, owner_reply, resource: str | None) -> list[Rule]:
    """Turn the model's specs into real Rules, dropping any the guard would reject."""
    rules: list[Rule] = []
    for spec in proposer.propose(describe(explorer, attempt, owner_reply, resource)):
        source = spec.source
        if spec.check in ("owner_of", "in_own_list"):
            source = _real_source(spec, explorer.operations)
            if not source:
                continue
        try:
            rules.append(Rule(attempt.operation.key, spec.check, spec.where, spec.field, source, spec.result))
        except (ValueError, TypeError):
            continue
    return list(dict.fromkeys(rules))
