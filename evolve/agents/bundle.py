"""The four agents, gathered so the loop can take them as one optional bundle.

When the bundle is absent the loop runs its rule-only baseline unchanged. When it
is present the model proposes at every decision and the existing deterministic
checks verify every proposal.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from evolve.agents.attacker import AgentAttacker, AgentMatcher
from evolve.agents.bypass import RouteProposer
from evolve.agents.defender import RuleProposer


@dataclass
class Agents:
    mapper: AgentMatcher          # links a new endpoint's field to an existing resource
    attacker: AgentAttacker       # proposes further requests to try on that endpoint
    defender: RuleProposer        # proposes the guard rule for a proven flaw
    bypass: RouteProposer         # proposes other routes to a repaired resource
    record: Callable[[], dict] | None = None  # says which model answered and how often its replies were unusable
