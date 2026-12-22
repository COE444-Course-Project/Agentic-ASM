"""Propose a rule for a confirmed flaw, and keep it only if the attack fails and normal use still works."""
from __future__ import annotations

from dataclasses import replace

from evolve.attack import Attempt, Explorer, Judge, leaves, parameters
from evolve.guard import Rule, Rules
from evolve.target import dig


def proposals(explorer: Explorer, attempt: Attempt, owner_reply, resource: str | None = None) -> list[Rule]:
    """Candidate rules, most direct first. `resource` is the earlier resource this endpoint reaches, if known."""
    target, owner, op = explorer.target, attempt.owner, attempt.operation
    me, found = target.id_of(owner), []
    named = {str(s.value) for s in attempt.sent}
    for s in attempt.sent:
        if str(s.value) == me:
            found.append(Rule(op.key, "caller_is", s.where, s.field))
    reply = list(leaves(owner_reply.data)) if op.method == "GET" and owner_reply and owner_reply.ok else []
    if me not in named:
        found += [Rule(op.key, "owner_in_reply", field=path) for path in dict.fromkeys(p for p, v in reply if str(v) == me)]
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
            if parameters(explorer.operations[key].path) or not own.ok:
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
            if value and value != me and str(v) == me and "[]" not in where:
                found.setdefault((explorer.resource_of(op.path), key, where), set()).add(value)
    return [(*k, ids) for k, ids in found.items()]


class Responder:
    def __init__(self, explorer: Explorer, judge: Judge, rules: Rules, guard_client):
        self.explorer, self.judge, self.rules, self.client = explorer, judge, rules, guard_client
        self.target = explorer.target
        self.rolled_back = 0

    def repair(self, attempts: list[tuple[Attempt, str]], candidates: list[Rule], template: str) -> Rule | None:
        """attempts: every (request, attacker) that must now fail. Returns the accepted rule, or None."""
        before = self.rules.read()
        for rule in candidates:
            rule = replace(rule, template=template)
            self.rules.write([*before, rule])
            if self._holds(attempts) and self._owners_still_served(attempts) and self.normal_use()[0] == self.normal_use()[1]:
                return rule
            self.rules.write(before)
            self.rolled_back += 1
        return None

    def _holds(self, attempts) -> bool:
        return all(self.judge.run(attempt, attacker, self.client).verdict == "blocked" for attempt, attacker in attempts)

    def _owners_still_served(self, attempts) -> bool:
        for attempt in {(a.owner, a.path, str(a.body)): a for a, _ in attempts}.values():
            method, replies = attempt.operation.method, []
            for client in (None, self.client):
                attempt = self.explorer.current(attempt)
                replies.append(self.target.send(attempt.owner, method, attempt.path, attempt.body, client))
                if method != "GET":
                    self.explorer.put_back()
            if replies[0].status != replies[1].status or (method == "GET" and replies[0].data != replies[1].data):
                return False
        return True

    def normal_use(self) -> tuple[int, int]:
        """(served, tried): everything each person could open before, opened again through the guard."""
        served = tried = 0
        for who, replies in self.explorer.replies.items():
            for (key, path), direct in replies.items():
                if direct.ok and not self._is_restricted(key, who):
                    tried += 1
                    again = self.target.send(who, "GET", path, client=self.client)
                    served += again.status == direct.status and again.data == direct.data
        return served, tried

    def _is_restricted(self, key: str, who: str) -> bool:
        roles = self.target.restricted.get(key)
        return roles is not None and self.target.role_of(who) not in roles
