# M0: Is learned matching worth it? Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Measure, on hand-labelled real API versions, whether a trained Matcher links new endpoints to known resources better than rules or untrained embeddings.

**Architecture:** `evolve/` parses OpenAPI files, builds resources and holds interchangeable matchers. `ml/` turns public specs into weak training labels and fits a small classifier. `evaluation/` owns the hand-made labels and the pass/fail gate, and `evolve/` can never import it.

> **After review (2026-12-22):** the code in this plan was the starting point. An independent review led to changes in
> the reader, version diff, rules, labels, embedding baseline and sampling. The repository is the truth where they differ.

**Tech Stack:** Python 3.13, PyYAML, scikit-learn, sentence-transformers (all-MiniLM-L6-v2), `unittest`.

**Spec:** `docs/superpowers/specs/2026-12-22-multi-version-matcher-design.md` (sections 3, 4, 10 and 11)

## Global Constraints

- The course system stays untouched: do not edit `agents/`, `core/`, `lab/`, `gui/` or `orchestrator.py`.
- `evolve/` never imports `evaluation/` or `ml/`.
- Weak labels train the model; they never support a claim.
- Schema component names, `operationId` and tags are never model features.
- Every API used in E1 to E5 is excluded from training and gold data (`ml/excluded_apis.txt`).
- Labellers never see matcher output, and they label every new operation in a sampled pair.
- The 5-point margin and the budget of 3 matches per new operation are agreed with Dr. Haj Hussein **before** the final gold set is scored.
- The final gate runs once. Its result is kept whether it passes or fails.
- Work on branch `m0-matcher`. Do not push.
- Run every command from the `agentic-asm/` folder.

## Review Focus

Each line is pinned by a test in the task that owns the code.

1. Broken, external or self-referencing schemas: the field list stays finite and empty where nothing resolves (Task 1).
2. YAML files with unquoted `200:` response codes: responses are still read (Task 1).
3. A path parameter renamed from `{id}` to `{orderId}`: not reported as a new endpoint (Task 1).
4. Bare `id`, `name` or `key` fields: they link to no resource (Task 2).
5. A labeller's typo, blank or repeated row: the sheet is rejected with its line number (Task 5).

## Who does what

| Task | Who | Needs |
|---|---|---|
| 1 to 5: code | Implementer | Approval to install packages in Task 4 |
| 6: data and pair count | Implementer | Approval to download the specs |
| 7: pilot | Two labellers, one adjudicator | Not the person tuning the matcher, if possible |
| 8: final gate | Labellers, then implementer | Professor's agreement on the margin and budget |

The code below was run before this plan was written: all 37 new tests pass, and they pass alongside the 62 existing
ones. The full command sequence was also run on made-up data with a fake encoder. **Not yet tried:** the real
APIs.guru data, the real text model, and installing the ML packages on Python 3.13.

---

### Task 1: Read OpenAPI files and find new endpoints

**Files:**
- Create: `evolve/__init__.py`
- Create: `evolve/names.py`
- Create: `evolve/spec_index.py`
- Create: `evolve/version_diff.py`
- Test: `tests/m0_fixtures.py`
- Test: `tests/test_spec_index.py`

**Interfaces:**
- Consumes: nothing
- Produces: `load_spec(path) -> dict`, `index_spec(doc) -> SpecIndex`, `added_operations(old, new) -> list[Operation]`, dataclasses `Field`, `Operation`, `SpecIndex`, error `SpecError`, and the helpers in `names.py`

- [ ] **Create the branch and package**

```bash
git switch -c m0-matcher
mkdir -p evolve/matching && touch evolve/__init__.py
```

- [ ] **Write the failing tests**

`tests/m0_fixtures.py`

````python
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
````

`tests/test_spec_index.py`

````python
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

    def test_unusable_documents_raise(self):
        for doc in (None, [], {}, {"paths": {}}, {"paths": {"/a": {"summary": "x"}}}):
            with self.assertRaises(SpecError):
                index_spec(doc)

    def test_added_operations_ignore_renamed_parameters(self):
        renamed = copy.deepcopy(ORDERS_V2)
        renamed["paths"]["/orders/{orderId}"] = renamed["paths"].pop("/orders/{id}")
        added = added_operations(index_spec(ORDERS_V1), index_spec(renamed))
        self.assertEqual([op.key for op in added], ["GET /invoices/{invoiceId}"])


if __name__ == "__main__":
    unittest.main()
````

- [ ] **Run them and see them fail**

Run: `.venv/bin/python -m unittest tests.test_spec_index -v`
Expected: FAIL with `ModuleNotFoundError`

- [ ] **Write the implementation**

`evolve/names.py`

````python
"""Small naming helpers shared by the resource builder and every matcher."""
import re

ID_WORDS = {"id", "ids", "uuid", "guid", "key", "identifier", "number", "ref"}
GENERIC = {"id", "ids", "uuid", "guid", "key", "identifier", "number", "ref", "name", "slug", "code", "value"}
WRAPPER_WORDS = {"response", "request", "dto", "model", "schema", "output", "input", "out", "in", "create",
                 "update", "read", "public", "list", "collection", "result", "body", "payload"}


def singular(word: str) -> str:
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if word.endswith(("sses", "uses", "xes", "ches", "shes")):
        return word[:-2]
    if len(word) > 3 and word.endswith("s") and not word.endswith(("ss", "us", "is")):
        return word[:-1]
    return word


def tokens(name: str) -> list[str]:
    spaced = re.sub(r"([a-z0-9])([A-Z])|([A-Z]+)([A-Z][a-z])", r"\1\3 \2\4", str(name))
    return [singular(t) for t in re.findall(r"[a-z]+|[0-9]+", spaced.lower())]


def resource_key(name: str) -> str:
    """'OrderResponse', 'orders' and 'app__models__Order' all become 'order'."""
    parts = tokens(re.split(r"\.|__", str(name))[-1])
    kept = [t for t in parts if t not in WRAPPER_WORDS] or parts
    return "".join(kept)


def is_identifier(name: str) -> bool:
    parts = tokens(name)
    return bool(parts) and parts[-1] in ID_WORDS


def id_target(name: str) -> str:
    """'orderId' -> 'order'. A bare 'id' names nothing, so it returns ''."""
    parts = tokens(name)
    return "".join(parts[:-1]) if parts and parts[-1] in ID_WORDS else ""
````

`evolve/spec_index.py`

````python
"""Turn an OpenAPI 2 or 3 document into plain operations and fields. Never touches the network."""
from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
from urllib.parse import unquote

import yaml

METHODS = ("get", "put", "post", "delete", "patch")
SCHEMA_PREFIXES = ("#/definitions/", "#/components/schemas/")
MAX_DEPTH = 4
MAX_FIELDS = 400


class SpecError(ValueError):
    """The document cannot be used. Callers must stop, never continue with an empty surface."""


@dataclass(frozen=True)
class Field:
    operation: str
    location: str  # path | query | body | response
    json_path: str
    name: str
    type: str = ""
    format: str = ""
    description: str = ""
    siblings: tuple[str, ...] = ()
    schema_ref: str | None = None  # component holding this field; for rules and labels, never a model feature
    object_ref: str | None = None  # component this field embeds; same restriction


@dataclass(frozen=True)
class Operation:
    key: str
    method: str
    path: str
    operation_id: str
    summary: str
    fields: tuple[Field, ...]
    links: tuple[str, ...] = ()  # operationIds named by OpenAPI links
    truncated: bool = False


@dataclass(frozen=True)
class SpecIndex:
    title: str
    version: str
    operations: tuple[Operation, ...]
    components: dict[str, tuple[str, ...]]  # component name -> property names


def load_spec(path: Path) -> dict:
    raw = Path(path).read_text(encoding="utf-8", errors="replace")
    try:
        if str(path).endswith(".json"):
            return json.loads(raw)
        return yaml.load(raw, Loader=getattr(yaml, "CSafeLoader", yaml.SafeLoader))
    except (ValueError, yaml.YAMLError, RecursionError) as exc:
        raise SpecError(f"{path}: cannot parse ({type(exc).__name__})") from exc


def _dict(value) -> dict:
    return value if isinstance(value, dict) else {}


def _text(value) -> str:
    return value if isinstance(value, str) else ""


def _type(node: dict) -> str:
    kind = node.get("type")
    if isinstance(kind, list):  # OpenAPI 3.1: ["string", "null"]
        kind = next((k for k in kind if k != "null"), "")
    return _text(kind)


class _Reader:
    def __init__(self, doc: dict):
        self.doc = doc

    def resolve(self, node) -> tuple[dict, str | None]:
        """Follow local references. External or broken ones become an empty schema."""
        name = None
        for _ in range(20):
            node = _dict(node)
            ref = node.get("$ref")
            if not isinstance(ref, str):
                return node, name
            if name is None and ref.startswith(SCHEMA_PREFIXES):
                name = ref.rsplit("/", 1)[-1]
            if not ref.startswith("#/"):
                return {}, name
            target = self.doc
            for part in ref[2:].split("/"):
                part = unquote(part).replace("~1", "/").replace("~0", "~")
                target = _dict(target).get(part)
            node = target
        return {}, name

    def properties(self, node: dict, depth: int = 0) -> dict:
        found = dict(_dict(node.get("properties")))
        if depth < MAX_DEPTH:
            for word in ("allOf", "oneOf", "anyOf"):
                for part in node.get(word) or []:
                    for key, value in self.properties(self.resolve(part)[0], depth + 1).items():
                        found.setdefault(key, value)
        return found

    def walk(self, schema, operation, location, prefix, out, holder=None, seen=(), depth=0):
        node, ref = self.resolve(schema)
        if ref and ref in seen:
            return
        seen = (*seen, ref) if ref else seen
        holder = ref or holder
        if _type(node) == "array" or "items" in node:
            self.walk(node.get("items"), operation, location, prefix + "[]", out, holder, seen, depth)
            return
        properties = self.properties(node)
        names = tuple(str(n) for n in properties)
        for raw_name, raw in properties.items():
            if len(out) >= MAX_FIELDS:
                return
            name = str(raw_name)
            child, child_ref = self.resolve(raw)
            if "items" in child and not child_ref:
                child_ref = self.resolve(child["items"])[1]
            path = f"{prefix}.{name}" if prefix else name
            out.append(Field(operation, location, path, name, _type(child), _text(child.get("format")),
                             _text(_dict(raw).get("description")) or _text(child.get("description")),
                             tuple(n for n in names if n != name), holder, child_ref))
            if depth < MAX_DEPTH:
                self.walk(raw, operation, location, path, out, None, seen, depth + 1)

    def content_schema(self, node: dict):
        if "schema" in node:  # OpenAPI 2
            return node["schema"]
        content = _dict(node.get("content"))
        chosen = next((v for k, v in content.items() if "json" in str(k)), next(iter(content.values()), {}))
        return _dict(chosen).get("schema")

    def operation(self, method: str, path: str, shared: list, op: dict) -> Operation:
        key = f"{method.upper()} {path}"
        out: list[Field] = []
        parameters = {}
        for raw in [*shared, *(op.get("parameters") or [])]:
            p = self.resolve(raw)[0]
            if p.get("name") or p.get("in") == "body":
                parameters[(p.get("in"), p.get("name"))] = p
        for (where, name), p in parameters.items():
            if where == "body":
                self.walk(p.get("schema"), key, "body", "", out)
            elif where in ("path", "query", "formData"):
                schema = self.resolve(p.get("schema"))[0] or p
                out.append(Field(key, "body" if where == "formData" else where, str(name), str(name),
                                 _type(schema), _text(schema.get("format")), _text(p.get("description"))))
        body = self.resolve(op.get("requestBody"))[0]
        if body:
            self.walk(self.content_schema(body), key, "body", "", out)
        responses = {str(code): value for code, value in _dict(op.get("responses")).items()}
        chosen = [v for c, v in responses.items() if c.startswith("2")] or [responses.get("default")]
        links = []
        for raw in chosen:
            response = self.resolve(raw)[0]
            self.walk(self.content_schema(response), key, "response", "", out)
            for link in _dict(response.get("links")).values():
                target = self.resolve(link)[0].get("operationId")
                if isinstance(target, str):
                    links.append(target)
        return Operation(key, method.upper(), path, _text(op.get("operationId")),
                         _text(op.get("summary")) or _text(op.get("description"))[:200],
                         tuple(out), tuple(links), len(out) >= MAX_FIELDS)


def index_spec(doc) -> SpecIndex:
    if not isinstance(doc, dict) or not isinstance(doc.get("paths"), dict) or not doc["paths"]:
        raise SpecError("document has no paths")
    reader = _Reader(doc)
    operations = []
    for path, raw in doc["paths"].items():
        item = reader.resolve(raw)[0]
        shared = item.get("parameters") or []
        for method in METHODS:
            if isinstance(item.get(method), dict):
                operations.append(reader.operation(method, str(path), shared, item[method]))
    if not operations:
        raise SpecError("document has no operations")
    schemas = _dict(doc.get("definitions")) or _dict(_dict(doc.get("components")).get("schemas"))
    components = {str(n): tuple(str(p) for p in reader.properties(reader.resolve(s)[0])) for n, s in schemas.items()}
    info = _dict(doc.get("info"))
    return SpecIndex(_text(info.get("title")), str(info.get("version", "")), tuple(operations), components)
````

`evolve/version_diff.py`

````python
"""Which operations are new in the next version."""
import re

from evolve.spec_index import Operation, SpecIndex


def _signature(operation: Operation) -> tuple[str, str]:
    # Renaming {id} to {orderId} does not create a new endpoint.
    return operation.method, re.sub(r"\{[^}]*\}", "{}", operation.path).rstrip("/")


def added_operations(old: SpecIndex, new: SpecIndex) -> list[Operation]:
    known = {_signature(op) for op in old.operations}
    return [op for op in new.operations if _signature(op) not in known]
````

- [ ] **Run the tests and see them pass**

Run: `.venv/bin/python -m unittest tests.test_spec_index -v`
Expected: `Ran 9 tests`, `OK`

- [ ] **Commit**

```bash
git add evolve/__init__.py evolve/names.py evolve/spec_index.py evolve/version_diff.py tests/m0_fixtures.py tests/test_spec_index.py
git commit -m "feat: parse OpenAPI versions and list new endpoints"
```

### Task 2: Known resources and the rule matcher

**Files:**
- Create: `evolve/resources.py`
- Create: `evolve/matching/__init__.py`
- Create: `evolve/matching/base.py`
- Create: `evolve/matching/rules.py`
- Test: `tests/test_rule_matcher.py`

**Interfaces:**
- Consumes: `SpecIndex`, `Operation`, `Field` from Task 1
- Produces: `Resource`, `build_resources(index) -> list[Resource]`, `path_resources(path)`, `specific_identifiers(resource)`, `Match`, `Matcher`, `ranked(matches)`, `RuleMatcher().match(operations, resources) -> list[Match]`

- [ ] **Create the package:** `touch evolve/matching/__init__.py`

- [ ] **Write the failing tests**

`tests/test_rule_matcher.py`

````python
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


if __name__ == "__main__":
    unittest.main()
````

- [ ] **Run them and see them fail**

Run: `.venv/bin/python -m unittest tests.test_rule_matcher -v`
Expected: FAIL with `ModuleNotFoundError`

- [ ] **Write the implementation**

`evolve/resources.py`

````python
"""Build the list of known resources from one version of an API."""
from __future__ import annotations

from dataclasses import dataclass, field
import re

from evolve.names import GENERIC, id_target, is_identifier, resource_key, tokens
from evolve.spec_index import SpecIndex

SKIP_SEGMENT = re.compile(r"v[0-9]+([a-z]+[0-9]*)?|api|rest", re.I)


@dataclass(frozen=True)
class Resource:
    id: str
    name: str
    identifier_fields: tuple[str, ...] = ()
    evidence_operations: tuple[str, ...] = ()
    operation_ids: tuple[str, ...] = ()
    field_names: tuple[str, ...] = ()
    schema_refs: frozenset[str] = frozenset()  # for rules and labels, never a model feature


@dataclass
class _Draft:
    name: str
    identifiers: dict = field(default_factory=dict)
    operations: dict = field(default_factory=dict)
    operation_ids: dict = field(default_factory=dict)
    fields: dict = field(default_factory=dict)
    refs: set = field(default_factory=set)


def path_resources(path: str) -> list[tuple[str, str]]:
    """'/orders/{orderId}/items/{id}' -> [('orders', 'orderId'), ('items', 'id')]."""
    found, literal = [], None
    for segment in path.strip("/").split("/"):
        match = re.match(r"\{\+?([^}]*)\}", segment)
        if match:
            if literal:
                found.append((literal, match[1]))
            literal = None
        elif not SKIP_SEGMENT.fullmatch(segment):
            literal = segment
    return found


def build_resources(index: SpecIndex) -> list[Resource]:
    drafts: dict[str, _Draft] = {}
    for op in index.operations:
        pairs = path_resources(op.path)
        for literal, parameter in pairs:
            key = resource_key(literal)
            if not key:
                continue
            draft = drafts.setdefault(key, _Draft(literal))
            draft.identifiers[parameter] = None
            draft.operations[op.key] = None
            if op.operation_id:
                draft.operation_ids[op.operation_id] = None
        if pairs and op.method == "GET" and op.path.rstrip("/").endswith("}"):
            draft = drafts.get(resource_key(pairs[-1][0]))
            if draft:
                top = [f for f in op.fields if f.location == "response" and "." not in f.json_path.removeprefix("[].")]
                draft.fields.update(dict.fromkeys(f.name for f in top))
                draft.refs.update(f.schema_ref for f in top if f.schema_ref)
    for component, names in index.components.items():
        key = resource_key(component)
        identifiers = [n for n in names if n.lower() in ("id", "uuid") or (is_identifier(n) and id_target(n) == key)]
        if not key or (key not in drafts and not identifiers):
            continue
        draft = drafts.setdefault(key, _Draft(component))
        draft.identifiers.update(dict.fromkeys(identifiers))
        draft.fields.update(dict.fromkeys(names))
        draft.refs.add(component)
    return [Resource(key, d.name, tuple(d.identifiers), tuple(d.operations), tuple(d.operation_ids),
                     tuple(d.fields), frozenset(d.refs))
            for key, d in sorted(drafts.items())]


def specific_identifiers(resource: Resource) -> set[str]:
    """Identifier names that point at this resource on their own, so never a bare 'id' or 'name'."""
    return {"".join(tokens(n)) for n in resource.identifier_fields if "".join(tokens(n)) not in GENERIC}
````

`evolve/matching/base.py`

````python
"""The contract every matcher follows, so the loop and the gate can swap them freely."""
from dataclasses import dataclass
from typing import Protocol

from evolve.resources import Resource
from evolve.spec_index import Field, Operation


@dataclass(frozen=True)
class Match:
    operation: str
    resource: str
    via_field: str
    signal: str  # path | request | response | link
    score: float
    matcher_version: str


class Matcher(Protocol):
    def match(self, operations: list[Operation], resources: list[Resource]) -> list[Match]: ...


def signal_for(field: Field) -> str:
    return {"path": "path", "response": "response"}.get(field.location, "request")


def ranked(matches: list[Match]) -> list[Match]:
    """Best first, with a fixed order for ties so runs repeat exactly."""
    return sorted(matches, key=lambda m: (-m.score, m.operation, m.resource))
````

`evolve/matching/rules.py`

````python
"""Deterministic matcher: path, name, shared schema and OpenAPI links."""
from evolve.matching.base import Match, ranked, signal_for
from evolve.names import id_target, resource_key, tokens
from evolve.resources import Resource, path_resources, specific_identifiers
from evolve.spec_index import Operation

VERSION = "rules-1"


class RuleMatcher:
    def match(self, operations: list[Operation], resources: list[Resource]) -> list[Match]:
        return ranked([m for op in operations for r in resources if (m := self._one(op, r))])

    def _one(self, op: Operation, resource: Resource) -> Match | None:
        def hit(via, signal):
            return Match(op.key, resource.id, via, signal, 1.0, VERSION)

        for literal, parameter in path_resources(op.path):
            if resource_key(literal) == resource.id:
                return hit(parameter, "path")
        specific = specific_identifiers(resource)
        for f in op.fields:
            if id_target(f.name) == resource.id or "".join(tokens(f.name)) in specific:
                return hit(f.json_path, signal_for(f))
            if {f.schema_ref, f.object_ref} & resource.schema_refs:
                return hit(f.json_path, signal_for(f))
        for target in op.links:
            if target in resource.operation_ids:
                return hit(target, "link")
        return None
````

- [ ] **Run the tests and see them pass**

Run: `.venv/bin/python -m unittest tests.test_rule_matcher -v`
Expected: `Ran 6 tests`, `OK`

- [ ] **Commit**

```bash
git add evolve/resources.py evolve/matching/__init__.py evolve/matching/base.py evolve/matching/rules.py tests/test_rule_matcher.py
git commit -m "feat: link new endpoints to resources with rules"
```

### Task 3: Embedding and learned matchers

**Files:**
- Create: `evolve/matching/features.py`
- Create: `evolve/matching/embedding.py`
- Create: `evolve/matching/hybrid.py`
- Create: `evolve/matching/learned.py`
- Test: `tests/test_learned_matcher.py`

**Interfaces:**
- Consumes: `Matcher`, `Match`, `ranked` and `Resource` from Task 2
- Produces: `FEATURES`, `pair_features(op, field, resource, encoder) -> list[float]`, `CachedEncoder`, `SentenceEncoder(revision)`, `EmbeddingMatcher(encoder, threshold)`, `LearnedMatcher(model, encoder, threshold=None)`, `RulesThen(rules, filler)`

- [ ] **Write the failing tests**

`tests/test_learned_matcher.py`

````python
import json
from pathlib import Path
import tempfile
import unittest

from evolve.matching.embedding import EmbeddingMatcher
from evolve.matching.features import FEATURES, CachedEncoder, pair_features
from evolve.matching.hybrid import RulesThen
from evolve.matching.learned import LearnedMatcher
from evolve.matching.rules import RuleMatcher
from evolve.resources import build_resources
from evolve.spec_index import index_spec
from evolve.version_diff import added_operations
from tests.m0_fixtures import ORDERS_V1, ORDERS_V2, FakeEncoder


def model(**weights):
    return {"version": "test", "features": list(FEATURES), "mean": [0.0] * len(FEATURES), "scale": [1.0] * len(FEATURES),
            "coef": [weights.get(name, 0.0) for name in FEATURES], "intercept": 0.0, "threshold": .6}


class LearnedMatcherTests(unittest.TestCase):
    def setUp(self):
        old = index_spec(ORDERS_V1)
        self.added, self.resources = added_operations(old, index_spec(ORDERS_V2)), build_resources(old)

    def test_features_never_read_component_names(self):
        from dataclasses import replace
        op, encoder = self.added[0], CachedEncoder(FakeEncoder())
        field, resource = op.fields[1], self.resources[0]
        plain = pair_features(op, field, resource, encoder)
        labelled = pair_features(op, replace(field, schema_ref="Order", object_ref="Order"),
                                 replace(resource, schema_refs=frozenset({"Order"})), encoder)
        self.assertEqual(plain, labelled)
        self.assertEqual(len(plain), len(FEATURES))

    def test_learned_matcher_applies_threshold(self):
        matches = LearnedMatcher(model(name_contains_resource=5.0), FakeEncoder()).match(self.added, self.resources)
        self.assertEqual([(m.resource, m.via_field) for m in matches], [("order", "orderId")])
        self.assertEqual(len(LearnedMatcher(model(), FakeEncoder(), threshold=0.0).match(self.added, self.resources)), 2)

    def test_model_round_trip_and_feature_check(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "model.json"
            path.write_text(json.dumps(model()))
            self.assertEqual(LearnedMatcher.load(path, FakeEncoder()).threshold, .6)
        with self.assertRaises(ValueError):
            LearnedMatcher({**model(), "features": ["old"]}, FakeEncoder())

    def test_operation_without_fields_is_skipped(self):
        from dataclasses import replace
        empty = [replace(self.added[0], fields=())]
        for matcher in (EmbeddingMatcher(FakeEncoder(), -1.0), LearnedMatcher(model(), FakeEncoder(), 0.0)):
            self.assertEqual(matcher.match(empty, self.resources), [])

    def test_rules_come_first_without_duplicates(self):
        matches = RulesThen(RuleMatcher(), EmbeddingMatcher(FakeEncoder(), -1.0)).match(self.added, self.resources)
        self.assertEqual([m.resource for m in matches], ["order", "user"])
        self.assertEqual(matches[0].matcher_version, "rules-1")


if __name__ == "__main__":
    unittest.main()
````

- [ ] **Run them and see them fail**

Run: `.venv/bin/python -m unittest tests.test_learned_matcher -v`
Expected: FAIL with `ModuleNotFoundError`

- [ ] **Write the implementation**

`evolve/matching/features.py`

````python
"""Numbers describing one (field, resource) pair. Schema component names are never read here."""
from __future__ import annotations

from typing import Protocol

from evolve.names import GENERIC, is_identifier, resource_key, tokens
from evolve.resources import Resource, path_resources, specific_identifiers
from evolve.spec_index import Field, Operation

FEATURES = ("token_overlap", "trigram", "name_contains_resource", "is_identifier", "is_generic", "known_identifier",
            "sibling_overlap", "description_mentions", "path_mentions", "in_path", "in_query", "in_body",
            "in_response", "field_similarity", "operation_similarity")


class Encoder(Protocol):
    def encode(self, texts: list[str]) -> list[list[float]]:
        """Return one unit-length vector per text."""


class CachedEncoder:
    def __init__(self, encoder: Encoder):
        self.encoder, self.cache = encoder, {}

    def warm(self, texts) -> None:
        missing = sorted({t for t in texts if t not in self.cache})
        if missing:
            self.cache.update(zip(missing, self.encoder.encode(missing)))

    def similarity(self, a: str, b: str) -> float:
        self.warm((a, b))
        return float(sum(x * y for x, y in zip(self.cache[a], self.cache[b])))


def field_text(f: Field) -> str:
    return f"{' '.join(tokens(f.name))}. {f.description[:200]}".strip()


def resource_text(r: Resource) -> str:
    return f"{' '.join(tokens(r.name))}: {', '.join(' '.join(tokens(n)) for n in r.field_names[:12])}"


def operation_text(op: Operation) -> str:
    return f"{' '.join(tokens(op.path))}. {op.summary[:200]}".strip()


def _jaccard(a: set, b: set) -> float:
    return len(a & b) / len(a | b) if a | b else 0.0


def _trigrams(text: str) -> set[str]:
    padded = f"  {text} "
    return {padded[i:i + 3] for i in range(len(padded) - 2)}


def pair_features(op: Operation, f: Field, r: Resource, encoder: CachedEncoder) -> list[float]:
    name, target = tokens(f.name), tokens(r.name)
    joined = "".join(name)
    literals = {resource_key(literal) for literal, _ in path_resources(op.path)}
    values = (
        _jaccard(set(name) - GENERIC, set(target)),
        _jaccard(_trigrams(joined), _trigrams("".join(target))),
        r.id in joined,
        is_identifier(f.name),
        joined in GENERIC,
        joined in specific_identifiers(r),
        _jaccard({"".join(tokens(s)) for s in f.siblings}, {"".join(tokens(s)) for s in r.field_names}),
        bool(target) and set(target) <= set(tokens(f.description)),
        r.id in literals,
        f.location == "path", f.location == "query", f.location == "body", f.location == "response",
        encoder.similarity(field_text(f), resource_text(r)),
        encoder.similarity(operation_text(op), resource_text(r)),
    )
    return [float(v) for v in values]
````

`evolve/matching/embedding.py`

````python
"""Untrained baseline: plain text similarity from a general pretrained model."""
from evolve.matching.base import Match, ranked, signal_for
from evolve.matching.features import CachedEncoder, Encoder, field_text, resource_text
from evolve.resources import Resource
from evolve.spec_index import Operation

VERSION = "embedding-1"


class SentenceEncoder:
    """all-MiniLM-L6-v2 at a fixed revision. Imported lazily so rules need no ML packages."""

    def __init__(self, revision: str, name: str = "sentence-transformers/all-MiniLM-L6-v2"):
        from sentence_transformers import SentenceTransformer
        self.model = SentenceTransformer(name, revision=revision)

    def encode(self, texts: list[str]) -> list[list[float]]:
        return self.model.encode(texts, normalize_embeddings=True, show_progress_bar=False).tolist()


class EmbeddingMatcher:
    def __init__(self, encoder: Encoder, threshold: float):
        self.encoder, self.threshold = CachedEncoder(encoder), threshold

    def match(self, operations: list[Operation], resources: list[Resource]) -> list[Match]:
        self.encoder.warm([field_text(f) for op in operations for f in op.fields]
                          + [resource_text(r) for r in resources])
        found = []
        for op in operations:
            for r in resources:
                scored = [(self.encoder.similarity(field_text(f), resource_text(r)), f) for f in op.fields]
                if scored:
                    score, f = max(scored, key=lambda pair: pair[0])
                    if score >= self.threshold:
                        found.append(Match(op.key, r.id, f.json_path, signal_for(f), score, VERSION))
        return ranked(found)
````

`evolve/matching/hybrid.py`

````python
"""Rule matches first, then another matcher fills the remaining budget."""
from evolve.matching.base import Match, Matcher
from evolve.resources import Resource
from evolve.spec_index import Operation


class RulesThen:
    def __init__(self, rules: Matcher, filler: Matcher):
        self.rules, self.filler = rules, filler

    def match(self, operations: list[Operation], resources: list[Resource]) -> list[Match]:
        first = self.rules.match(operations, resources)
        taken = {(m.operation, m.resource) for m in first}
        return first + [m for m in self.filler.match(operations, resources) if (m.operation, m.resource) not in taken]
````

`evolve/matching/learned.py`

````python
"""Trained matcher. The model file is plain JSON, so loading it can never run code."""
from __future__ import annotations

import json
import math
from pathlib import Path

from evolve.matching.base import Match, ranked, signal_for
from evolve.matching.features import (FEATURES, CachedEncoder, Encoder, field_text, operation_text, pair_features,
                                      resource_text)
from evolve.resources import Resource
from evolve.spec_index import Operation


class LearnedMatcher:
    def __init__(self, model: dict, encoder: Encoder, threshold: float | None = None):
        if tuple(model["features"]) != FEATURES:
            raise ValueError("model was trained with different features; retrain it")
        self.model, self.encoder = model, CachedEncoder(encoder)
        self.threshold = model["threshold"] if threshold is None else threshold

    @classmethod
    def load(cls, path: Path, encoder: Encoder, threshold: float | None = None) -> "LearnedMatcher":
        return cls(json.loads(Path(path).read_text()), encoder, threshold)

    def probability(self, values: list[float]) -> float:
        m = self.model
        z = m["intercept"] + sum(c * (v - mean) / scale for c, v, mean, scale
                                 in zip(m["coef"], values, m["mean"], m["scale"]))
        return 1 / (1 + math.exp(-max(-60.0, min(60.0, z))))

    def match(self, operations: list[Operation], resources: list[Resource]) -> list[Match]:
        self.encoder.warm([field_text(f) for op in operations for f in op.fields]
                          + [operation_text(op) for op in operations] + [resource_text(r) for r in resources])
        found = []
        for op in operations:
            for r in resources:
                scored = [(self.probability(pair_features(op, f, r, self.encoder)), f) for f in op.fields]
                if scored:
                    score, f = max(scored, key=lambda pair: pair[0])
                    if score >= self.threshold:
                        found.append(Match(op.key, r.id, f.json_path, signal_for(f), score, self.model["version"]))
        return ranked(found)
````

- [ ] **Run the tests and see them pass**

Run: `.venv/bin/python -m unittest tests.test_learned_matcher -v`
Expected: `Ran 5 tests`, `OK`

- [ ] **Commit**

```bash
git add evolve/matching/features.py evolve/matching/embedding.py evolve/matching/hybrid.py evolve/matching/learned.py tests/test_learned_matcher.py
git commit -m "feat: add embedding and learned matchers behind one interface"
```

### Task 4: Weak labels and training

**Files:**
- Create: `ml/__init__.py`
- Create: `ml/excluded_apis.txt`
- Create: `ml/corpus.py`
- Create: `ml/weak_labels.py`
- Create: `ml/train_matcher.py`
- Create: `requirements-ml.txt`
- Create: `requirements-ml.lock`
- Test: `tests/test_ml_training.py`

**Interfaces:**
- Consumes: everything from Tasks 1 to 3
- Produces: `find_specs(root, excluded)`, `assign_splits(refs) -> dict[str, str]`, `versions_by_api`, `comparable`, `excluded_names`, `weak_examples(api, index, resources, rng, limit)`, `fit(train, validation, encoder, seed) -> (model, report)`, and the command `python -m ml.train_matcher`

- [ ] **Ask for approval, then install the ML packages**

`requirements-ml.txt`

```text
pyyaml
scikit-learn
sentence-transformers
```

```bash
mkdir -p ml && touch ml/__init__.py
.venv/bin/python -m pip install -r requirements-ml.txt
.venv/bin/python -m pip freeze > requirements-ml.lock
```

If a package has no build for Python 3.13, stop and report it. Do not switch Python versions silently.

- [ ] **Write the failing tests**

`tests/test_ml_training.py`

````python
import importlib.util
import json
from pathlib import Path
import random
import tempfile
import unittest

from evolve.matching.features import CachedEncoder
from evolve.resources import build_resources
from evolve.spec_index import index_spec
from ml.corpus import SpecRef, assign_splits, comparable, find_specs, versions_by_api
from ml.train_matcher import collect, fit
from ml.weak_labels import weak_examples
from tests.m0_fixtures import FakeEncoder


def shop(nouns):
    """An API where each resource embeds the next one and names it by id."""
    paths, schemas = {}, {}
    for noun, following in zip(nouns, nouns[1:] + nouns[:1]):
        schemas[noun.title()] = {"properties": {
            "id": {"type": "string"}, f"{following}Id": {"type": "string", "description": f"The {following}"},
            "assignee": {"$ref": f"#/components/schemas/{following.title()}"}, "active": {"type": "boolean"}}}
        body = {"200": {"content": {"application/json": {"schema": {"$ref": f"#/components/schemas/{noun.title()}"}}}}}
        paths[f"/{noun}s/{{id}}"] = {"get": {"responses": body}}
        paths[f"/latest-{noun}"] = {"get": {"responses": body}}
    return {"openapi": "3.0.0", "info": {"title": "Shop", "version": "1"}, "paths": paths, "components": {"schemas": schemas}}


def write(root, api, version, doc):
    folder = root / "APIs" / api / version
    folder.mkdir(parents=True)
    (folder / "openapi.json").write_text(json.dumps(doc))


class TrainingDataTests(unittest.TestCase):
    def examples(self):
        index = index_spec(shop(["order", "parcel", "bed", "garage"]))
        return weak_examples("shop", index, build_resources(index), random.Random(1))

    def test_all_kinds_with_both_labels(self):
        found = {(e.kind, e.label) for e in self.examples()}
        for kind in ("same_object", "embedded_object", "hidden_name"):
            self.assertLessEqual({(kind, 0), (kind, 1)}, found)
        self.assertIn(("non_identifier", 0), found)

    def test_hidden_names_do_not_contain_the_answer(self):
        hidden = [e for e in self.examples() if e.kind == "hidden_name" and e.label]
        self.assertTrue(hidden)
        self.assertFalse([e.field.name for e in hidden if e.resource.id in e.field.name.lower()])

    def test_known_links_are_never_negative(self):
        for e in self.examples():
            if e.label == 0 and e.kind != "non_identifier":
                self.assertNotIn(e.resource.id + "id", e.field.name.lower())

    def test_corpus_split_exclusion_and_version_order(self):
        single = [SpecRef(f"p{i}.com", f"p{i}.com", "1", Path("x")) for i in range(200)]
        history = [SpecRef(p, f"{p}/api", v, Path("x")) for p in ("azure.com", "h.com") for v in ("1", "2")]
        splits = assign_splits(single + history)
        self.assertEqual((splits["azure.com"], splits["h.com"]), ("train", "gold"))
        self.assertEqual({splits[r.provider] for r in single}, {"train", "validation"})
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for api, version in (("a.com", "10.0"), ("a.com", "9.0"), ("a.com", "beta"), ("b.com/crapi", "1")):
                write(root, api, version, shop(["order", "parcel"]))
            refs, skipped = find_specs(root, ["crapi"])
            self.assertEqual(skipped["excluded"], 1)
            self.assertEqual([r.version for r in versions_by_api(comparable(refs))["a.com"]], ["9.0", "10.0"])

    def test_gold_providers_are_never_collected(self):
        with tempfile.TemporaryDirectory() as folder:
            for version in ("1", "2"):
                write(Path(folder), "history.com", version, shop(["order", "parcel", "driver"]))
            data, counts = collect(Path(folder), 1)
            self.assertEqual((data, counts["gold_untouched"]), ({"train": [], "validation": []}, 1))

    @unittest.skipUnless(importlib.util.find_spec("sklearn"), "needs requirements-ml.txt")
    def test_fit_beats_chance_on_an_unseen_api(self):
        def examples(nouns, seed):
            index = index_spec(shop(nouns))
            return weak_examples("x", index, build_resources(index), random.Random(seed))
        train = examples(["order", "parcel", "driver", "garage"], 1) + examples(["patient", "clinic", "visit", "bed"], 2)
        validation = examples(["course", "tutor", "exam", "lesson"], 3)
        model, report = fit(train, validation, CachedEncoder(FakeEncoder()), 444)
        chance = sum(e.label for e in validation) / len(validation)
        self.assertGreater(report["validation_average_precision"], chance + .2)
        self.assertEqual(json.loads(json.dumps(model)), model)


if __name__ == "__main__":
    unittest.main()
````

- [ ] **Run them and see them fail**

Run: `.venv/bin/python -m unittest tests.test_ml_training -v`
Expected: FAIL with `ModuleNotFoundError`

- [ ] **Write the implementation**

`ml/excluded_apis.txt`

````text
# One name per line. Any API whose provider, path or title contains it is kept out of training and gold data.
# Add every E1-E5 target here as soon as the target inventory names it.
vampi
crapi
````

`ml/corpus.py`

````python
"""Find specs in a local APIs.guru checkout and assign each provider to one split."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
from pathlib import Path
import re

SPEC_NAMES = ("openapi.yaml", "openapi.json", "swagger.yaml", "swagger.json")
VERSION = re.compile(r"v?[0-9]+([._-][0-9]+)*(-preview)?", re.I)
MAX_BYTES = 5_000_000
EXCLUDED_FILE = Path(__file__).with_name("excluded_apis.txt")


@dataclass(frozen=True)
class SpecRef:
    provider: str
    api: str  # provider, or provider/service
    version: str
    path: Path


def assign_splits(refs: list[SpecRef]) -> dict[str, str]:
    """Give every provider one split.

    Gold needs version history, which is rare outside Azure, so every other provider with an API in two or more
    comparable versions is gold. Training needs no history: it gets Azure and the single-version providers.
    """
    gold = {r[0].provider for r in versions_by_api(comparable(refs)).values() if len(r) > 1} - {"azure.com"}
    splits = {}
    for provider in {r.provider for r in refs}:
        bucket = int(hashlib.sha256(f"m0:{provider}".encode()).hexdigest(), 16) % 100
        splits[provider] = ("gold" if provider in gold else
                            "train" if provider == "azure.com" or bucket < 85 else "validation")
    return splits


def excluded_names(path: Path = EXCLUDED_FILE) -> list[str]:
    lines = (line.strip().lower() for line in path.read_text().splitlines())
    return [line for line in lines if line and not line.startswith("#")]


def find_specs(root: Path, excluded: list[str]) -> tuple[list[SpecRef], dict[str, int]]:
    """Return usable specs plus a count of everything skipped, so nothing disappears silently."""
    base = Path(root) / "APIs"
    if not base.is_dir():
        raise FileNotFoundError(f"{base} not found; is this an openapi-directory checkout?")
    refs, skipped = [], {"excluded": 0, "too_large": 0}
    for path in sorted(p for name in SPEC_NAMES for p in base.rglob(name)):
        parts = path.relative_to(base).parts[:-1]
        if len(parts) < 2:
            continue
        if any(name in "/".join(parts).lower() for name in excluded):
            skipped["excluded"] += 1
        elif path.stat().st_size > MAX_BYTES:
            skipped["too_large"] += 1
        else:
            refs.append(SpecRef(parts[0], "/".join(parts[:-1]), parts[-1], path))
    return refs, skipped


def version_key(version: str) -> tuple[int, ...]:
    return tuple(int(n) for n in re.findall(r"[0-9]+", version))


def versions_by_api(refs: list[SpecRef]) -> dict[str, list[SpecRef]]:
    grouped: dict[str, list[SpecRef]] = {}
    for ref in refs:
        grouped.setdefault(ref.api, []).append(ref)
    return {api: sorted(items, key=lambda r: (version_key(r.version), r.version)) for api, items in grouped.items()}


def comparable(refs: list[SpecRef]) -> list[SpecRef]:
    return [r for r in refs if VERSION.fullmatch(r.version)]
````

`ml/weak_labels.py`

````python
"""Make noisy training examples from one spec. These train the model and never support a claim."""
from __future__ import annotations

from dataclasses import dataclass, replace
import random

from evolve.matching.rules import RuleMatcher
from evolve.names import id_target, is_identifier, resource_key, singular, tokens
from evolve.resources import Resource
from evolve.spec_index import Field, Operation, SpecIndex

IGNORED_COMPONENT = {"error", "problem", "status", "pagination", "page", "meta", "metadata", "link", "message"}
CERTAIN_NEGATIVE_TYPES = {"boolean", "number"}
CERTAIN_NEGATIVE_FORMATS = {"date", "date-time"}
NEGATIVES_PER_POSITIVE = 4


@dataclass(frozen=True)
class Example:
    api: str
    kind: str  # same_object | embedded_object | hidden_name | non_identifier
    label: int
    operation: Operation
    field: Field
    resource: Resource


def _thin(names: tuple[str, ...], rng: random.Random) -> tuple[str, ...]:
    """Drop about half the names. Two uses of one schema would otherwise be trivially identical."""
    return tuple(n for n in names if rng.random() < .5)


def _hide(name: str, rng: random.Random) -> str:
    """'orderId' -> 'ordId', 'oId' or 'refId'. Short names skip the first form, which would give them away."""
    target = id_target(name)
    return rng.choice([target[:1], "ref"] + ([target[:3]] if len(target) > 4 else [])) + "Id"


def _usable(component: str | None, resource: Resource) -> bool:
    return (component in resource.schema_refs
            and not set(tokens(component)) & {singular(w) for w in IGNORED_COMPONENT})


def weak_examples(api: str, index: SpecIndex, resources: list[Resource], rng: random.Random,
                  limit: int = 300) -> list[Example]:
    if len(resources) < 2:
        return []  # no wrong answer to learn from
    rules, examples = RuleMatcher(), []

    def known_links(op: Operation, f: Field) -> set[str]:
        return {m.resource for m in rules.match([replace(op, fields=(f,), links=())], resources)}

    def add(kind: str, op: Operation, original: Field, shown: Field, positive: Resource):
        shown = replace(shown, siblings=_thin(shown.siblings, rng))
        examples.append(Example(api, kind, 1, op, shown, replace(positive, field_names=_thin(positive.field_names, rng))))
        avoid = known_links(op, original) | {positive.id}
        wrong = [r for r in resources if r.id not in avoid]
        for r in rng.sample(wrong, min(NEGATIVES_PER_POSITIVE, len(wrong))):
            examples.append(Example(api, kind, 0, op, shown, replace(r, field_names=_thin(r.field_names, rng))))

    operations = list(index.operations)
    rng.shuffle(operations)
    for op in operations:
        if len(examples) >= limit:
            break
        seen = set()
        for f in op.fields:
            for r in resources:
                elsewhere = any(key != op.key for key in r.evidence_operations)
                if (_usable(f.schema_ref, r) and is_identifier(f.name) and elsewhere
                        and ("same", f.schema_ref) not in seen):
                    seen.add(("same", f.schema_ref))
                    add("same_object", op, f, f, r)
                if _usable(f.object_ref, r) and ("embedded", f.name, r.id) not in seen:
                    seen.add(("embedded", f.name, r.id))
                    add("embedded_object", op, f, replace(f, name=f"{f.name}Id", type="string"), r)
                if (id_target(f.name) == r.id and f.location != "path"
                        and ("hidden", f.name) not in seen):
                    seen.add(("hidden", f.name))
                    add("hidden_name", op, f, replace(f, name=_hide(f.name, rng)), r)
        certain = [f for f in op.fields if not is_identifier(f.name) and not f.object_ref
                   and (f.type in CERTAIN_NEGATIVE_TYPES or f.format in CERTAIN_NEGATIVE_FORMATS)]
        paths = {resource_key(part) for part in op.path.split("/") if part and not part.startswith("{")}
        others = [r for r in resources if r.id not in paths]
        if certain and others:
            examples.append(Example(api, "non_identifier", 0, op, rng.choice(certain), rng.choice(others)))
    return examples[:limit]
````

`ml/train_matcher.py`

````python
"""Train the first learned matcher on weak labels.

  python -m ml.train_matcher --corpus DIR --corpus-commit SHA --encoder-revision SHA --output models/m0
"""
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import random

from evolve.matching.embedding import SentenceEncoder
from evolve.matching.features import (FEATURES, CachedEncoder, field_text, operation_text, pair_features,
                                      resource_text)
from evolve.resources import build_resources
from evolve.spec_index import SpecError, index_spec, load_spec
from ml.corpus import assign_splits, excluded_names, find_specs, versions_by_api
from ml.weak_labels import Example, weak_examples

PROVIDER_LIMIT = 2000


def collect(root: Path, seed: int) -> tuple[dict[str, list[Example]], dict]:
    refs, skipped = find_specs(root, excluded_names())
    names, splits = excluded_names(), assign_splits(refs)
    counts, per_provider = Counter(skipped), Counter()
    data: dict[str, list[Example]] = {"train": [], "validation": []}
    apis = list(versions_by_api(refs).items())
    random.Random(seed).shuffle(apis)  # so a provider's limit is not filled alphabetically
    for api, versions in apis:
        ref = versions[-1]
        split = splits[ref.provider]
        if split == "gold":
            counts["gold_untouched"] += 1
            continue
        room = PROVIDER_LIMIT - per_provider[ref.provider]
        if room <= 0:
            counts["provider_limit"] += 1
            continue
        try:
            index = index_spec(load_spec(ref.path))
        except SpecError:
            counts["unusable"] += 1
            continue
        if any(name in index.title.lower() for name in names):
            counts["excluded"] += 1
            continue
        found = weak_examples(api, index, build_resources(index), random.Random(f"{seed}:{api}"), min(300, room))
        per_provider[ref.provider] += len(found)
        data[split].extend(found)
        counts["used"] += 1
    return data, dict(counts)


def to_matrix(examples: list[Example], encoder: CachedEncoder) -> tuple[list[list[float]], list[int]]:
    encoder.warm(t for e in examples for t in (field_text(e.field), operation_text(e.operation), resource_text(e.resource)))
    return [pair_features(e.operation, e.field, e.resource, encoder) for e in examples], [e.label for e in examples]


def fit(train: list[Example], validation: list[Example], encoder: CachedEncoder, seed: int) -> tuple[dict, dict]:
    from sklearn.linear_model import LogisticRegression
    from sklearn.metrics import average_precision_score, precision_recall_curve
    from sklearn.preprocessing import StandardScaler

    x, y = to_matrix(train, encoder)
    vx, vy = to_matrix(validation, encoder)
    if len(set(y)) < 2 or len(set(vy)) < 2:
        raise ValueError("training and validation data both need positive and negative examples")
    scaler = StandardScaler().fit(x)
    classifier = LogisticRegression(class_weight="balanced", max_iter=1000, random_state=seed)
    classifier.fit(scaler.transform(x), y)
    scores = classifier.predict_proba(scaler.transform(vx))[:, 1].tolist()
    precision, recall, thresholds = precision_recall_curve(vy, scores)
    f1 = [2 * p * r / (p + r) if p + r else 0 for p, r in zip(precision[:-1], recall[:-1])]
    model = {"version": "learned-1", "features": list(FEATURES), "mean": scaler.mean_.tolist(),
             "scale": scaler.scale_.tolist(), "coef": classifier.coef_[0].tolist(),
             "intercept": float(classifier.intercept_[0]),
             "threshold": float(thresholds[max(range(len(f1)), key=f1.__getitem__)])}
    similarity = FEATURES.index("field_similarity")
    report = {"validation_average_precision": float(average_precision_score(vy, scores)),
              "embedding_only_average_precision": float(average_precision_score(vy, [row[similarity] for row in vx])),
              "validation_by_kind": {}}
    for kind in sorted({e.kind for e in validation}):
        rows = [i for i, e in enumerate(validation) if e.kind == kind]
        if len({vy[i] for i in rows}) == 2:
            report["validation_by_kind"][kind] = float(
                average_precision_score([vy[i] for i in rows], [scores[i] for i in rows]))
    return model, report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--corpus", type=Path, required=True)
    parser.add_argument("--corpus-commit", required=True)
    parser.add_argument("--encoder-revision", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--seed", type=int, default=444)
    args = parser.parse_args()
    data, counts = collect(args.corpus, args.seed)
    encoder = CachedEncoder(SentenceEncoder(args.encoder_revision))
    model, report = fit(data["train"], data["validation"], encoder, args.seed)
    model.update(encoder_revision=args.encoder_revision, corpus_commit=args.corpus_commit, seed=args.seed)
    report.update(specs=counts, examples={split: dict(Counter(f"{e.kind}:{e.label}" for e in rows))
                                          for split, rows in data.items()})
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / "model.json").write_text(json.dumps(model, indent=2))
    (args.output / "training-report.json").write_text(json.dumps(report, indent=2))
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
````

- [ ] **Run the tests and see them pass**

Run: `.venv/bin/python -m unittest tests.test_ml_training -v`
Expected: `Ran 6 tests`, `OK`

- [ ] **Commit**

```bash
git add ml/__init__.py ml/excluded_apis.txt ml/corpus.py ml/weak_labels.py ml/train_matcher.py requirements-ml.txt requirements-ml.lock tests/test_ml_training.py
git commit -m "feat: train the matcher on weak labels from public specs"
```

### Task 5: Hand labels and the gate

**Files:**
- Create: `evaluation/__init__.py`
- Create: `evaluation/gold.py`
- Create: `evaluation/matcher_gate.py`
- Test: `tests/test_matcher_evaluation.py`

**Interfaces:**
- Consumes: matchers from Tasks 2 and 3, corpus helpers from Task 4
- Produces: `write_sample`, `read_labels(folder, sheet) -> dict[(pair, operation), frozenset[str]]`, `compare(folder, a, b)`, `evaluate(corpus, gold, labels, matchers) -> list[dict]`, `decide(rows) -> dict`, `suggested_size(rows)`, and the commands `python -m evaluation.gold` and `python -m evaluation.matcher_gate`

- [ ] **Create the package:** `mkdir -p evaluation && touch evaluation/__init__.py`

- [ ] **Write the failing tests**

`tests/test_matcher_evaluation.py`

````python
import ast
import csv
import json
from pathlib import Path
import tempfile
import unittest

from evaluation.gold import LabelError, _cell, compare, read_labels, write_sample
from evaluation.matcher_gate import BASELINES, METHOD, decide, evaluate, suggested_size
from evolve.matching.embedding import EmbeddingMatcher
from evolve.matching.hybrid import RulesThen
from evolve.matching.rules import RuleMatcher
from tests.m0_fixtures import ORDERS_V1, ORDERS_V2, FakeEncoder

ROOT = Path(__file__).resolve().parent.parent


def row(links, method, baseline, missed=0, provider="a.com"):
    return {"provider": provider, "links": links, "hits": {**{b: baseline for b in BASELINES}, METHOD: method},
            "proposed": {n: links for n in (*BASELINES, METHOD)}, "missed_by_rules": missed,
            "recovered": {n: 0 for n in (*BASELINES, METHOD)}}


class GoldTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        for version, doc in (("1.0", ORDERS_V1), ("2.0", ORDERS_V2)):
            folder = self.root / "APIs" / "shop.com" / version
            folder.mkdir(parents=True)
            (folder / "openapi.json").write_text(json.dumps(doc))
        self.gold = self.root / "gold"
        self.assertEqual(write_sample(self.root, self.gold, 5, 0, 444), 1)

    def label(self, name, value):
        with (self.gold / "to-label.csv").open(newline="") as handle:
            rows = list(csv.DictReader(handle))
        for r in rows:
            r["resources"] = value
        path = self.gold / name
        with path.open("w", newline="") as handle:
            writer = csv.DictWriter(handle, rows[0])
            writer.writeheader()
            writer.writerows(rows)
        return path

    def test_sheet_lists_every_new_operation_and_is_never_overwritten(self):
        text = (self.gold / "to-label.csv").read_text()
        self.assertIn("GET /invoices/{invoiceId}", text)
        self.assertNotIn("GET /orders/{id}", text)
        with self.assertRaises(FileExistsError):
            write_sample(self.root, self.gold, 5, 0, 444)

    def test_labels_are_validated(self):
        key = next(iter(read_labels(self.gold, self.label("ok.csv", "order"))))
        self.assertEqual(read_labels(self.gold, self.gold / "ok.csv")[key], {"order"})
        self.assertEqual(read_labels(self.gold, self.label("none.csv", "NONE"))[key], frozenset())
        self.assertEqual(read_labels(self.gold, self.label("other.csv", "OTHER: Tax"))[key], {"other:tax"})
        for bad in ("", "ordr", "NONE; order"):
            with self.assertRaises(LabelError):
                read_labels(self.gold, self.label("bad.csv", bad))

    def test_agreement(self):
        a, b, c = self.label("a.csv", "order"), self.label("b.csv", "order"), self.label("c.csv", "user")
        self.assertEqual(compare(self.gold, a, b)["kappa"], 1.0)
        result = compare(self.gold, a, c)
        self.assertLess(result["kappa"], 0)
        self.assertEqual(len(result["disagreements"]), 1)

    def test_spreadsheet_formulas_are_defused(self):
        self.assertEqual(_cell("=HYPERLINK(1)"), "'=HYPERLINK(1)")

    def test_evaluate_scores_the_running_example(self):
        rules, embedding = RuleMatcher(), EmbeddingMatcher(FakeEncoder(), -1.0)
        matchers = {"rules": rules, "embedding": embedding, "rules_then_embedding": RulesThen(rules, embedding),
                    METHOD: RulesThen(rules, embedding)}
        rows = evaluate(self.root, self.gold, self.label("a.csv", "order; OTHER:tax"), matchers)
        self.assertEqual((rows[0]["links"], rows[0]["hits"]["rules"], rows[0]["missed_by_rules"]), (2, 1, 1))
        spec = next(self.root.glob("APIs/*/2.0/openapi.json"))
        spec.write_text(spec.read_text() + " ")
        with self.assertRaises(ValueError):
            evaluate(self.root, self.gold, self.gold / "a.csv", matchers)


class GateTests(unittest.TestCase):
    def test_clear_gain_passes(self):
        self.assertTrue(decide([row(10, 9, 6)] * 20, samples=500)["passed"])

    def test_small_or_uncertain_gain_fails(self):
        self.assertFalse(decide([row(100, 63, 60)] * 20, samples=500)["passed"])
        self.assertFalse(decide([row(10, 10, 4)] + [row(10, 5, 5)] * 5, samples=500)["passed"])

    def test_apis_without_links_are_allowed_but_not_alone(self):
        self.assertTrue(decide([row(10, 9, 6)] * 20 + [row(0, 0, 0)] * 5, samples=500)["passed"])
        with self.assertRaises(ValueError):
            decide([row(0, 0, 0)], samples=10)


    def test_result_is_repeated_without_the_largest_provider(self):
        result = decide([row(10, 10, 5)] * 3 + [row(10, 5, 5, provider="b.com")] * 2, samples=100)
        self.assertEqual(result["gain_without_largest_provider"], {"provider": "a.com", "apis": 2, "gain": 0.0})

    def test_pilot_suggests_a_final_size(self):
        self.assertEqual(suggested_size([row(10, 9, 6)] * 5, samples=200), 10)
        noisy = suggested_size([row(10, 9, 3), row(10, 5, 5)], samples=200)
        self.assertTrue(noisy is None or noisy > 10)


class IndependenceTests(unittest.TestCase):
    def test_system_never_imports_ground_truth_or_training_code(self):
        files = list((ROOT / "evolve").rglob("*.py"))
        self.assertTrue(files)
        for path in files:
            for node in ast.walk(ast.parse(path.read_text())):
                names = ([a.name for a in node.names] if isinstance(node, ast.Import)
                         else [node.module or ""] if isinstance(node, ast.ImportFrom) else [])
                for name in names:
                    self.assertNotIn(name.split(".")[0], {"evaluation", "ml"}, f"{path} imports {name}")


if __name__ == "__main__":
    unittest.main()
````

- [ ] **Run them and see them fail**

Run: `.venv/bin/python -m unittest tests.test_matcher_evaluation -v`
Expected: FAIL with `ModuleNotFoundError`

- [ ] **Write the implementation**

`evaluation/gold.py`

````python
"""Sample version pairs for hand labelling, check the sheets and measure agreement.

  python -m evaluation.gold count --corpus DIR
  python -m evaluation.gold sample --corpus DIR --output gold/pilot --count 10
  python -m evaluation.gold sample --corpus DIR --output gold/final --count N --skip 10
  python -m evaluation.gold compare gold/pilot annotator-a.csv annotator-b.csv
"""
from __future__ import annotations

import argparse
from collections import Counter
import csv
import hashlib
import json
from pathlib import Path
import random

from evolve.resources import build_resources
from evolve.spec_index import SpecError, SpecIndex, index_spec, load_spec
from evolve.version_diff import added_operations
from ml.corpus import assign_splits, comparable, excluded_names, find_specs, versions_by_api

MAX_ADDED = 40  # every new operation is labelled, so a pair must stay small enough to finish
PER_PROVIDER = 5  # Google holds most non-Azure histories; do not let it dominate
COLUMNS = ("pair", "operation", "summary", "fields", "resources", "via_field", "notes")


class LabelError(ValueError):
    pass


def _cell(text: str) -> str:
    """Spec text is untrusted; stop spreadsheets from running it as a formula."""
    text = " ".join(str(text).split())
    return "'" + text if text[:1] in "=+-@" else text


def candidate_pairs(root: Path, seed: int):
    names = excluded_names()
    refs, _ = find_specs(root, names)
    splits = assign_splits(refs)
    grouped = versions_by_api(comparable([r for r in refs if splits[r.provider] == "gold"]))
    apis = sorted(grouped)
    random.Random(seed).shuffle(apis)
    per_provider = Counter()
    for api in apis:
        versions = grouped[api]
        if per_provider[versions[0].provider] >= PER_PROVIDER:
            continue
        steps = list(zip(versions, versions[1:]))
        random.Random(f"{seed}:{api}").shuffle(steps)
        for old_ref, new_ref in steps:
            try:
                old, new = index_spec(load_spec(old_ref.path)), index_spec(load_spec(new_ref.path))
            except SpecError:
                continue
            if any(name in new.title.lower() for name in names):
                continue
            added = added_operations(old, new)
            if 1 <= len(added) <= MAX_ADDED and build_resources(old):
                per_provider[old_ref.provider] += 1
                yield api, old_ref, new_ref, old, added
                break  # one pair per API


def write_sample(root: Path, output: Path, count: int, skip: int, seed: int) -> int:
    if (output / "pairs.json").exists():
        raise FileExistsError(f"{output} already holds a sample; labels must not be overwritten")
    output.mkdir(parents=True, exist_ok=True)
    pairs, rows, known = [], [], []
    for number, (api, old_ref, new_ref, old, added) in enumerate(candidate_pairs(root, seed)):
        if number < skip:
            continue
        if len(pairs) == count:
            break
        pair = f"P{number:03d}"
        pairs.append({"pair": pair, "api": api, "provider": old_ref.provider,
                      **{side: {"version": ref.version, "path": str(ref.path.relative_to(root)),
                                "sha256": hashlib.sha256(ref.path.read_bytes()).hexdigest()}
                         for side, ref in (("old", old_ref), ("new", new_ref))}})
        for r in build_resources(old):
            known.append({"pair": pair, "resource": r.id, "name": _cell(r.name),
                          "example_operations": _cell("; ".join(r.evidence_operations[:3])),
                          "fields": _cell(", ".join(r.field_names[:15]))})
        for op in added:
            fields = "; ".join(f"{f.location}:{f.json_path}" for f in op.fields[:60])
            rows.append({"pair": pair, "operation": op.key, "summary": _cell(op.summary), "fields": _cell(fields),
                         "resources": "", "via_field": "", "notes": ""})
    (output / "pairs.json").write_text(json.dumps({"seed": seed, "skip": skip, "pairs": pairs}, indent=2))
    for name, columns, data in (("to-label.csv", COLUMNS, rows),
                                ("known-resources.csv", ("pair", "resource", "name", "example_operations", "fields"), known)):
        with (output / name).open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, columns)
            writer.writeheader()
            writer.writerows(data)
    return len(pairs)


def _read(path: Path) -> list[dict]:
    with Path(path).open(newline="", encoding="utf-8-sig") as handle:
        return list(csv.DictReader(handle))


def read_labels(folder: Path, sheet: Path) -> dict[tuple[str, str], frozenset[str]]:
    """Resources are ids separated by ';', NONE, or OTHER:<name> for one missing from the list."""
    known: dict[str, set[str]] = {}
    for row in _read(folder / "known-resources.csv"):
        known.setdefault(row["pair"], set()).add(row["resource"])
    expected = {(r["pair"], r["operation"]) for r in _read(folder / "to-label.csv")}
    labels = {}
    for line, row in enumerate(_read(sheet), start=2):
        key = (row["pair"], row["operation"])
        values = [v.strip() for v in row["resources"].split(";") if v.strip()]
        if key not in expected or key in labels:
            raise LabelError(f"{sheet} line {line}: unexpected or repeated operation {key}")
        if not values:
            raise LabelError(f"{sheet} line {line}: not labelled; write NONE if it reaches no resource")
        if "NONE" in values and len(values) > 1:
            raise LabelError(f"{sheet} line {line}: NONE cannot be combined with a resource")
        chosen = {("other:" + v[6:].strip().lower()) if v.upper().startswith("OTHER:") else v for v in values} - {"NONE"}
        unknown = {v for v in chosen if not v.startswith("other:")} - known.get(row["pair"], set())
        if unknown:
            raise LabelError(f"{sheet} line {line}: unknown resource {sorted(unknown)}")
        labels[key] = frozenset(chosen)
    if missing := expected - set(labels):
        raise LabelError(f"{sheet}: {len(missing)} operation(s) missing, first {sorted(missing)[0]}")
    return labels


def compare(folder: Path, a: Path, b: Path) -> dict:
    """Cohen's kappa over every (new operation, known resource) decision."""
    first, second = read_labels(folder, a), read_labels(folder, b)
    known: dict[str, set[str]] = {}
    for row in _read(folder / "known-resources.csv"):
        known.setdefault(row["pair"], set()).add(row["resource"])
    both = only_a = only_b = neither = 0
    for key in first:
        for r in known[key[0]] | first[key] | second[key]:
            in_a, in_b = r in first[key], r in second[key]
            both += in_a and in_b
            only_a += in_a and not in_b
            only_b += in_b and not in_a
            neither += not in_a and not in_b
    total = both + only_a + only_b + neither
    observed = (both + neither) / total
    chance = ((both + only_a) * (both + only_b) + (neither + only_b) * (neither + only_a)) / total ** 2
    return {"decisions": total, "kappa": 1.0 if chance == 1 else (observed - chance) / (1 - chance),
            "disagreements": [{"pair": k[0], "operation": k[1], "a": sorted(first[k]), "b": sorted(second[k])}
                              for k in sorted(first) if first[k] != second[k]]}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    count = commands.add_parser("count", help="how many pairs exist, and how many operations they hold")
    count.add_argument("--corpus", type=Path, required=True)
    count.add_argument("--seed", type=int, default=444)
    sample = commands.add_parser("sample")
    sample.add_argument("--corpus", type=Path, required=True)
    sample.add_argument("--output", type=Path, required=True)
    sample.add_argument("--count", type=int, required=True)
    sample.add_argument("--skip", type=int, default=0)
    sample.add_argument("--seed", type=int, default=444)
    check = commands.add_parser("compare")
    check.add_argument("folder", type=Path)
    check.add_argument("a", type=Path)
    check.add_argument("b", type=Path)
    args = parser.parse_args()
    if args.command == "count":
        found = [(old_ref.provider, len(added)) for _, old_ref, _, _, added in candidate_pairs(args.corpus, args.seed)]
        print(json.dumps({"pairs": len(found), "new_operations": sum(n for _, n in found),
                          "pairs_by_provider": dict(Counter(p for p, _ in found).most_common())}, indent=2))
    elif args.command == "sample":
        made = write_sample(args.corpus, args.output, args.count, args.skip, args.seed)
        print(f"wrote {made} pair(s) to {args.output}")
        if made < args.count:
            raise SystemExit(f"only {made} of {args.count} requested pairs are available")
    else:
        print(json.dumps(compare(args.folder, args.a, args.b), indent=2))


if __name__ == "__main__":
    main()
````

`evaluation/matcher_gate.py`

````python
"""Decide whether the learned matcher earns its place.

  python -m evaluation.matcher_gate --corpus DIR --gold gold/final --labels gold/final/agreed.csv \\
      --model models/m0/model.json --output reports/m0-gate.json
"""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import random

from evaluation.gold import read_labels
from evolve.matching.base import Matcher
from evolve.matching.embedding import EmbeddingMatcher, SentenceEncoder
from evolve.matching.hybrid import RulesThen
from evolve.matching.learned import LearnedMatcher
from evolve.matching.rules import RuleMatcher
from evolve.resources import build_resources
from evolve.spec_index import index_spec, load_spec
from evolve.version_diff import added_operations

BUDGET = 3  # average matches allowed per new operation, the same for every matcher
MARGIN = .05
BASELINES = ("rules", "embedding", "rules_then_embedding")
METHOD = "rules_then_learned"


def score_pair(added, resources, truth: dict[str, frozenset[str]], matchers: dict[str, Matcher]) -> dict:
    """Count true links found by each matcher within one shared budget."""
    links = {(op, r) for op, found in truth.items() for r in found}
    results = {name: [(m.operation, m.resource) for m in matcher.match(added, resources)]
               for name, matcher in matchers.items()}
    budget = max(BUDGET * len(added), len(results["rules"]))
    kept = {name: set(found[:budget]) for name, found in results.items()}
    missed = links - kept["rules"]
    return {"links": len(links), "hits": {n: len(k & links) for n, k in kept.items()},
            "proposed": {n: len(k) for n, k in kept.items()}, "missed_by_rules": len(missed),
            "recovered": {n: len(k & missed) for n, k in kept.items()}}


def _recall(rows: list[dict], name: str) -> float:
    total = sum(r["links"] for r in rows)
    return sum(r["hits"][name] for r in rows) / total if total else 0.0


def _gain(rows: list[dict]) -> float:
    return _recall(rows, METHOD) - max(_recall(rows, name) for name in BASELINES)


def _interval(rows: list[dict], size: int, seed: int, samples: int) -> tuple[float, float]:
    rng = random.Random(seed)
    gains = sorted(_gain([rng.choice(rows) for _ in range(size)]) for _ in range(samples))
    return gains[int(.025 * samples)], gains[int(.975 * samples) - 1]


def suggested_size(rows: list[dict], seed: int = 444, samples: int = 2000) -> int | None:
    """Smallest number of APIs whose interval is narrower than the margin on each side, judged from the pilot."""
    for size in range(10, 201, 10):
        low, high = _interval(rows, size, seed, samples)
        if (high - low) / 2 <= MARGIN:
            return size
    return None


def decide(rows: list[dict], seed: int = 444, samples: int = 10_000) -> dict:
    if not sum(r["links"] for r in rows):
        raise ValueError("the gold set holds no true links, so recall is undefined")
    low, high = _interval(rows, len(rows), seed, samples)
    gain = _gain(rows)
    missed = sum(r["missed_by_rules"] for r in rows)
    names = (*BASELINES, METHOD)
    largest = Counter(r["provider"] for r in rows).most_common(1)[0][0]
    others = [r for r in rows if r["provider"] != largest]
    return {"apis": len(rows), "links": sum(r["links"] for r in rows), "budget_per_operation": BUDGET,
            "recall": {n: _recall(rows, n) for n in names},
            "precision": {n: sum(r["hits"][n] for r in rows) / max(1, sum(r["proposed"][n] for r in rows)) for n in names},
            "links_missed_by_rules": missed,
            "recovered_from_missed": {n: sum(r["recovered"][n] for r in rows) / missed if missed else None for n in names},
            "gain_without_largest_provider": {"provider": largest, "apis": len(others),
                                              "gain": _gain(others) if others else None},
            "gain": gain, "gain_ci95": [low, high], "margin": MARGIN,
            "passed": gain >= MARGIN - 1e-9 and low > 0}


def evaluate(corpus: Path, gold: Path, labels: Path, matchers: dict[str, Matcher]) -> list[dict]:
    truth = read_labels(gold, labels)
    rows = []
    for pair in json.loads((gold / "pairs.json").read_text())["pairs"]:
        for side in ("old", "new"):
            actual = hashlib.sha256((corpus / pair[side]["path"]).read_bytes()).hexdigest()
            if actual != pair[side]["sha256"]:
                raise ValueError(f"{pair['pair']} {side}: spec changed since it was labelled")
        old, new = (index_spec(load_spec(corpus / pair[side]["path"])) for side in ("old", "new"))
        mine = {op: found for (name, op), found in truth.items() if name == pair["pair"]}
        rows.append({"pair": pair["pair"], "api": pair["api"], "provider": pair["provider"],
                     **score_pair(added_operations(old, new), build_resources(old), mine, matchers)})
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--corpus", type=Path, required=True)
    parser.add_argument("--gold", type=Path, required=True)
    parser.add_argument("--labels", type=Path, required=True)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--pilot", action="store_true", help="exploratory run: reports numbers, never a decision")
    args = parser.parse_args()
    if args.output.exists():
        raise SystemExit(f"{args.output} exists; a gate result is never overwritten")
    model = json.loads(args.model.read_text())
    encoder = SentenceEncoder(model["encoder_revision"])
    rules, embedding = RuleMatcher(), EmbeddingMatcher(encoder, -1.0)
    learned = LearnedMatcher(model, encoder, threshold=0.0)
    rows = evaluate(args.corpus, args.gold, args.labels, {
        "rules": rules, "embedding": embedding, "rules_then_embedding": RulesThen(rules, embedding),
        METHOD: RulesThen(rules, learned)})
    report = {"model": {k: model[k] for k in ("version", "corpus_commit", "encoder_revision", "seed")},
              "labels_sha256": hashlib.sha256(args.labels.read_bytes()).hexdigest(), **decide(rows), "per_api": rows}
    if args.pilot:
        report.update(passed=None, suggested_final_apis=suggested_size(rows))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2))
    print(json.dumps({k: v for k, v in report.items() if k != "per_api"}, indent=2))


if __name__ == "__main__":
    main()
````

- [ ] **Run the tests and see them pass**

Run: `.venv/bin/python -m unittest tests.test_matcher_evaluation -v`
Expected: `Ran 11 tests`, `OK`

- [ ] **Run the whole suite**

Run: `.venv/bin/python -m unittest discover -s tests`
Expected: `Ran 99 tests`, `OK` (62 existing and 37 new)

- [ ] **Commit**

```bash
git add evaluation/__init__.py evaluation/gold.py evaluation/matcher_gate.py tests/test_matcher_evaluation.py
git commit -m "feat: add gold labelling and the matcher gate"
```

### Task 6: Download the specs and count usable version pairs

**Files:**
- Create: `results/m0/README.md`

**Interfaces:**
- Consumes: `python -m evaluation.gold count`
- Produces: the corpus at `../openapi-directory`, its commit SHA, and the number of pairs available

`results/` is used because `.gitignore` excludes `reports/`.

- [ ] **Ask for approval, then download**

Source: `https://github.com/APIs-guru/openapi-directory`, licensed CC0-1.0. GitHub lists the full repository at about
784 MB; a shallow clone skips the history and should be smaller.

```bash
git clone --depth 1 https://github.com/APIs-guru/openapi-directory.git ../openapi-directory
git -C ../openapi-directory rev-parse HEAD
```

- [ ] **Count the pairs**

Run: `.venv/bin/python -m evaluation.gold count --corpus ../openapi-directory`
Expected: JSON with `pairs`, `new_operations` and `pairs_by_provider`

- [ ] **Record it** in `results/m0/README.md`: corpus commit, date, the exact command and its full output.

- [ ] **CHECKPOINT: stop and report the count.** The brief found only 53 non-Azure APIs that add endpoints, so expect a
small number. With fewer than 30 pairs the final gate is probably too weak to decide anything. The fallback is to hide
one endpoint from single-version APIs and treat it as new. That is a simulation, so it needs Dr. Haj Hussein's agreement
and its own plan.

- [ ] **Commit**

```bash
git add results/m0/README.md
git commit -m "data: record M0 corpus and available version pairs"
```

### Task 7: Train, then run the pilot

**Files:**
- Create: `models/m0/model.json`, `models/m0/training-report.json` (written by the command)
- Create: `gold/pilot/` (sheets written by the command, labels by people), `results/m0/pilot.json`

**Interfaces:**
- Consumes: the corpus and commit from Task 6
- Produces: a trained model, labeller agreement and a suggested size for the final gold set

- [ ] **Train.** This downloads the text model from Hugging Face (Apache-2.0), so confirm approval first.

```bash
.venv/bin/python -m ml.train_matcher --corpus ../openapi-directory \
  --corpus-commit "$(git -C ../openapi-directory rev-parse HEAD)" \
  --encoder-revision 1110a243fdf4706b3f48f1d95db1a4f5529b4d41 --output models/m0
```

Expected: a report where `validation_average_precision` is above `embedding_only_average_precision`. If it is not, stop
and look at `validation_by_kind` before anyone starts labelling.

- [ ] **Create the pilot sheets**

```bash
.venv/bin/python -m evaluation.gold sample --corpus ../openapi-directory --output gold/pilot --count 10
```

- [ ] **Two people label separately.** Each copies `to-label.csv` to their own file and fills in `resources`:
  - Use ids from `known-resources.csv`, separated by `;`.
  - Write `NONE` if the endpoint reaches none of them.
  - Write `OTHER:name` if it reaches a resource that existed before but is missing from the list.
  - An endpoint *reaches* a resource if a request to it reads, changes or reveals one identified object of that kind,
    including by returning that object's identifier.
  - Do not discuss labels or look at matcher output until both sheets are finished.

- [ ] **Measure agreement**

Run: `.venv/bin/python -m evaluation.gold compare gold/pilot gold/pilot/a.csv gold/pilot/b.csv`
Expected: `kappa` and a list of disagreements. Below 0.6, make the definition clearer and label the pilot again before
going on.

- [ ] **A third person settles each disagreement** and saves the result as `gold/pilot/agreed.csv`.

- [ ] **Score the pilot**

```bash
.venv/bin/python -m evaluation.matcher_gate --corpus ../openapi-directory --gold gold/pilot \
  --labels gold/pilot/agreed.csv --model models/m1/model.json --output results/m0/pilot.json --pilot
```

Expected: `"passed": null` and a `suggested_final_apis` number. The pilot may be used to improve the model. The final set
may not.

- [ ] **Commit**

```bash
git add models/m0 gold/pilot results/m0/pilot.json
git commit -m "data: add M0 model, pilot labels and pilot result"
```

### Task 8: Final labels and the decision

**Files:**
- Create: `gold/final/`, `results/m0/gate.json`
- Modify: `results/m0/README.md`, and section 4 of the design document

**Interfaces:**
- Consumes: the frozen model from Task 7
- Produces: the decision on which matcher M3 uses

- [ ] **Agree the rules first.** Record in `results/m0/README.md` the date and Dr. Haj Hussein's agreement on the margin
(5 points), the budget (3) and the final number of APIs. If fewer pairs exist than the pilot suggested, write down now
that the result may be inconclusive.

- [ ] **Freeze the model.** Commit any last change to `models/m1`, and keep a copy of `models/m1/text-model`. Nothing in `evolve/` or `models/` changes after this.

- [ ] **Create and label the final set** with the Task 7 steps. Replace `40` with the agreed number; `--exclude gold/pilot` keeps the
pilot APIs out.

```bash
.venv/bin/python -m evaluation.gold sample --corpus ../openapi-directory --output gold/final --count 40 --exclude gold/pilot
```

- [ ] **Run the gate once**

```bash
.venv/bin/python -m evaluation.matcher_gate --corpus ../openapi-directory --gold gold/final \
  --labels gold/final/agreed.csv --model models/m1/model.json --output results/m0/gate.json
```

- [ ] **Record the decision**

| Result | Decision |
|---|---|
| `passed: true` | M3 uses rules, then the learned matcher |
| `passed: false`, and the interval is entirely below 5 points | Use the best simpler matcher; report the negative result |
| `passed: false`, and the interval includes 5 points | Inconclusive: use the simpler matcher and say the test was too small |

Also report `gain_without_largest_provider`. If the gain disappears there, the result is about one provider, not APIs in
general.

- [ ] **Commit**

```bash
git add gold/final results/m0 docs/superpowers/specs/2026-12-22-multi-version-matcher-design.md
git commit -m "results: record the M0 matcher decision"
```

## Known limits

- The gold set leaves out Azure, which is used for training. Results therefore say nothing about Azure-style APIs, which
  the brief reports separately.
- Pairs with more than 40 new operations are skipped so that every one can be labelled.
- Google may appear in both the pilot and the final set, though never the same API.
- The fine-tuned text encoder from the design is not in this plan. It gets its own plan if the pilot shows a clear gap.
