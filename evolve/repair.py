"""Propose a rule for a confirmed flaw, and keep it only if the attack fails and normal use still works."""
from __future__ import annotations

from dataclasses import replace
from itertools import product

from evolve.attack import Attempt, Explorer, Judge, leaves, parameters
from evolve.names import tokens
from evolve.guard import Rule, Rules
from evolve.target import dig

MAX_PAIRS = 6  # combinations of two rules to try when one is not enough
PAGES = {"page", "limit", "offset", "cursor", "skip", "perpage", "pagesize", "after", "before", "next", "nextpage", "pagetoken",
         "nextpagetoken", "nextcursor", "hasmore", "continuationtoken", "size"}


def has_pages(op, data) -> bool:
    """A list that comes in parts cannot prove that something is missing from it."""
    names = [f.name for f in op.fields if f.location == "query"] + (list(data) if isinstance(data, dict) else [])
    return any("".join(tokens(n)) in PAGES for n in names)


def proposals(explorer: Explorer, attempt: Attempt, owner_reply, resource: str | None = None) -> list[Rule]:
    """Candidate rules, most direct first. `resource` is the earlier resource this endpoint reaches, if known."""
    target, owner, op = explorer.target, attempt.owner, attempt.operation
    found, named = [], {str(s.value) for s in attempt.sent}
    for s in attempt.sent:
        if explorer.is_person(owner, s.field, s.value, op.path):
            found.append(Rule(op.key, "caller_is", s.where, s.field))
    reply = list(leaves(owner_reply.data)) if op.method == "GET" and owner_reply and owner_reply.ok else []
    found += [Rule(op.key, "owner_in_reply", field=path)
              for path in dict.fromkeys(p for p, v in reply if explorer.is_person(owner, p, v, op.path))]
    places = [(s.where, s.field, str(s.value)) for s in attempt.sent] + \
        [("reply", path, str(v)) for path, v in reply if v is not None and str(v) not in named]
    if target.lookup:
        sources = owner_sources(explorer, owner)
        sources.sort(key=lambda source: source[0] != resource)
        found += [Rule(op.key, "owner_of", where, name, source, result)
                  for _, source, result, ids in sources if source != op.key
                  for where, name, value in places if value in ids]
    for where, name, value in places:
        for (key, path), own in explorer.replies[owner].items():
            if parameters(explorer.operations[key].path) or not own.ok or has_pages(explorer.operations[key], own.data):
                continue
            for listed in dict.fromkeys(p for p, v in leaves(own.data) if str(v) == value and "[]" in p):
                if not any(value in map(str, dig(explorer.replies[other][key, path].data, listed))
                           for other in explorer.people if other != owner):
                    found.append(Rule(op.key, "in_own_list", where, name, key, listed))
    return list(dict.fromkeys(found))


def owner_sources(explorer: Explorer, owner: str) -> list[tuple[str, str, str, set[str]]]:
    """Endpoints that show one object and its owner: (resource, endpoint, where the owner is, this owner's ids)."""
    found: dict[tuple, set[str]] = {}
    me = explorer.target.id_of(owner)
    for (key, path), reply in explorer.replies[owner].items():
        op = explorer.operations[key]
        if len(parameters(op.path)) != 1 or not reply.ok or not op.path.endswith("}"):
            continue
        value = next((str(a.sent[0].value) for a in explorer.attempts(op, owner, None) if a.path == path), None)
        for where, v in leaves(reply.data):
            if value and value != me and "[]" not in where and explorer.is_person(owner, where, v, op.path):
                found.setdefault((explorer.resource_of(op.path), key, where), set()).add(value)
    return [(*k, ids) for k, ids in found.items()]


class Responder:
    def __init__(self, explorer: Explorer, judge: Judge, rules: Rules, guard_client):
        self.explorer, self.judge, self.rules, self.client = explorer, judge, rules, guard_client
        self.target = explorer.target
        self.rolled_back = 0

    def repair(self, attempts: list[tuple[Attempt, str]], candidates: list[Rule], template: str) -> list[Rule]:
        """attempts: every (request, attacker) that must now fail. Returns the accepted rules, or []."""
        staff = self._staff(attempts)
        candidates = [replace(rule, template=template, roles=staff) for rule in candidates]
        groups: dict[tuple, list[Rule]] = {}
        for rule in candidates:
            groups.setdefault((rule.where, rule.field), []).append(rule)
        columns = list(groups.values())
        pairs = [pair for i, first in enumerate(columns) for second in columns[i + 1:] for pair in product(first[:2], second[:2])]
        return self.accept(attempts[0][0].operation.key, [[rule] for rule in candidates] + [list(p) for p in pairs[:MAX_PAIRS]],
                           lambda: self.holds(attempts) and self.owners_served(attempts))

    def accept(self, key: str, choices: list[list[Rule]], works) -> list[Rule]:
        """Keep the first choice that works and takes nothing away from normal use. Otherwise the earlier rules return."""
        before = self.rules.read()
        others, unserved = [r for r in before if r.operation != key], self.unserved()
        for rules in choices:
            good = False
            self.rules.write([*others, *rules])
            try:
                good = works() and self.unserved() <= unserved
            finally:
                if not good:
                    self.rules.write(before)
            if good:
                return rules
            self.rolled_back += 1
        return []

    def holds(self, attempts) -> bool:
        """Every plain attack must be refused. A mixed one may also be answered, as long as nothing of the owner's leaks."""
        for attempt, attacker in attempts:
            verdict = self.judge.run(attempt, attacker, self.client).verdict
            if verdict == "violated" or (verdict != "blocked" and not attempt.attacker):
                return False
        return bool(attempts)

    def _staff(self, attempts) -> tuple[str, ...]:
        """The role that may read everyone's objects, if it can really read these. It gets no exception for changes."""
        role, reads = self.explorer.staff_role, {a.path for a, _ in attempts if not a.attacker}
        if role and attempts[0][0].operation.method == "GET" and \
                all(self.target.send(self.target.lookup["name"], "GET", path).ok for path in reads):
            return (role,)
        return ()

    def owners_served(self, attempts) -> bool:
        for attempt in {(a.owner, a.path, str(a.body)): a for a, _ in attempts if not a.attacker}.values():
            method = attempt.operation.method
            if method == "GET":
                if not self._same_answer(attempt.owner, self.explorer.current(attempt).path):
                    return False
                continue
            replies = []
            for client in (None, self.client):
                attempt = self.explorer.current(attempt)
                replies.append(self.target.send(attempt.owner, method, attempt.path, attempt.body, client))
                self.explorer.put_back()
            if replies[0].status != replies[1].status:
                return False
        return True

    def _same_answer(self, who: str, path: str, known=None) -> bool:
        """Does the guard give this person what the API gives them? Values that change by themselves do not count."""
        def ask(client=None):
            return self.target.send(who, "GET", path, client=client)
        if known and ask(self.client) == known:
            return True
        first, guarded, second = ask(), ask(self.client), ask()
        def differences(a, b):
            return {name for name, _ in set(self._leaves(a)) ^ set(self._leaves(b))}
        return guarded.status in (first.status, second.status) and differences(first, guarded) <= differences(first, second)

    @staticmethod
    def _leaves(reply):
        return [(path, repr(value)) for path, value in leaves(reply.data)]

    def _normal(self):
        staff = [(self.target.lookup["name"], self.explorer.staff_replies)] if self.explorer.staff_role else []
        for who, replies in [*self.explorer.replies.items(), *staff]:
            for (key, path), direct in list(replies.items()):
                if direct.ok and not self._is_restricted(key, who):
                    yield who, key, path, direct

    def unserved(self) -> set[tuple[str, str]]:
        """(person, endpoint) for everything someone could open before and cannot open through the guard."""
        return {(who, key) for who, key, path, direct in self._normal() if not self._same_answer(who, path, direct)}

    def normal_use(self) -> tuple[int, int]:
        """(served, tried): everything each person could open before, opened again through the guard."""
        served = [self._same_answer(who, path, direct) for who, _, path, direct in self._normal()]
        return sum(served), len(served)

    def _is_restricted(self, key: str, who: str) -> bool:
        roles = self.target.restricted.get(key)
        return roles is not None and self.target.role_of(who) not in roles
