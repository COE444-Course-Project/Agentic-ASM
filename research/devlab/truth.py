"""Which practice endpoints are really broken. Only tests may read this; evolve/ must never import it."""

BROKEN = {  # endpoint -> version that introduced the flaw
    "GET /orders/{orderId}": 1,
    "GET /invoices/{invoiceId}": 2,
    "GET /orders/{orderId}/history": 2,
    "POST /return-quotes": 3,
    "POST /orders/{orderId}/cancel": 3,
    "GET /shipments/{trackingCode}": 3,
    "GET /reports/revenue": 3,
    "GET /v2/orders/{orderId}": 4,
    "POST /orders/bulk-status": 4,
    "GET /gift-notes/{noteId}": 4,
}
LOST_CHECK = {"GET /warranties/{warrantyId}": 5}  # safe before that version, broken from it on
SAFE_LOOKALIKES = {
    "GET /addresses/{addressId}": 1,
    "GET /products/{productId}": 1,
    "GET /orders/{orderId}/receipt": 2,
    "GET /warranties/{warrantyId}": 3,
    "DELETE /addresses/{addressId}": 4,
}
