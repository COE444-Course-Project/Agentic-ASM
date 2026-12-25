# Agentic ASM — running the agentic loop, and what's left to do

Branch `dynamic-agents`, December 2026. This is the up-to-date companion to [`HANDOFF.md`](../HANDOFF.md):
it covers the four model-driven agents, the four targets, the `/agents` page, and the open work.
Read `HANDOFF.md` first for the idea and the version-loop; read this for *how to run it today* and *what to do next*.

---

## Part 1 — What your friends need to get it running

**Short answer: nothing extra to send.** Everything is on the pushed `dynamic-agents` branch, including the
trained Matcher model (`research/models/`). The only local files not in git are junk nobody needs
(`logo.jpeg`, `runs/`, `.claude/`). Your teammates install Ollama and Docker on their own machines — those
can't be sent.

### 1. The code

```bash
git clone https://github.com/COE444-Course-Project/Agentic-ASM.git
cd Agentic-ASM
git switch dynamic-agents
```

### 2. Python

Python **3.13**. Make a virtual environment and install the runtime dependencies:

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

`requirements-ml.txt` is only needed if someone retrains the Matcher model; it is not needed to run the loop.

### 3. Ollama — only for "Four agents" mode

The four agents ask a **local language model** at every step. Install [Ollama](https://ollama.com) and pull the model:

```bash
ollama pull qwen2.5
```

The runner reads the model name from `MODEL` (default `qwen2.5`). There is no fallback, because agents are compared
with the rules: if Ollama is off, the model is missing or a reply takes longer than `MODEL_TIMEOUT` seconds (default 120),
the run stops and says why. A reply the agents cannot use is counted as a failed suggestion and the run goes on.
`MODEL_TEMPERATURE` and `MODEL_SEED` are optional. Each run saves the model, its build, these settings and the counts
in `summary.json` and `SUMMARY.md`.
The **Rules baseline** mode needs no model at all.

### 4. Docker — only for the real targets

The built-in practice shop runs in-process and needs no Docker. The three real targets each run as a container:

```bash
LAB_INITIAL_COLLECTIONS=15 LAB_GROWTH_SECONDS=0 docker compose -f compose.lab.yml up -d growing-api
```
```bash
docker compose up -d vampi-vulnerable vampi-secure
```
```bash
docker run -d --name memos-probe -p 5230:5230 neosmemo/memos:0.8.3
```

Ports: growing lab `8000`, VAmPI vulnerable `5002` / secure `5001`, Memos `5230`. The GUI shows "— not running"
next to any target whose container is down, with the command to start it.

### 5. Run it

The web page (recommended):

```bash
.venv/bin/python -m gui.server --port 8765
```

Then open **http://localhost:8765/agents**. Pick a **Target** (Practice shop / Growing API lab / VAmPI / Memos),
pick a **Brain** (Four agents / Rules baseline), and press **Run the loop**. The diagram lights up the live agent
as it runs; findings appear underneath.

The same thing from the command line:

```bash
.venv/bin/python scripts/run_versions.py                 # practice shop, rules
.venv/bin/python scripts/run_memos.py --agents           # Memos, four agents (needs the Memos container + Ollama)
```

### 6. Check nothing is broken

```bash
.venv/bin/python -m unittest discover -s tests
```

250 tests should pass. (Two stderr lines — "Policy read failed" and "matcher model could not be loaded" — are
expected messages from tests that exercise those error paths; they are not failures.)

---

## Part 2 — Future work (open problems for others)

This is honest. The system **works as a prototype** and the plumbing is solid, but the research claim is not won yet.
Everything below maps to Dr. Haj Hussein's action list (phases and experiments **E0–E5**).

### 2.1 The weakest part: the agents do not yet beat the rules

This is the single most important open problem. With the local 7B `qwen2.5` model, the four agents **match or
underperform the plain deterministic rules**:

| Target | Rules baseline | Four agents | What it shows |
|---|---|---|---|
| Practice shop | 10 found / 10 repaired | same | no difference |
| VAmPI | 3 found / **3 repaired** | 3 found / **1 repaired** | agents repair *fewer* |
| Memos | 1 found / 0 repaired, ~296 requests | 1 found / 0 repaired, ~426–556 requests | agents cost ~2× for the same result |

So right now the ML is a **cost with no measured benefit**, and on VAmPI it actively hurts repair. The agents also
sometimes propose malformed rules (we had to add a guard so a bad proposal denies instead of crashing the run —
commit `c60a428`). This is a real, publishable *finding* ("the small local defender is weaker than the rules on
re-repair"), but if the paper wants to claim the agents *help*, that has to be shown, not assumed.

**Where to improve first:**
- **Try stronger models** (a larger local model, or an API model) and measure whether the agents then beat the rules.
  This is experiment **E5 (robustness: different models)** and the cheapest way to change the headline result.
- **Ablations (E4):** turn each agent off one at a time and see which, if any, earns its place.

### 2.2 The evidence is anecdotal

Every number above is from a **single** run, and the model is non-deterministic, so two runs differ. There are no
repeated trials, no confidence intervals, and the practice shop is not paper evidence (we wrote it).
The professor's **Phase 3** requires **≥10 runs per experiment**, and **Phase 4** requires confidence intervals,
paired tests, and a pre-stated "falsified if" condition per experiment. None of that exists yet.

### 2.3 Thin fixtures block real repairs

- **Memos** finds a genuine BOLA (`DELETE /api/memo/{memoId}` lets a non-owner delete another user's memo) but
  **cannot repair it**: the fixture (`research/devlab/memos.json`) has no owner-lookup account, so no `owner_of`
  rule can be built. Adding a host/owner "lookup" identity should unblock the repair — a concrete, small task.
- The **growing lab** returned **0 findings** for two reasons, both fixed. The loop's reset emptied the lab, so it
  must now start full and stand still (the command above); otherwise the run stops and says so. And the lab lists ids
  under `/items` while the flaws are under `/documents` and others, so the loop now also tries ids listed under the
  same parent address. It finds 6 of the 8 flaw types. **B4** (a batch read that checks only the first id) and **B6**
  (a share link made by someone else) need new attacks. Checked inside the tests, not yet on the container.
- The **Memos OpenAPI spec is hand-written** (`research/devlab/memos-openapi.json`) because Memos ships none. It
  may be incomplete or wrong; it needs checking against the real API surface.

### 2.4 The agents are single-shot, not multi-turn

Each agent asks the model **once** per decision and the deterministic checks accept or reject it. That is honest
and keeps "the model proposes, plain code decides," but it is not a multi-turn ReAct agent with memory. Making it
iterative is possible future work — but weigh it against 2.1: more agent machinery is not worth it until the agents
are shown to beat the rules at all.

### 2.5 Baselines are missing

The professor's **Phase 2** names baselines to compare against — EvoMaster, RESTler checkers, BACFuzz, a
re-implemented RvB, a no-LLM pipeline, a tuned deny-by-default rule, stored-attack replay, exploit porting, and
bypass search. None are built. Without them there is nothing to compare the loop *to*.

### 2.6 What to do next in tests

In rough priority order:

1. **A statistical run harness: built** (`scripts/run_experiment.py`), but the experiments still have to be run
   (Phase 2 "run harness" + Phase 4 "checks"). One config per experiment; every run
   saves its configuration, target version, code commit and raw results. Then run each target **N ≥ 10** times and
   report found / repaired / wrongly-denied / requests / tokens / time with confidence intervals. This is the
   single most valuable piece of test infrastructure to add, and it is what turns the anecdotes in 2.1 into a result.
2. **Guard fuzz / property tests: done** (`tests/test_model_agents.py`). The crash we just fixed came from the model proposing a malformed rule field.
   The guard must be robust to *any* model output. Add a test that feeds every `Rule` field adversarial values and
   asserts the guard always denies or refuses — never crashes, never forwards an unchecked request.
3. **Golden regression tests per target: done for the practice shop** (`tests/test_golden.py`). Freeze the current findings for practice / VAmPI / Memos so a future
   change that silently drops a finding is caught.
4. **Fix the growing lab (2.3) with a test: done, except B4 and B6** (`tests/test_growing_lab_loop.py`). It asserts the growing fixture surfaces the flaws it injects.
5. **Repair tests on real targets:** add owner-lookup accounts to `memos.json` / `vampi.json` and assert a repair
   actually lands.
6. **The professor's experiment scripts E0–E5** (see the map below), each saving its own config/version/results and
   checked against its falsified-if condition.

### 2.7 The professor's action list, mapped

| Phase / Experiment | What it is | Status here |
|---|---|---|
| **P1** Freeze & prepare targets | Tag the course version; README runs on VAmPI from a clean machine; target inventory (Liu et al. 46, ABSENTIA 30, WebFuzzing 36); Dockerize, generate OpenAPI, renamed VAmPI/crAPI, 3 private APIs | Partly: VAmPI + Memos + growing lab ready; the renamed/private targets and the full inventory are not. **Fixtures, injected flaws, later private-API versions and the two legitimate-request suites are assigned to a person outside the student team — do not write those.** |
| **P2** Method & baselines | Scout / Template store / Matcher / Responder; the baselines in 2.5; the run harness | Our loop ≈ Scout + Matcher + Responder; **baselines and the run harness are missing** |
| **E0** base rate | Count flaws over WebFuzzing histories via schema links | not started |
| **E1** repair loop | All systems on all targets: flaws repaired, wrong denials, cost, middleware speed | we have our system on 3 targets, single runs only |
| **E2** repairs over versions | Versions 1–10: repairs still valid, new endpoints left open, wrong denials; BOLA vs BFLA/tenant separately. **This is the kept research question: after a repair, how often does a later version open another path to the same data?** (the Bypass hunter's job) | the loop supports multi-version; only the 5-version practice shop exercised |
| **E3** cost | Our re-testing vs one-time scan / full re-scan / EvoMaster: recall, tokens, time, requests | not started |
| **E4** ablations | Remove each agent / templates / each matching signal / route map and re-run | not started |
| **E5** robustness | Different **models**, renamed/private/real targets, user counts, endpoint-add rate, spec errors, budgets | not started — **start here to address 2.1** |
| **P4** Results package | Scripted tables/figures, CIs, paired tests, falsified-if checks, handover notes | needs the run harness (2.6 #1) first |

### 2.8 One-line summary for the team

The loop is solid and now runs cleanly on four targets with a live view. The open research work is to **show the
agents are worth their cost** — a stronger model (E5), a statistical run harness (≥10 runs with confidence
intervals), the missing baselines, and richer fixtures so real repairs can land.
