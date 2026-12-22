"""One running API: how to sign in, who is who, and a record of every request. All of it comes from a fixture file."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import hmac
import json
import re
import secrets
from urllib.parse import quote

import httpx

METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE"}
HIDDEN_NAME = re.compile(r"pass_?(word|wd|phrase|code)|pwd|token|secret|jwt|api_?key|private_?key|credential|cookie|session"
                         r"|authorization|^auth$", re.I)


class TargetError(RuntimeError):
    """The target or its fixture cannot be used. The run must stop rather than report an API as safe."""


@dataclass(frozen=True)
class Reply:
    status: int
    data: object = None  # parsed JSON, or None

    @property
    def ok(self) -> bool:
        return 200 <= self.status < 300


def dig(data, path: str) -> list:
    """Every value at 'order.customer' or '[].orderId'. A missing part gives no value."""
    found = [data]
    for part in path.split("."):
        name, lists = part.replace("[]", ""), part.count("[]")
        if name:
            found = [v[name] for v in found if isinstance(v, dict) and name in v]
        for _ in range(lists):
            found = [item for v in found if isinstance(v, list) for item in v]
    return found


def redact(value):
    if isinstance(value, dict):
        return {k: "(hidden)" if HIDDEN_NAME.search(str(k)) else redact(v) for k, v in value.items()}
    return [redact(v) for v in value] if isinstance(value, list) else value


class Target:
    def __init__(self, fixture: dict, client: httpx.Client, log=None):
        self.fixture, self.client, self.log = fixture, client, log or (lambda entry: None)
        try:
            self.name, self.spec_path, self.whoami = fixture["name"], fixture["spec"], fixture["whoami"]
            self.people = {p["name"]: p for p in fixture["identities"]}
            self.whoami["path"], self.whoami["id_field"]
        except (KeyError, TypeError) as exc:
            raise TargetError(f"the fixture is missing {exc}") from None
        if len(self.people) < 2:
            raise TargetError("the fixture needs at least two identities")
        self.credential = fixture.get("credential_header", "Authorization")
        self.lookup = fixture.get("lookup")
        self.reset_call = fixture.get("reset")
        self.restricted = {k: [str(r) for r in v] for k, v in fixture.get("restricted", {}).items()}
        self.shared = set(fixture.get("shared", ()))  # endpoints where people may open each other's objects on purpose
        self.requests = 0
        people = [*self.people.values(), *([self.lookup] if self.lookup else [])]
        self._secrets = {str(v) for p in people for k, v in [*p.items(), *p.get("login", {}).items()] if HIDDEN_NAME.search(k)}
        self._tokens, self._ids, self._salt = {}, {}, secrets.token_bytes(16)

    def _request(self, method, path, headers=None, body=None, client=None) -> Reply:
        self.requests += 1
        try:
            response = (client or self.client).request(method, path, headers=headers, json=body)
        except httpx.HTTPError as exc:
            raise TargetError(f"{self.name} did not answer: {type(exc).__name__}") from exc
        try:
            data = response.json()
        except ValueError:
            data = None
        return Reply(response.status_code, data)

    def spec(self) -> dict:
        reply = self._request("GET", self.spec_path)
        if not reply.ok or not isinstance(reply.data, dict):
            raise TargetError(f"{self.name} has no readable OpenAPI file at {self.spec_path}")
        return reply.data

    def sign_in(self, who: str) -> str | None:
        """A fresh token, or None when the target refuses."""
        person = self.lookup if self.lookup and who == self.lookup["name"] else self.people[who]
        if "token" in person:
            return person["token"]
        login = self.fixture["login"]
        reply = self._request("POST", login["path"], body=person["login"])
        token = next(iter(dig(reply.data, login["token_field"])), None) if reply.ok else None
        if not isinstance(token, str):
            return None
        self._secrets.add(token)
        return token

    def _clean(self, text: str) -> str:
        """Remove every known token and password, whatever the field that shows it is called."""
        for secret in sorted(self._secrets, key=len, reverse=True):
            if len(secret) > 3:
                text = text.replace(secret, "(hidden)").replace(quote(secret, safe=""), "(hidden)")
        return text

    def headers(self, who: str) -> dict:
        if who not in self._tokens:
            token = self.sign_in(who)
            if token is None:
                raise TargetError(f"{self.name}: could not sign in as {who}")
            self._tokens[who] = token
        scheme = self.fixture.get("login", {}).get("scheme", "Bearer")
        return {self.credential: f"{scheme} {self._tokens[who]}".strip()}

    def send(self, who: str, method: str, path: str, body=None, client=None) -> Reply:
        """client: send through the guard instead of straight to the target."""
        headers = self.headers(who)
        reply = self._request(method, path, headers, body, client)
        if reply.status == 401 and "token" not in (self.lookup if self.lookup and who == self.lookup["name"] else self.people[who]):
            self._tokens.pop(who)  # sign-ins expire, so try once more with a fresh one
            reply = self._request(method, path, self.headers(who), body, client)
        self.log({"who": who, "session": hmac.new(self._salt, self._tokens[who].encode(), hashlib.sha256).hexdigest()[:12],
                  "through_guard": client is not None, "method": method, "path": self._clean(path),
                  "body": json.loads(self._clean(json.dumps(redact(body)))),
                  "status": reply.status, "reply": self._clean(json.dumps(redact(reply.data)))[:2000]})
        return reply

    def identity(self, headers: dict) -> tuple[str, str] | None:
        """(id, role) as the target itself sees this caller, or None. The token is never decoded here."""
        reply = self._request("GET", self.whoami["path"], headers)
        found = dig(reply.data, self.whoami["id_field"]) if reply.ok else []
        if len(found) != 1 or not is_id(found[0]):
            return None
        role = dig(reply.data, self.whoami["role_field"]) if self.whoami.get("role_field") else []
        return str(found[0]), str(role[0]) if len(role) == 1 else ""

    def id_of(self, who: str) -> str:
        if who not in self._ids:
            found = self.identity(self.headers(who))
            if not found:
                raise TargetError(f"{self.name}: {self.whoami['path']} does not say who {who} is")
            self._ids[who] = found
        return self._ids[who][0]

    def role_of(self, who: str) -> str:
        self.id_of(who)
        return self._ids[who][1]

    def reset(self) -> bool:
        if not self.reset_call:
            return False
        self._tokens.clear()
        # VAmPI picks random names and fails when two are equal, so one failure is not the end.
        return any(self._request(self.reset_call["method"], self.reset_call["path"]).ok for _ in range(3))


def is_id(value) -> bool:
    return isinstance(value, (str, int)) and not isinstance(value, bool) and value != ""
