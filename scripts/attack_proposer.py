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
