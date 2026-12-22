import copy
from pathlib import Path
import tempfile
import unittest

from evolve.names import id_target, resource_key
from evolve.spec_index import MAX_FIELDS, SpecError, index_spec, load_spec
from evolve.version_diff import added_operations
from tests.m0_fixtures import ORDERS_V1, ORDERS_V2


def only(doc):
    return index_spec(doc).operations[0]


def doc_with(operation, **extra):
    return {"paths": {"/things": {"post": operation}}, **extra}


class SpecIndexTests(unittest.TestCase):
    def test_names(self):
        self.assertEqual([resource_key(n) for n in ("orders", "OrderResponse", "app__models__Order", "order_items")],
                         ["order", "order", "order", "orderitem"])
        self.assertEqual([id_target(n) for n in ("orderId", "order_ids", "id", "status")], ["order", "order", "", ""])

    def test_response_fields_keep_their_component(self):
        fields = {f.json_path: f for f in index_spec(ORDERS_V1).operations[0].fields if f.location == "response"}
        self.assertEqual(set(fields), {"id", "owner", "total"})
        self.assertEqual(fields["owner"].schema_ref, "Order")
        self.assertEqual(fields["owner"].siblings, ("id", "total"))

    def test_openapi_2_body_and_definitions(self):
        op = only(doc_with({"parameters": [{"in": "body", "name": "b", "schema": {"$ref": "#/definitions/Order"}}],
                            "responses": {"200": {"schema": {"type": "array", "items": {"$ref": "#/definitions/Order"}}}}},
                           definitions={"Order": {"properties": {"id": {"type": "integer"}}}}))
        self.assertEqual([(f.location, f.json_path, f.schema_ref) for f in op.fields],
                         [("body", "id", "Order"), ("response", "[].id", "Order")])

    def test_integer_response_codes_from_yaml(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "openapi.yaml"
            path.write_text("paths:\n  /a:\n    get:\n      responses:\n        200:\n          content:\n"
                            "            application/json:\n              schema:\n                properties:\n"
                            "                  orderId: {type: string}\n")
            self.assertEqual([f.name for f in only(load_spec(path)).fields], ["orderId"])

    def test_recursive_schema_stops(self):
        node = {"properties": {"id": {"type": "string"}, "parent": {"$ref": "#/components/schemas/Node"}}}
        op = only(doc_with({"responses": {"200": {"content": {"application/json": {
            "schema": {"$ref": "#/components/schemas/Node"}}}}}}, components={"schemas": {"Node": node}}))
        self.assertLess(len(op.fields), 10)

    def test_broken_and_external_references_are_empty(self):
        for ref in ("#/components/schemas/Missing", "other.yaml#/X", "https://example.com/x.json"):
            op = only(doc_with({"responses": {"200": {"content": {"application/json": {"schema": {"$ref": ref}}}}}}))
            self.assertEqual(op.fields, ())

    def test_huge_operation_is_marked_truncated(self):
        schema = {"properties": {f"f{i}": {"type": "string"} for i in range(MAX_FIELDS + 50)}}
        op = only(doc_with({"requestBody": {"content": {"application/json": {"schema": schema}}}, "responses": {}}))
        self.assertEqual((len(op.fields), op.truncated), (MAX_FIELDS, True))

    def test_arrays_do_not_use_up_depth(self):
        schema = {"properties": {"last": {"type": "string"}}}
        for name in "dcba":
            schema = {"properties": {name: {"type": "array", "items": schema}}}
        op = only(doc_with({"requestBody": {"content": {"application/json": {"schema": schema}}}, "responses": {}}))
        self.assertIn("last", {f.name for f in op.fields})

    def test_unusable_documents_raise(self):
        for doc in (None, [], {}, {"paths": {}}, {"paths": {"/a": {"summary": "x"}}}):
            with self.assertRaises(SpecError):
                index_spec(doc)

    def test_added_operations_ignore_renamed_parameters(self):
        renamed = copy.deepcopy(ORDERS_V2)
        renamed["paths"]["/orders/{orderId}"] = renamed["paths"].pop("/orders/{id}")
        added = added_operations(index_spec(ORDERS_V1), index_spec(renamed))
        self.assertEqual([op.key for op in added], ["GET /invoices/{invoiceId}"])

    def moved(self, old_paths, new_paths):
        old, new = ({"paths": {p: {"get": {}} for p in paths}} for paths in (old_paths, new_paths))
        return [op.path for op in added_operations(index_spec(old), index_spec(new))]

    def test_moving_to_a_new_version_prefix_is_not_new(self):
        self.assertEqual(self.moved(["/v1/orders/{id}"], ["/v2/orders/{orderId}", "/v2/bills"]), ["/v2/bills"])
        self.assertEqual(self.moved(["/v1beta1/a"], ["/v1/a"]), [])

    def test_a_second_version_beside_the_old_one_is_new(self):
        self.assertEqual(self.moved(["/v1/orders"], ["/v1/orders", "/v2/orders"]), ["/v2/orders"])


if __name__ == "__main__":
    unittest.main()
