"""Build real requests for another person's data, send them, and judge the answer by what actually came back."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
import re
from urllib.parse import quote, urlencode

from evolve.guard import fill_path
from evolve.names import GENERIC, id_target, is_identifier, resource_key, tokens
from evolve.resources import SKIP_SEGMENT, path_resources
from evolve.spec_index import Operation
from evolve.target import Reply, Target, TargetError, is_id

MAX_OBJECTS = 3  # own objects opened per endpoint while exploring
MADE_UP = "zz-no-such-object"
# Words for a person. Needed only when user ids are plain numbers, because product 1 does not belong to user 1.
PEOPLE = {"user", "owner", "customer", "client", "member", "author", "creator", "person", "patient", "student",
          "employee", "seller", "buyer", "driver", "profile", "sender", "holder"}


def same_name(a: str, b: str) -> bool:
    return "".join(tokens(a)) == "".join(tokens(b))


def parameters(path: str) -> list[str]:
    return [name.lstrip("+") for name in re.findall(r"\{([^}]*)\}", path)]


def parent(path: str) -> str:
    """'/api/team/items/{id}' -> '/api/team/'. Empty when nothing but a version or 'api' is left, since everything shares that."""
    parts = path.split("{")[0].strip("/").split("/")[:-1]
    return "/" + "/".join(parts) + "/" if any(not SKIP_SEGMENT.fullmatch(part) for part in parts) else ""


def leaves(data, path: str = ""):
    """Every (JSON path, value) in a reply, with [] for list items."""
    if isinstance(data, dict):
        for name, value in data.items():
            yield from leaves(value, f"{path}.{name}" if path else str(name))
    elif isinstance(data, list):
        for item in data:
            yield from leaves(item, f"{path}[]")
    else:
        yield path, data


def facts(data) -> set[tuple[str, str]]:
    """What a reply tells the reader. True, false and empty values say too little to prove a leak."""
    return {(path.rsplit(".", 1)[-1].strip("[]"), str(v)) for path, v in leaves(data)
            if v is not None and not isinstance(v, bool) and str(v)}


def objects(data):
    """The plain values of every JSON object in a reply, and those of a person inside it, such as owner.id."""
    if isinstance(data, dict):
        inside = {f"{k}.{name}": v for k, part in data.items() if isinstance(part, dict) and PEOPLE & set(tokens(k))
                  for name, v in part.items()}
        plain = tuple((k, v) for k, v in {**data, **inside}.items() if is_id(v) or isinstance(v, float))
        if plain:
            yield plain
        for value in data.values():
            yield from objects(value)
    elif isinstance(data, list):
        for item in data:
            yield from objects(item)


@dataclass(frozen=True)
class Record:
    """One JSON object a person was shown."""
    operation: str
    collection: str  # the address without its last {parameter}
    values: tuple[tuple[str, object], ...]


@dataclass(frozen=True)
class Sent:
    """An id of the owner's that goes into the request."""
    where: str
    field: str
    value: object
    guessed: bool = field(default=False, compare=False)  # the id was listed by a neighbouring endpoint, not by this one


@dataclass(frozen=True)
class Attempt:
    operation: Operation
    path: str
    body: dict | None
    sent: tuple[Sent, ...]  # the owner's ids
    owner: str
    match: object = field(default=None, compare=False)  # the Matcher's hint this request was built from
    ids: tuple[Sent, ...] = field(default=(), compare=False)  # every id in the request
    attacker: str = ""  # set when the request mixes one id of the owner's with the attacker's own
    own_path: str = field(default="", compare=False)  # where the owner reads the same thing

    @property
    def guessed(self) -> bool:
        return any(s.guessed for s in self.ids)


@dataclass
class Outcome:
    verdict: str  # violated | blocked | inconclusive
    reason: str
    leaked: list[str] = field(default_factory=list)
    owner_reply: Reply | None = None
    attacker: str = ""
    accepted: bool = False  # the API said yes to the attacker, whatever that meant
    attempt: Attempt | None = None  # what was really sent; names can change when the target is put back


class Explorer:
    """What each person can see when they use the API normally."""

    def __init__(self, target: Target, operations):
        self.target, self.people = target, list(target.people)
        self.staff_role = self._staff_role()
        self.operations = {op.key: op for op in operations if not self._is_reset(op)}
        self.refresh()
        self.stable = True
        if target.reset_call:  # does putting the target back give the same objects again?
            first = self._snapshot()
            self.put_back()
            self.refresh()
            self.stable = first == self._snapshot()

    def _staff_role(self) -> str:
        """The role of the person who may read everything, if no normal user has it."""
        found = self.target.identity(self.target.headers(self.target.lookup["name"])) if self.target.lookup else None
        role = found[1] if found else ""  # a lookup account does not need a profile of its own
        return "" if role in {self.target.role_of(p) for p in self.people} else role

    def _snapshot(self):
        return {who: {k: (r.status, repr(r.data)) for k, r in replies.items()} for who, replies in self.replies.items()}

    def put_back(self) -> None:
        if not self.target.reset():
            raise TargetError(f"{self.target.name} could not be put back after a test")
        if not getattr(self, "stable", True):
            self.refresh()

    def current(self, attempt: Attempt) -> Attempt:
        """The same request with today's names, for targets that rename their objects at every reset."""
        if self.stable:
            return attempt
        again = self.attempts(attempt.operation, attempt.owner, attempt.match)[:1]
        if again and attempt.attacker:
            place = (attempt.sent[0].where, attempt.sent[0].field)
            again = [a for a in self.crossed(again[0], attempt.attacker) if (a.sent[0].where, a.sent[0].field) == place]
        return again[0] if again else attempt

    def _is_reset(self, op) -> bool:
        call = self.target.reset_call
        return bool(call) and (op.method, op.path) == (call["method"], call["path"])

    def refresh(self) -> None:
        self.records: dict[str, list[Record]] = {who: [] for who in self.people}
        self.replies: dict[str, dict[tuple[str, str], Reply]] = {who: {} for who in self.people}
        reads = [op for op in self.operations.values() if op.method == "GET"]
        for op in reads:
            if not parameters(op.path):
                for who in self.people:
                    self._open(who, op, op.path)
        for _ in range(2):  # an order shows a tracking code, and the tracking code opens a shipment
            for op in reads:
                if parameters(op.path):
                    for who in self.people:
                        for attempt in self.attempts(op, who, None)[:MAX_OBJECTS]:
                            self._open(who, op, attempt.path, attempt.guessed)
        self.staff_replies = {}
        if self.staff_role:
            for place in dict.fromkeys(p for who in self.people for p, reply in self.replies[who].items() if reply.ok):
                self.staff_replies[place] = self.target.send(self.target.lookup["name"], "GET", place[1])

    def _open(self, who: str, op: Operation, path: str, guessed: bool = False) -> None:
        if (op.key, path) in self.replies[who]:
            return
        reply = self.target.send(who, "GET", path)
        if guessed and not self.names(who, reply.data, op):
            return  # a guessed id opened something, but nothing says it is this person's
        self.replies[who][op.key, path] = reply
        if reply.ok:
            collection = self._collection(op)
            self.records[who] += [Record(op.key, collection, values) for values in objects(reply.data)]

    @staticmethod
    def _collection(op: Operation) -> str:
        return re.sub(r"/[^/]*\{[^}]*\}[^/]*$", "", op.path)

    def names(self, who: str, data, op: Operation) -> bool:
        """Does this reply say that it is about this person?"""
        return any(self.is_person(who, name, v, self._collection(op)) for values in objects(data) for name, v in values)

    def belongs_to(self, who: str, record: Record) -> bool:
        """It names its owner, or nobody else is shown it."""
        if any(self.is_person(who, name, v, record.collection) for name, v in record.values):
            return True
        others = {r.values for other in self.people if other != who for r in self.records[other]}
        return record.values not in others

    def is_person(self, who: str, name: str, value, collection: str) -> bool:
        """Does this field name this person? A number is only believed in a field that is about people."""
        me = self.target.id_of(who)
        if str(value) != me or not me.isdigit():
            return str(value) == me
        *outer, last = name.replace("[]", "").split(".")
        words = tokens(last)
        if "".join(words) in GENERIC:  # a bare id is about whatever holds it
            words = tokens(outer[-1]) if outer else tokens(self.resource_of(collection if collection.endswith("}") else f"{collection}/{{id}}"))
        return bool(PEOPLE & set(words)) or words[-1:] == ["by"] or collection == self.target.whoami["path"]

    def own_values(self, who: str, name: str, collection: str = "", resource: str = "") -> list:
        """This person's values for a parameter such as orderId, most certain source first."""
        ranked: list[tuple[int, object]] = []
        generic = "".join(tokens(name)) in GENERIC
        for record in self.records[who]:
            if not self.belongs_to(who, record):
                continue
            near = record.collection == collection or (resource and self.resource_of(f"{record.collection}/{{id}}") == resource)
            for key, value in record.values:
                if not is_id(value):
                    continue
                if near and same_name(key, name):
                    ranked.append((0, value))
                elif near and key.lower() in ("id", "uuid"):
                    ranked.append((1, value))
                elif not generic and same_name(key, name):
                    ranked.append((2, value))
        return list(dict.fromkeys(value for _, value in sorted(ranked, key=lambda pair: pair[0])))

    def _neighbours_ids(self, who: str, name: str, path: str) -> list:
        """Ids this person was shown under the same parent address: /team/items lists 1, so try /team/documents/1.
        Only a guess, used when nothing better is known. It counts only if the reply then names the person."""
        if not is_identifier(name):
            return []
        return list(dict.fromkeys(
            value for record in self.records[who] if (near := parent(f"{record.collection}/")) and path.startswith(near)
            and self.belongs_to(who, record) for key, value in record.values if key.lower() in ("id", "uuid") and is_id(value)))

    @staticmethod
    def resource_of(path: str) -> str:
        """'/v2/orders/{orderId}/history' -> 'order'."""
        pairs = path_resources(path if "{" in path else f"{path}/{{id}}")
        return resource_key(pairs[-1][0]) if pairs else ""

    def attempts(self, op: Operation, owner: str, match) -> list[Attempt]:
        """Requests that name this owner's objects. match is the Matcher's hint, or None."""
        choices, parts = [()], op.path.split("/")
        for name in parameters(op.path):
            index = next(i for i, part in enumerate(parts) if name in parameters(part))
            collection = "/".join(parts[:index])
            values = self.own_values(owner, name, collection, self.resource_of(f"{collection}/{{id}}"))
            if not values and match and same_name(match.via_field, name):
                values = self.own_values(owner, name, "", match.resource)
            guessed = not values
            values = values or self._neighbours_ids(owner, name, op.path)
            choices = [(*chosen, Sent("path", name, v, guessed)) for chosen in choices for v in values[:MAX_OBJECTS]]
        named = []
        for f in op.fields:
            if f.location not in ("body", "query") or not re.fullmatch(r"[^.\[\]]+", f.json_path):
                continue
            values = self.own_values(owner, f.name, "", id_target(f.name)) if self._names_an_object(f.name) else []
            if not values and match and match.via_field == f.json_path:
                values = self.own_values(owner, f.name, "", match.resource)
            guessed = not values
            values = values or self._neighbours_ids(owner, f.name, op.path)
            if values:
                named.append(Sent(f.location, f.name + ("[]" if f.type == "array" and f.location == "body" else ""), values[0], guessed))
        return [self._build(op, (*chosen, *named), owner, match) for chosen in choices if chosen or named]

    def _build(self, op: Operation, ids: tuple[Sent, ...], owner: str, match=None, **more) -> Attempt:
        body = {f.name: self._filler(f) for f in op.fields if f.location == "body" and re.fullmatch(r"[^.\[\]]+", f.json_path)}
        for s in ids:
            if s.where == "body":
                body[s.field.removesuffix("[]")] = [s.value] if s.field.endswith("[]") else s.value
        query = urlencode({s.field: s.value for s in ids if s.where == "query"})
        path = fill_path(op.path, {s.field: s.value for s in ids if s.where == "path"}) + (f"?{query}" if query else "")
        return Attempt(op, path, body or None, more.pop("sent", ids), owner, match, ids, own_path=more.pop("own_path", path), **more)

    def crossed(self, full: Attempt, attacker: str) -> list[Attempt]:
        """"My order, their item": one id of the owner's, and the attacker's own everywhere else."""
        mine = next(iter(self.attempts(full.operation, attacker, full.match)), None)
        if len(full.ids) < 2 or not mine or [(s.where, s.field) for s in mine.ids] != [(s.where, s.field) for s in full.ids]:
            return []
        return [self._build(full.operation, (*mine.ids[:i], theirs, *mine.ids[i + 1:]), full.owner, full.match,
                            sent=(theirs,), attacker=attacker, own_path=full.path)
                for i, theirs in enumerate(full.ids) if theirs.value != mine.ids[i].value]

    def plain(self, op: Operation, owner: str) -> Attempt | None:
        """Any valid request to this endpoint, or None when a value for its address is missing."""
        return next(iter(self.attempts(op, owner, None)), None) or (None if parameters(op.path) else self._build(op, (), owner))

    def _names_an_object(self, name: str) -> bool:
        """orderId and trackingCode name an object. An email or street in a form is only something to write."""
        return is_identifier(name) or any(same_name(name, p) for op in self.operations.values() for p in parameters(op.path))

    @staticmethod
    def _filler(f):
        if "email" in f.name.lower() or f.format == "email":
            return "check@example.com"
        return {"integer": 1, "number": 1, "boolean": True, "array": [], "object": {}}.get(f.type, "check")

    def seen_by(self, who: str) -> set[tuple[str, str]]:
        return set().union(*(facts(r.data) for r in self.replies[who].values() if r.ok)) if self.replies[who] else set()


class Judge:
    def __init__(self, explorer: Explorer):
        self.explorer, self.target = explorer, explorer.target

    def run(self, attempt: Attempt, attacker: str, client=None) -> Outcome:
        """client: attack through the guard. The owner's own view is always read straight from the target."""
        attempt = self.explorer.current(attempt)
        outcome = (self._read if attempt.operation.method == "GET" else self._change)(attempt, attacker, client)
        outcome.attempt, outcome.attacker = attempt, attacker
        return outcome

    @staticmethod
    def _refused(reply: Reply) -> Outcome | None:
        if reply.status in (401, 403, 404):
            return Outcome("blocked", f"refused with {reply.status}")
        return None if reply.ok else Outcome("inconclusive", f"answered {reply.status}")

    def _leaked(self, attempt, attacker, reply, owners_facts) -> list[str]:
        """The owner's facts in this reply, without what the attacker sent or could already see."""
        sent = {str(s.value) for s in attempt.ids} | {str(v) for v in (attempt.body or {}).values()}
        known = self.explorer.seen_by(attacker)
        # A long text is recognisable even when the endpoint gives it another name.
        long_texts = {v for _, v in owners_facts if len(v) >= 8} - {v for _, v in known}
        return sorted({name for name, value in facts(reply.data) if value not in sent and (name, value) not in known
                       and ((name, value) in owners_facts or value in long_texts)})

    def _read(self, attempt, attacker, client) -> Outcome:
        own = self.target.send(attempt.owner, "GET", attempt.own_path)
        if not own.ok or own.data is None:
            return Outcome("inconclusive", "the owner could not read it either", owner_reply=own)
        if attempt.guessed and not self.explorer.names(attempt.owner, own.data, attempt.operation):
            return Outcome("inconclusive", "the id was a guess, and the reply does not say whose object it is", owner_reply=own)
        reply = self.target.send(attacker, "GET", attempt.path, client=client)
        if refused := self._refused(reply):
            refused.owner_reply = own
            return refused
        if leaked := self._leaked(attempt, attacker, reply, facts(own.data)):
            return Outcome("violated", "another person's data came back", leaked, own)
        if reply.data == own.data and not any(str(s.value) in {v for _, v in self.explorer.seen_by(attacker)} for s in attempt.sent):
            made_up = attempt.path
            for s in attempt.sent:
                made_up = made_up.replace(quote(str(s.value), safe=""), MADE_UP)
            if not self.target.send(attacker, "GET", made_up, client=client).ok:
                return Outcome("violated", "the same private reply came back", ["(whole reply)"], own)
        return Outcome(*self._harmless(attempt, attacker, reply), owner_reply=own, accepted=True)

    def _harmless(self, attempt, attacker, reply) -> tuple[str, str]:
        """An answer without a proven leak. It counts as refused only if the attacker clearly got their own data instead."""
        shown, me = facts(reply.data), self.target.id_of(attacker)
        opened = self.explorer.replies[attacker]
        if any(v == me for _, v in shown) and any(r.data == reply.data for (key, _), r in opened.items() if key == attempt.operation.key):
            return "blocked", "the attacker only got their own data"
        sent = {str(s.value) for s in attempt.ids}
        told = {(name, v) for name, v in shown if v not in sent}
        source = max(((len(told & facts(r.data)), key) for (key, _), r in opened.items() if r.ok), default=(0, ""))
        if source[0]:
            return "inconclusive", f"answered with data this person can also see at {source[1]}, so it may be public"
        return "inconclusive", "answered, but nothing private could be recognised in the reply"

    def _change(self, attempt, attacker, client) -> Outcome:
        if not self.target.reset_call:
            return Outcome("inconclusive", "not tried: this target cannot be put back afterwards")
        before = self._view(attempt.owner)
        visible = {str(v) for seen in before.values() for _, v in seen}
        if not all(str(s.value) in visible for s in attempt.sent):
            return Outcome("inconclusive", "the owner's object is gone")
        moving = {name for _, name in self._differences(before, self._view(attempt.owner))}
        owners_facts = set().union(*(facts(r.data) for r in self.explorer.replies[attempt.owner].values() if r.ok))
        reply = self.target.send(attacker, attempt.operation.method, attempt.path, attempt.body, client)
        after = self._view(attempt.owner)
        changed = sorted({f"{path} {name}".strip() for path, name in self._differences(before, after) if name not in moving})
        leaked = self._leaked(attempt, attacker, reply, owners_facts) if reply.ok else []
        self.explorer.put_back()
        if leaked:
            return Outcome("violated", "another person's data came back", leaked)
        if changed and attempt.attacker and attempt.sent[0].where != "path":
            return Outcome("inconclusive", "it changed something of another person's, which can be normal when a request names both people",
                           accepted=True)
        if changed:
            return Outcome("violated", "the owner's data was changed", changed)
        return self._refused(reply) or Outcome("inconclusive", "accepted, but the owner's data did not visibly change", accepted=True)

    def _view(self, owner: str) -> dict[tuple[str, bool], Counter]:
        """The owner's data as the owner sees it, and whether they can still sign in. True marks a single object."""
        view = {}
        for (key, path), old in self.explorer.replies[owner].items():
            if not old.ok:
                continue
            reply, single = self.target.send(owner, "GET", path), bool(parameters(self.explorer.operations[key].path))
            if not reply.ok:
                seen = [("", f"answers {reply.status}")]
            elif single:
                seen = [(name, v if is_id(v) else repr(v)) for name, v in leaves(reply.data)]
            else:  # a list can show other people's records too, and those are theirs to change
                seen = [pair for values in objects(reply.data)
                        if self.explorer.belongs_to(owner, Record(key, path, values)) for pair in values]
            view[path, single] = Counter(seen)
        if "login" in self.target.people[owner]:
            view["", True] = Counter({("sign in", self.target.sign_in(owner) is not None): 1})
        return view

    @staticmethod
    def _differences(before, after) -> set[tuple[str, str]]:
        """What the owner lost or had changed. New entries count only inside one object: anyone may add to a shared list."""
        found = set()
        for (path, single), old in before.items():
            new = after.get((path, single), Counter())
            found |= {(path, name) for name, _ in old - new}
            if single:
                found |= {(path, name) for name, _ in new - old}
        return found
