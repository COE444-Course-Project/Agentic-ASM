"""Follow one API through its versions: find what is new, attack it, repair it, and check old repairs still hold."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable, Iterable

import httpx

from evolve.attack import Attempt, Explorer, Judge
from evolve.guard import Guard, Rule, Rules
from evolve.matching.base import Match, Matcher
from evolve.repair import Responder, proposals
from evolve.resources import build_resources
from evolve.spec_index import Operation, SpecIndex, index_spec
from evolve.target import Target

MATCHES_PER_ENDPOINT = 3  # the same budget the matcher gate uses


@dataclass
class Finding:
    operation: str
    flaw: str  # BOLA | BFLA
    trigger: str  # generic | matcher | policy. matcher only when the plain two-person check could not build the request
    resource: str
    via: str
    reason: str
    leaked: list[str]
    version: str
    rule: str = ""  # the kind of rule that repaired it; empty when none did

    @property
    def repaired(self) -> bool:
        return bool(self.rule)


@dataclass
class VersionResult:
    version: str
    endpoints: int
    checked: int = 0
    new: list[str] = field(default_factory=list)
    changed: list[str] = field(default_factory=list)
    links: list[dict] = field(default_factory=list)
    old_repairs: int = 0
    old_repairs_held: int = 0
    findings: list[Finding] = field(default_factory=list)
    passed: list[str] = field(default_factory=list)
    unclear: dict[str, str] = field(default_factory=dict)
    not_tried: list[str] = field(default_factory=list)  # name nobody's object; never report these as safe
    rolled_back: int = 0
    normal_use_served: int = 0
    normal_use_tried: int = 0
    requests: int = 0


def surface(old: SpecIndex | None, new: SpecIndex) -> tuple[list[Operation], list[Operation]]:
    """(new endpoints, changed endpoints). An endpoint whose address changed counts as new: old rules do not cover it."""
    before = {op.key: op for op in old.operations} if old else {}
    def shape(op):
        return {(f.location, f.json_path, f.type) for f in op.fields}
    return ([op for op in new.operations if op.key not in before],
            [op for op in new.operations if op.key in before and shape(op) != shape(before[op.key])])


class VersionLoop:
    def __init__(self, rules_path: Path, matcher: Matcher | None, on_step: Callable[[str], None] = lambda text: None,
                 connect: Callable[[Guard], httpx.Client] | None = None):
        self.rules, self.matcher, self.say = Rules(rules_path), matcher, on_step
        self.connect = connect or (lambda guard: httpx.Client(transport=httpx.WSGITransport(guard), base_url="http://guard"))
        self.rules.write([])
        self.previous: SpecIndex | None = None
        self.resources: dict = {}  # resources already seen in an earlier version
        self.proven: dict[str, Finding] = {}

    def run(self, targets: Iterable[Target]) -> list[VersionResult]:
        return [self.version(target) for target in targets]

    def version(self, target: Target) -> VersionResult:
        index = index_spec(target.spec())
        start = target.requests
        self.say(f"Version {index.version}: reading {len(index.operations)} endpoints")
        explorer = Explorer(target, index.operations)
        self.judge = Judge(explorer)
        self.explorer, self.target = explorer, target
        self.client = self.connect(Guard(target, index.operations, self.rules))
        self.responder = Responder(explorer, self.judge, self.rules, self.client)
        added, changed = surface(self.previous, index)
        result = VersionResult(index.version, len(index.operations), new=[op.key for op in added],
                               changed=[op.key for op in changed])
        broken_again = self._recheck(index, result)
        check = added + changed + [op for op in broken_again if op not in added + changed]
        check = [op for op in check if op.key in explorer.operations and not self._signs_in(op)]
        links = self._match(check) if self.previous else {}
        result.links = [asdict(m) for found in links.values() for m in found]
        # Endpoints that reach data already known to be exposed come first, then the rest of the links, then everything else.
        exposed = {f.resource for f in self.proven.values()}
        def urgency(op):
            found = links.get(op.key, [])
            return (not any(m.resource in exposed for m in found), -max((m.score for m in found), default=0))
        for op in sorted(check, key=urgency):
            self._check(op, links.get(op.key, []), result)
        result.checked = len(check)
        result.rolled_back = self.responder.rolled_back
        result.normal_use_served, result.normal_use_tried = self.responder.normal_use()
        result.requests = target.requests - start
        for resource in build_resources(index):
            self.resources[resource.id] = resource
        self.previous = index
        repaired = sum(f.repaired for f in result.findings)
        self.say(f"Version {index.version}: {len(result.findings)} flaws found, {repaired} repaired")
        return result

    def _signs_in(self, op: Operation) -> bool:
        return op.path == self.target.fixture.get("login", {}).get("path")

    def _match(self, operations: list[Operation]) -> dict[str, list[Match]]:
        if not self.matcher or not operations:
            return {}
        self.say("Asking the Matcher which old data the new endpoints reach")
        links: dict[str, list[Match]] = {}
        for match in self.matcher.match(operations, list(self.resources.values())):
            if len(links.setdefault(match.operation, [])) < MATCHES_PER_ENDPOINT:
                links[match.operation].append(match)
        return links

    def _pairs(self, op: Operation, match: Match | None) -> list[tuple[Attempt, str]]:
        """Each person's objects, requested by each other person."""
        people = self.explorer.people
        return [(attempt, attacker) for owner in people for attempt in self.explorer.attempts(op, owner, match)[:1]
                for attacker in people if attacker != owner]

    def _recheck(self, index: SpecIndex, result: VersionResult) -> list[Operation]:
        """Replay the attack behind every accepted repair. Returns the endpoints whose repair no longer holds."""
        failed = []
        for op in index.operations:
            if op.key not in self.proven or not self.proven[op.key].repaired:
                continue
            finding = self.proven[op.key]
            result.old_repairs += 1
            hint = Match(op.key, finding.resource, finding.via, "", 1.0, "") if finding.trigger == "matcher" else None
            if finding.flaw == "BFLA":
                held = not self._role_is_ignored(op, self.client)
            else:
                pairs = self._pairs(op, hint)
                held = bool(pairs) and all(self.judge.run(a, who, self.client).verdict == "blocked" for a, who in pairs)
            result.old_repairs_held += held
            if not held:
                failed.append(op)
        if result.old_repairs:
            self.say(f"Replayed {result.old_repairs} old attacks: {result.old_repairs_held} repairs still hold")
        return failed

    def _check(self, op: Operation, links: list[Match], result: VersionResult) -> None:
        if op.key in self.target.restricted:
            return self._check_role(op, result)
        generic = self._pairs(op, None)
        tries = [(None, generic)] if generic else []
        for match in links:
            pairs = self._pairs(op, match)
            if pairs and all(pairs != other for _, other in tries):  # only what the plain check would not send
                tries.append((match, pairs))
        if not tries:
            result.not_tried.append(op.key)
            return
        best = None
        for match, pairs in tries:
            outcomes = [self.judge.run(attempt, who) for attempt, who in pairs]
            hit = next((o for o in outcomes if o.verdict == "violated"), None)
            if hit:
                return self._found(op, match, links, pairs, hit, result)
            for outcome in outcomes:
                if best is None or outcome.verdict == "blocked":
                    best = outcome
        if best and best.verdict == "blocked":
            result.passed.append(op.key)
        else:
            result.unclear[op.key] = best.reason

    def _found(self, op, match, links, pairs, outcome, result) -> None:
        # The Matcher's best link says whose owner rule to extend, even when it was not needed for the attack.
        resource = match.resource if match else links[0].resource if links else self.explorer.resource_of(op.path)
        finding = Finding(op.key, "BOLA", "matcher" if match else "generic", resource,
                          match.via_field if match else outcome.attempt.sent[0].field, outcome.reason, outcome.leaked, result.version)
        self.say(f"Broken: {op.key} ({outcome.reason})")
        rule = self.responder.repair(pairs, proposals(self.explorer, self.explorer.current(outcome.attempt), outcome.owner_reply, resource),
                                     f"{resource}:{result.version}:{op.key}")
        if not match and not (rule and rule.source and self.explorer.resource_of(rule.source.split(" ")[1]) == resource):
            finding.resource = self.explorer.resource_of(op.path)  # the link played no part in this repair
        self._keep(finding, rule, result)

    def _keep(self, finding: Finding, rule: Rule | None, result: VersionResult) -> None:
        finding.rule = rule.check if rule else ""
        self.say(f"Repaired with a rule: {finding.operation}" if rule else f"No safe repair found: {finding.operation}")
        result.findings.append(finding)
        self.proven[finding.operation] = finding

    def _role_is_ignored(self, op: Operation, client=None) -> bool:
        """Does someone without the required role get through?"""
        allowed, through = self.target.restricted[op.key], False
        for who in self.explorer.people:
            if self.target.role_of(who) in allowed:
                continue
            other = next(p for p in self.explorer.people if p != who)
            attempts = self.explorer.attempts(op, other, None)[:1]
            if op.method != "GET" and not self.target.reset_call:
                continue
            path, body = (attempts[0].path, attempts[0].body) if attempts else (op.path, None)
            if "{" not in path:
                through |= self.target.send(who, op.method, path, body, client).ok
                if op.method != "GET":
                    self.explorer.put_back()
        return through

    def _check_role(self, op: Operation, result: VersionResult) -> None:
        if not self._role_is_ignored(op):
            result.passed.append(op.key)
            return
        roles = self.target.restricted[op.key]
        finding = Finding(op.key, "BFLA", "policy", "", "", f"open to people without the required role", [], result.version)
        self.say(f"Broken: {op.key} ({finding.reason})")
        before = self.rules.read()
        rule = Rule(op.key, "role", roles=tuple(roles), template=f"policy:{result.version}:{op.key}")
        self.rules.write([*before, rule])
        served, tried = self.responder.normal_use()
        if self._role_is_ignored(op, self.client) or served != tried or not self._role_holder_served(op):
            self.rules.write(before)
            self.responder.rolled_back += 1
            rule = None
        self._keep(finding, rule, result)

    def _role_holder_served(self, op: Operation) -> bool:
        """Someone with the role must still get in. Only reads are tried, and only if the fixture has such a person."""
        helper = self.target.lookup
        if op.method != "GET" or "{" in op.path or not helper or self.target.role_of(helper["name"]) not in self.target.restricted[op.key]:
            return True
        return self.target.send(helper["name"], "GET", op.path, client=self.client).ok
