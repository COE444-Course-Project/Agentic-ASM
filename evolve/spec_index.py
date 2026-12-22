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
    return parse_spec(raw, is_json=str(path).endswith(".json"), label=str(path))


def parse_spec(raw: str, is_json: bool, label: str = "document") -> dict:
    try:
        if is_json:
            return json.loads(raw)
        return yaml.load(raw, Loader=getattr(yaml, "CSafeLoader", yaml.SafeLoader))
    except (ValueError, yaml.YAMLError, RecursionError) as exc:
        raise SpecError(f"{label}: cannot parse ({type(exc).__name__})") from exc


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
