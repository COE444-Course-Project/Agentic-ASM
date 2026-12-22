"""Rule matches first, then another matcher fills the remaining budget."""
from evolve.matching.base import Match, Matcher
from evolve.resources import Resource
from evolve.spec_index import Operation


class RulesThen:
    def __init__(self, rules: Matcher, filler: Matcher):
        self.rules, self.filler = rules, filler

    def match(self, operations: list[Operation], resources: list[Resource]) -> list[Match]:
        first = self.rules.match(operations, resources)
        taken = {(m.operation, m.resource) for m in first}
        return first + [m for m in self.filler.match(operations, resources) if (m.operation, m.resource) not in taken]
