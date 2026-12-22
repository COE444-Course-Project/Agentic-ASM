import copy
import unittest

from evolve.matching.rules import RuleMatcher
from evolve.resources import build_resources, path_resources
from evolve.spec_index import index_spec
from evolve.version_diff import added_operations
from tests.m0_fixtures import ORDERS_V1, ORDERS_V2


def match_new(path, operation):
    new = copy.deepcopy(ORDERS_V1)
    new["paths"][path] = operation
    old, new = index_spec(ORDERS_V1), index_spec(new)
    return {(m.resource, m.signal) for m in RuleMatcher().match(added_operations(old, new), build_resources(old))}


def returns(properties):
    return {"200": {"content": {"application/json": {"schema": {"properties": properties}}}}}


class RuleMatcherTests(unittest.TestCase):
    def test_resources_come_from_paths_and_schemas(self):
        resources = {r.id: r for r in build_resources(index_spec(ORDERS_V1))}
        self.assertEqual(set(resources), {"order", "user"})
        self.assertEqual(resources["order"].identifier_fields, ("id",))
        self.assertIn("owner", resources["order"].field_names)
        self.assertEqual(path_resources("/api/v1/orders/{orderId}/items/{id}/cancel"), [("orders", "orderId"), ("items", "id")])
        self.assertEqual(path_resources("/users/v1/{username}"), [("users", "username")])

    def test_running_example_links_invoice_to_order(self):
        old, new = index_spec(ORDERS_V1), index_spec(ORDERS_V2)
        matches = RuleMatcher().match(added_operations(old, new), build_resources(old))
        self.assertEqual([(m.operation, m.resource, m.via_field, m.signal) for m in matches],
                         [("GET /invoices/{invoiceId}", "order", "orderId", "response")])

    def test_path_request_and_link_signals(self):
        self.assertEqual(match_new("/orders/{id}/receipt", {"get": {"responses": {}}}), {("order", "path")})
        body = {"content": {"application/json": {"schema": {"properties": {"order_id": {"type": "string"}}}}}}
        self.assertEqual(match_new("/exports", {"post": {"requestBody": body, "responses": {}}}), {("order", "request")})
        linked = {"201": {"description": "", "links": {"order": {"operationId": "getOrder"}}}}
        self.assertEqual(match_new("/checkout", {"post": {"responses": linked}}), {("order", "link")})

    def test_shared_schema(self):
        schema = {"type": "array", "items": {"$ref": "#/components/schemas/Order"}}
        responses = {"200": {"content": {"application/json": {"schema": schema}}}}
        self.assertEqual(match_new("/recent", {"get": {"responses": responses}}), {("order", "response")})

    def test_generic_names_do_not_match(self):
        generic = returns({"id": {"type": "string"}, "name": {"type": "string"}, "key": {"type": "string"}})
        self.assertEqual(match_new("/health", {"get": {"responses": generic}}), set())

    def test_user_id_matches_only_user(self):
        self.assertEqual(match_new("/audit", {"get": {"responses": returns({"userId": {"type": "string"}})}}),
                         {("user", "response")})

    def test_collection_paths_reach_the_resource(self):
        self.assertEqual(match_new("/orders/export", {"get": {"responses": {}}}), {("order", "path")})

    def test_shared_response_wrapper_links_to_nothing(self):
        wrapper = {"200": {"content": {"application/json": {"schema": {"$ref": "#/components/schemas/Envelope"}}}}}
        paths = {f"/{n}/{{id}}": {"get": {"responses": wrapper}} for n in ("orders", "users", "bills")}
        doc = {"paths": paths, "components": {"schemas": {"Envelope": {"properties": {"ok": {"type": "boolean"}}}}}}
        old = index_spec(doc)
        doc["paths"] = {**paths, "/health": {"get": {"responses": wrapper}}}
        self.assertEqual(RuleMatcher().match(added_operations(old, index_spec(doc)), build_resources(old)), [])


if __name__ == "__main__":
    unittest.main()
