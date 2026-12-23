"""Run the version loop against a live upstream Memos (neosmemo/memos:0.8.3).

Memos is a real app we did not write. Unlike VAmPI or the practice shop it ships no
OpenAPI file, authenticates with a cookie rather than a bearer token, and has no reset
endpoint. This runner bridges those three gaps WITHOUT changing any loop code: a small
httpx transport serves the hand-written spec (research/devlab/memos-openapi.json) for the
fixture's /__spec__ path, turns the sign-in Set-Cookie into the "token" the fixture reads,
and answers /__reset__ by re-seeding over HTTP. Everything else forwards to Memos unchanged.

Only the three Memos files are new; evolve/ and scripts/run_versions.py are untouched and
imported as they are, so --agents off stays identical to every other target.

  # 1. start Memos once:
  #   docker run -d --name memos -p 5230:5230 neosmemo/memos:0.8.3
  # 2. the rules baseline:
  python scripts/run_memos.py
  # 3. the four agents (needs Ollama):
  python scripts/run_memos.py --agents

Only run it against a Memos instance you are allowed to attack: it reads, changes and
re-seeds data there.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

import httpx

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from evolve.spec_index import SpecError
from evolve.target import Target, TargetError
from scripts.attack_proposer import ModelError
from scripts.run_versions import build_agents, choose_matcher, new_folder, run

FIXTURE = ROOT / "research" / "devlab" / "memos.json"
SPEC = ROOT / "research" / "devlab" / "memos-openapi.json"
SPEC_PATH = "/__spec__"
RESET_PATH = "/__reset__"
SIGNIN_PATH = "/api/auth/signin"

# The seed Memos is put into, and returned to on every reset. One owner with memos of each
# visibility, plus a second owner, is enough for the loop to tell "whose object is this?".
HOST = {"username": "alice", "password": "alicepass123"}
USER = {"username": "bobby", "password": "bobbypass123"}
SEED_MEMOS = {
    "alice": [("alice private note", "PRIVATE"), ("alice protected note", "PROTECTED"), ("alice public note", "PUBLIC")],
    "bobby": [("bobby private note", "PRIVATE")],
}
PEOPLE = {"alice": HOST, "bobby": USER}


def _signed_in(base_url: str, creds: dict) -> httpx.Client | None:
    """A throwaway client already carrying this person's session cookie, or None."""
    client = httpx.Client(base_url=base_url, timeout=15)
    if client.post(SIGNIN_PATH, json=creds).status_code == 200:
        return client
    client.close()
    return None


def ensure_users(base_url: str) -> None:
    """Make sure the two fixture accounts exist. The very first sign-up becomes the host."""
    host = _signed_in(base_url, HOST)
    if host is None:
        httpx.Client(base_url=base_url, timeout=15).post("/api/auth/signup", json={**HOST, "role": "HOST"})
        host = _signed_in(base_url, HOST)
    if host is None:
        raise TargetError("Memos: could not sign in or create the host account (is the container up on this URL?)")
    if _signed_in(base_url, USER) is None:  # the host creates the second user
        host.post("/api/user", json={**USER, "role": "USER"})
    host.close()


def reseed(base_url: str) -> None:
    """Delete both people's memos and shortcuts, then recreate the fixed seed set.

    Ids are not reused after a delete, so the loop sees new ids each reset; that is the
    'renames its objects' case target.reset already supports, and the seed is otherwise
    identical, so a repair proven on one pass is re-checked honestly on the next.
    """
    ensure_users(base_url)
    for creds in PEOPLE.values():
        client = _signed_in(base_url, creds)
        if client is None:
            continue
        for collection in ("/api/memo", "/api/shortcut"):
            for item in (client.get(collection).json().get("data") or []):
                client.delete(f"{collection}/{item['id']}")
        client.close()
    for who, memos in SEED_MEMOS.items():
        client = _signed_in(base_url, PEOPLE[who])
        for content, visibility in memos:
            client.post("/api/memo", json={"content": content, "visibility": visibility})
        client.close()


class MemosTransport(httpx.BaseTransport):
    """Serve the local spec and reset, carry the sign-in cookie back as a readable token,
    and keep the client's own cookie jar empty so each request's explicit Cookie header
    (one per user) is the only thing that authenticates it."""

    def __init__(self, base_url: str):
        self.base_url = base_url
        self.spec_bytes = SPEC.read_bytes()
        self.inner = httpx.HTTPTransport()

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == SPEC_PATH:
            return httpx.Response(200, headers={"content-type": "application/json"}, content=self.spec_bytes)
        if path == RESET_PATH:
            reseed(self.base_url)
            return httpx.Response(200, headers={"content-type": "application/json"}, content=b'{"data":"reset"}')

        response = self.inner.handle_request(request)
        cookies = [v for k, v in response.headers.multi_items() if k.lower() == "set-cookie"]
        if not cookies and path != SIGNIN_PATH:
            return response  # untouched; its stream is read by the client as usual

        response.read()
        body = response.content
        session = next((c.split(";", 1)[0] for c in cookies if c.startswith("memos_session=")), None)
        if path == SIGNIN_PATH and session:
            try:
                parsed = json.loads(body)
                if isinstance(parsed, dict):
                    parsed["__session__"] = session  # the fixture's token_field reads this
                    body = json.dumps(parsed).encode()
            except ValueError:
                pass
        headers = httpx.Headers([(k, v) for k, v in response.headers.multi_items()
                                 if k.lower() not in ("set-cookie", "content-encoding", "content-length")])
        headers["content-length"] = str(len(body))
        return httpx.Response(response.status_code, headers=headers, content=body)


def memos_targets(base_url: str, log):
    reseed(base_url)  # start every run from the known seed
    client = httpx.Client(base_url=base_url, transport=MemosTransport(base_url), timeout=30)
    yield Target(json.loads(FIXTURE.read_text()), client, log)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--url", default="http://localhost:5230", help="the running Memos (default %(default)s)")
    parser.add_argument("--matcher", choices=("none", "rules", "trained", "agent"), help="default: rules")
    parser.add_argument("--agents", action="store_true", help="run the full agentic loop (needs Ollama)")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.agents and args.matcher:
        parser.error("--agents brings its own mapper, so --matcher would be ignored")

    folder = args.output or new_folder("memos-agents" if args.agents else "memos")
    try:
        agents = build_agents()[1] if args.agents else None
        run(lambda log: memos_targets(args.url, log), args.matcher or "rules", folder,
            lambda text: print(text, flush=True), agents=agents)
    except (TargetError, SpecError, ModelError, OSError, ValueError) as exc:
        raise SystemExit(f"Stopped: {exc}")
    print(f"\n{(folder / 'SUMMARY.md').read_text()}\nSaved in {folder}")


if __name__ == "__main__":
    main()
