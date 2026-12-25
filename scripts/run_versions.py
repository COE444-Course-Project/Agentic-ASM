"""Follow an API through its versions: find new endpoints, attack them, repair them with the guard, re-check old repairs.

  python scripts/run_versions.py                                   # the practice shop, versions 1 to 5
  python scripts/run_versions.py --matcher trained                 # the same with the trained model, to compare
  python scripts/run_versions.py --fixture research/devlab/vampi.json --url http://localhost:5002
  python scripts/run_versions.py --serve 9000                      # afterwards, keep the repaired practice shop running

Only run it against an API you are allowed to attack: it reads, changes and resets data there.
"""
from __future__ import annotations

import argparse
from dataclasses import asdict
from datetime import datetime
import hashlib
import json
import logging
from pathlib import Path
import subprocess
import time

import httpx
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # so the project folders can be imported

from evolve.guard import Guard
from evolve.matching.hybrid import RulesThen
from evolve.matching.rules import RuleMatcher
from evolve.spec_index import SpecError
from evolve.target import Target, TargetError
from evolve.version_loop import VersionLoop, VersionResult
from scripts.attack_proposer import ModelError

ROOT = Path(__file__).resolve().parent.parent
PRACTICE = ROOT / "research" / "devlab" / "fixture.json"


def practice_targets(log):
    from research.devlab.app import LATEST, create_app
    for version in range(1, LATEST + 1):
        client = httpx.Client(transport=httpx.WSGITransport(create_app(version)), base_url="http://practice-shop")
        yield Target(json.loads(PRACTICE.read_text()), client, log)


def real_targets(fixture: Path, urls: list[str], log):
    for url in urls:
        yield Target(json.loads(Path(fixture).read_text()), httpx.Client(base_url=url, timeout=20), log)


def choose_matcher(name: str):
    """(matcher, what was really used). Falls back to the rules when the trained model is not on this computer."""
    if name == "none":
        return None, "none"
    if name == "trained":
        from gui.matcher_panel import trained_matcher
        learned, note = trained_matcher()
        if learned:
            learned.threshold = 0.0  # the loop limits guesses per endpoint instead, as the matcher gate does
            return RulesThen(RuleMatcher(), learned), f"rules, then trained ({learned.model['version']})"
        return RuleMatcher(), f"rules only. {note}"
    if name == "agent":
        from evolve.agents.attacker import AgentMatcher
        from scripts.attack_proposer import LocalModel, ModelProposer
        model = LocalModel()
        model.check()
        return AgentMatcher(ModelProposer(model)), f"agent attacker, local model {model.name}"
    return RuleMatcher(), "rules"


def build_agents(model=None):
    """The four model-driven agents, each verified by the loop's deterministic checks. Raises ModelError without a model."""
    from evolve.agents.attacker import AgentAttacker, AgentMatcher
    from evolve.agents.bundle import Agents
    from scripts.attack_proposer import LocalModel, ModelProposer, RouteModelProposer, RuleModelProposer
    model = model or LocalModel()
    model.check()
    mapper = AgentMatcher(ModelProposer(model, "mapper"))
    agents = Agents(mapper=mapper, attacker=AgentAttacker(ModelProposer(model, "attacker")),
                    defender=RuleModelProposer(model), bypass=RouteModelProposer(model), model=model)
    return mapper, agents, f"four agents, local model {model.name}"


def run(targets, matcher_name: str, folder: Path, say, agents=None, remember=True) -> tuple[list[VersionResult], VersionLoop]:
    """Run the loop and save everything needed to check it later. remember=False starts from nothing in every version."""
    start = time.monotonic()
    if agents is not None:
        matcher, used, model = agents.mapper, "four agents", agents.model
    else:
        matcher, used = choose_matcher(matcher_name)
        model = matcher.proposer.model if matcher_name == "agent" else None
    folder.mkdir(parents=True)
    if model:
        def save_question(entry):
            with (folder / "model.jsonl").open("a", encoding="utf-8") as questions:
                questions.write(json.dumps(entry) + "\n")
        model.log = save_question
    def new_loop():
        return VersionLoop(folder / "rules.json", matcher, say, agents=agents)
    loop = new_loop()
    specs, name, results = [], "", []
    with (folder / "requests.jsonl").open("w", encoding="utf-8") as record:
        for target in targets(lambda entry: record.write(json.dumps(entry) + "\n")):
            name = target.name
            if results and not remember:
                loop = new_loop()
            results.append(loop.version(target))
            specs.append(hashlib.sha256(json.dumps(target.spec(), sort_keys=True).encode()).hexdigest())
    try:
        commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    except OSError:  # git is not installed here, for example in the Docker image
        commit = ""
    used_model = model.record() if model else None
    (folder / "summary.json").write_text(json.dumps({
        "target": name, "matcher": used, "model": used_model, "seconds": round(time.monotonic() - start, 2), "code_commit": commit, "spec_sha256": specs,
        "versions": [asdict(r) for r in results]}, indent=2))
    (folder / "SUMMARY.md").write_text(summary(name, used, results, used_model))
    return results, loop


BEFORE = {"": "", "safe": " (an earlier version refused this)", "found": " (known, never repaired)",
          "repaired": " (old repair broke)"}
SHOWN = " (this person's lists also show the object, so check that it is not shared on purpose)"


def model_lines(model: dict | None) -> list[str]:
    if not model:
        return []
    def setting(key):
        return "model default" if model[key] is None else model[key]
    lines = [f"Model: {model['name']} (build {model['digest'][:12] or 'unknown'}), temperature {setting('temperature')}, seed {setting('seed')}",
             "", "| Agent | Questions | Unusable replies | Unusable suggestions | Tokens in | Tokens out |", "|---|---|---|---|---|---|"]
    return lines + [f"| {agent} | {u['calls']} | {u['bad_replies']} | {u['bad_items']} | {u['input_tokens']} | {u['output_tokens']} |"
                    for agent, u in model["agents"].items()] + [""]


def summary(name: str, matcher: str, results: list[VersionResult], model: dict | None = None) -> str:
    lines = [f"# {name}: {len(results)} version{'s' if len(results) != 1 else ''}", "", f"Matcher: {matcher}", "", *model_lines(model),
             "| Version | New endpoints | New flaws | Repaired | Old repairs still holding | Made again | Normal use served | Requests |",
             "|---|---|---|---|---|---|---|---|"]
    for r in results:
        lost = f" ({r.old_repairs_leaking} leaking)" if r.old_repairs_leaking else ""
        lines.append(f"| {r.version} | {len(r.new)} | {len(r.new_flaws)} | {sum(f.repaired for f in r.new_flaws)} | "
                     f"{r.old_repairs_held} of {r.old_repairs}{lost} | {sum(f.repaired for f in r.findings if f.before == 'repaired')} | {r.normal_use_served} of {r.normal_use_tried} | {r.requests} |")
    lines += ["", "| Version | Broken endpoint | What happened | Found by | Repair |", "|---|---|---|---|---|"]
    lines += [f"| {r.version} | `{f.operation}` | {f.reason}{BEFORE[f.before]}{SHOWN if f.listed else ''} | {f.trigger} | {f.rule or '**none found**'} |"
              for r in results for f in r.findings]
    unclear = [(r.version, key, why) for r in results for key, why in r.unclear.items()]
    if unclear:
        lines += ["", "Not decided, so not counted as safe:", ""] + [f"- version {v}, `{key}`: {why}" for v, key, why in unclear]
    skipped = [f"`{key}`" for r in results for key in r.not_tried]
    if skipped:
        lines += ["", f"Not attacked, because no person's object was seen for them or the fixture says they are shared: {', '.join(dict.fromkeys(skipped))}"]
    return "\n".join(lines) + "\n"


def new_folder(label: str) -> Path:
    return ROOT / "runs" / f"{datetime.now():%Y-%m-%d_%H-%M-%S}_versions-{label}"


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--matcher", choices=("none", "rules", "trained", "agent"),
                        help="default: rules. trained adds our text model; agent asks a local language model. Both are experimental")
    parser.add_argument("--fixture", type=Path, help="who can sign in to your API, and how. See research/devlab/fixture.json")
    parser.add_argument("--url", action="append", default=[], help="one address per version, oldest first")
    parser.add_argument("--serve", type=int, metavar="PORT", help="keep the guard running in front of the last version")
    parser.add_argument("--agents", action="store_true",
                        help="run the full agentic loop: a local model proposes at every step, the checks verify")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if bool(args.fixture) != bool(args.url):
        parser.error("--fixture and --url go together")
    if args.agents and args.matcher:
        parser.error("--agents brings its own mapper, so --matcher would be ignored")
    logging.getLogger("werkzeug").setLevel(logging.ERROR)
    label = "agents" if args.agents else ("practice" if not args.fixture else args.fixture.stem)
    folder = args.output or new_folder(label)
    targets = (lambda log: real_targets(args.fixture, args.url, log)) if args.fixture else practice_targets
    try:
        agents = build_agents()[1] if args.agents else None
        _, loop = run(targets, args.matcher or "rules", folder, lambda text: print(text, flush=True), agents=agents)
    except (TargetError, SpecError, ModelError, OSError, ValueError) as exc:
        raise SystemExit(f"Stopped: {exc}")
    print(f"\n{(folder / 'SUMMARY.md').read_text()}\nSaved in {folder}")
    if args.serve:
        from werkzeug.serving import make_server
        loop.target.log = lambda entry: None
        print(f"The guard is running at http://127.0.0.1:{args.serve}. Press Ctrl+C to stop.", flush=True)
        guard = Guard(loop.target, loop.explorer.operations.values(), loop.rules)
        make_server("127.0.0.1", args.serve, guard, threaded=True).serve_forever()


if __name__ == "__main__":
    main()
