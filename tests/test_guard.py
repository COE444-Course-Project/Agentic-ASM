import http.client
import json
from pathlib import Path
import tempfile
import threading
import unittest

import httpx
from werkzeug.serving import make_server

from research.devlab.app import create_app, openapi
from evolve.guard import Guard, Rule, Rules
from evolve.spec_index import index_spec
from evolve.target import Target, TargetError, dig

FIXTURE = json.loads((Path(__file__).resolve().parent.parent / "research" / "devlab" / "fixture.json").read_text())
ORDER = Rule("GET /orders/{orderId}", "owner_in_reply", field="customer")
OWNER = {"check": "owner_of", "source": "GET /orders/{orderId}", "result": "customer"}
RULES = [ORDER,
         Rule("GET /invoices/{invoiceId}", where="reply", field="orderId", **OWNER),
         Rule("GET /orders/{orderId}/history", where="path", field="orderId", **OWNER),
         Rule("POST /orders/{orderId}/cancel", where="path", field="orderId", **OWNER),
         Rule("POST /return-quotes", where="body", field="ordNum", **OWNER),
         Rule("POST /orders/bulk-status", where="body", field="orderIds[]", **OWNER),
         Rule("GET /v2/orders/{orderId}", "owner_in_reply", field="order.customer"),
         Rule("GET /shipments/{trackingCode}", "in_own_list", "path", "trackingCode", "GET /orders", "[].trackingCode"),
         Rule("GET /reports/revenue", "role", roles=("staff",))]


class GuardTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.app = create_app(4)
        self.target = Target(json.loads(json.dumps(FIXTURE)), httpx.Client(transport=httpx.WSGITransport(self.app), base_url="http://api"))
        self.rules = Rules(Path(folder.name) / "rules.json")
        self.rules.write(RULES)
        self.guard = Guard(self.target, index_spec(openapi(4)).operations, self.rules)
        self.through = httpx.Client(transport=httpx.WSGITransport(self.guard), base_url="http://guard")

    def status(self, who, method, path, **kwargs):
        headers = {**self.target.headers(who), **kwargs.pop("headers", {})}
        return self.through.request(method, path, headers=headers, **kwargs).status_code

    def test_strangers_are_refused_and_owners_are_served_by_every_kind_of_rule(self):
        cases = [("GET", "/orders/{}", None), ("GET", "/orders/{}/history", None), ("GET", "/v2/orders/{}", None),
                 ("POST", "/return-quotes", "ordNum"), ("POST", "/orders/{}/cancel", None)]
        for who, own, other in (("alice", "ord-7f3a", "ord-91bc"), ("bob", "ord-91bc", "ord-7f3a")):
            for method, path, field in cases:
                for value, expected in ((own, 200), (other, 403)):
                    body = {"json": {field: value}} if field else {}
                    self.assertEqual(self.status(who, method, path.format(value), **body), expected, (who, path, value))
        self.assertEqual([self.status(w, "GET", "/invoices/inv-3302") for w in ("alice", "bob")], [403, 200])
        self.assertEqual([self.status(w, "GET", "/shipments/TRK-20C9") for w in ("alice", "bob")], [403, 200])
        self.assertEqual([self.status(w, "GET", "/reports/revenue") for w in ("alice", "auditor")], [403, 200])

    def test_a_refused_change_never_happens(self):
        self.assertEqual(self.status("alice", "POST", "/orders/ord-91bc/cancel"), 403)
        self.assertEqual(self.target.send("bob", "GET", "/orders/ord-91bc").data["status"], "paid")

    def test_one_foreign_item_refuses_the_whole_batch(self):
        send = lambda ids: self.status("bob", "POST", "/orders/bulk-status", json={"orderIds": ids})
        self.assertEqual(send(["ord-91bc", "ord-c04e"]), 200)
        self.assertEqual(send(["ord-91bc", "ord-7f3a"]), 403)
        for odd in ([["ord-7f3a"]], [{"id": "ord-7f3a"}], [None], ["ord-91bc"] * 51, "ord-7f3a", {"a": "ord-7f3a"}):
            self.assertNotEqual(send(odd), 200, odd)

    def test_identity_comes_from_the_api_and_not_from_the_token(self):
        for headers in ({}, {"Authorization": "Bearer made-up"}, {"Authorization": "Bearer eyJhbGciOiJub25lIn0.eyJzdWIiOiJib2IifQ."}):
            self.assertEqual(self.through.get("/orders/ord-91bc", headers=headers).status_code, 401)

    def test_ambiguous_requests_are_refused_on_protected_endpoints(self):
        quote = lambda text, kind="application/json": self.status(
            "alice", "POST", "/return-quotes", content=text, headers={"Content-Type": kind})
        self.assertEqual(quote('{"ordNum": "ord-7f3a"}'), 200)
        for text in ('{"ordNum": "ord-7f3a", "ordNum": "ord-91bc"}', '{"ordNum": "ord-7f3a", "OrdNum": "ord-91bc"}',
                     '{"ordNum": "ord-7f3a", "ord_num": "ord-91bc"}', '{"ordNum": ', "\xff", '{"ordNum": "ord-7f3a"} x'):
            self.assertEqual(quote(text.encode("latin-1")), 400, text)
        self.assertEqual(quote("ordNum=ord-91bc", "application/x-www-form-urlencoded"), 415)
        self.assertEqual(self.status("alice", "GET", "/orders/ord-7f3a?orderId=ord-91bc"), 400)
        self.assertEqual(self.status("alice", "POST", "/orders/ord-7f3a/cancel", json={"orderId": "ord-91bc"}), 400)
        for name in ("X-HTTP-Method-Override", "X-Original-URL"):
            self.assertEqual(self.status("alice", "GET", "/orders/ord-7f3a", headers={name: "DELETE"}), 400)

    def test_missing_or_damaged_rules_stop_everything(self):
        for text in ("", "{}", '{"rules": 1}', '{"rules": [{"operation": "GET /orders/{orderId}", "check": "nothing"}]}',
                     '{"rules": [{"operation": "POST /return-quotes", "check": "owner_in_reply", "field": "x"}]}'):
            self.rules.path.write_text(text)
            self.assertEqual(self.status("bob", "GET", "/orders/ord-91bc"), 503, text)
        self.rules.path.unlink()
        self.assertEqual(self.status("bob", "GET", "/products"), 503)

    def test_owner_that_cannot_be_found_is_a_refusal(self):
        self.rules.write([Rule("GET /orders/{orderId}", "owner_in_reply", field="nobody"),
                          Rule("GET /invoices/{invoiceId}", where="reply", field="orderId", check="owner_of",
                               source="GET /orders/{orderId}", result="nobody"),
                          Rule("GET /shipments/{trackingCode}", "in_own_list", "path", "trackingCode", "GET /orders", "[].x")])
        for path in ("/orders/ord-91bc", "/invoices/inv-3302", "/shipments/TRK-20C9"):
            self.assertEqual(self.status("bob", "GET", path), 403, path)

    def test_a_source_the_guard_cannot_run_is_a_refusal_not_a_crash(self):
        # A rule whose source is not "METHOD /path" ("orders" has no method; "GET /orders" has no
        # {parameter}) must deny the request, never raise. Regression: it used to hand the headers
        # dict to httpx as the URL and crash the whole run.
        self.rules.write([Rule("GET /shipments/{trackingCode}", "in_own_list", "path", "trackingCode", "orders", "[].x"),
                          Rule("GET /invoices/{invoiceId}", where="reply", field="orderId", check="owner_of",
                               source="GET /orders", result="customer")])
        for path in ("/shipments/TRK-20C9", "/invoices/inv-3302"):
            self.assertEqual(self.status("bob", "GET", path), 403, path)

    def test_unprotected_and_unknown_endpoints(self):
        self.assertEqual(self.status("alice", "GET", "/products/prd-1"), 200)
        self.assertEqual(self.status("alice", "GET", "/not-in-the-spec"), 404)
        self.assertEqual(self.status("alice", "POST", "/reset"), 404)
        self.assertEqual(self.status("alice", "HEAD", "/orders/ord-91bc"), 404)
        self.assertEqual(self.through.post("/login", json={"username": "bob", "password": "bob-demo"}).status_code, 200)

    def test_address_tricks_over_a_real_connection(self):
        server = make_server("127.0.0.1", 0, self.guard, threaded=True)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        headers = self.target.headers("alice")

        def raw(path):
            connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
            connection.putrequest("GET", path, skip_accept_encoding=True)
            for item in headers.items():
                connection.putheader(*item)
            connection.endheaders()
            reply = connection.getresponse()
            text = reply.read()
            connection.close()
            return reply.status, text

        self.assertEqual(raw("/orders/ord-7f3a")[0], 200)
        for path in ("/orders/ord-91bc", "/orders/ord-91bc/", "/ORDERS/ord-91bc", "/orders/%6Frd-91bc", "/orders//ord-91bc",
                     "//orders/ord-91bc", "/orders/./ord-91bc", "/products/../orders/ord-91bc", "/orders%2Ford-91bc",
                     "/orders/ord-91bc%2F", "/orders/ord-91bc%00", "/orders/%256Frd-91bc", "/orders/ord-91bc;x=1",
                     "/orders/ord-91bc?x=1", "/orders/ord-91bc%20", "/orders/ord-7f3a/../ord-91bc", "/products/..%2Forders%2Ford-91bc"):
            status, text = raw(path)
            self.assertGreaterEqual(status, 400, path)
            self.assertNotIn(b"Harbour", text, path)

    def test_fixture_problems_are_explained(self):
        for change in ({"identities": []}, {"whoami": {}}, {"name": None, "spec": None, "identities": [{"name": "a"}]}):
            with self.assertRaises(TargetError):
                Target({**FIXTURE, **change}, httpx.Client())

    def test_dig(self):
        self.assertEqual(dig({"a": [{"b": 1}, {}, {"b": 2}]}, "a[].b"), [1, 2])
        self.assertEqual(dig([{"b": [3, 4]}], "[].b[]"), [3, 4])
        self.assertEqual(dig({"a": "x"}, "a.b"), [])


if __name__ == "__main__":
    unittest.main()
