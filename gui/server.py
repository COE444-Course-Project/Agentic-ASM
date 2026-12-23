"""
Live dashboard for the attacker/defender agents.

Reads the exact state/ files that orchestrator.py and the CLIs write, so this
process and the CLI are independent: leave the page open while a run happens
from a terminal, or start one here and it drives the same orchestrator in a
background thread. Runs: a single assessment, a single defender pass, or the
bounded closed loop (orchestrator.run_closed_loop).

    .venv/bin/python3 gui/server.py [--port 8765]
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import tempfile
import threading
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo
from urllib.parse import urlparse

import httpx

from flask import Flask, Response, jsonify, request, send_from_directory

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import orchestrator  # noqa: E402
from agents.lab_operator import run_llm_sample  # noqa: E402
from core.vampi_setup import prepare_vampi
from core import state_store as store  # noqa: E402
from core.lab_checks import assess, PATH as LAB_PATH  # noqa: E402
from core.metrics import write_loop_report  # noqa: E402
from gui import matcher_panel  # noqa: E402
from evolve.spec_index import SpecError  # noqa: E402
from evolve.target import TargetError  # noqa: E402
from scripts import run_versions  # noqa: E402
from scripts import agentic_targets  # noqa: E402
from scripts.attack_proposer import ModelError  # noqa: E402

MAX_LLM_SAMPLE = 50  # a hard ceiling on the dashboard's "LLM-sampled checks" field -- see run_dashboard_round
LOOP_LIMITS = {"rounds": (1, 20), "grow_per_round": (0, 50), "drift": (0, 20), "llm_sample": (0, MAX_LLM_SAMPLE)}

app = Flask(__name__, static_folder=None)

# Same env vars scripts/run_attacker.py reads. Native default hits VAmPI's
# port-mapped localhost URL; the dockerized compose setup overrides these
# to the in-network service name (e.g. http://vampi-vulnerable:5000) so the
# page's default fields are correct without editing this file.
DEFAULT_TARGET = os.environ.get("TARGET", "http://localhost:5002")
DEFAULT_MODEL = os.environ.get("MODEL", "qwen2.5")
# Ground truth for which custom-lab collections the defender has actually
# patched -- see core/lab_checks.assess()'s policy_file param. Only present
# when this process can see the host's lab-policy/ (mounted in docker-compose
# .yml); absent natively unless LAB_POLICY_FILE is set to match run_defender
# .py's --policy-file. Missing/unreadable is fine -- assess() falls back to
# its own history, same as before this existed.
LAB_POLICY_FILE = Path(os.environ.get("LAB_POLICY_FILE", ROOT / "lab-policy" / "policy.json"))

# Populates the target dropdown and the "what does this target do" sidebar.
# Each service has two addresses -- an in-network Docker service name and a
# host-published localhost port -- but only one of the two is actually
# reachable from wherever *this process* runs: inside the docker-compose
# network (TARGET already points at the in-network vampi-vulnerable host)
# "localhost" means the agent container itself, not your machine, so only
# the in-network names resolve; run gui/server.py natively and it's the
# other way around. `reachable` reflects that so the sidebar can say so
# instead of letting someone pick an address that silently fails. The field
# stays free text regardless -- this is known-good starting points, not a
# restriction. Port 8001 (an earlier default in planning conversation) and
# host port 5000 (claimed by macOS's AirPlay Receiver, not Docker) are
# deliberately not listed; see the sidebar guide.
_DOCKERIZED = "vampi-vulnerable" in DEFAULT_TARGET
KNOWN_TARGETS = [
    {"label": "VAmPI vulnerable", "scope": "internal", "kind": "vampi",
     "url": os.environ.get("VAMPI_VULNERABLE_INTERNAL", "http://vampi-vulnerable:5000"),
     "description": "Intentionally vulnerable VAmPI instance -- the main attack benchmark. Checks here should mostly come back VULNERABLE.",
     "reachable": _DOCKERIZED},
    {"label": "VAmPI vulnerable", "scope": "host", "kind": "vampi",
     "url": os.environ.get("VAMPI_VULNERABLE_HOST", "http://localhost:5002"),
     "description": "Same instance, reached via its published host port. Only reachable if this dashboard runs natively on your machine, not in Docker.",
     "reachable": not _DOCKERIZED},
    {"label": "VAmPI secure", "scope": "internal", "kind": "vampi",
     "url": os.environ.get("VAMPI_SECURE_INTERNAL", "http://vampi-secure:5000"),
     "description": "Hardened VAmPI instance -- used to confirm checks correctly come back defended/secure instead of always flagging VULNERABLE.",
     "reachable": _DOCKERIZED},
    {"label": "VAmPI secure", "scope": "host", "kind": "vampi",
     "url": os.environ.get("VAMPI_SECURE_HOST", "http://localhost:5001"),
     "description": "Same instance, reached via its published host port. Only reachable if this dashboard runs natively on your machine, not in Docker.",
     "reachable": not _DOCKERIZED},
    {"label": "Custom API lab", "scope": "internal", "kind": "custom",
     "url": os.environ.get("CUSTOM_API_INTERNAL", "http://growing-api:8000"),
     "description": "The self-growing FastAPI lab (compose.lab.yml) -- adds one of 8 ownership-vulnerability templates on a timer. Has its own growth controls below.",
     "reachable": _DOCKERIZED},
    {"label": "Custom API lab", "scope": "host", "kind": "custom",
     "url": os.environ.get("CUSTOM_API_HOST", "http://localhost:8000"),
     "description": "Same lab, reached via its published host port. Only reachable if this dashboard runs natively on your machine, not in Docker.",
     "reachable": not _DOCKERIZED},
]


def _valid_target(raw) -> str | None:
    """Normalize and validate a target URL, or return None if it isn't one."""
    if not isinstance(raw, str):
        return None
    target = raw.strip().rstrip("/")
    parsed = urlparse(target)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return None
    return target

_run_lock = threading.Lock()
_running = {"active": False, "target": None, "model": None, "mode": None, "llm_sample": 0, "error": None, "stopping": False}
# Cooperative cancellation only: set between modules/collections, never mid-request
# (an in-flight Ollama call or HTTP probe always finishes first -- see run_queue()/assess()).
_cancel_event = threading.Event()


async def run_dashboard_round(target: str, model: str, mode: str = "auto", should_stop=None, llm_sample: int = 0):
    """Route one assessment using the public API schema, without applying repairs.

    `llm_sample`, custom API only: after the deterministic pass covers every
    collection, also run `llm_sample` independent LLM-driven missions (same
    users, same documented operation, decided by `model` via Ollama) against
    that many randomly chosen collections, as an additional cross-check --
    see agents/lab_operator.py's module docstring for why this is sampled
    rather than exhaustive."""
    with httpx.Client(base_url=target, timeout=10) as client:
        response = client.get("/openapi.json")
        response.raise_for_status()
        paths = response.json().get("paths", {})
        detected = ("custom" if "/auth/login" in paths and any(LAB_PATH.fullmatch(p) for p in paths)
                    else "vampi" if "/users/v1/login" in paths else None)
        if detected is None:
            raise ValueError("Unsupported API: expected VAmPI or the custom API lab.")
        if mode != "auto" and mode != detected:
            raise ValueError(f"Selected {mode}, but this target exposes the {detected} API. Check the target URL.")
        _running["mode"] = detected
        store.log_event("orchestrator", f"Dashboard selected {detected} assessment for {target}")
        if detected == "custom":
            orchestrator.scout.run(target, None)
            result = assess(client, target, should_stop=should_stop,
                            policy_file=LAB_POLICY_FILE if LAB_POLICY_FILE.exists() else None)
            if llm_sample > 0 and not (should_stop and should_stop()):
                candidates = [(f["collection"], f["template"]) for f in result["findings"] if f.get("template")]
                sample_size = min(llm_sample, len(candidates))
                # assess() already finish_round()'d this round from the fast
                # deterministic pass alone -- without this, the assessment
                # chip reads "done" the instant that pass completes, and
                # nothing in the UI shows that `sample_size` real LLM calls
                # are still running in the background afterward.
                store.update_round(result["round"], llm_sample_requested=llm_sample,
                                    llm_sample_size=sample_size, llm_sample_status="running")
                store.log_event("orchestrator", f"Running {sample_size} LLM-sampled cross-check(s) via {model}")
                llm_findings = await run_llm_sample(target, model, candidates, result["round"], llm_sample,
                                                     should_stop=should_stop,
                                                     policy_file=LAB_POLICY_FILE if LAB_POLICY_FILE.exists() else None)
                # "patched" mirrors the deterministic chip: verdict False AND a
                # verified defender patch is in effect, as opposed to a collection
                # that was simply never exploitable. "defended" keeps its broad
                # meaning (any non-exploitable collection); "patched" is a subset.
                llm_summary = {
                    "vulnerable": sum(f["verdict"] is True for f in llm_findings),
                    "patched": sum(f["verdict"] is False and f.get("status") == "patched" for f in llm_findings),
                    "defended": sum(f["verdict"] is False for f in llm_findings),
                    "inconclusive": sum(f["verdict"] is None for f in llm_findings),
                }
                stopped_early = bool(should_stop and should_stop())
                store.update_round(result["round"], llm_sample_status="stopped" if stopped_early else "done",
                                    llm_summary=llm_summary)
                result = {**result, "llm_findings": llm_findings, "llm_summary": llm_summary}
            return result
    prepare_vampi(target)
    store.log_event("orchestrator", f"VAmPI database reset and seeded accounts/books verified for {target}")
    return await orchestrator.run_attacker_round(target, model, should_stop=should_stop)


def _require_lab(client) -> None:
    response = client.get("/openapi.json")
    response.raise_for_status()
    paths = response.json().get("paths", {})
    if "/auth/login" not in paths or "/admin/growth" not in paths:
        raise ValueError("The defender and closed loop only support the custom API lab target.")


async def run_dashboard_defense(target: str):
    with httpx.Client(base_url=target, timeout=30) as client:
        _require_lab(client)
        return await orchestrator.run_defender_round(target, LAB_POLICY_FILE, client)


async def run_dashboard_loop(target: str, model: str, should_stop=None, **config):
    with httpx.Client(base_url=target, timeout=30) as client:
        _require_lab(client)
        result = await orchestrator.run_closed_loop(target, LAB_POLICY_FILE, client, model=model,
                                                    should_stop=should_stop, **config)
    folder = ROOT / "runs" / (datetime.now(ZoneInfo("Asia/Dubai")).strftime("%Y-%m-%d_%H-%M-%S") + "_loop")
    write_loop_report(folder, result)
    store.log_event("orchestrator", f"loop report saved to runs/{folder.name}")
    return result


def _run_round_in_background(target: str, model: str, mode: str = "auto", llm_sample: int = 0, job=None) -> bool:
    with _run_lock:
        if _running["active"]:
            return False
        _cancel_event.clear()
        _running.update(active=True, target=target, model=model, mode=mode, llm_sample=llm_sample,
                         error=None, stopping=False)

    def _worker():
        try:
            asyncio.run(job() if job else run_dashboard_round(target, model, mode, should_stop=_cancel_event.is_set,
                                                              llm_sample=llm_sample))
        except Exception as exc:
            _running["error"] = str(exc)
        finally:
            with _run_lock:
                _running["active"] = False
                _running["stopping"] = False

    threading.Thread(target=_worker, daemon=True).start()
    return True


@app.get("/")
def index():
    html = (Path(__file__).parent / "static" / "index.html").read_text(encoding="utf-8")
    html = (html.replace("__DEFAULT_TARGET__", DEFAULT_TARGET)
                .replace("__DEFAULT_MODEL__", DEFAULT_MODEL)
                .replace("__KNOWN_TARGETS_JSON__", json.dumps(KNOWN_TARGETS)))
    return Response(html, mimetype="text/html")


@app.get("/agents")
def agents_page():
    """A separate page (mint, not purple) for the agentic loop, kept apart from the static-rules dashboard."""
    html = (Path(__file__).parent / "static" / "agents.html").read_text(encoding="utf-8")
    return Response(html, mimetype="text/html")


@app.get("/fonts/<path:name>")
def fonts(name):
    return send_from_directory(Path(__file__).parent / "static" / "fonts", name, max_age=86400)


@app.get("/api/state")
def api_state():
    snap = store.snapshot()
    snap["running"] = dict(_running)
    return jsonify(snap)


@app.get("/api/matcher")
def api_matcher_facts():
    return jsonify(matcher_panel.facts())


@app.post("/api/matcher")
def api_matcher_compare():
    if (request.content_length or 0) > 4 * matcher_panel.MAX_BYTES:  # two files, plus JSON escaping
        return jsonify({"ok": False, "error": "These files are too large. The limit is 2 MB each."}), 413
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify({"ok": False, "error": "Expected a JSON object"}), 400
    try:
        result = matcher_panel.example() if body.get("example") is True else matcher_panel.compare(body.get("old"), body.get("new"))
    except matcher_panel.PanelError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    return jsonify({"ok": True, **result})


versions_lock = threading.Lock()


@app.post("/api/versions")
def api_versions():
    """Run the version loop on the built-in practice shop. It runs inside this process and touches nothing else."""
    body = request.get_json(silent=True)
    if not isinstance(body, dict) or body.get("matcher") not in ("none", "rules", "trained"):
        return jsonify({"ok": False, "error": "Choose a Matcher setting"}), 400
    if not versions_lock.acquire(blocking=False):
        return jsonify({"ok": False, "error": "The practice shop is already running. Wait for it to finish."}), 409
    try:
        with tempfile.TemporaryDirectory() as folder:
            run_versions.run(run_versions.practice_targets, body["matcher"], Path(folder) / "run", lambda text: None)
            saved = json.loads((Path(folder) / "run" / "summary.json").read_text())
    except (TargetError, SpecError, OSError, ValueError) as exc:
        return jsonify({"ok": False, "error": f"The run stopped: {exc}"}), 500
    finally:
        versions_lock.release()
    return jsonify({"ok": True, "matcher": saved["matcher"], "versions": saved["versions"]})


# The agentic run streams its progress so the page can show which agent is live. It runs in a
# background thread; the page polls /api/agents/progress. One run at a time (versions_lock).
_agents_lock = threading.Lock()
_agents_run = {"active": False, "target": None, "mode": None, "stage": None,
               "events": [], "result": None, "error": None, "done": False}


def _emit(stage, text):
    with _agents_lock:
        if stage:
            _agents_run["stage"] = stage
        _agents_run["events"].append({"stage": stage or _agents_run["stage"], "text": text})
        _agents_run["events"] = _agents_run["events"][-40:]


def _wrap_agents(agents):
    """Make each proposer announce itself as the loop calls it, so the diagram shows the live
    stage. This shadows the instance method only; evolve/ and the agent classes are untouched."""
    def tag(obj, method, stage, label):
        orig = getattr(obj, method)

        def wrapped(*a, **k):
            first = a[0] if a else None
            where = getattr(first, "key", "") or (first.get("operation", "") if isinstance(first, dict)
                                                  else first if isinstance(first, str) else "")
            _emit(stage, f"{label}{(' · ' + where) if where else ''}")
            return orig(*a, **k)
        setattr(obj, method, wrapped)

    tag(agents.mapper, "match", "mapper", "Mapper links the new fields to resources")
    tag(agents.attacker, "links", "attacker", "Attacker proposes a cross-user request")
    tag(agents.defender, "propose", "defender", "Defender proposes a guard rule")
    tag(agents.bypass, "propose", "bypass", "Bypass hunter looks for another route")
    return agents


def _agentic_say(text):
    low = text.lower()
    stage = ("reading" if "reading" in low else
             "verify" if ("broken" in low or "repair" in low or "no safe" in low) else None)
    _emit(stage, text)


def _agentic_worker(name, mode):
    try:
        agents = _wrap_agents(run_versions.build_agents()[1]) if mode == "agents" else None
        matcher = "agent" if mode == "agents" else "rules"
        with tempfile.TemporaryDirectory() as folder:
            run_versions.run(lambda log: agentic_targets.make(name, log), matcher,
                             Path(folder) / "run", _agentic_say, agents=agents)
            saved = json.loads((Path(folder) / "run" / "summary.json").read_text())
        with _agents_lock:
            _agents_run["result"] = {"matcher": saved["matcher"], "versions": saved["versions"], "target": name}
    except (TargetError, SpecError, ModelError, OSError, ValueError) as exc:
        with _agents_lock:
            _agents_run["error"] = str(exc)
    except Exception as exc:  # a live target can fail in ways the loop does not model; surface it, don't hang
        with _agents_lock:
            _agents_run["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        with _agents_lock:
            _agents_run.update(active=False, stage="done", done=True)
        versions_lock.release()


@app.get("/api/agents/targets")
def api_agents_targets():
    """The targets the agentic loop can run against, and whether each is reachable right now."""
    out = []
    for name in agentic_targets.names():
        t = agentic_targets.TARGETS[name]
        out.append({"name": name, "label": t["label"], "blurb": t["blurb"],
                    "needs_container": t["needs_container"], "reachable": agentic_targets.reachable(name),
                    "start": t.get("start")})
    return jsonify({"targets": out})


@app.get("/api/agents/progress")
def api_agents_progress():
    with _agents_lock:
        return jsonify({k: _agents_run[k] for k in
                        ("active", "target", "mode", "stage", "events", "result", "error", "done")})


@app.post("/api/agents")
def api_agents():
    """Start the agentic loop against a chosen target, in the background. The page polls
    /api/agents/progress to drive the diagram and show the result. mode 'rules' runs the same
    loop with the no-model baseline, for the side-by-side comparison."""
    body = request.get_json(silent=True) or {}
    name = body.get("target", "practice")
    mode = body.get("mode", "agents")
    if name not in agentic_targets.names():
        return jsonify({"ok": False, "error": "Unknown target"}), 400
    if mode not in ("agents", "rules"):
        return jsonify({"ok": False, "error": "mode must be agents or rules"}), 400
    if not agentic_targets.reachable(name):
        t = agentic_targets.TARGETS[name]
        return jsonify({"ok": False, "error": f"{t['label']} is not reachable at {t['url']}. "
                        f"Start it, then try again:  {t.get('start', '')}"}), 503
    if not versions_lock.acquire(blocking=False):
        return jsonify({"ok": False, "error": "A run is already in progress. Wait for it to finish."}), 409
    with _agents_lock:
        _agents_run.update(active=True, target=name, mode=mode, stage="reading",
                           events=[], result=None, error=None, done=False)
    threading.Thread(target=_agentic_worker, args=(name, mode), daemon=True).start()
    return jsonify({"ok": True, "target": name, "mode": mode})


@app.post("/api/run")
def api_run():
    body = request.get_json(silent=True)
    if body is None:
        body = {}
    if not isinstance(body, dict):
        return jsonify({"ok": False, "error": "Expected a JSON object"}), 400
    model = body.get("model", DEFAULT_MODEL)
    mode = body.get("mode", "auto")
    llm_sample = body.get("llm_sample", 0)
    if not isinstance(model, str) or mode not in ("auto", "vampi", "custom"):
        return jsonify({"ok": False, "error": "Invalid target, model or assessment type"}), 400
    if not isinstance(llm_sample, int) or isinstance(llm_sample, bool) or not 0 <= llm_sample <= MAX_LLM_SAMPLE:
        return jsonify({"ok": False, "error": f"llm_sample must be an integer from 0 to {MAX_LLM_SAMPLE}"}), 400
    target = _valid_target(body.get("target", DEFAULT_TARGET))
    if target is None:
        return jsonify({"ok": False, "error": "Enter a valid HTTP or HTTPS target URL"}), 400
    if not _run_round_in_background(target, model, mode, llm_sample):
        return jsonify({"ok": False, "error": "a round is already running"}), 409
    return jsonify({"ok": True, "target": target, "model": model, "mode": mode, "llm_sample": llm_sample})


@app.post("/api/defend")
def api_defend():
    body = request.get_json(silent=True) or {}
    target = _valid_target(body.get("target", DEFAULT_TARGET)) if isinstance(body, dict) else None
    if target is None:
        return jsonify({"ok": False, "error": "Enter a valid HTTP or HTTPS target URL"}), 400
    if not _run_round_in_background(target, DEFAULT_MODEL, "defend", job=lambda: run_dashboard_defense(target)):
        return jsonify({"ok": False, "error": "a run is already in progress"}), 409
    return jsonify({"ok": True, "target": target})


@app.post("/api/loop")
def api_loop():
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify({"ok": False, "error": "Expected a JSON object"}), 400
    target = _valid_target(body.get("target", DEFAULT_TARGET))
    if target is None:
        return jsonify({"ok": False, "error": "Enter a valid HTTP or HTTPS target URL"}), 400
    model = body.get("model", DEFAULT_MODEL)
    if not isinstance(model, str):
        return jsonify({"ok": False, "error": "Invalid model"}), 400
    config = {}
    for key, (low, high) in LOOP_LIMITS.items():
        value = body.get(key, low if key != "rounds" else 3)
        if not isinstance(value, int) or isinstance(value, bool) or not low <= value <= high:
            return jsonify({"ok": False, "error": f"{key} must be an integer from {low} to {high}"}), 400
        config[key] = value
    delay = body.get("phase_delay", 1.0)
    if not isinstance(delay, (int, float)) or isinstance(delay, bool) or not 0 <= delay <= 5:
        return jsonify({"ok": False, "error": "phase_delay must be between 0 and 5 seconds"}), 400
    seed = body.get("seed")
    if seed is not None and (not isinstance(seed, int) or isinstance(seed, bool)):
        return jsonify({"ok": False, "error": "seed must be an integer"}), 400
    job = lambda: run_dashboard_loop(target, model, should_stop=_cancel_event.is_set, phase_delay=float(delay),
                                     seed=seed, **config)
    if not _run_round_in_background(target, model, "loop", config["llm_sample"], job=job):
        return jsonify({"ok": False, "error": "a run is already in progress"}), 409
    return jsonify({"ok": True, "target": target, **config})


@app.post("/api/stop")
def api_stop():
    with _run_lock:
        if not _running["active"]:
            return jsonify({"ok": False, "error": "no round is running"}), 409
        if _running["stopping"]:
            return jsonify({"ok": False, "error": "stop already requested"}), 409
        _running["stopping"] = True
    _cancel_event.set()
    store.log_event("orchestrator", "stop requested from dashboard; finishing the in-flight module/collection")
    return jsonify({"ok": True})


@app.get("/api/lab-growth")
def api_lab_growth_get():
    """Proxy to the custom API lab's own /admin/growth, so the dashboard's
    browser never needs direct/CORS access to the lab -- it only ever talks
    to this backend, same as every other panel."""
    target = _valid_target(request.args.get("target", ""))
    if target is None:
        return jsonify({"ok": False, "error": "Enter a valid HTTP or HTTPS target URL"}), 400
    try:
        with httpx.Client(timeout=10) as client:
            response = client.get(f"{target}/admin/growth")
    except httpx.HTTPError as exc:
        return jsonify({"ok": False, "error": f"Could not reach {target}: {exc}"}), 502
    if response.status_code == 404:
        return jsonify({"ok": False, "error": "This target has no growth controls (not the custom API lab?)"}), 404
    if response.is_error:
        return jsonify({"ok": False, "error": response.text[:300]}), response.status_code
    return jsonify({"ok": True, **response.json()})


@app.post("/api/lab-growth")
def api_lab_growth_set():
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify({"ok": False, "error": "Expected a JSON object"}), 400
    target = _valid_target(body.get("target"))
    if target is None:
        return jsonify({"ok": False, "error": "Enter a valid HTTP or HTTPS target URL"}), 400
    updates = {k: v for k, v in body.items() if k != "target"}
    try:
        with httpx.Client(timeout=10) as client:
            response = client.post(f"{target}/admin/growth", json=updates)
    except httpx.HTTPError as exc:
        return jsonify({"ok": False, "error": f"Could not reach {target}: {exc}"}), 502
    if response.status_code == 404:
        return jsonify({"ok": False, "error": "This target has no growth controls (not the custom API lab?)"}), 404
    if response.is_error:
        detail = response.text[:300]
        try:
            detail = response.json().get("detail", detail)
        except ValueError:
            pass
        return jsonify({"ok": False, "error": detail}), response.status_code
    return jsonify({"ok": True, **response.json()})


@app.post("/api/lab-grow")
def api_lab_grow():
    """Proxy to the custom API lab's /admin/grow: grow the lab on demand up to
    its configured max (or by an explicit count), instead of waiting on the
    timer. Lets the lab default to no automatic growth and still be grown
    deliberately from the dashboard. Refused while an assessment is running,
    same as reset, so the surface doesn't move mid-assessment."""
    body = request.get_json(silent=True) or {}
    if not isinstance(body, dict):
        return jsonify({"ok": False, "error": "Expected a JSON object"}), 400
    target = _valid_target(body.get("target"))
    if target is None:
        return jsonify({"ok": False, "error": "Enter a valid HTTP or HTTPS target URL"}), 400
    payload = {}
    if body.get("count") is not None:
        payload["count"] = body["count"]
    with _run_lock:
        if _running["active"]:
            return jsonify({"ok": False, "error": "an assessment is currently running"}), 409
    try:
        with httpx.Client(timeout=30) as client:
            response = client.post(f"{target}/admin/grow", json=payload)
    except httpx.HTTPError as exc:
        return jsonify({"ok": False, "error": f"Could not reach {target}: {exc}"}), 502
    if response.status_code == 404:
        return jsonify({"ok": False, "error": "This target has no grow endpoint (not the custom API lab?)"}), 404
    if response.is_error:
        detail = response.text[:300]
        try:
            detail = response.json().get("detail", detail)
        except ValueError:
            pass
        return jsonify({"ok": False, "error": detail}), response.status_code
    return jsonify({"ok": True, **response.json()})


@app.post("/api/lab-reset")
def api_lab_reset():
    """Proxy to the custom API lab's /admin/reset: clears every collection
    and reseeds to its configured initial count, in place -- no scenario
    volume deletion or container restart needed. See lab/app.py's
    Scenario.reset() for exactly what is and isn't touched (notably: never
    the policy file, which isn't reachable from here)."""
    body = request.get_json(silent=True) or {}
    if not isinstance(body, dict):
        return jsonify({"ok": False, "error": "Expected a JSON object"}), 400
    target = _valid_target(body.get("target"))
    if target is None:
        return jsonify({"ok": False, "error": "Enter a valid HTTP or HTTPS target URL"}), 400
    with _run_lock:
        if _running["active"]:
            return jsonify({"ok": False, "error": "an assessment is currently running"}), 409
    try:
        with httpx.Client(timeout=10) as client:
            response = client.post(f"{target}/admin/reset")
    except httpx.HTTPError as exc:
        return jsonify({"ok": False, "error": f"Could not reach {target}: {exc}"}), 502
    if response.status_code == 404:
        return jsonify({"ok": False, "error": "This target has no reset endpoint (not the custom API lab?)"}), 404
    if response.is_error:
        detail = response.text[:300]
        try:
            detail = response.json().get("detail", detail)
        except ValueError:
            pass
        return jsonify({"ok": False, "error": detail}), response.status_code
    cleared = False
    if body.get("clear_policy") is True:
        # Collections are renumbered from 1, so stale entries would silently pre-patch the new ones.
        import fcntl
        from core.lab_policy import write_policy
        LAB_POLICY_FILE.parent.mkdir(parents=True, exist_ok=True)
        with LAB_POLICY_FILE.with_suffix(".lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            try:
                write_policy(LAB_POLICY_FILE, {"version": 1, "collections": {}})
            finally:
                fcntl.flock(lock, fcntl.LOCK_UN)
        cleared = True
        store.log_event("orchestrator", "lab reset to 0 and its applied fixes cleared")
    return jsonify({"ok": True, **response.json(), "policy_cleared": cleared})


@app.post("/api/reset")
def api_reset():
    with _run_lock:
        if _running["active"]:
            return jsonify({"ok": False, "error": "a round is currently running"}), 409
    store.reset_all()
    return jsonify({"ok": True})


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--host", default=os.environ.get("HOST", "127.0.0.1"),
                     help="Bind address. The Docker image overrides this to 0.0.0.0 so the published port reaches the container.")
    args = ap.parse_args()
    print(f"attacker-agent dashboard: http://localhost:{args.port}")
    app.run(host=args.host, port=args.port, debug=False)


if __name__ == "__main__":
    main()
