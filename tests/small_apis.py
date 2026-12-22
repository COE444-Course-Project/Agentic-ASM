"""Tiny APIs of different shapes, for testing the version loop on something other than the practice shop."""
from flask import Flask, abort, jsonify, request
import httpx

from evolve.target import Target

TEXT, NUMBER = {"type": "string"}, {"type": "integer"}


def operation(path=(), body=None, reply=(), query=(), kind=TEXT):
    made = {"parameters": [{"name": p, "in": "path", "schema": kind} for p in path]
            + [{"name": p, "in": "query", "schema": kind} for p in query],
            "responses": {"200": {"content": {"application/json": {"schema": {"properties": dict.fromkeys(reply, TEXT)}}}}}}
    if body:
        made["requestBody"] = {"content": {"application/json": {"schema": {"type": "object", "properties": body}}}}
    return made


def caller():
    token = request.headers.get("Authorization", "").removeprefix("Bearer ")
    return token[:-6] if token.endswith("-token") else abort(401)


class Api:
    """api.on("GET /orders/{orderId}", handler, reply=[...]) adds an endpoint to both the server and the OpenAPI file."""

    def __init__(self, version="1", ids=None):
        self.app, self.paths, self.fill, self.ids = Flask(f"api{version}"), {}, lambda: None, ids or {}
        self.version = version
        self.app.get("/openapi.json", endpoint="spec")(lambda: jsonify(openapi="3.0.0", info={"version": version}, paths=self.paths))
        self.on("GET /me", lambda: jsonify(id=self.ids.get(caller(), caller()), role="staff" if caller() == "admin" else "customer"),
                reply=["id", "role"])
        self.app.post("/reset", endpoint="reset")(lambda: (self.fill(), jsonify(ok=True))[1])
        for code in (400, 401, 403, 404, 405, 415, 500):
            self.app.register_error_handler(code, lambda e: (jsonify(error=e.name), e.code))

    def on(self, key, handler, **about):
        method, path = key.split(" ")
        names = [part.split("}")[0] for part in path.split("{")[1:]]
        self.paths.setdefault(path, {})[method.lower()] = operation(names, **about)
        self.app.add_url_rule(path.replace("{", "<").replace("}", ">"), f"e{len(self.app.view_functions)}", handler, methods=[method])
        return self

    def target(self, log=None, **changes):
        return Target({"name": "small", "spec": "/openapi.json", "whoami": {"path": "/me", "id_field": "id", "role_field": "role"},
                       "identities": [{"name": n, "token": f"{n}-token"} for n in ("alice", "bob")],
                       "reset": {"method": "POST", "path": "/reset"}, **changes},
                      httpx.Client(transport=httpx.WSGITransport(self.app), base_url="http://api"), log)


ADMIN = {"name": "admin", "token": "admin-token"}


def ask(loop, who, method, path, **more):
    """One request through the guard."""
    headers = {"Authorization": f"Bearer {who}-token", **more.pop("headers", {})}
    return loop.client.request(method, path, headers=headers, **more)


def orders(api, leak=True, owner="customer", **extra):
    """Everyone lists their own orders. One order can be opened by anyone if leak is true."""
    def one(orderId):
        if not leak and caller() not in (orderId[2:], "admin"):
            abort(403)
        caller()
        return jsonify({"id": orderId, owner: orderId[2:], "address": f"street of {orderId}", **extra})
    api.on("GET /orders", lambda: jsonify([{"id": f"o-{caller()}"}]), reply=["id"])
    return api.on("GET /orders/{orderId}", one, reply=["id", owner, "address"])
