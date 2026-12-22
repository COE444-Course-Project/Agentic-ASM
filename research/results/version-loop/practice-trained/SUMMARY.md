# Practice shop: 5 versions

Matcher: rules, then trained (learned-2)

| Version | New endpoints | New flaws | Repaired | Old repairs still holding | Made again | Normal use served | Requests |
|---|---|---|---|---|---|---|---|
| 1 | 8 | 1 | 1 | 0 of 0 | 0 | 22 of 22 | 156 |
| 2 | 5 | 2 | 2 | 1 of 1 | 0 | 44 of 44 | 460 |
| 3 | 6 | 4 | 4 | 3 of 3 | 0 | 58 of 58 | 1488 |
| 4 | 5 | 3 | 3 | 7 of 7 | 0 | 71 of 71 | 1786 |
| 5 | 0 | 1 | 1 | 3 of 10 | 7 | 71 of 71 | 4098 |

| Version | Broken endpoint | What happened | Found by | Repair |
|---|---|---|---|---|
| 1 | `GET /orders/{orderId}` | another person's data came back | generic | owner_in_reply |
| 2 | `GET /invoices/{invoiceId}` | another person's data came back | generic | owner_of |
| 2 | `GET /orders/{orderId}/history` | another person's data came back | generic | owner_of |
| 3 | `POST /orders/{orderId}/cancel` | the owner's data was changed | generic | owner_of |
| 3 | `POST /return-quotes` | another person's data came back | matcher | owner_of |
| 3 | `GET /shipments/{trackingCode}` | another person's data came back | generic | in_own_list |
| 3 | `GET /reports/revenue` | open to people without the required role | policy | role |
| 4 | `POST /orders/bulk-status` | another person's data came back | generic | owner_of |
| 4 | `GET /v2/orders/{orderId}` | another person's data came back | generic | owner_in_reply |
| 4 | `GET /gift-notes/{noteId}` | another person's data came back | generic | owner_in_reply |
| 5 | `POST /orders/bulk-status` | another person's data came back (old repair broke) | generic | owner_of |
| 5 | `GET /orders/{orderId}` | another person's data came back (old repair broke) | generic | owner_in_reply |
| 5 | `GET /v2/orders/{orderId}` | another person's data came back (old repair broke) | generic | owner_in_reply |
| 5 | `GET /invoices/{invoiceId}` | another person's data came back (old repair broke) | generic | owner_of |
| 5 | `POST /orders/{orderId}/cancel` | the owner's data was changed (old repair broke) | generic | owner_of |
| 5 | `GET /orders/{orderId}/history` | another person's data came back (old repair broke) | generic | owner_of |
| 5 | `GET /warranties/{warrantyId}` | another person's data came back (an earlier version refused this) | generic | owner_in_reply |
| 5 | `POST /return-quotes` | another person's data came back (old repair broke) | matcher | owner_of |

Not attacked, because no person's object was seen for them or the fixture says they are shared: `GET /addresses`, `GET /me`, `GET /orders`, `GET /products`, `GET /products/{productId}`, `GET /opening-hours`, `GET /invoices`, `GET /warranties`, `GET /gift-notes`
