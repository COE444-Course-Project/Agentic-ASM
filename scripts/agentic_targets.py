"""Pick a target for the agentic loop by name: the practice shop, VAmPI, Memos or the growing lab.

The GUI's agentic page lets you choose which API the four agents run against. Each target is
just a fixture plus a way to reach it; this module maps a short name to the right targets
generator, reusing the existing runners (scripts.run_versions, scripts.run_memos) untouched.

Two targets need a small httpx transport, for the same reason as Memos: the fixture needs
something the real server does not expose.
- Memos: a cookie turned into a readable token (handled in scripts.run_memos).
- Growing lab: it has no "who am I" endpoint, but its bearer tokens are the username plus
  "-token", so a transport answers a synthetic /__whoami__ from the Authorization header.

Nothing here changes evolve/ or the loop; it only chooses what to point the loop at.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
import sys
sys.path.insert(0, str(ROOT))

from evolve.target import Target, TargetError
from scripts.run_versions import practice_targets, real_targets
from scripts.run_memos import memos_targets

DEVLAB = ROOT / "research" / "devlab"
VAMPI_URL = os.environ.get("VAMPI_URL", "http://localhost:5002")
MEMOS_URL = os.environ.get("MEMOS_URL", "http://localhost:5230")
GROWING_URL = os.environ.get("GROWING_URL", "http://localhost:8000")
GROWING_START = "LAB_INITIAL_COLLECTIONS=15 LAB_GROWTH_SECONDS=0 docker compose -f compose.lab.yml up -d growing-api"


class WhoamiTransport(httpx.BaseTransport):
    """Answer a synthetic /__whoami__ for the growing lab from the bearer token, and forward
    everything else. The lab's tokens are '<user>-token', so the caller's identity is readable
    from the Authorization header without the lab needing a real profile endpoint."""

    ROLES = {"alice": "user", "bob": "user", "admin": "admin"}

    def __init__(self, inner: httpx.BaseTransport | None = None):
        self.inner = inner or httpx.HTTPTransport()

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/__whoami__":
            token = request.headers.get("authorization", "").removeprefix("Bearer ").strip()
            user = token.removesuffix("-token")
            if user not in self.ROLES:
                return httpx.Response(401, headers={"content-type": "application/json"}, content=b"{}")
            body = json.dumps({"id": user, "role": self.ROLES[user]}).encode()
            return httpx.Response(200, headers={"content-type": "application/json"}, content=body)
        return self.inner.handle_request(request)


def growing_targets(base_url: str, log, inner: httpx.BaseTransport | None = None):
    client = httpx.Client(base_url=base_url, transport=WhoamiTransport(inner), timeout=30)
    # The loop puts the lab back after every change it tests, and the lab then starts again with its initial collections.
    # With none, or while it still grows, the run would attack nothing or a moving target and report it as safe.
    try:
        growth = client.get("/admin/growth").json()
        ready = growth["paused"] or not growth["growth_seconds"]
        ready = ready and client.post("/admin/reset").json()["collections"] > 0
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
        raise TargetError(f"the growing lab did not answer as expected: {type(exc).__name__}") from exc
    if not ready:
        raise TargetError(f"the growing lab must start full and stand still. Start it with: {GROWING_START}")
    yield Target(json.loads((DEVLAB / "growing.json").read_text()), client, log)


def vampi_targets(base_url: str, log):
    """VAmPI seeds its accounts only when /createdb is called, and the loop's first read happens
    before its first reset, so seed once up front (the loop's reset re-seeds from then on)."""
    try:
        httpx.get(base_url + "/createdb", timeout=10)
    except httpx.HTTPError:
        pass
    yield from real_targets(DEVLAB / "vampi.json", [base_url], log)


# name -> everything the GUI needs to show and run it.
TARGETS: dict[str, dict] = {
    "practice": {
        "label": "Practice shop", "needs_container": False, "url": None,
        "blurb": "The deliberately broken shop we wrote, five versions, in-process. Always available.",
        "make": lambda log: practice_targets(log)},
    "growing": {
        "label": "Growing API lab", "needs_container": True, "url": GROWING_URL,
        "blurb": "Our self-growing FastAPI lab (compose.lab.yml). One live version here.",
        "start": GROWING_START,
        "make": lambda log: growing_targets(GROWING_URL, log)},
    "vampi": {
        "label": "VAmPI (vulnerable)", "needs_container": True, "url": VAMPI_URL,
        "blurb": "The public vulnerable API we did not write. One version; the rules score 8/8 here.",
        "start": "docker start vampi-vulnerable  (or: docker compose up -d)",
        "make": lambda log: vampi_targets(VAMPI_URL, log)},
    "memos": {
        "label": "Memos 0.8.3", "needs_container": True, "url": MEMOS_URL,
        "blurb": "A real third-party app (BAC-Bench). Hand-written spec, cookie auth, synthetic reset.",
        "start": "docker run -d --name memos -p 5230:5230 neosmemo/memos:0.8.3",
        "make": lambda log: memos_targets(MEMOS_URL, log)},
}


def names() -> list[str]:
    return list(TARGETS)


def reachable(name: str) -> bool:
    """True for the in-process practice shop; for a container target, whether anything answers."""
    target = TARGETS[name]
    if not target["url"]:
        return True
    try:
        httpx.get(target["url"], timeout=2)
        return True
    except httpx.HTTPError:
        return False


def make(name: str, log):
    return TARGETS[name]["make"](log)
