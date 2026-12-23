"""The guard: a small proxy in front of an API that refuses requests for other people's data.

Rules live in a JSON file that is read again for every request. Only endpoints in the OpenAPI file can be reached.
Anything the guard cannot decide on a protected endpoint is refused.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
import re
from urllib.parse import quote

import httpx
from werkzeug.wrappers import Request, Response

from evolve.names import GENERIC, tokens
from evolve.spec_index import Operation
from evolve.target import Target, TargetError, dig, is_id

MAX_BODY = 1_000_000
MAX_IDS = 50  # objects one request may name
CHECKS = {"caller_is", "owner_in_reply", "owner_of", "in_own_list", "role"}
OVERRIDES = ("X-HTTP-Method-Override", "X-HTTP-Method", "X-Method-Override", "X-Original-URL", "X-Rewrite-URL")
CREDENTIALS = {"authorization", "cookie", "x-api-key", "proxy-authorization"}
NOT_FORWARDED = {"host", "connection", "keep-alive", "te", "trailer", "transfer-encoding", "upgrade", "content-length",
                 "content-type", "accept-encoding", "range", "if-none-match", "if-modified-since", "if-range", "forwarded"}
NOT_RETURNED = {"connection", "keep-alive", "transfer-encoding", "content-length", "content-encoding", "upgrade", "trailer"}
FILES = re.compile(r"(image|audio|video)/.+|application/(octet-stream|pdf|zip)")
SOURCE = re.compile(r"GET (/[^\s\x00-\x1f\x7f]*)")  # looking up an owner may only read, never change anything
UNSAFE_VALUE = re.compile(r"[\x00-\x1f\x7f\\/;]|%[0-9a-fA-F]{2}|^\.{1,2}$")


@dataclass(frozen=True)
class Rule:
    operation: str
    check: str
    where: str = ""     # path | query | body | reply: where the object's id is
    field: str = ""     # its name, or JSON path such as orderIds[]
    source: str = ""    # owner_of: endpoint that shows the object. in_own_list: endpoint that lists the caller's objects
    result: str = ""    # JSON path in that reply: the owner, or the ids
    roles: tuple[str, ...] = ()  # role: who may use the endpoint. Other checks: roles that may read everyone's objects
    template: str = ""  # the finding this rule came from

    def __post_init__(self):
        if not all(isinstance(v, str) for v in (self.operation, self.check, self.where, self.field, self.source, self.result)):
            raise ValueError("every part of a rule is text")
        needs = {"caller_is": ("where", "field"), "owner_in_reply": ("field",), "role": ("roles",),
                 "owner_of": ("where", "field", "source", "result"), "in_own_list": ("where", "field", "source", "result")}
        if self.check not in CHECKS or not all(getattr(self, name) for name in needs[self.check]):
            raise ValueError("incomplete rule")
        if self.where not in ("", "path", "query", "body", "reply") or (self.check == "caller_is" and self.where == "reply"):
            raise ValueError("bad place for an id")
        if self.reads_reply and not self.operation.startswith("GET "):
            raise ValueError("a change must be checked before it happens")

    @property
    def reads_reply(self) -> bool:
        return self.check == "owner_in_reply" or self.where == "reply"


class Rules:
    """The rule file. A missing or damaged file raises, and the guard then refuses everything."""

    def __init__(self, path: Path):
        self.path = Path(path)

    def read(self) -> list[Rule]:
        rows = json.loads(self.path.read_text(encoding="utf-8"))["rules"]
        return [Rule(**{**row, "roles": tuple(row.get("roles", ()))}) for row in rows]

    def write(self, rules: list[Rule]) -> None:
        temporary = self.path.with_suffix(".new")
        temporary.write_text(json.dumps({"rules": [asdict(r) for r in rules]}, indent=2), encoding="utf-8")
        os.replace(temporary, self.path)


class Routes:
    """Match a request to an endpoint of the OpenAPI file, and rebuild the address from that endpoint."""

    def __init__(self, operations):
        self.routes = [(op, [self._segment(s) for s in op.path.split("/")]) for op in operations]
        # Fixed words win over {parameters}, as they do in web frameworks. {orderId}.csv comes between them.
        self.routes.sort(key=lambda route: [rank for rank, _, _ in route[1]])

    @staticmethod
    def _segment(text: str) -> tuple[int, re.Pattern, list[str]]:
        pieces = re.split(r"\{\+?([^}]*)\}", text)  # fixed, name, fixed, name, ..., fixed
        pattern = "".join("([^/]+?)" if i % 2 else re.escape(piece) for i, piece in enumerate(pieces))
        rank = 0 if len(pieces) == 1 else 2 if not "".join(pieces[::2]) else 1
        return rank, re.compile(pattern, re.I), pieces[1::2]

    def find(self, method: str, path: str) -> tuple[Operation, dict, str] | None:
        for op, parts in self.routes:
            given = path.split("/")
            if len(given) == len(parts) + 1 and given[-1] == "":
                given.pop()  # /orders/ is /orders
            elif len(given) == len(parts) - 1 and op.path.endswith("/"):
                given.append("")
            if op.method != method or len(given) != len(parts):
                continue
            values = {}
            for (_, pattern, names), text in zip(parts, given):
                match = pattern.fullmatch(text)
                if not match or any(UNSAFE_VALUE.search(value) for value in match.groups()):
                    break
                values.update(zip(names, match.groups()))
            else:
                return op, values, fill_path(op.path, values)
        return None


def fill_path(template: str, values: dict) -> str:
    return re.sub(r"\{\+?([^}]*)\}", lambda m: quote(str(values[m[1]]), safe=""), template)


def _no_duplicates(pairs):
    found = dict(pairs)
    if len(found) != len(pairs):
        raise ValueError("a name appears twice")
    return found


def _same_name(a: str, b: str) -> bool:
    return "".join(tokens(a)) == "".join(tokens(b))


def _names(data, path: str = ""):
    """Every (JSON path, name, value) in a JSON body."""
    if isinstance(data, dict):
        for name, value in data.items():
            here = f"{path}.{name}" if path else str(name)
            yield here, name, value
            yield from _names(value, here)
    elif isinstance(data, list):
        for item in data:
            yield from _names(item, f"{path}[]")


class Refused(Exception):
    def __init__(self, status: int, reason: str):
        self.status, self.reason = status, reason


class Guard:
    """A WSGI application. `target` is used for "who is this caller" and for looking up owners."""

    def __init__(self, target: Target, operations, rules: Rules):
        self.target, self.routes, self.rules = target, Routes(operations), rules

    def __call__(self, environ, start_response):
        request = Request(environ)
        try:
            response = self.handle(request)
        except Refused as refused:
            response = Response(json.dumps({"error": refused.reason, "by": "guard"}), refused.status,
                                mimetype="application/json")
        except (TargetError, httpx.HTTPError):
            response = Response('{"error": "the API did not answer", "by": "guard"}', 502, mimetype="application/json")
        return response(environ, start_response)

    def handle(self, request: Request) -> Response:
        try:
            rules = self.rules.read()
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            raise Refused(503, "the rule file cannot be read, so nothing is allowed through") from None
        found = self.routes.find(request.method, request.path)
        reset = self.target.reset_call
        if not found or (reset and (request.method, found[2]) == (reset["method"], reset["path"])):
            raise Refused(404, "not an endpoint of this API")
        op, values, path = found
        if any(name in request.headers for name in OVERRIDES) or "_method" in request.args:
            raise Refused(400, "method and address overrides are not allowed")
        if (request.content_length or 0) > MAX_BODY:
            raise Refused(413, "request is too large")
        raw = request.get_data()
        if len(raw) > MAX_BODY:
            raise Refused(413, "request is too large")
        mine = [r for r in rules if r.operation == op.key]
        headers = [(k, v) for k, v in request.headers if k.lower() not in NOT_FORWARDED and not k.lower().startswith("x-forwarded")]
        query = list(request.args.items(multi=True))
        if not mine:
            if request.headers.get("Content-Type"):
                headers.append(("Content-Type", request.headers["Content-Type"]))
            return self._answer(self._forward(op.method, path, headers, query, raw))

        body = self._strict(op, mine, request, query, raw)
        credential = self.target.credential.lower()
        headers = [(k, v) for k, v in headers if k.lower() not in CREDENTIALS or k.lower() == credential]
        given = [v for k, v in headers if k.lower() == credential]
        caller = self.target.identity({self.target.credential: given[0]}) if len(given) == 1 else None
        if caller is None:
            raise Refused(401, "sign in first")
        places = {"path": values, "query": dict(query), "body": body}
        for rule in mine:
            if not rule.reads_reply:
                self._check(rule, caller, places, {self.target.credential: given[0]})
        if raw and body is None:
            headers.append(("Content-Type", request.mimetype))
        elif raw:
            raw = json.dumps(body).encode()  # forward exactly what was checked
            headers.append(("Content-Type", "application/json"))
        reply = self._forward(op.method, path, headers, query, raw)
        after = [r for r in mine if r.reads_reply]
        if after and 200 <= reply.status_code < 300:
            try:
                places["reply"] = json.loads(reply.content)
            except ValueError:
                raise Refused(403, "the owner cannot be read from this reply") from None
            for rule in after:
                self._check(rule, caller, places, {self.target.credential: given[0]})
        return self._answer(reply)

    def _strict(self, op, rules, request, query, raw):
        """On protected endpoints, refuse anything two programs could read in two ways."""
        known = {f.name for f in op.fields if f.location == "query"}
        if len({k for k, _ in query}) != len(query) or not {k for k, _ in query} <= known:
            raise Refused(400, "unknown or repeated query parameter")
        body = None
        if raw and FILES.fullmatch(request.mimetype) and not any(r.where == "body" for r in rules):
            try:
                json.loads(raw)
            except (ValueError, RecursionError):
                return None  # really a file, and no rule needs to read it
            raise Refused(415, "this is JSON, not a file")
        if raw:
            if request.mimetype != "application/json":
                raise Refused(415, "send JSON")
            try:
                body = json.loads(raw.decode("utf-8"), object_pairs_hook=_no_duplicates, parse_constant=float)
            except (ValueError, RecursionError):
                raise Refused(400, "the JSON is not valid, or a name appears twice") from None
        for rule in rules:
            if rule.where in ("path", "query", "body"):
                name = re.sub(r"\[\]", "", rule.field).split(".")[-1]
                exact = rule.field.removesuffix("[]") if rule.where == "body" else None
                for path, other, value in _names(body):
                    if not _same_name(other, name) or path == exact or ("".join(tokens(name)) in GENERIC and path != other):
                        continue  # an "id" deeper inside belongs to something else
                    if exact or str(value) != str(self._given(rule, op, request)):
                        raise Refused(400, f"{name} is given twice, or in an unexpected form")
                if exact and (isinstance(body, list) and not exact.startswith("[]") or any(_same_name(k, name) for k, _ in query)):
                    raise Refused(400, f"{name} is given twice, or in an unexpected form")
        return body

    def _given(self, rule, op, request):
        if rule.where == "query":
            return request.args.get(rule.field)
        return self.routes.find(request.method, request.path)[1].get(rule.field)

    def _check(self, rule: Rule, caller: tuple[str, str], places: dict, headers: dict) -> None:
        refuse = Refused(403, "this belongs to someone else")
        if rule.check == "role":
            if caller[1] not in rule.roles:
                raise Refused(403, "your role may not do this")
            return
        if caller[1] in rule.roles:
            return
        if rule.check == "owner_in_reply":
            owners = dig(places["reply"], rule.field)
            if self._empty_list(places["reply"], rule.field):
                return
            if not owners or any(str(o) != caller[0] for o in owners) or not self._complete(places["reply"], rule.field):
                raise refuse
            return
        data = places[rule.where]
        ids = dig(data, rule.field)
        if rule.where == "reply" and self._empty_list(data, rule.field):
            return
        if not ids or len(ids) > MAX_IDS or not all(is_id(i) for i in ids) or not self._complete(data, rule.field):
            raise refuse
        if any(UNSAFE_VALUE.search(str(i)) for i in ids):
            raise Refused(400, "this id has characters that are not allowed")
        if rule.check == "caller_is":
            allowed = all(str(i) == caller[0] for i in ids)
        elif rule.check == "in_own_list":
            source = SOURCE.fullmatch(rule.source)
            if not source:
                raise refuse  # a source the guard cannot run denies the request; it is never a crash
            listed = self.target._request("GET", source[1], headers)
            own = {str(v) for v in dig(listed.data, rule.result)} if listed.ok else set()
            allowed = all(str(i) in own for i in ids)
        else:
            allowed = all(self._owner(rule, i) == caller[0] for i in set(ids))
        if not allowed:
            raise refuse

    def _owner(self, rule: Rule, object_id) -> str | None:
        source = SOURCE.fullmatch(rule.source)
        named = re.findall(r"\{\+?([^}]*)\}", source[1]) if source else []
        if len(named) != 1:
            return None  # cannot look the owner up, so no match: the request is denied, not crashed
        reply = self.target.send(self.target.lookup["name"], "GET", fill_path(source[1], {named[0]: object_id})) \
            if self.target.lookup else None
        owners = dig(reply.data, rule.result) if reply and reply.ok else []
        return str(owners[0]) if len(owners) == 1 and is_id(owners[0]) else None

    @staticmethod
    def _empty_list(data, field: str) -> bool:
        head = field.split("[]")[0].strip(".")
        return "[]" in field and dig(data, head or "") == [[]] if head else "[]" in field and data == []

    @staticmethod
    def _complete(data, field: str) -> bool:
        """In a list, every item must carry the value: one without it could be anyone's."""
        if "[]" not in field:
            return True
        head, _, tail = field.rpartition("[]")
        return not tail.strip(".") or all(dig(item, tail.strip(".")) for item in dig(data, head + "[]"))

    def _forward(self, method, path, headers, query, raw) -> httpx.Response:
        return self.target.client.request(method, path, headers=[*headers, ("Accept-Encoding", "identity")],
                                          params=query or None, content=raw or None, follow_redirects=False)

    @staticmethod
    def _answer(reply: httpx.Response) -> Response:
        return Response(reply.content, reply.status_code,
                        [(k, v) for k, v in reply.headers.multi_items() if k.lower() not in NOT_RETURNED])
