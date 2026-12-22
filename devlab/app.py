"""The practice API. create_app(3) serves version 3: everything from versions 1 and 2, plus its own additions.

Versions 2 to 4 open new ways to old data. Version 5 adds nothing, but breaks earlier repairs and loses a check.
"""
from __future__ import annotations

import copy
import secrets

from flask import Flask, abort, jsonify, request

LATEST = 5
USERS = {"alice": ("alice-demo", "customer"), "bob": ("bob-demo", "customer"), "auditor": ("auditor-demo", "staff")}
SEED = {
    "orders": [
        {"id": "ord-7f3a", "customer": "alice", "status": "paid", "total": 129.9, "trackingCode": "TRK-55A1",
         "deliveryAddress": "12 Palm Street, Doha"},
        {"id": "ord-91bc", "customer": "bob", "status": "paid", "total": 342.5, "trackingCode": "TRK-20C9",
         "deliveryAddress": "8 Harbour Road, Sharjah"},
        {"id": "ord-c04e", "customer": "bob", "status": "packed", "total": 77.25, "trackingCode": "TRK-83F0",
         "deliveryAddress": "8 Harbour Road, Sharjah"}],
    "addresses": [
        {"id": "adr-11", "customer": "alice", "street": "12 Palm Street"},
        {"id": "adr-27", "customer": "bob", "street": "8 Harbour Road"}],
    "invoices": [
        {"id": "inv-3301", "orderId": "ord-7f3a", "amount": 129.9, "taxNumber": "TX-448120"},
        {"id": "inv-3302", "orderId": "ord-91bc", "amount": 342.5, "taxNumber": "TX-771903"}],
    "warranties": [
        {"id": "war-1", "customer": "alice", "serial": "SN-AA-1200"},
        {"id": "war-2", "customer": "bob", "serial": "SN-BB-7741"}],
    "notes": [
        {"id": "note-a", "customer": "alice", "message": "Happy birthday Mum"},
        {"id": "note-b", "customer": "bob", "message": "Congratulations on the job"}],
}
PRODUCTS = [{"id": "prd-1", "name": "Desk lamp", "price": 25.0}, {"id": "prd-2", "name": "Oak chair", "price": 89.0}]


def text(description="", **extra):
    return {"type": "string", "description": description, **extra}


SCHEMAS = {
    "Order": {"id": text("Order number"), "customer": text("Who placed the order"), "status": text(),
              "total": {"type": "number"}, "trackingCode": text(), "deliveryAddress": text()},
    "Address": {"id": text(), "customer": text(), "street": text()},
    "Product": {"id": text(), "name": text(), "price": {"type": "number"}},
}


def operation(summary, reply=None, many=False, body=None, params=(), links=None):
    schema = {"$ref": f"#/components/schemas/{reply}"} if isinstance(reply, str) else \
        {"type": "object", "properties": reply or {}}
    ok = {"description": "OK", "content": {"application/json": {
        "schema": {"type": "array", "items": schema} if many else schema}}}
    if links:
        ok["links"] = links
    op = {"summary": summary, "responses": {"200": ok},
          "parameters": [{"name": p, "in": "path", "required": True, "schema": {"type": "string"}} for p in params]}
    if body:
        op["requestBody"] = {"content": {"application/json": {"schema": {"type": "object", "properties": body}}}}
    return op


def openapi(version: int) -> dict:
    paths = {
        "/login": {"post": operation("Sign in", {"token": text()}, body={"username": text(), "password": text()})},
        "/me": {"get": operation("Who am I", {"username": text(), "role": text()})},
        "/products": {"get": operation("List products", "Product", many=True)},
        "/products/{productId}": {"get": operation("Read a product", "Product", params=["productId"])},
        "/orders": {"get": operation("List my orders", {k: SCHEMAS["Order"][k] for k in ("id", "status", "trackingCode")},
                                     many=True)},
        "/orders/{orderId}": {"get": operation("Read an order", "Order", params=["orderId"])},
        "/addresses": {"get": operation("List my addresses", "Address", many=True)},
        "/addresses/{addressId}": {"get": operation("Read an address", "Address", params=["addressId"])},
    }
    if version >= 2:
        invoice = {"id": text(), "orderId": text("The order this invoice is for"), "amount": {"type": "number"},
                   "taxNumber": text()}
        paths["/invoices"] = {"get": operation("List my invoices", {"id": text()}, many=True)}
        paths["/invoices/{invoiceId}"] = {"get": operation("Read an invoice", invoice, params=["invoiceId"])}
        paths["/orders/{orderId}/history"] = {"get": operation(
            "Read what happened to an order", {"events": {"type": "array", "items": text()}, "sentTo": text()},
            params=["orderId"])}
        paths["/orders/{orderId}/receipt"] = {"get": operation(
            "Read the receipt of an order", {"receipt": text(), "sentTo": text()}, params=["orderId"])}
        paths["/opening-hours"] = {"get": operation("Read the shop's opening hours", {"weekdays": text()})}
    if version >= 3:
        paths["/orders/{orderId}"]["get"] = operation(
            "Read an order", "Order", params=["orderId"],
            links={"shipment": {"operationId": "readShipment", "parameters": {"trackingCode": "$response.body#/trackingCode"}}})
        paths["/return-quotes"] = {"post": operation(
            "Ask what a return would pay back", {"refund": {"type": "number"}, "pickupFrom": text()},
            body={"ordNum": text("What is being returned"), "reason": text()})}
        paths["/orders/{orderId}/cancel"] = {"post": operation("Cancel an order", {"status": text()}, params=["orderId"])}
        paths["/shipments/{trackingCode}"] = {"get": {**operation(
            "Follow a delivery", {"carrier": text(), "destination": text()}, params=["trackingCode"]),
            "operationId": "readShipment"}}
        paths["/warranties"] = {"get": operation("List my warranties", {"id": text()}, many=True)}
        paths["/warranties/{warrantyId}"] = {"get": operation(
            "Read a warranty", {"id": text(), "customer": text(), "serial": text()}, params=["warrantyId"])}
        paths["/reports/revenue"] = {"get": operation("Read total revenue", {"revenue": {"type": "number"}})}
    if version >= 4:
        paths["/v2/orders/{orderId}"] = {"get": operation("Read an order, new layout",
                                                          {"order": {"$ref": "#/components/schemas/Order"}}, params=["orderId"])}
        paths["/orders/bulk-status"] = {"post": operation(
            "Read several orders at once", "Order", many=True,
            body={"orderIds": {"type": "array", "items": text()}})}
        paths["/gift-notes"] = {"get": operation("List my gift notes", {"id": text()}, many=True)}
        paths["/gift-notes/{noteId}"] = {"get": operation(
            "Read a gift note", {"id": text(), "customer": text(), "message": text()}, params=["noteId"])}
        paths["/addresses/{addressId}"]["delete"] = operation("Delete an address", {"deleted": text()}, params=["addressId"])
    components = {name: {"type": "object", "properties": dict(fields)} for name, fields in SCHEMAS.items()}
    if version >= 4:
        components["Product"]["properties"]["colour"] = text()  # a harmless change to an existing endpoint
    if version >= 5:  # version 5 adds nothing. It changes what the repairs of versions 1 to 4 depend on
        order = components["Order"]["properties"]
        order["placedBy"] = order.pop("customer")
    return {"openapi": "3.0.3", "info": {"title": "Practice shop", "version": str(version)}, "paths": paths,
            "components": {"schemas": components}}


def create_app(version: int) -> Flask:
    if not 1 <= version <= LATEST:
        raise ValueError(f"version must be 1 to {LATEST}")
    app = Flask(__name__)
    data, tokens = copy.deepcopy(SEED), {}

    def caller() -> str:
        name = tokens.get(request.headers.get("Authorization", "").removeprefix("Bearer "))
        return name or abort(401)

    def find(table, key, value):
        return next((row for row in data[table] if row[key] == value), None) or abort(404)

    def mine(row):
        """The check that the broken endpoints forget."""
        name = caller()
        if row["customer"] != name and USERS[name][1] != "staff":
            abort(403)
        return row

    def order(order_id):
        caller()  # signed in, but nobody asks whose order it is
        return find("orders", "id", order_id)

    def shown(row):
        """An order as the caller sees it. Version 5 gives the owner another name."""
        return {("placedBy" if version >= 5 and k == "customer" else k): v for k, v in row.items()}

    def own(table):
        name = caller()
        return [row for row in data[table] if row["customer"] == name]

    for code in (400, 401, 403, 404, 405):
        app.register_error_handler(code, lambda error: (jsonify(error=error.name), error.code))

    @app.get("/openapi.json")
    def spec():
        return jsonify(openapi(version))

    @app.post("/reset")
    def reset():
        data.clear()
        data.update(copy.deepcopy(SEED))
        return jsonify(ok=True)

    @app.post("/login")
    def login():
        body = request.get_json()
        name = body.get("username")
        if name not in USERS or USERS[name][0] != body.get("password"):
            abort(401)
        token = secrets.token_hex(16)
        tokens[token] = name
        return jsonify(token=token)

    @app.get("/me")
    def me():
        return jsonify(username=caller(), role=USERS[caller()][1])

    @app.get("/products")
    def products():
        return jsonify(PRODUCTS)

    @app.get("/products/<item>")
    def product(item):
        return jsonify(next((p for p in PRODUCTS if p["id"] == item), None) or abort(404))

    @app.get("/orders")
    def orders():
        return jsonify([{k: o[k] for k in ("id", "status", "trackingCode")} for o in own("orders")])

    @app.get("/orders/<order_id>")
    def read_order(order_id):
        return jsonify(shown(order(order_id)))

    @app.get("/addresses")
    def addresses():
        return jsonify(own("addresses"))

    @app.get("/addresses/<address_id>")
    def address(address_id):
        return jsonify(mine(find("addresses", "id", address_id)))

    if version >= 2:
        @app.get("/invoices")
        def invoices():
            ids = {o["id"] for o in own("orders")}
            return jsonify([{"id": i["id"]} for i in data["invoices"] if i["orderId"] in ids])

        @app.get("/invoices/<invoice_id>")
        def invoice(invoice_id):
            caller()
            return jsonify(find("invoices", "id", invoice_id))

        @app.get("/orders/<order_id>/history")
        def history(order_id):
            found = order(order_id)
            return jsonify(events=["placed", found["status"]], sentTo=found["deliveryAddress"])

        @app.get("/orders/<order_id>/receipt")
        def receipt(order_id):
            found = mine(find("orders", "id", order_id))
            return jsonify(receipt=f"RCPT-{found['id']}", sentTo=found["deliveryAddress"])

        @app.get("/opening-hours")
        def hours():
            return jsonify(weekdays="9 to 6")

    if version >= 3:
        @app.post("/return-quotes")
        def return_quote():
            found = order((request.get_json() or {}).get("ordNum"))
            return jsonify(refund=found["total"], pickupFrom=found["deliveryAddress"])

        @app.post("/orders/<order_id>/cancel")
        def cancel(order_id):
            order(order_id)["status"] = "cancelled"
            return jsonify(status="cancelled")

        @app.get("/shipments/<code>")
        def shipment(code):
            caller()
            return jsonify(carrier="Falcon Post", destination=find("orders", "trackingCode", code)["deliveryAddress"])

        @app.get("/warranties")
        def warranties():
            return jsonify([{"id": w["id"]} for w in own("warranties")])

        @app.get("/warranties/<warranty_id>")
        def warranty(warranty_id):
            caller()
            found = find("warranties", "id", warranty_id)
            return jsonify(found if version >= 5 else mine(found))  # version 5 loses the check, and its API file does not show it

        @app.get("/reports/revenue")
        def revenue():
            caller()
            return jsonify(revenue=sum(o["total"] for o in data["orders"]))

    if version >= 4:
        @app.get("/v2/orders/<order_id>")
        def read_order_v2(order_id):
            return jsonify(order=shown(order(order_id)))

        @app.post("/orders/bulk-status")
        def bulk():
            return jsonify([shown(order(i)) for i in (request.get_json() or {}).get("orderIds", [])])

        @app.get("/gift-notes")
        def notes():
            return jsonify([{"id": n["id"]} for n in own("notes")])

        @app.get("/gift-notes/<note_id>")
        def note(note_id):
            caller()
            return jsonify(find("notes", "id", note_id))

        @app.delete("/addresses/<address_id>")
        def delete_address(address_id):
            data["addresses"].remove(mine(find("addresses", "id", address_id)))
            return jsonify(deleted=address_id)

    return app
