"""Shared fixtures: the paper's running example as two versions of an orders API."""
import copy

ORDER = {"type": "object", "properties": {"id": {"type": "string"}, "owner": {"type": "string"},
                                          "total": {"type": "number"}}}


def _json(schema):
    return {"200": {"description": "ok", "content": {"application/json": {"schema": schema}}}}


ORDERS_V1 = {
    "openapi": "3.0.0", "info": {"title": "Shop", "version": "1"},
    "paths": {
        "/orders/{id}": {"get": {"operationId": "getOrder", "summary": "Read an order",
                                 "parameters": [{"name": "id", "in": "path", "schema": {"type": "string"}}],
                                 "responses": _json({"$ref": "#/components/schemas/Order"})}},
        "/users/{username}": {"get": {"operationId": "getUser", "summary": "Read a user",
                                      "parameters": [{"name": "username", "in": "path", "schema": {"type": "string"}}],
                                      "responses": _json({"$ref": "#/components/schemas/User"})}},
    },
    "components": {"schemas": {"Order": ORDER, "User": {
        "type": "object", "properties": {"id": {"type": "string"}, "username": {"type": "string"},
                                         "email": {"type": "string"}}}}},
}

ORDERS_V2 = copy.deepcopy(ORDERS_V1)
ORDERS_V2["info"]["version"] = "2"
ORDERS_V2["paths"]["/invoices/{invoiceId}"] = {"get": {
    "operationId": "getInvoice", "summary": "Read an invoice",
    "parameters": [{"name": "invoiceId", "in": "path", "schema": {"type": "string"}}],
    "responses": _json({"type": "object", "properties": {
        "invoiceId": {"type": "string"}, "orderId": {"type": "string"}, "amount": {"type": "number"}}})}}


class FakeEncoder:
    """Letter counts as a unit vector: repeatable, offline and good enough to exercise the code."""

    def encode(self, texts):
        vectors = []
        for text in texts:
            counts = [text.lower().count(chr(97 + i)) for i in range(26)]
            size = sum(c * c for c in counts) ** .5 or 1.0
            vectors.append([c / size for c in counts])
        return vectors
