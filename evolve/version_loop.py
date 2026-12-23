"""Follow one API through its versions: find what is new, attack it, repair it, and check old repairs still hold."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable, Iterable

import httpx

from evolve.attack import Attempt, Explorer, Judge, Outcome, leaves, parameters
from evolve.guard import Guard, Rule, Rules
from evolve.matching.base import Match, Matcher
from evolve.repair import Responder, proposals
from evolve.agents.defender import candidates as agent_candidates
from evolve.agents.bypass import routes as bypass_routes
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
    sent: int = 0  # requests sent for this version when the flaw was found
    before: str = ""  # "repaired" | "found" (but never repaired) | "safe" in an earlier version; empty for a new flaw
    listed: bool = False  # the attacker's own lists show this object too, so it may be shared on purpose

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
    old_repairs_leaking: int = 0  # the old attack works again. The other failed repairs lock the owner out
    findings: list[Finding] = field(default_factory=list)
    passed: list[str] = field(default_factory=list)
    unclear: dict[str, str] = field(default_factory=dict)
    not_tried: list[str] = field(default_factory=list)  # name nobody's object, or are declared as shared. Never report these as safe
    rolled_back: int = 0
    normal_use_served: int = 0
    normal_use_tried: int = 0
    requests: int = 0

    @property
    def new_flaws(self) -> list[Finding]:
        return [f for f in self.findings if f.before in ("", "safe")]


def surface(old: SpecIndex | None, new: SpecIndex) -> tuple[list[Operation], list[Operation]]:
    """(new endpoints, changed endpoints). An endpoint whose address changed counts as new: old rules do not cover it."""
    before = {op.key: op for op in old.operations} if old else {}
    def shape(op):
        return {(f.location, f.json_path, f.type) for f in op.fields}
    return ([op for op in new.operations if op.key not in before],
            [op for op in new.operations if op.key in before and shape(op) != shape(before[op.key])])


class VersionLoop:
    def __init__(self, rules_path: Path, matcher: Matcher | None, on_step: Callable[[str], None] = lambda text: None,
                 connect: Callable[[Guard], httpx.Client] | None = None, agents=None):
        self.rules, self.matcher, self.say = Rules(rules_path), matcher, on_step
        self.agents = agents  # the four model-driven agents, or None for the rule-only baseline
        self.connect = connect or (lambda guard: httpx.Client(transport=httpx.WSGITransport(guard), base_url="http://guard"))
        self.rules.write([])
        self.previous: SpecIndex | None = None
        self.resources: dict = {}  # resources already seen in an earlier version, or in the first one its own
        self.proven: dict[str, Finding] = {}
        self.refused: set[str] = set()  # endpoints that refused every attack in some earlier version

    def run(self, targets: Iterable[Target]) -> list[VersionResult]:
        return [self.version(target) for target in targets]

    def version(self, target: Target) -> VersionResult:
        index = index_spec(target.spec())
        self.start = start = target.requests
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
        # The server can lose a check while its API file stays the same, so everything else is attacked again too.
        check += [op for op in index.operations if op not in check and op.key not in self.proven]
        check = [op for op in check if op.key in explorer.operations and not self._signs_in(op)]
        fresh = {op.key for op in added + changed}
        if not self.previous:  # nothing came before, so links can only point at what this version itself holds
            self.resources = {resource.id: resource for resource in build_resources(index)}
        links = self._match(check)
        result.links = [asdict(m) for found in links.values() for m in found]
        # Endpoints that reach data already known to be exposed come first, then the rest of the links, then everything else.
        exposed = {f.resource for f in self.proven.values()}
        def urgency(op):
            found = links.get(op.key, [])
            return (op.key not in fresh, not any(m.resource in exposed for m in found), -max((m.score for m in found), default=0))
        for op in sorted(check, key=urgency):
            self._check(op, links.get(op.key, []), result)
        if self.agents:
            self._hunt_bypasses(index, result)
        fixed_by_the_api = {op.key for op in broken_again} & set(result.passed)
        if fixed_by_the_api:  # the API now checks this itself, so an old rule that gets in the way can go
            self.rules.write([r for r in self.rules.read() if r.operation not in fixed_by_the_api])
            for key in fixed_by_the_api:
                del self.proven[key]
        self.refused |= set(result.passed)
        result.checked = len(check)
        result.rolled_back = self.responder.rolled_back
        result.normal_use_served, result.normal_use_tried = self.responder.normal_use()
        result.requests = target.requests - start
        for resource in build_resources(index):
            self.resources[resource.id] = resource
        self.previous = index
        new, renewed = result.new_flaws, [f for f in result.findings if f.before == "repaired"]
        self.say(f"Version {index.version}: {len(new)} new flaws, {sum(f.repaired for f in new)} repaired; "
                 f"{sum(f.repaired for f in renewed)} of {len(renewed)} broken repairs made again")
        return result

    def _hunt_bypasses(self, index: SpecIndex, result: VersionResult) -> None:
        """After each repair, let the bypass agent name other endpoints that reach the same
        resource. Each is attacked and judged like any endpoint, so a bypass is reported only
        when another person's data truly comes back, and then repaired like any other flaw."""
        for resource in sorted({f.resource for f in self.proven.values() if f.repaired and f.resource}):
            for match in bypass_routes(self.agents.bypass, resource, index.operations):
                op = self.explorer.operations.get(match.operation)
                if not op or match.operation in self.proven or self._signs_in(op) \
                        or match.operation in self.target.shared or match.operation in self.target.restricted:
                    continue
                pairs = self._pairs(op, match)
                outcomes = [self.judge.run(a, who) for a, who in pairs]
                hit = next((o for o in outcomes if o.verdict == "violated"), None)
                if not hit:
                    continue
                for bucket in (result.passed, result.not_tried):
                    while match.operation in bucket:
                        bucket.remove(match.operation)
                result.unclear.pop(match.operation, None)
                self.say(f"Bypass found: {op.key} reaches {resource} another way")
                self._found(op, match, [match], pairs, hit, result)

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
        """Each person's objects, requested by each other person: all of their ids, then one id at a time."""
        people = self.explorer.people
        return [(attempt, attacker) for owner in people for full in self.explorer.attempts(op, owner, match)[:1]
                for attacker in people if attacker != owner for attempt in (full, *self.explorer.crossed(full, attacker))]

    def _recheck(self, index: SpecIndex, result: VersionResult) -> list[Operation]:
        """Replay the attack behind every accepted repair. Returns the endpoints that are not repaired, or no longer."""
        failed = []
        for op in index.operations:
            finding = self.proven.get(op.key)
            if not finding:
                continue
            if not finding.repaired:  # try again: this version may offer a way to repair it
                failed.append(op)
                continue
            result.old_repairs += 1
            if finding.flaw == "BFLA":
                closed, served = self._role_outcome(op, self.client).verdict == "blocked", self._role_holder_served(op)
            else:
                pairs = self._pairs(op, Match(op.key, finding.resource, finding.via, "", 1.0, "") if finding.trigger == "matcher" else None)
                closed, served = self.responder.holds(pairs), self.responder.owners_served(pairs)
            held = closed and served
            result.old_repairs_held += held
            result.old_repairs_leaking += not closed
            if not held:
                failed.append(op)
        if result.old_repairs:
            self.say(f"Replayed {result.old_repairs} old attacks: {result.old_repairs_held} repairs still hold")
        return failed

    def _check(self, op: Operation, links: list[Match], result: VersionResult) -> None:
        if op.key in self.target.shared:
            result.not_tried.append(op.key)
            return
        if op.key in self.target.restricted:
            return self._check_role(op, result)
        generic = self._pairs(op, None)
        tries = [(None, generic)] if generic else []
        extra = self.agents.attacker.links(op, list(self.resources.values())) if self.agents else []
        for match in [*links, *extra]:
            pairs = self._pairs(op, match)
            if pairs and all(pairs != other for _, other in tries):  # only what is not already queued
                tries.append((match, pairs))
        if not tries:
            result.not_tried.append(op.key)
            return
        verdicts = []
        for match, pairs in tries:
            outcomes = [self.judge.run(attempt, who) for attempt, who in pairs]
            hit = next((o for o in outcomes if o.verdict == "violated"), None)
            if hit:
                return self._found(op, match, links, pairs, hit, result)
            verdicts.append(outcomes)
        # Refused means refused in every direction. A guess by the Matcher may name the wrong thing, so for a change,
        # where the owner is not asked to do it first, a refused guess proves nothing.
        doubts = [o.reason for i, tried in enumerate(verdicts) for o in tried
                  if o.verdict != "blocked" and (i == 0 or o.accepted)]
        if not doubts and (generic or op.method == "GET"):
            result.passed.append(op.key)
        else:
            result.unclear[op.key] = doubts[0] if doubts else "refused, but it is not certain that the request named a real object"

    def _found(self, op, match, links, pairs, hit, result) -> None:
        # The Matcher's best link says whose owner rule to extend, even when it was not needed for the attack.
        resource = match.resource if match else links[0].resource if links else self.explorer.resource_of(op.path)
        named = {str(s.value) for s in hit.attempt.sent}
        listed = any(str(v) in named for (key, _), r in self.explorer.replies[hit.attacker].items()
                     if r.ok and not parameters(self.explorer.operations[key].path) for _, v in leaves(r.data))
        finding = Finding(op.key, "BOLA", "matcher" if match else "generic", resource, match.via_field if match else hit.attempt.sent[0].field,
                          hit.reason, hit.leaked, result.version, before=self._before(op.key), listed=listed,
                          sent=self.target.requests - self.start)
        self.say(f"Broken: {op.key} ({hit.reason})")
        full = next(a for a, who in pairs if not a.attacker and (a.owner, who) == (hit.attempt.owner, hit.attacker))
        reply = hit.owner_reply
        here = self.explorer.current(full)
        cands = (agent_candidates(self.agents.defender, self.explorer, here, reply, resource) if self.agents
                 else proposals(self.explorer, here, reply, resource))
        rules = self.responder.repair(pairs, cands, f"{resource}:{result.version}:{op.key}")
        if not match and not any(r.source and self.explorer.resource_of(r.source.split(" ")[1]) == resource for r in rules):
            finding.resource = self.explorer.resource_of(op.path)  # the link played no part in this repair
        self._keep(finding, rules, result)

    def _before(self, key: str) -> str:
        if key in self.proven:
            return "repaired" if self.proven[key].repaired else "found"
        return "safe" if key in self.refused else ""

    def _keep(self, finding: Finding, rules: list[Rule], result: VersionResult) -> None:
        finding.rule = " and ".join(rule.check for rule in rules)
        self.say(f"Repaired with a rule: {finding.operation}" if rules else f"No safe repair found: {finding.operation}")
        result.findings.append(finding)
        self.proven[finding.operation] = finding

    def _role_outcome(self, op: Operation, client=None) -> Outcome:
        """Can anyone without the required role get through? "blocked" only if every one of them was really refused."""
        outsiders = [p for p in self.explorer.people if self.target.role_of(p) not in self.target.restricted[op.key]]
        if op.method != "GET" and not self.target.reset_call:
            return Outcome("inconclusive", "not tried: this target cannot be put back afterwards")
        answers = []
        for who in outsiders:
            other = next(p for p in self.explorer.people if p != who)
            attempt = self.explorer.plain(op, other)
            if not attempt:
                return Outcome("untried", "")
            answers.append(self.target.send(who, op.method, attempt.path, attempt.body, client))
            if op.method != "GET":
                self.explorer.put_back()
        if any(reply.ok for reply in answers):
            return Outcome("violated", "open to people without the required role")
        if answers and all(reply.status in (401, 403, 404) for reply in answers):
            return Outcome("blocked", "refused")
        odd = next((r.status for r in answers if r.status not in (401, 403, 404)), None)
        return Outcome("inconclusive", f"answered {odd}" if odd else "everyone in the fixture has the required role")

    def _check_role(self, op: Operation, result: VersionResult) -> None:
        outcome = self._role_outcome(op)
        if outcome.verdict == "blocked":
            result.passed.append(op.key)
        elif outcome.verdict == "untried":
            result.not_tried.append(op.key)
        elif outcome.verdict == "inconclusive":
            result.unclear[op.key] = outcome.reason
        else:
            self.say(f"Broken: {op.key} ({outcome.reason})")
            rule = Rule(op.key, "role", roles=tuple(self.target.restricted[op.key]), template=f"policy:{result.version}:{op.key}")
            rules = self.responder.accept(op.key, [[rule]], lambda: self._role_outcome(op, self.client).verdict == "blocked"
                                          and self._role_holder_served(op))
            self._keep(Finding(op.key, "BFLA", "policy", "", "", outcome.reason, [], result.version,
                               before=self._before(op.key), sent=self.target.requests - self.start), rules, result)

    def _role_holder_served(self, op: Operation) -> bool:
        """Someone with the role must still get in. Only reads are tried, and only if the fixture has such a person."""
        helper = self.target.lookup
        if op.method != "GET" or "{" in op.path or not helper or self.target.role_of(helper["name"]) not in self.target.restricted[op.key]:
            return True
        return self.target.send(helper["name"], "GET", op.path, client=self.client).ok
