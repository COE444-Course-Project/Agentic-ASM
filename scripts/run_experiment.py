"""Repeat an experiment and report averages with 95% confidence intervals.

  python scripts/run_experiment.py --systems rules,retest --runs 10 --output ~/results/practice
  MODEL_TIMEOUT=600 python scripts/run_experiment.py --systems rules,agents --runs 10 --output ~/results/agents

Systems:
  rules    the version loop with the simple matcher
  none     the same without a matcher
  trained  the rules, then the trained matcher
  agents   the four model-driven agents (needs Ollama)
  retest   the simple baseline: the rules again, but every version is tested and repaired from nothing

Run the same command again to carry on after an interruption, or with a higher --runs to add more. Finished runs are
kept, a run that stopped halfway is set aside, and runs made with other code or another model are refused.
Only run it against an API you are allowed to attack: it reads, changes and resets data there.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import logging
from math import sqrt
from pathlib import Path
from statistics import mean, stdev
import subprocess
import sys

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))  # so the project folders can be imported

from evolve.spec_index import SpecError
from evolve.target import TargetError
from scripts import agentic_targets, run_versions
from scripts.attack_proposer import SEED, LocalModel, ModelError

SYSTEMS = ("rules", "none", "trained", "agents", "retest")
# Two-sided 95% points of Student's t for 1 to 30 degrees of freedom; beyond that the last one is slightly too wide.
T95 = (12.706, 4.303, 3.182, 2.776, 2.571, 2.447, 2.365, 2.306, 2.262, 2.228, 2.201, 2.179, 2.160, 2.145, 2.131, 2.120, 2.110,
       2.101, 2.093, 2.086, 2.080, 2.074, 2.069, 2.064, 2.060, 2.056, 2.052, 2.048, 2.045, 2.042)
MEASURES = {
    "found": "Flaws found", "ever_repaired": "Repaired at least once", "repairs_working_at_end": "Working repairs after the last version",
    "old_repairs_held": "Old repairs that held, all versions", "broken_repairs_made_again": "Broken repairs made again",
    "normal_reads_denied": "Normal reads wrongly denied, all versions", "requests": "Requests", "seconds": "Seconds",
    "questions": "Questions to the model", "bad_replies": "Unusable replies and suggestions", "tokens": "Tokens in and out"}


class ExperimentError(ValueError):
    pass


def code_state() -> str:
    """The commit, plus a mark for any change to a tracked file that is not in it."""
    def git(*args):
        return subprocess.run(["git", *args], cwd=ROOT, capture_output=True).stdout
    try:
        changes = git("diff", "HEAD")
        return git("rev-parse", "HEAD").decode().strip() + (f"+{hashlib.sha256(changes).hexdigest()[:12]}" if changes else "")
    except OSError:
        return "unknown"


def measures(saved: dict) -> dict[str, float]:
    """The numbers of one run. An endpoint counts once, in however many versions it was found."""
    versions = saved["versions"]
    findings = [f for v in versions for f in v["findings"]]
    # A repair that stops holding always comes back as a finding, so the last finding tells how an endpoint ended.
    last = {f["operation"]: f["rule"] for f in findings}
    agents = ((saved.get("model") or {}).get("agents") or {}).values()
    return {
        "found": len(last), "ever_repaired": len({f["operation"] for f in findings if f["rule"]}),
        "repairs_working_at_end": sum(bool(rule) for rule in last.values()),
        "old_repairs_held": sum(v["old_repairs_held"] for v in versions),
        "broken_repairs_made_again": sum(bool(f["rule"]) for f in findings if f["before"] == "repaired"),
        "normal_reads_denied": sum(v["normal_use_tried"] - v["normal_use_served"] for v in versions),
        "requests": sum(v["requests"] for v in versions), "seconds": saved["seconds"],
        "questions": sum(a["calls"] for a in agents), "bad_replies": sum(a["bad_replies"] + a["bad_items"] for a in agents),
        "tokens": sum(a["input_tokens"] + a["output_tokens"] for a in agents)}


def interval(values: list[float]) -> dict:
    """The mean and its 95% confidence interval (Student's t). One run has no interval."""
    middle, half = mean(values), None
    if len(values) > 1:
        half = T95[min(len(values) - 1, len(T95)) - 1] * stdev(values) / sqrt(len(values))
    return {"mean": middle, "low": None if half is None else middle - half, "high": None if half is None else middle + half,
            "smallest": min(values), "largest": max(values), "values": values}


def shown(got: dict) -> str:
    def number(value):
        return f"{value:.0f}" if value == int(value) or abs(value) >= 100 else f"{value:.1f}"
    if got["low"] is None:
        return f"{number(got['mean'])} (one run)"
    if got["smallest"] == got["largest"]:
        return f"{number(got['mean'])} (same in every run)"
    return f"{number(got['mean'])} ({number(got['low'])} to {number(got['high'])})"


def _write(path: Path, data) -> None:
    """All or nothing, so a file that exists is complete."""
    temporary = path.with_suffix(".new")
    temporary.write_text(json.dumps(data, indent=2))
    temporary.replace(path)


def _same_conditions(folder: Path, now: dict) -> None:
    """Remember what this experiment is made with, and refuse to add runs made with anything else."""
    path = folder / "experiment.json"
    before = json.loads(path.read_text()) if path.exists() else {}
    for part, value in now.items():
        if before.get(part) not in (None, value):
            raise ExperimentError(f"this folder holds runs with another {part} ({before[part]}, now {value}). Use a new --output")
    _write(path, {**before, **now})


def _set_aside(run: Path) -> None:
    number = 1
    while (aside := run.with_name(f"{run.name}.stopped-{number}")).exists():
        number += 1
    run.rename(aside)


def one_run(target: str, system: str, folder: Path, say, model=None) -> dict:
    agents = run_versions.build_agents(model)[1] if system == "agents" else None
    matcher = system if system in ("none", "trained") else "rules"
    with folder.with_suffix(".log").open("w", encoding="utf-8") as log:
        def step(text):
            print(text, file=log, flush=True)
            if text.startswith("Version"):
                say(f"    {text}")
        run_versions.run(lambda record: agentic_targets.make(target, record), matcher, folder, step, agents=agents,
                         remember=system != "retest")
    saved = json.loads((folder / "summary.json").read_text())
    if system == "trained" and "rules only" in saved["matcher"]:
        raise ExperimentError(f"the trained matcher is not available: {saved['matcher']}")
    return saved


def experiment(folder: Path, target: str, systems: list[str], runs: int, say, model=LocalModel, seed: int | None = SEED) -> dict:
    """model(seed=...) makes a fresh model for one run, so its counts start at zero."""
    folder.mkdir(parents=True, exist_ok=True)
    conditions = {"target": target, "code": code_state()}
    if "agents" in systems:
        used = model(seed=seed)
        used.check()
        conditions["model"] = {k: v for k, v in used.record().items() if k != "agents"}
    _same_conditions(folder, conditions)
    for number in range(1, runs + 1):  # take turns, so a stop leaves every system with about as many runs
        for system in systems:
            run = folder / system / f"run-{number:02d}"
            if (run / "run.json").exists():
                continue
            if run.exists():
                _set_aside(run)
            run.parent.mkdir(exist_ok=True)
            say(f"{system}, run {number} of {runs}")
            # With one fixed seed every run would be the same run, so each gets the next one.
            saved = one_run(target, system, run, say, model(seed=None if seed is None else seed + number - 1) if system == "agents" else None)
            _write(run / "run.json", measures(saved))
            report(folder)
    return report(folder)


def report(folder: Path) -> dict:
    result = {}
    for system in SYSTEMS:
        done = [json.loads(path.read_text()) for path in sorted((folder / system).glob("run-*/run.json"))]
        if done:
            result[system] = {"runs": len(done), **{name: interval([run[name] for run in done]) for name in MEASURES}}
    made = json.loads((folder / "experiment.json").read_text())
    _write(folder / "results.json", {"made_with": made, "systems": result})
    lines = [f"# {agentic_targets.TARGETS[made['target']]['label']}: {', '.join(result)}", "", f"Code: {made['code']}"]
    if made.get("model"):
        m = made["model"]
        lines += ["", f"Model: {m['name']} (build {m['digest'][:12]}), temperature {m['temperature']}, first seed {m['seed']}. "
                  "None means the model's own default."]
    lines += ["", "Average per run, with the 95% confidence interval.", "", "| | " + " | ".join(result) + " |", "|---" * (len(result) + 1) + "|",
              "| Runs | " + " | ".join(str(got["runs"]) for got in result.values()) + " |"]
    lines += [f"| {label} | " + " | ".join(shown(got[name]) for got in result.values()) + " |" for name, label in MEASURES.items()]
    lines += ["", "- `retest` starts from nothing in every version, so it has no old repairs to hold or make again.",
              "- Normal use is checked with reads only.", "- An interval says how much runs differ, not whether the target is realistic.", ""]
    (folder / "RESULTS.md").write_text("\n".join(lines))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--systems", default="rules,retest", help="separated by commas (default %(default)s)")
    parser.add_argument("--target", choices=agentic_targets.names(), default="practice")
    parser.add_argument("--runs", type=int, default=10)
    parser.add_argument("--output", type=Path, required=True, help="a new folder, or one to carry on with")
    args = parser.parse_args()
    systems = list(dict.fromkeys(s.strip() for s in args.systems.split(",")))
    if unknown := [s for s in systems if s not in SYSTEMS]:
        parser.error(f"unknown system: {', '.join(unknown)}. Choose from {', '.join(SYSTEMS)}")
    if args.runs < 1:
        parser.error("--runs must be at least 1")
    if not agentic_targets.reachable(args.target):
        parser.error(f"{args.target} is not running. Start it with: {agentic_targets.TARGETS[args.target].get('start')}")
    logging.getLogger("werkzeug").setLevel(logging.ERROR)
    folder = args.output.expanduser()
    try:
        experiment(folder, args.target, systems, args.runs, lambda text: print(text, flush=True))
    except KeyboardInterrupt:
        raise SystemExit("\nStopped. Run the same command again to carry on.")
    except (TargetError, SpecError, ModelError, OSError, ValueError) as exc:
        raise SystemExit(f"Stopped: {exc}\nFinished runs are kept. Run the same command again to carry on.")
    print(f"\n{(folder / 'RESULTS.md').read_text()}\nSaved in {folder}")


if __name__ == "__main__":
    main()
