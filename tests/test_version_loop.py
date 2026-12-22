import itertools
import json
from pathlib import Path
import tempfile
import unittest

from flask import Flask, jsonify, request
import httpx

from research.devlab.app import LATEST, create_app
from research.devlab.truth import BROKEN, LOST_CHECK, SAFE_LOOKALIKES
from evolve.attack import Explorer, Judge
from evolve.guard import Rule, Rules
from evolve.matching.base import Match
from evolve.matching.rules import RuleMatcher
from evolve.spec_index import index_spec
from evolve.target import Target, TargetError
from evolve.version_loop import VersionLoop

FIXTURE = json.loads((Path(__file__).resolve().parent.parent / "research" / "devlab" / "fixture.json").read_text())


def target(app, log=None, **changes):
    return Target({**json.loads(json.dumps(FIXTURE)), **changes},
                  httpx.Client(transport=httpx.WSGITransport(app), base_url="http://api"), log)


def shelf_app(resets=itertools.count(), fail_first=False):
    """Like VAmPI: a public list, private details, and names that change at every reset."""
    app, state = Flask("shelf"), {"failed": not fail_first}
    def fill():
        state["books"] = {f"{who}-book-{next(resets)}": who for who in ("alice", "bob")}
        state["emails"] = {"alice": "a@mail.com", "bob": "b@mail.com"}
    fill()
    text = {"type": "string"}
    def op(path=(), body=None, reply=None):
        made = {"parameters": [{"name": p, "in": "path", "schema": text} for p in path],
                "responses": {"200": {"content": {"application/json": {"schema": {"properties": dict.fromkeys(reply or [], text)}}}}}}
        return {**made, "requestBody": {"content": {"application/json": {"schema": {"properties": body}}}}} if body else made
    spec = {"openapi": "3.0.0", "info": {"version": "1"}, "paths": {
        "/me": {"get": op(reply=["username"])},
        "/books": {"get": op(reply=["title", "user"]), "post": op(body={"title": text})},
        "/people": {"get": op(reply=["username", "email"])},
        "/people/{username}/email": {"put": op(["username"], body={"email": text})},
        "/books/{title}": {"get": op(["title"], reply=["title", "secret", "owner"]), "delete": op(["title"])}}}
    who = lambda: request.headers["Authorization"].removeprefix("Bearer ").removesuffix("-token")
    app.get("/openapi.json")(lambda: jsonify(spec))
    app.get("/me", endpoint="me")(lambda: jsonify(username=who()))
    app.get("/people", endpoint="people")(lambda: jsonify([{"username": n, "email": e} for n, e in state["emails"].items()]))
    @app.put("/people/<username>/email")
    def email(username):  # safe: whatever the address says, the caller changes their own
        state["emails"][who()] = request.get_json()["email"]
        return jsonify(ok=True)
    app.get("/books", endpoint="list")(lambda: jsonify([{"title": t, "user": u} for t, u in state["books"].items()]))
    @app.post("/books")
    def add():
        state["books"][request.get_json()["title"] + "-new"] = who()
        return jsonify(ok=True)
    @app.get("/books/<title>")
    def read(title):
        owner = state["books"].get(title)
        return jsonify(title=title, secret=f"secret of {title}", owner=owner) if owner else (jsonify(error="none"), 404)
    @app.delete("/books/<title>")
    def remove(title):
        return jsonify(ok=True) if state["books"].pop(title, None) else (jsonify(error="none"), 404)
    @app.post("/reset")
    def reset():
        if not state["failed"]:
            state["failed"] = True
            return jsonify(error="collision"), 500
        fill()
        return jsonify(ok=True)
    return app


SHELF = {"identities": [{"name": n, "token": f"{n}-token"} for n in ("alice", "bob")], "restricted": {}, "lookup": None,
         "whoami": {"path": "/me", "id_field": "username"}}


class LoopCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.rules = Path(folder.name) / "rules.json"

    def loop(self, matcher=None):
        return VersionLoop(self.rules, matcher)


class PracticeShopTests(LoopCase):
    def test_flaws_are_found_repaired_and_stay_repaired_across_versions(self):
        results = self.loop(RuleMatcher()).run(target(create_app(v)) for v in range(1, 5))
        found = {f.operation: f for r in results for f in r.findings}
        # The odd name ordNum needs the trained Matcher, which the plain rules do not replace.
        self.assertEqual(set(found), set(BROKEN) - {"POST /return-quotes"})
        self.assertFalse(set(found) & set(SAFE_LOOKALIKES))
        self.assertTrue(all(f.repaired for f in found.values()))
        self.assertEqual({key: int(f.version) for key, f in found.items()}, {k: BROKEN[k] for k in found})
        self.assertEqual([(r.old_repairs, r.old_repairs_held) for r in results], [(0, 0), (1, 1), (3, 3), (6, 6)])
        for r in results:
            self.assertEqual(r.normal_use_served, r.normal_use_tried)
            self.assertGreater(r.normal_use_tried, 5)
        self.assertIn("POST /return-quotes", results[2].not_tried)

    def test_version_that_breaks_repairs_gets_them_back(self):
        loop = self.loop(RuleMatcher())
        *_, before, last = loop.run(target(create_app(v)) for v in range(1, LATEST + 1))
        repaired = set(BROKEN) - {"POST /return-quotes"}
        self.assertEqual((last.new, last.old_repairs), ([], len(repaired)))
        self.assertLess(last.old_repairs_held, last.old_repairs)
        renewed = {f.operation for f in last.findings if f.before == "repaired"}
        self.assertEqual(len(renewed), last.old_repairs - last.old_repairs_held)
        self.assertEqual([(f.operation, f.before) for f in last.new_flaws], [(key, "safe") for key in LOST_CHECK])
        self.assertTrue(all(f.repaired for f in last.findings))
        self.assertEqual(last.normal_use_served, last.normal_use_tried)
        self.assertEqual(last.normal_use_tried, before.normal_use_tried)

    def test_running_example_extends_the_order_rule_to_invoices(self):
        self.loop(RuleMatcher()).run(target(create_app(v)) for v in (1, 2))
        invoice = next(r for r in Rules(self.rules).read() if r.operation == "GET /invoices/{invoiceId}")
        self.assertEqual((invoice.check, invoice.where, invoice.field, invoice.source, invoice.result),
                         ("owner_of", "reply", "orderId", "GET /orders/{orderId}", "customer"))

    def test_matcher_gets_credit_only_when_it_was_needed(self):
        class Hint:
            def match(self, operations, resources):
                return [Match(op.key, "order", "ordNum" if "quotes" in op.path else "id", "request", .5, "t") for op in operations]
        results = self.loop(Hint()).run(target(create_app(v)) for v in range(1, 5))
        self.assertEqual({f.operation for r in results for f in r.findings if f.trigger == "matcher"}, {"POST /return-quotes"})
        self.assertEqual({f.operation for r in results for f in r.findings}, set(BROKEN))
        notes = next(f for f in results[3].findings if "notes" in f.operation)
        self.assertEqual(notes.resource, "giftnote")  # the wrong hint is not reported as the reason

    def test_a_repair_that_stops_holding_is_found_and_made_again(self):
        loop = self.loop()
        loop.version(target(create_app(1)))
        Rules(self.rules).write([])
        result = loop.version(target(create_app(1)))
        self.assertEqual((result.old_repairs, result.old_repairs_held), (1, 0))
        self.assertEqual([(f.operation, f.repaired) for f in result.findings], [("GET /orders/{orderId}", True)])

    def test_bad_rule_is_rolled_back(self):
        loop = self.loop()
        loop.version(target(create_app(1)))
        before = Rules(self.rules).read()
        op = next(o for o in loop.explorer.operations.values() if o.key == "GET /orders/{orderId}")
        for bad in (Rule(op.key, "owner_in_reply", field="status"), Rule("GET /products", "role", roles=("nobody",))):
            self.assertEqual(loop.responder.repair(loop._pairs(op, None), [bad], "t"), [])
            self.assertEqual(Rules(self.rules).read(), before)
        self.assertEqual(loop.responder.rolled_back, 2)

    def test_tokens_and_passwords_never_reach_the_record(self):
        entries, seen = [], []
        t = target(create_app(1), entries.append)
        headers = t.headers
        t.headers = lambda who: seen.append(headers(who)) or seen[-1]
        self.loop().version(t)
        text = json.dumps(entries)
        for secret in {h["Authorization"].removeprefix("Bearer ") for h in seen} | {"alice-demo", "bob-demo"}:
            self.assertNotIn(secret, text)
        self.assertGreater(len(entries), 20)

    def test_without_a_reset_nothing_is_changed(self):
        entries = []
        self.loop().run(target(create_app(v), entries.append, reset=None) for v in (2, 3, 4))
        self.assertEqual({e["method"] for e in entries}, {"GET"})

    def test_target_without_a_spec_stops_the_run(self):
        with self.assertRaises(TargetError):
            self.loop().version(target(Flask("empty")))


class UnstableTargetTests(LoopCase):
    def test_flaws_are_repaired_although_every_reset_renames_the_objects(self):
        result = self.loop().version(target(shelf_app(), **SHELF))
        found = {f.operation: f.rule for f in result.findings}
        self.assertEqual(found["GET /books/{title}"], "owner_in_reply")
        self.assertIn("DELETE /books/{title}", found)
        # The public list shows everyone's books, so no rule can tell whose book is deleted without a lookup identity.
        self.assertEqual(found["DELETE /books/{title}"], "")

    def test_with_a_lookup_identity_the_delete_is_repaired_too(self):
        result = self.loop().version(target(shelf_app(), **{**SHELF, "lookup": {"name": "alice2", "token": "alice2-token"}}))
        self.assertEqual({f.operation: f.rule for f in result.findings}["DELETE /books/{title}"], "owner_of")

    def test_adding_to_a_public_list_is_not_an_attack(self):
        result = self.loop().version(target(shelf_app(), **SHELF))
        self.assertNotIn("POST /books", {f.operation for f in result.findings})

    def test_changing_your_own_public_record_is_not_an_attack(self):
        result = self.loop().version(target(shelf_app(), **SHELF))
        self.assertNotIn("PUT /people/{username}/email", {f.operation for f in result.findings})

    def test_a_missing_object_is_never_called_blocked(self):
        t = target(shelf_app(), **SHELF)
        explorer = Explorer(t, index_spec(t.spec()).operations)
        op = explorer.operations["DELETE /books/{title}"]
        attempt = explorer.attempts(op, "bob", None)[0]
        explorer.current = lambda a: a  # keep asking for the old name
        t.reset()
        self.assertEqual(Judge(explorer).run(attempt, "alice").verdict, "inconclusive")

    def test_one_failed_reset_is_retried(self):
        self.assertTrue(target(shelf_app(fail_first=True), **SHELF).reset())


if __name__ == "__main__":
    unittest.main()
