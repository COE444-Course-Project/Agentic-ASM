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
MAX_SIBLINGS = 60
MAX_TOTAL_FIELDS = 400_000  # across the whole document
MAX_NESTING = 100
MAX_MERGED = 200_000
MALFORMED = (TypeError, AttributeError, ValueError, OverflowError, RecursionError)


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
    return parse_spec(raw, is_json=str(path).endswith(".json"), label=str(path))


class _Loader(getattr(yaml, "CSafeLoader", yaml.SafeLoader)):
    """Safe loading, plus a limit on YAML merge keys, which can otherwise multiply without end."""
    merged = 0

    def flatten_mapping(self, node):
        merges = any(key.tag == "tag:yaml.org,2002:merge" for key, _ in node.value)
        super().flatten_mapping(node)
        if merges:
            self.merged += len(node.value)
            if self.merged > MAX_MERGED:
                raise yaml.YAMLError("too many merged keys")


def _check_nesting(raw: str) -> None:
    """The C loader recurses and crashes Python on deep input; reading its events does not recurse."""
    depth = 0
    for event in yaml.parse(raw, Loader=_Loader):
        if isinstance(event, yaml.CollectionStartEvent):
            depth += 1
            if depth > MAX_NESTING:
                raise yaml.YAMLError("nested too deeply")
        elif isinstance(event, yaml.CollectionEndEvent):
            depth -= 1


def parse_spec(raw: str, is_json: bool, label: str = "document") -> dict:
    try:
        if is_json:
            return json.loads(raw)
        _check_nesting(raw)
        return yaml.load(raw, Loader=_Loader)
    except (yaml.YAMLError, *MALFORMED) as exc:
        raise SpecError(f"{label}: cannot parse ({type(exc).__name__})") from exc


def _dict(value) -> dict:
    return value if isinstance(value, dict) else {}


def _list(value) -> list:
    return value if isinstance(value, list) else []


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
        self.known: dict[int, dict] = {}  # properties by id() of a node owned by self.doc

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

    def properties(self, node: dict) -> dict:
        if not node:
            return {}
        if id(node) not in self.known:
            found: dict = {}
            self._collect(node, found, set(), 0)
            self.known[id(node)] = found
        return self.known[id(node)]

    def _collect(self, node: dict, found: dict, visited: set[int], depth: int) -> None:
        if id(node) in visited:  # each part counts once, however often it is listed
            return
        visited.add(id(node))
        for key, value in _dict(node.get("properties")).items():
            if len(found) >= MAX_FIELDS:
                return
            found.setdefault(key, value)
        if depth < MAX_DEPTH:
            for word in ("allOf", "oneOf", "anyOf"):
                for part in _list(node.get(word)):
                    self._collect(self.resolve(part)[0], found, visited, depth + 1)

    def walk(self, schema, operation, location, prefix, out, holder=None, seen=(), depth=0, arrays=0):
        node, ref = self.resolve(schema)
        if ref and ref in seen:
            return
        seen = (*seen, ref) if ref else seen
        holder = ref or holder
        if _type(node) == "array" or "items" in node:
            if arrays < MAX_DEPTH:  # arrays inside arrays
                self.walk(node.get("items"), operation, location, prefix + "[]", out, holder, seen, depth, arrays + 1)
            return
        properties = self.properties(node)
        names = tuple(str(n) for n in properties)[:MAX_SIBLINGS + 1]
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
                             tuple(n for n in names if n != name)[:MAX_SIBLINGS], holder, child_ref))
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
        for raw in [*shared, *_list(op.get("parameters"))]:
            p = self.resolve(raw)[0]
            if p.get("name") or p.get("in") == "body":
                parameters[(str(p.get("in")), str(p.get("name")))] = p
        for (where, name), p in parameters.items():
            if where == "body":
                self.walk(p.get("schema"), key, "body", "", out)
            elif where in ("path", "query", "formData"):
                schema = self.resolve(p.get("schema"))[0] or p
                out.append(Field(key, "body" if where == "formData" else where, name, name,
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
    try:
        return _index(doc)
    except SpecError:
        raise
    except MALFORMED as exc:
        raise SpecError(f"document is malformed ({type(exc).__name__})") from exc


def _index(doc) -> SpecIndex:
    if not isinstance(doc, dict) or not isinstance(doc.get("paths"), dict) or not doc["paths"]:
        raise SpecError("document has no paths")
    reader = _Reader(doc)
    operations, total = [], 0
    for path, raw in doc["paths"].items():
        item = reader.resolve(raw)[0]
        shared = _list(item.get("parameters"))
        for method in METHODS:
            if isinstance(item.get(method), dict):
                operations.append(reader.operation(method, str(path), shared, item[method]))
                total += len(operations[-1].fields)
                if total > MAX_TOTAL_FIELDS:
                    raise SpecError("document is too large")
    if not operations:
        raise SpecError("document has no operations")
    schemas = _dict(doc.get("definitions")) or _dict(_dict(doc.get("components")).get("schemas"))
    components = {str(n): tuple(str(p) for p in reader.properties(reader.resolve(s)[0])) for n, s in schemas.items()}
    info = _dict(doc.get("info"))
    return SpecIndex(_text(info.get("title")), str(info.get("version", "")), tuple(operations), components)
