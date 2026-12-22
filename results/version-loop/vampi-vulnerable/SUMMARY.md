# VAmPI: 1 version

Matcher: rules

| Version | New endpoints | New flaws | Repaired | Old repairs still holding | Made again | Normal use served | Requests |
|---|---|---|---|---|---|---|---|
| 0.1 | 14 | 3 | 3 | 0 of 0 | 0 | 21 of 21 | 961 |

| Version | Broken endpoint | What happened | Found by | Repair |
|---|---|---|---|---|
| 0.1 | `GET /books/v1/{book_title}` | another person's data came back (this person's lists also show the object, so check that it is not shared on purpose) | generic | owner_in_reply |
| 0.1 | `GET /users/v1/_debug` | open to people without the required role | policy | role |
| 0.1 | `PUT /users/v1/{username}/password` | the owner's data was changed (this person's lists also show the object, so check that it is not shared on purpose) | generic | caller_is |

Not decided, so not counted as safe:

- version 0.1, `POST /books/v1`: answered 500
- version 0.1, `POST /users/v1/register`: accepted, but the owner's data did not visibly change
- version 0.1, `GET /users/v1/{username}`: answered with data this person can also see at GET /users/v1/_debug, so it may be public
- version 0.1, `PUT /users/v1/{username}/email`: accepted, but the owner's data did not visibly change

Not attacked, because no person's object was seen for them or the fixture says they are shared: `GET /`, `GET /books/v1`, `GET /me`, `GET /users/v1`
