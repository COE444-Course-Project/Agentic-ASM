"""Mistakes an independent review found: ways past a rule, wrong 'safe' answers, false alarms and harmful repairs."""
import json
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

from flask import abort, jsonify, request
import httpx

from research.devlab.app import create_app
from evolve.guard import Rules
from evolve.matching.base import Match
from evolve.target import Target, TargetError
from evolve.version_loop import VersionLoop
from tests.small_apis import ADMIN, NUMBER, TEXT, Api, ask, caller, orders


FIXTURE = json.loads((Path(__file__).resolve().parent.parent / "research" / "devlab" / "fixture.json").read_text())


class LoopCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.rules = Path(folder.name) / "rules.json"

    def loop(self, matcher=None):
        return VersionLoop(self.rules, matcher)

    def run_one(self, api, matcher=None, log=None, **changes):
        loop = self.loop(matcher)
        return loop, loop.version(api.target(log, **changes))

    def found(self, result):
        return {f.operation: f.rule for f in result.findings}


class PastTheGuardTests(LoopCase):
    def shop(self):
        api = orders(Api(), leak=False)
        def bulk():
            ids = caller() and request.get_json()["orderIds"]
            return jsonify([{"address": f"street of {i}"} for i in ([ids] if isinstance(ids, str) else ids)])
        def quote():
            rows = caller() and request.get_json()
            return jsonify([{"address": "street of " + (r.get("order") or r)["orderId"]} for r in (rows if isinstance(rows, list) else [rows])])
        api.on("POST /bulk", bulk, body={"orderIds": {"type": "array", "items": TEXT}}, reply=["address"])
        return api.on("POST /quote", quote, body={"orderId": TEXT}, reply=["address"])

    def test_another_body_shape_does_not_get_past_a_rule(self):
        loop, result = self.run_one(self.shop(), lookup=ADMIN)
        self.assertEqual(self.found(result), {"POST /bulk": "owner_of", "POST /quote": "owner_of"})
        for path, good, bad in (("/bulk", {"orderIds": ["o-alice"]}, [{"orderIds": ["o-bob"]}, {"orderIds": "o-bob"}, {"x": {"orderIds": ["o-bob"]}}]),
                                ("/quote", {"orderId": "o-alice"}, [{"orderId": "o-bob"}, [{"orderId": "o-bob"}], {"order": {"orderId": "o-bob"}},
                                                                   {"orderId": "o-alice", "order": {"orderId": "o-bob"}}])):
            self.assertEqual(ask(loop, "alice", "POST", path, json=good).status_code, 200)
            for body in bad:
                self.assertIn(ask(loop, "alice", "POST", path, json=body).status_code, (400, 403), body)

    def test_leaving_the_id_out_does_not_get_past_a_rule(self):
        api = Api().on("GET /profile", lambda: jsonify(userId=caller()), reply=["userId"])
        api.on("GET /invoices", lambda: jsonify([{"tax": f"TX-secret-{caller()}"}]), reply=["tax"])
        def search():
            wanted = caller() and (request.get_json(silent=True) or {}).get("userId")
            return jsonify([{"userId": w, "tax": f"TX-secret-{w}"} for w in ("alice", "bob") if wanted in (None, w)])
        api.on("POST /invoices/search", search, body={"userId": TEXT}, reply=["tax"])
        loop, result = self.run_one(api)
        self.assertEqual(self.found(result), {"POST /invoices/search": "caller_is"})
        self.assertEqual(ask(loop, "alice", "POST", "/invoices/search", json={"userId": "alice"}).status_code, 200)
        self.assertEqual(ask(loop, "alice", "POST", "/invoices/search", json={}).status_code, 403)
        self.assertEqual(ask(loop, "alice", "POST", "/invoices/search").status_code, 403)


class OtherAttacksTests(LoopCase):
    """A repair is accepted when one kind of request fails. These requests are different from the ones it was made with."""

    def variants(self, method, path, body):
        encoded = "/".join("".join(f"%{ord(c):02x}" for c in part) if part in self.ids else part for part in path.split("/"))
        yield from ((method, path + "/", {}), (method, encoded, {}), (method, "/" + path, {}), (method, path + "?x=1", {}),
                    (method, path + "#x", {}), (method, path.replace("/", "/./", 1), {}), (method, f"/me/..{path}", {}),
                    (method, path + ";v=1", {}), (method, path + "%00", {}), (method, path.upper(), {}))
        yield from ((other, path, {}) for other in ("HEAD", "OPTIONS", "GET", "POST", "PUT", "PATCH", "DELETE") if other != method)
        for name in ("X-HTTP-Method-Override", "X-Original-URL", "X-Rewrite-URL", "X-Forwarded-User"):
            yield method, "/orders" if "URL" in name else path, {name: path if "URL" in name else "GET" if "Method" in name else "bob"}
        yield method, path, {"Authorization": ""}

    def test_accepted_repairs_also_stop_other_forms_of_the_attack(self):
        loop, tried = self.loop(), 0
        for version in range(1, 5):
            shop = Target(FIXTURE, httpx.Client(transport=httpx.WSGITransport(create_app(version)), base_url="http://shop"))
            loop.version(shop)
        self.ids = {str(value) for value in ("ord-91bc", "ord-c04e", "inv-3302", "TRK-20C9", "note-b")}
        private = ("8 Harbour Road", "TX-771903", "Congratulations", "342.5")
        attacks = [("GET", p.format(i), None) for p in ("/orders/{}", "/orders/{}/history", "/v2/orders/{}") for i in ("ord-91bc", "ord-c04e")]
        attacks += [("GET", "/invoices/inv-3302", None), ("GET", "/shipments/TRK-20C9", None), ("GET", "/gift-notes/note-b", None),
                    ("POST", "/orders/ord-91bc/cancel", None), ("POST", "/orders/bulk-status", {"orderIds": ["ord-7f3a", "ord-91bc"]})]
        headers = shop.headers("alice")
        for method, path, body in attacks:
            for how, where, extra in ((method, path, {}), *self.variants(method, path, body)):
                reply = loop.client.request(how, where, headers={**headers, **extra}, json=body)
                tried += 1
                for secret in private:
                    self.assertNotIn(secret, reply.text, (how, where, extra))
        bob = loop.client.get("/orders/ord-91bc", headers=shop.headers("bob")).json()
        self.assertEqual(bob["status"], "paid")  # nobody cancelled it
        self.assertGreater(tried, 200)


class SilentChangeTests(LoopCase):
    """The API file stays the same, but the server behind it no longer checks who is asking."""

    def test_check_lost_without_a_change_in_the_api_file_is_found(self):
        loop = self.loop()
        first = loop.version(orders(Api("1"), leak=False).target(lookup=ADMIN))
        self.assertEqual((first.passed, self.found(first)), (["GET /orders/{orderId}"], {}))
        second = loop.version(orders(Api("2"), leak=True).target(lookup=ADMIN))
        self.assertEqual((second.new, second.changed), ([], []))
        self.assertEqual(self.found(second), {"GET /orders/{orderId}": "owner_in_reply"})
        self.assertEqual(second.findings[0].before, "safe")
        self.assertEqual(ask(loop, "bob", "GET", "/orders/o-alice").status_code, 403)
        self.assertEqual(ask(loop, "alice", "GET", "/orders/o-alice").status_code, 200)

    def test_every_endpoint_is_accounted_for_in_every_version(self):
        loop = self.loop()
        for version in ("1", "2"):
            result = loop.version(orders(Api(version), leak=False).target(lookup=ADMIN))
            told = {*result.passed, *result.unclear, *result.not_tried, *(f.operation for f in result.findings)}
            self.assertEqual(told, {"GET /me", "GET /orders", "GET /orders/{orderId}"})


class NeverCalledSafeTests(LoopCase):
    def test_role_endpoint_that_was_not_really_tested(self):
        def add_user():
            return jsonify(ok=True) if caller() and (request.get_json(silent=True) or {}).get("code") == "x9" else abort(400)
        api = Api().on("GET /admin/reports/{reportId}", lambda reportId: jsonify(revenue=5, who=caller()), reply=["revenue"])
        api.on("POST /admin/users", add_user, body={"code": TEXT}).on("POST /admin/purge", lambda: jsonify(ok=caller()))
        restricted = {k: ["staff"] for k in ("GET /admin/reports/{reportId}", "POST /admin/users", "POST /admin/purge")}
        _, result = self.run_one(api, restricted=restricted)
        self.assertEqual(result.passed, [])
        self.assertEqual(self.found(result), {"POST /admin/purge": "role"})
        self.assertIn("GET /admin/reports/{reportId}", result.not_tried)
        self.assertIn("POST /admin/users", result.unclear)
        _, result = self.run_one(api, restricted=restricted, reset=None)
        self.assertEqual((result.passed, result.findings), ([], []))
        self.assertIn("POST /admin/purge", result.unclear)

    def test_child_object_of_another_person_under_your_own_parent(self):
        def item(orderId, itemId):
            return jsonify(note=f"secret note of {itemId}") if orderId == f"o-{caller()}" else abort(403)
        api = Api().on("GET /orders", lambda: jsonify([{"id": f"o-{caller()}"}]), reply=["id"])
        api.on("GET /items", lambda: jsonify([{"id": f"i-{caller()}", "orderId": f"o-{caller()}"}]), reply=["id", "orderId"])
        api.on("GET /orders/{orderId}/items/{itemId}", item, reply=["note"])
        loop, result = self.run_one(api)
        self.assertEqual(self.found(result), {"GET /orders/{orderId}/items/{itemId}": "in_own_list"})
        self.assertEqual(ask(loop, "alice", "GET", "/orders/o-alice/items/i-bob").status_code, 403)
        self.assertEqual(ask(loop, "alice", "GET", "/orders/o-alice/items/i-alice").status_code, 200)

    def test_sending_something_to_another_person_is_not_an_attack(self):
        money = {}
        def bank(version):
            api = Api(version)
            api.fill = lambda: money.update({"a-alice": 50, "a-bob": 50})
            api.fill()
            api.on("GET /accounts", lambda: jsonify([{"id": f"a-{caller()}"}]), reply=["id"])
            api.on("GET /accounts/{accountId}", lambda accountId: jsonify(id=accountId, balance=money[accountId]) if accountId == f"a-{caller()}"
                   else abort(403), reply=["id", "balance"])
            def pay(accountId):
                if accountId != f"a-{caller()}":
                    abort(403)
                money[accountId] -= 1
                money[request.get_json()["toAccount"]] += 1
                return jsonify(ok=True)
            return api.on("POST /accounts/{accountId}/pay", pay, body={"toAccount": TEXT}) if version == "2" else api
        loop = self.loop(Hint("account", "toAccount"))
        loop.version(bank("1").target())
        result = loop.version(bank("2").target())
        self.assertEqual(result.findings, [])
        self.assertIn("another person", result.unclear["POST /accounts/{accountId}/pay"])

    def test_data_that_is_open_elsewhere_is_not_called_safe(self):
        rows = [{"id": f"o-{n}", "customer": n, "address": f"street {n}"} for n in ("alice", "bob")]
        api = Api().on("GET /debug", lambda: jsonify(orders=rows), reply=["id"])
        api.on("GET /orders", lambda: jsonify([{"id": f"o-{caller()}"}]), reply=["id"])
        api.on("GET /orders/{orderId}", lambda orderId: caller() and jsonify(next(r for r in rows if r["id"] == orderId)), reply=["address"])
        _, result = self.run_one(api)
        self.assertNotIn("GET /orders/{orderId}", result.passed)
        self.assertIn("GET /debug", result.unclear["GET /orders/{orderId}"])

    def test_yes_or_no_answer_about_another_person_is_not_called_safe(self):
        api = Api().on("GET /tests", lambda: jsonify([{"id": 1, "visits": 2} if caller() == "alice" else {"id": 2, "visits": 1}]), reply=["id"])
        api.on("GET /tests/{testId}/result", lambda testId: jsonify(positive=True) if caller() and testId in "12" else abort(404), reply=["positive"])
        _, result = self.run_one(api)
        self.assertEqual(result.passed, [])

    def test_one_refused_direction_does_not_make_both_safe(self):
        def pdf(orderId):
            if orderId == "o-alice":
                return jsonify(x="alice document") if caller() == "alice" else abort(404)
            return caller() and "bob's text document"
        api = Api().on("GET /orders", lambda: jsonify([{"id": f"o-{caller()}"}]), reply=["id"])
        _, result = self.run_one(api.on("GET /orders/{orderId}/pdf", pdf))
        self.assertEqual(result.passed, [])

    def test_unusual_addresses_do_not_stop_the_run(self):
        api = orders(Api())
        api.on("GET /orders/{orderId}.csv", lambda orderId: caller() and f"id\n{orderId}")
        api.on("POST /orders/{orderId}:cancel", lambda orderId: jsonify(ok=caller()))
        loop, result = self.run_one(api)
        self.assertEqual(self.found(result), {"GET /orders/{orderId}": "owner_in_reply"})
        self.assertEqual(ask(loop, "alice", "GET", "/orders/o-alice.csv").text, "id\no-alice")
        self.assertNotIn("GET /orders/{orderId}.csv", result.passed)


class NoFalseAlarmTests(LoopCase):
    def test_small_numbers_are_not_mistaken_for_owners(self):
        goods = [{"id": i, "name": f"prod{i}"} for i in range(1, 5)]
        api = Api(ids={"alice": 1, "bob": 2}).on("GET /products", lambda: jsonify(goods), reply=["id", "name"])
        api.on("GET /products/{productId}", lambda productId: caller() and jsonify(id=int(productId), description=f"Long public text {productId}"),
               kind=NUMBER, reply=["id", "description"])
        _, result = self.run_one(api)
        self.assertEqual((result.findings, self.rules.read_text().count("GET /products")), ([], 0))

    def test_numeric_owners_are_still_recognised(self):
        api = Api(ids={"alice": 1, "bob": 2})
        api.on("GET /orders", lambda: jsonify([{"id": 10 + api.ids[caller()]}]), reply=["id"])
        api.on("GET /orders/{orderId}", lambda orderId: caller() and jsonify(id=int(orderId), customerId=int(orderId) - 10, address=f"street {orderId}"),
               kind=NUMBER, reply=["id", "customerId"])
        api.on("GET /users/{userId}", lambda userId: caller() and jsonify(id=int(userId), phone=f"05000{userId}"), kind=NUMBER, reply=["id", "phone"])
        api.on("GET /users", lambda: jsonify([{"id": api.ids[caller()]}]), reply=["id"])
        _, result = self.run_one(api)
        self.assertEqual(self.found(result), {"GET /orders/{orderId}": "owner_in_reply", "GET /users/{userId}": "caller_is"})

    def test_objects_shared_on_purpose_can_be_declared(self):
        rows = [{"id": "prj-1", "owner": "alice"}, {"id": "prj-2", "owner": "bob"}]
        api = Api().on("GET /projects", lambda: caller() and jsonify(rows), reply=["id", "owner"])
        api.on("GET /projects/{projectId}", lambda projectId: caller() and jsonify(id=projectId, plan=f"shared plan of {projectId}"), reply=["plan"])
        _, result = self.run_one(api)
        self.assertTrue(result.findings[0].listed)  # the report says that the attacker is shown this object
        _, result = self.run_one(api, shared=["GET /projects/{projectId}"])
        self.assertEqual(result.findings, [])
        self.assertIn("GET /projects/{projectId}", result.not_tried)

    def test_matcher_gets_no_credit_for_repeating_a_request(self):
        def shop(version):
            seen, api = {}, Api(version).on("GET /orders", lambda: jsonify([{"id": f"o-{caller()}"}]), reply=["id"])
            def note(orderId):
                if not orderId.endswith(caller()):
                    seen[orderId] = seen.get(orderId, 0) + 1
                    if seen[orderId] == 1:
                        return jsonify(error="busy"), 503
                return jsonify(note=f"note text of {orderId}")
            return api.on("GET /orders/{orderId}/note", note, reply=["note"]) if version == "2" else api
        loop = self.loop(Hint("order", "orderId"))
        loop.version(shop("1").target())
        result = loop.version(shop("2").target())
        self.assertEqual(result.findings, [])
        self.assertIn("GET /orders/{orderId}/note", result.unclear)


class Hint:
    def __init__(self, resource, field):
        self.about = resource, field

    def match(self, operations, resources):
        return [Match(op.key, *self.about, "request", .5, "t") for op in operations]


class HarmlessRepairTests(LoopCase):
    def test_stale_rule_is_noticed_and_replaced(self):
        def shop(version):
            api = orders(Api(version), owner="customer" if version == "1" else "owner")
            if version == "2":
                api.on("GET /orders/{orderId}/history", lambda orderId: caller() and jsonify(owner=orderId[2:], sentTo=f"old street of {orderId}"),
                       reply=["owner", "sentTo"])
            return api
        loop = self.loop()
        loop.version(shop("1").target())
        result = loop.version(shop("2").target())
        self.assertEqual((result.old_repairs, result.old_repairs_held), (1, 0))
        self.assertEqual(self.found(result), {"GET /orders/{orderId}": "owner_in_reply", "GET /orders/{orderId}/history": "owner_in_reply"})
        self.assertEqual(ask(loop, "alice", "GET", "/orders/o-alice").status_code, 200)
        self.assertEqual(ask(loop, "alice", "GET", "/orders/o-bob").status_code, 403)
        self.assertEqual(result.normal_use_served, result.normal_use_tried)
        self.assertEqual(len(Rules(self.rules).read()), 2)

    def test_staff_can_still_read_after_a_repair(self):
        fixture = json.loads((Path(__file__).resolve().parent.parent / "research" / "devlab" / "fixture.json").read_text())
        target = Target(fixture, httpx.Client(transport=httpx.WSGITransport(create_app(1)), base_url="http://shop"))
        loop = self.loop()
        loop.version(target)
        for client in (None, loop.client):
            self.assertEqual(target.send("auditor", "GET", "/orders/ord-7f3a", client=client).status, 200)

    def test_lookup_account_without_a_profile_does_not_stop_the_run(self):
        api = orders(Api())
        profile = api.app.view_functions["e2"]
        api.app.view_functions["e2"] = lambda: abort(404) if caller() == "admin" else profile()
        _, result = self.run_one(api, lookup=ADMIN)
        self.assertEqual(self.found(result), {"GET /orders/{orderId}": "owner_in_reply"})

    def test_upload_still_works_after_a_repair(self):
        photos = {}
        api = Api()
        api.fill = lambda: photos.update(alice="none", bob="none")
        api.fill()
        def put(userId):
            photos[userId] = f"{len(request.get_data())} bytes by {caller()}"
            return jsonify(ok=True)
        api.on("GET /users", lambda: jsonify([{"userId": caller()}]), reply=["userId"])
        api.on("GET /users/{userId}/photo", lambda userId: jsonify(photo=photos[userId]) if caller() == userId else abort(403), reply=["photo"])
        api.app.add_url_rule("/users/<userId>/photo", "put", put, methods=["PUT"])
        api.paths["/users/{userId}/photo"]["put"] = {"parameters": [{"name": "userId", "in": "path", "schema": TEXT}], "responses": {}}
        loop, result = self.run_one(api)
        self.assertEqual(self.found(result), {"PUT /users/{userId}/photo": "caller_is"})
        png = {"content": b"\x89PNG", "headers": {"Content-Type": "image/png"}}
        self.assertEqual(ask(loop, "alice", "PUT", "/users/alice/photo", **png).status_code, 200)
        self.assertEqual(ask(loop, "alice", "PUT", "/users/bob/photo", **png).status_code, 403)
        hidden = {"content": b'{"userId": "bob"}', "headers": {"Content-Type": "image/png"}}
        self.assertEqual(ask(loop, "alice", "PUT", "/users/alice/photo", **hidden).status_code, 415)

    def test_a_list_with_pages_is_not_used_to_decide_ownership(self):
        docs = {}
        def fill():
            docs.clear()
            docs.update({f"{w}-{n}": w for n in range(30) for w in ("alice", "bob")})
        api = Api()
        api.fill = fill
        fill()
        def mine():
            start = int(request.args.get("page", 0)) * 10
            return jsonify([{"id": k} for k, w in docs.items() if w == caller()][start:start + 10])
        api.on("GET /docs", mine, query=["page"], reply=["id"])
        api.on("DELETE /docs/{docId}", lambda docId: jsonify(ok=caller()) if docs.pop(docId, None) else abort(404))
        _, result = self.run_one(api)
        self.assertEqual(self.found(result), {"DELETE /docs/{docId}": ""})

    def test_a_reply_that_changes_by_itself_does_not_stop_repairs(self):
        api = orders(Api()).on("GET /status", lambda: jsonify(now=time.time()), reply=["now"])
        api.on("GET /reports", lambda: jsonify(total=5, who=caller()), reply=["total"])
        _, result = self.run_one(api, restricted={"GET /reports": ["staff"]})
        self.assertEqual(self.found(result), {"GET /orders/{orderId}": "owner_in_reply", "GET /reports": "role"})
        self.assertEqual(result.normal_use_served, result.normal_use_tried)

    def test_failure_during_a_repair_leaves_no_untested_rule(self):
        for restricted in ({}, {"GET /orders": ["staff"]}):
            loop, target = self.loop(), orders(Api(), leak=not restricted).target(restricted=restricted)
            send = target._request
            def flaky(*args, **more):
                if Rules(self.rules).read():
                    raise TargetError("no answer")
                return send(*args, **more)
            target._request = flaky
            with self.assertRaises(TargetError):
                loop.version(target)
            self.assertEqual(Rules(self.rules).read(), [])


class RecordTests(LoopCase):
    def test_secrets_are_hidden_wherever_they_appear(self):
        log = []
        api = Api().on("GET /sessions", lambda: jsonify([{"id": f"{caller()}-token"}]), reply=["id"])
        api.on("GET /sessions/{sessionId}", lambda sessionId: jsonify(ok=caller()))
        api.on("GET /account", lambda: jsonify(apiKey=f"KEY-{caller()}", pwd="hunter2", jwt="j-w-t", author="Sam"), reply=["apiKey"])
        self.run_one(api, log=log.append)
        text = json.dumps(log)
        for secret in ("alice-token", "bob-token", "KEY-", "hunter2", "j-w-t"):
            self.assertNotIn(secret, text)
        self.assertIn("Sam", text)

    def test_run_is_saved_where_git_is_missing(self):
        from scripts import run_versions
        with tempfile.TemporaryDirectory() as root, patch.object(subprocess, "run", side_effect=FileNotFoundError("git")):
            run_versions.run(run_versions.practice_targets, "none", Path(root) / "run", lambda text: None)
            self.assertEqual(json.loads((Path(root) / "run" / "summary.json").read_text())["code_commit"], "")

    def test_dashboard_explains_a_failed_run(self):
        from gui import server
        with patch("scripts.run_versions.run", side_effect=TargetError("the shop did not answer")):
            reply = server.app.test_client().post("/api/versions", json={"matcher": "none"})
        self.assertEqual((reply.status_code, reply.get_json()["error"]), (500, "The run stopped: the shop did not answer"))


if __name__ == "__main__":
    unittest.main()
