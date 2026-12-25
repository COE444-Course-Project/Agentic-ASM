"""The local language model behind the four agents, and the question each agent asks it.

It returns guesses as plain JSON. It never sends a request to the API under test and never
decides anything: evolve/agents/ keeps only guesses that name real things, and the attack and
repair code proves or rejects each one. Lives here, not in evolve/, so evolve carries no model
dependency and stays unable to import anything that could leak the answers.

A reply that cannot be used is counted as a failed suggestion. A model that does not answer at
all raises ModelError and stops the run: agents are compared with the rules, so a run without
its model must never look like a run the agents lost.
"""
from __future__ import annotations

from collections import Counter
import json
import os
import time

import httpx

from evolve.agents.attacker import Pick
from evolve.agents.bypass import Route
from evolve.agents.defender import RuleSpec
from evolve.spec_index import Operation

OLLAMA = os.environ.get("OLLAMA_BASE_URL", "http://localhost:11434")
MODEL = os.environ.get("MODEL", "qwen2.5")
TIMEOUT = float(os.environ.get("MODEL_TIMEOUT", "120"))  # seconds for one reply
# Left out unless set, so the model's own defaults apply. The run record shows None for those.
TEMPERATURE = float(os.environ["MODEL_TEMPERATURE"]) if os.environ.get("MODEL_TEMPERATURE") else None
SEED = int(os.environ["MODEL_SEED"]) if os.environ.get("MODEL_SEED") else None


class ModelError(RuntimeError):
    """The model cannot be used, so the run must stop."""


class LocalModel:
    """One Ollama model, and a count of what each agent asked it and got back."""

    def __init__(self, name: str = MODEL, base_url: str = OLLAMA, timeout: float = TIMEOUT,
                 temperature: float | None = TEMPERATURE, seed: int | None = SEED, transport=None):
        self.name, self.timeout, self.temperature, self.seed = name, timeout, temperature, seed
        self.base_url, self.digest = base_url, ""
        self.client = httpx.Client(base_url=base_url, timeout=timeout, transport=transport)
        self.used: dict[str, Counter] = {}
        self.log = lambda entry: None  # gets every question with its answer

    def _call(self, method: str, path: str, **more) -> dict:
        try:
            reply = self.client.request(method, path, **more)
        except httpx.TimeoutException:
            raise ModelError(f"the model {self.name} did not answer within {self.timeout:g} seconds. "
                             "Set MODEL_TIMEOUT to wait longer") from None
        except httpx.HTTPError as exc:
            raise ModelError(f"no answer from {self.base_url} ({type(exc).__name__}). Is Ollama running?") from None
        if not reply.is_success:
            raise ModelError(f"the model {self.name} could not answer: {reply.status_code} {reply.text[:200]}")
        try:
            data = reply.json()
        except ValueError:
            data = None
        if not isinstance(data, dict):
            raise ModelError(f"{self.base_url} does not answer like Ollama")
        return data

    def check(self) -> None:
        """Stop now if the model is missing, and remember exactly which build of it this is."""
        installed = {m["name"]: m for m in self._call("GET", "/api/tags").get("models") or []}
        found = installed.get(self.name) or installed.get(f"{self.name}:latest")
        if not found:
            raise ModelError(f"the model {self.name} is not installed. Run: ollama pull {self.name}")
        self.digest = found.get("digest", "")

    def ask(self, agent: str, prompt: str, wanted: str) -> list[dict]:
        """The objects in the list called `wanted`. Anything of another shape is counted and left out."""
        options = {k: v for k, v in (("temperature", self.temperature), ("seed", self.seed)) if v is not None}
        start = time.monotonic()
        data = self._call("POST", "/api/chat", json={
            "model": self.name, "stream": False, "format": "json",
            "messages": [{"role": "user", "content": prompt}], **({"options": options} if options else {})})
        used = self._used(agent)
        used.update(calls=1, input_tokens=data.get("prompt_eval_count") or 0, output_tokens=data.get("eval_count") or 0)
        message = data.get("message")
        self.log({"agent": agent, "prompt": prompt, "reply": message.get("content") if isinstance(message, dict) else None,
                  "seconds": round(time.monotonic() - start, 2), "input_tokens": data.get("prompt_eval_count"),
                  "output_tokens": data.get("eval_count")})
        try:
            items = json.loads(data["message"]["content"])[wanted]
        except (KeyError, TypeError, ValueError, RecursionError):
            items = None
        if not isinstance(items, list):
            used["bad_replies"] += 1
            return []
        return items

    def texts(self, agent: str, prompt: str, wanted: str, needs: tuple[str, ...], may: tuple[str, ...] = ()) -> list[dict]:
        """Like ask, but only items whose fields are all text and that have every field in `needs`."""
        good = []
        for item in self.ask(agent, prompt, wanted):
            if isinstance(item, dict) and all(isinstance(item.get(k), str) for k in needs) \
                    and all(isinstance(item.get(k, ""), str) for k in may):
                good.append(item)
            else:
                self._used(agent)["bad_items"] += 1
        return good

    def _used(self, agent: str) -> Counter:
        return self.used.setdefault(agent, Counter(calls=0, bad_replies=0, bad_items=0, input_tokens=0, output_tokens=0))

    def record(self) -> dict:
        """What a saved run needs to say about its model."""
        return {"name": self.name, "digest": self.digest, "temperature": self.temperature, "seed": self.seed,
                "agents": {agent: dict(used) for agent, used in self.used.items()}}


PROMPT = """You help test an API for broken object-level authorization.
A new endpoint may take an id that belongs to another user. Say which request field
holds an id, and which resource that id names, choosing resources only from the list.

Endpoint: {method} {path}
Request fields: {fields}
Known resources: {resources}

Reply as JSON: {{"picks": [{{"field": "<field>", "resource": "<resource>"}}]}}
Use only field names and resources from the lists. Reply with {{"picks": []}} if none fits."""


class ModelProposer:
    """Mapper and attacker: asks which field of an endpoint holds an id of which resource."""

    def __init__(self, model: LocalModel, agent: str = "mapper"):
        self.model, self.agent = model, agent

    def propose(self, op: Operation, resources: list[str]) -> list[Pick]:
        fields = [f.json_path for f in op.fields if f.location in ("path", "query", "body")]
        if not fields or not resources:
            return []
        prompt = PROMPT.format(method=op.method, path=op.path, fields=fields, resources=resources)
        return [Pick(item["field"], item["resource"])
                for item in self.model.texts(self.agent, prompt, "picks", ("field", "resource"))]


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
    """Defender: asks the model for candidate guard rules."""

    def __init__(self, model: LocalModel):
        self.model = model

    def propose(self, context: dict) -> list[RuleSpec]:
        prompt = _RULE_PROMPT.format(**{k: context[k] for k in ("operation", "resource", "sent", "reply_fields", "sources")})
        rest = ("where", "field", "source", "result")
        return [RuleSpec(item["check"], *(item.get(k, "") for k in rest))
                for item in self.model.texts("defender", prompt, "rules", ("check",), rest)]


_ROUTE_PROMPT = """A flaw that exposed the resource "{resource}" was just repaired.
Name any other endpoint below that could reach the same resource through a different field.

Endpoints: {endpoints}

Reply as JSON: {{"routes": [{{"operation": "<METHOD /path>", "field": "<field>"}}]}}
Use only endpoints and fields from the list. Reply with {{"routes": []}} if none fits."""


class RouteModelProposer:
    """Bypass hunter: asks the model for other routes to a repaired resource."""

    def __init__(self, model: LocalModel):
        self.model = model

    def propose(self, resource: str, endpoints: list[dict]) -> list[Route]:
        prompt = _ROUTE_PROMPT.format(resource=resource, endpoints=endpoints)
        return [Route(item["operation"], item["field"], resource)
                for item in self.model.texts("bypass", prompt, "routes", ("operation", "field"))]
