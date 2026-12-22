"""A local language model that proposes field-to-resource links for the attacker.

It reads one endpoint and the list of known resources and returns guesses as plain
JSON. It never sends a request and never decides anything: evolve/agents/attacker.py
keeps only guesses whose field and resource really exist, and the attack code proves
or rejects each one. Lives here, not in evolve/, so evolve carries no model
dependency and stays unable to import anything that could leak the answers.
"""
from __future__ import annotations

import json
import os

import httpx

from evolve.agents.attacker import Pick
from evolve.spec_index import Operation

OLLAMA = os.environ.get("OLLAMA_BASE_URL", "http://localhost:11434")
MODEL = os.environ.get("MODEL", "qwen2.5")

PROMPT = """You help test an API for broken object-level authorization.
A new endpoint may take an id that belongs to another user. Say which request field
holds an id, and which resource that id names, choosing resources only from the list.

Endpoint: {method} {path}
Request fields: {fields}
Known resources: {resources}

Reply as JSON: {{"picks": [{{"field": "<field>", "resource": "<resource>"}}]}}
Use only field names and resources from the lists. Reply with {{"picks": []}} if none fits."""


class ModelProposer:
    """Asks the local model once per endpoint and parses its JSON into Picks."""

    def __init__(self, model: str = MODEL, base_url: str = OLLAMA, timeout: float = 60.0):
        self.model, self.base_url, self.timeout = model, base_url, timeout

    def propose(self, op: Operation, resources: list[str]) -> list[Pick]:
        fields = [f.json_path for f in op.fields if f.location in ("path", "query", "body")]
        if not fields or not resources:
            return []
        prompt = PROMPT.format(method=op.method, path=op.path, fields=fields, resources=resources)
        try:
            reply = httpx.post(f"{self.base_url}/api/chat", timeout=self.timeout, json={
                "model": self.model, "stream": False, "format": "json",
                "messages": [{"role": "user", "content": prompt}]}).json()
            data = json.loads(reply["message"]["content"])
        except (httpx.HTTPError, KeyError, ValueError):
            return []
        picks = []
        for item in data.get("picks", []) if isinstance(data, dict) else []:
            if isinstance(item, dict) and isinstance(item.get("field"), str) and isinstance(item.get("resource"), str):
                picks.append(Pick(item["field"], item["resource"]))
        return picks


def _chat_json(prompt: str, model: str, base_url: str, timeout: float):
    """One JSON reply from the local model, or None if it cannot be reached or parsed."""
    try:
        reply = httpx.post(f"{base_url}/api/chat", timeout=timeout, json={
            "model": model, "stream": False, "format": "json",
            "messages": [{"role": "user", "content": prompt}]}).json()
        data = json.loads(reply["message"]["content"])
        return data if isinstance(data, dict) else None
    except (httpx.HTTPError, KeyError, ValueError):
        return None


_RULE_PROMPT = """You repair a broken-authorization flaw by proposing a guard rule.
The rule decides, for each request, whether the caller owns the object named in it.

Flaw: {operation}  (resource: {resource})
The attack placed an id in: {sent}
The owner's reply contains fields: {reply_fields}
Endpoints that show an object and its owner: {sources}

Choose from these checks:
- owner_in_reply: the reply names the owner in a field (GET only). Give "field".
- owner_of: fetch the object from a source endpoint and read its owner. Give "where","field","source","result".
- in_own_list: the id must appear in the caller's own list. Give "where","field","source","result".
- caller_is: the sent value is the caller's own identity. Give "where","field".

Reply as JSON: {{"rules": [{{"check": "...", "where": "...", "field": "...", "source": "...", "result": "..."}}]}}
Offer the most likely rules first. Use only fields and endpoints named above."""


class RuleModelProposer:
    """Defender: asks the local model for candidate guard rules."""

    def __init__(self, model: str = MODEL, base_url: str = OLLAMA, timeout: float = 60.0):
        self.model, self.base_url, self.timeout = model, base_url, timeout

    def propose(self, context: dict):
        from evolve.agents.defender import RuleSpec
        data = _chat_json(_RULE_PROMPT.format(
            operation=context["operation"], resource=context["resource"], sent=context["sent"],
            reply_fields=context["reply_fields"], sources=context["sources"]), self.model, self.base_url, self.timeout)
        specs = []
        for item in (data or {}).get("rules", []):
            if isinstance(item, dict) and isinstance(item.get("check"), str):
                specs.append(RuleSpec(item["check"], item.get("where", ""), item.get("field", ""),
                                      item.get("source", ""), item.get("result", "")))
        return specs


_ROUTE_PROMPT = """A flaw that exposed the resource "{resource}" was just repaired.
Name any other endpoint below that could reach the same resource through a different field.

Endpoints: {endpoints}

Reply as JSON: {{"routes": [{{"operation": "<METHOD /path>", "field": "<field>"}}]}}
Use only endpoints and fields from the list. Reply with {{"routes": []}} if none fits."""


class RouteModelProposer:
    """Bypass hunter: asks the local model for other routes to a repaired resource."""

    def __init__(self, model: str = MODEL, base_url: str = OLLAMA, timeout: float = 60.0):
        self.model, self.base_url, self.timeout = model, base_url, timeout

    def propose(self, resource: str, endpoints: list[dict]):
        from evolve.agents.bypass import Route
        data = _chat_json(_ROUTE_PROMPT.format(resource=resource, endpoints=endpoints),
                          self.model, self.base_url, self.timeout)
        routes = []
        for item in (data or {}).get("routes", []):
            if isinstance(item, dict) and isinstance(item.get("operation"), str) and isinstance(item.get("field"), str):
                routes.append(Route(item["operation"], item["field"], resource))
        return routes
