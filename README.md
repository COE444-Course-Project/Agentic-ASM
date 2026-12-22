<img src="docs/readme/logo.svg" alt="Agentic ASM mark: five stops around a loop" width="84">

# Agentic ASM

**Attacker and defender agents that keep up with a growing API**

[![Python 3.13][py-badge]][py] [![FastAPI][fastapi-badge]][fastapi] [![LangGraph][langgraph-badge]][langgraph] [![Ollama qwen2.5][ollama-badge]][ollama] [![MCP][mcp-badge]][mcp] [![Docker Compose][docker-badge]][docker]

[![Last commit][commit-badge]][commits] [![Commit activity][activity-badge]][activity] [![Contributors][contrib-badge]][contributors] [![Tests][tests-badge]](tests/) [![VAmPI benchmark][vampi-badge]][vampi]

[![Remediation 100%][fix-badge]](#results-at-a-glance) [![Legitimate checks 284/284][legit-badge]](#results-at-a-glance) [![VAmPI 8/8][vampi-result-badge]](#vampi-benchmark) [![COE444 course project][course-badge]](#team)

<img src="docs/readme/closed_loop.svg" alt="Animation: a dot travels the Grow, Discover, Attack, Defend, Verify loop while API collections light up as lamps. Round 1 breaches and fixes 3 of 5; in round 2 five more appear, one fix is reverted, and all 5 breached collections are fixed" width="100%">

**Agentic ASM** asks one question: *can attacker and defender agents keep finding, fixing and re-testing
vulnerabilities while an API keeps changing?*

A FastAPI lab keeps opening new endpoints, some deliberately broken. Each round, the attacker finds them and probes
them with real HTTP requests. The defender applies a fix, replays the exploit, checks that legitimate users still get
through, and rolls back if anything fails. A separate reassessment then confirms what held.

```bash
docker compose -f compose.lab.yml up -d --build        # the growing lab
.venv/bin/python scripts/run_loop.py --rounds 5 --grow 5 --drift 1 --seed 444
```

| round | collections | new exposure | regressions | found | verified fixed | open after | legitimate checks | seconds |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1 | 5 | 3 | 0 | 3 | 3 | 0 | 10/10 | 0.61 |
| 2 | 10 | 4 | 1 | 5 | 5 | 0 | 20/20 | 1.06 |
| 3 | 15 | 2 | 1 | 3 | 3 | 0 | 30/30 | 1.09 |
| 4 | 20 | 4 | 1 | 5 | 5 | 0 | 40/40 | 1.45 |
| 5 | 25 | 2 | 1 | 3 | 3 | 0 | 50/50 | 1.45 |

In [this run](runs/2026-11-15_09-31-04_loop/SUMMARY.md), all 19 vulnerabilities were fixed and verified, including 4
simulated regressions, and every legitimate request still worked. Verdicts come from real HTTP responses, never from a
model's own claim.

<img src="docs/readme/dashboard-closed-loop.jpg" alt="The live dashboard after a 4-round closed loop: the Grow, Discover, Attack, Defend, Verify ring, 24 collection lamps marked fixed or secure, and the round scoreboard with a 100% fix rate and 168 of 168 legitimate checks passed" width="100%">

---

**Contents:** [Results](#results-at-a-glance) · [How it works](#how-it-works) · [Quick start](#quick-start) ·
[Lab](#the-growing-lab) · [Attacker](#the-attacker) · [Defender](#the-defender) · [Closed loop](#the-closed-loop) ·
[Dashboard](#the-dashboard) · [Live experiment](#running-a-live-experiment) · [Metrics](#metrics) ·
[Evaluation](#evaluation-harness) · [Roadmap](#roadmap-and-limitations) · [Layout](#project-layout) ·
[Contributing](#contributing) · [Team](#team)

## Results at a glance

| run | what happened |
|---|---|
| [21 October 2026, live run](runs/2026-10-21_12-38-52/SUMMARY.md) | 141 collections, 56 vulnerable, **56/56 repairs verified (100%)**, 0 failed patches, 0 rollbacks, **284/284 legitimate checks** passed |
| [15 November 2026, closed loop](runs/2026-11-15_09-31-04_loop/SUMMARY.md) | 5 rounds, 0 → 25 collections, **19/19 vulnerabilities** fixed (15 new + 4 regressions), 150/150 legitimate checks, 0 rollbacks, about 1.1 s per round |
| [15 November 2026, VAmPI regression](runs/2026-11-15_vampi-regression.md) | **8/8 vulnerable** on the vulnerable instance, all 5 LLM missions flip to defended on the secure one, 0 inconclusive |

In the October run, one new vulnerable collection appeared while the agents were working, so the final snapshot shows
141 defended and 1 vulnerable. It counts as new exposure, not a failed repair. Every run's raw evidence is in
[`runs/`](runs/README.md).

**Scope.** The lab attacker is a deterministic adapter for eight known authorization flaws, with an optional LLM
cross-check. The defender enforces predefined policies and doesn't write source patches. See
[limitations](#roadmap-and-limitations).

## How it works

```mermaid
flowchart LR
    G["Grow<br/>lab adds scenarios,<br/>optional drift"] --> D["Discover<br/>Scout rereads OpenAPI"]
    D --> A["Attack<br/>two-user assessment<br/>of every collection"]
    A --> F["Defend<br/>Watcher → Analyst → Responder"]
    F --> V["Verify<br/>independent reassessment"]
    V -- "next round" --> G
```

1. **Grow.** The lab adds new scenarios. With drift, some verified patches are reverted to simulate a regression.
2. **Discover.** Scout rereads the OpenAPI schema.
3. **Attack.** Two test users probe every collection, plus optional LLM missions through Ollama.
4. **Defend.** Reproduce the issue, apply the policy, replay the exploit, check legitimate users, roll back on failure.
5. **Verify.** An independent reassessment confirms what held.

There are two targets. The **growing lab** is the main experiment. **[VAmPI][vampi]** is the fixed external benchmark,
attacked mostly by LLM modules.

### Architecture

```mermaid
flowchart LR
    UI["scripts/run_attacker.py<br/>gui/server.py"] -- "VAmPI" --> S["Scout"] --> P["Planner"] --> O["Operator"]
    UI -- "lab" --> C["lab_checks"] -. "optional" .-> LO["lab_operator"]
    O --> ST[("state/")]
    C --> ST
    LO --> ST
    ST --> W["Watcher"] --> AN["Analyst"] --> R["Responder"] --> ST
```

| part | job |
|---|---|
| `agents/scout.py` | maps the API, no exploits |
| `agents/planner.py` | orders the attack modules for what Scout found (a simple heuristic) |
| `agents/operator.py` | runs each VAmPI module, as an HTTP check or a LangGraph ReAct agent using the MCP `http_request` tool |
| `core/lab_checks.py` | checks every lab collection, no LLM |
| `agents/lab_operator.py` | runs the same kind of LLM agent on a random sample of lab collections |
| Watcher → Analyst → Responder | read open findings → pick a fix → reproduce, apply, verify or roll back |
| `core/state_store.py` | shared state for all of the above, saved under `state/` |

<details>
<summary><b>Extending it</b></summary>

- **New VAmPI attack:** add an entry to `MODULES` in `agents/operator.py` (`requires` = OpenAPI paths it needs, `kind` =
  `"deterministic"` or `"llm"`). Planner and Operator pick it up automatically.
- **New lab attack:** add an entry to `_SPECS` in `agents/lab_operator.py` (`path`, `body`, `needle`) and a row to
  `TEMPLATES` in `core/template_catalog.py`. The prompt and grader already work for any template.
- **New target:** Scout works with any OpenAPI-documented API. Only `MODULES` is VAmPI-specific.
- **Smarter planning:** replace `plan()` in `agents/planner.py` with an LLM call. It already receives prior findings but
  doesn't use them yet.
- **More defenses:** add adapters beyond the lab's policies. `mark_verified_patch()` records the evidence and closes
  findings. Scheduled re-verification is future work.

</details>

## Quick start

### What to install

| tool | why | get it |
|---|---|---|
| **Git** | clone this repo and VAmPI | `git-scm.com` |
| **Docker Desktop** (or Docker Engine + Compose v2) | runs the lab, VAmPI and optionally the agent | `docker.com/products/docker-desktop` |
| **Ollama** | runs the local LLM. Install it **natively**: Docker on macOS has no GPU access, so it's much slower there | `brew install ollama` or `ollama.com/download` |
| **Python 3.11+** | only for Option A below | `python.org` or `brew install python` |

```bash
ollama pull qwen2.5        # once
```

<details>
<summary><b>Memory requirements</b></summary>

`qwen2.5` uses about 4.6 GB and Docker Desktop about 3.8 GB, so 16 GB+ of RAM is best. On an 8 GB machine, a full VAmPI
LLM assessment took **~218 s** with the lab stopped and **~315 s** with a large lab running (~2,000 collections).
Checks without an LLM (`--skip-llm` or `llm_sample: 0`) take under 2 seconds.

If it feels slow, pause or reset the lab, use a smaller or quantized model, close heavy apps, or reboot. The dashboard
warns you before an LLM run if the lab is large and still growing.

</details>

### Clone this repo and VAmPI side by side

Both options expect VAmPI at `../VAmPI`.

```bash
mkdir agentic-asm-workspace && cd agentic-asm-workspace
git clone https://github.com/COE444-Course-Project/Agentic-ASM.git agentic-asm
git clone https://github.com/erev0s/VAmPI.git
```

### Option A: native (best for development)

```bash
cd agentic-asm
python3 -m venv .venv
.venv/bin/python3 -m pip install -r requirements.txt

cd ../VAmPI && docker compose up -d && cd ../agentic-asm
curl localhost:5001/createdb && curl localhost:5002/createdb   # once, after first boot

.venv/bin/python3 scripts/run_attacker.py --target http://localhost:5002
.venv/bin/python3 gui/server.py            # → http://localhost:8765
```

### Option B: all in Docker

Needs only Docker and Ollama with `qwen2.5` pulled.

```bash
cd agentic-asm
docker compose up -d --build               # VAmPI (5001/5002) + GUI (8765)
curl localhost:5001/createdb && curl localhost:5002/createdb   # once, after first boot
open http://localhost:8765                  # Assess once → Run assessment, or Closed loop → Start loop

# or run the CLI instead of/alongside the GUI, same shared state/:
docker compose run --rm agent python3 scripts/run_attacker.py --target http://vampi-vulnerable:5000 --rounds 3

docker compose down                         # stop everything
```

Quick check for either option, with no LLM needed:

```bash
.venv/bin/python3 scripts/run_attacker.py --target http://localhost:5002 --skip-llm
```

`scripts/smoke_agent.py` is an early MCP wiring check and isn't part of this pipeline.

## The growing lab

```bash
docker compose -f compose.lab.yml up -d --build
```

Open http://localhost:8000/docs to see the API (the schema is at `/openapi.json`). It starts with two collections and
adds one every 60 seconds, up to 100. Reload the page to see new routes.

```bash
# Short demo: one collection every 3 seconds, stopping at 15
LAB_GROWTH_SECONDS=3 LAB_MAX_COLLECTIONS=15 docker compose -f compose.lab.yml up -d

# Watch startup and growth events
docker compose -f compose.lab.yml logs -f growing-api
```

| setting | default | meaning |
|---|---|---|
| `LAB_SEED` | `444` | repeatable secure/vulnerable ordering |
| `LAB_INITIAL_COLLECTIONS` | `2` | minimum collections at the start |
| `LAB_GROWTH_SECONDS` | `60` | seconds between additions; `0` freezes growth |
| `LAB_MAX_COLLECTIONS` | `100` | maximum collections; `0` means unlimited, which uses more memory the longer it runs |
| `LAB_VULNERABILITY_PROBABILITY` | `0.5` | chance that a new scenario is vulnerable, from `0` (all secure) to `1` (all vulnerable) |
| `LAB_TEMPLATES` | `B1,B2,B3,B4,B5,B6,B7,V1` | which scenario types to draw from |

### How growth works

Think of the API as a building that keeps opening different kinds of rooms. Each tick adds **one** random scenario type,
which may or may not be vulnerable, and updates OpenAPI without a restart. The seed makes the choices repeatable, though
a short run can miss some types.

The attacker only sees the public OpenAPI schema, never the private labels. Each scenario gets its own policy, so fixing
one never fixes another.

### Vulnerability templates

Routes are under `/api/collection_NNNN`. Each collection has one type, and its supporting routes stay protected.

| ID | operation | deliberate flaw | verified defense |
|---|---|---|---|
| B1 | `GET /documents/{id}` | reads another user's document | enforce ownership |
| B2 | `POST /exports` | exports another user's document from a JSON reference | authorize the referenced document |
| B3 | `GET /projects/{project_id}/files/{file_id}` | file belongs to a different project | check project membership and file/project relationship |
| B4 | `POST /documents/batch` | only the first ID in a mixed batch is checked | authorize every ID; reject the whole batch if any fails |
| B5 | `PATCH /documents/{id}` | changes another user's content | enforce update ownership |
| B6 | `POST /documents/{id}/share` | creates a working link to another user's document | require ownership before sharing |
| B7 | `GET /organisations/{org_id}/invoices/{id}` | billing role alone allows cross-tenant access | check organisation membership and invoice scope |
| V1 | `POST /admin/users/{id}/disable` | ordinary user disables an account within that scenario | enforce administrator role |

```bash
# Focused experiment: only B2 and B4, mostly vulnerable
LAB_TEMPLATES=B2,B4 LAB_VULNERABILITY_PROBABILITY=0.75 \
  LAB_GROWTH_SECONDS=3 LAB_MAX_COLLECTIONS=15 docker compose -f compose.lab.yml up -d
```

New settings only affect future collections. For a separate experiment, use a new seed with fresh scenario and policy
storage.

<details>
<summary><b>Users and fixtures</b></summary>

- `alice` (item 1) and `bob` (item 2) own different records, projects and organisations, and both have the billing role.
  `admin` is the administrator.
- All three log in at `POST /auth/login` with the password `lab-password` and use the returned `access_token` as a
  bearer token. These are fixed lab tokens, not real credentials.
- Listings only show the current user's records. Disabling an account only affects that scenario.
- Probes undo their changes and verify the cleanup before counting success, so run one assessment at a time.
- Test data resets when the API restarts. Scenarios and repair policies persist.

</details>

<details>
<summary><b>State, ground truth and restarts</b></summary>

- A restart resumes saved collections and restarts the growth timer, without catching up on missed time.
- The answer key (`/data/scenario.json` in the container) is never served by the API or mounted into the attacker. Keep
  it out of agent prompts.
- Run one Uvicorn worker only, or workers will disagree about routes and state.
- Invalid saved state stops startup instead of silently resetting the experiment.
- Older collections without a template keep the original `/items/{item_id}` scenario and their fixes. New fixes are
  stored per template, for example `{"collection_NNNN": {"B2": true}}`.

```bash
# Evaluator-only inspection
docker compose -f compose.lab.yml exec growing-api cat /data/scenario.json

# Stop while keeping the scenario
docker compose -f compose.lab.yml down

# Start over: deletes the lab scenario volume (not benchmark or agent state)
docker compose -f compose.lab.yml down -v
```

To run the lab without Docker:

```bash
.venv/bin/python -m pip install -r lab/requirements.txt
.venv/bin/python -m uvicorn lab.app:create_app --factory --port 8000 --workers 1
```

Its state is saved in `lab-state/scenario.json`. A new seed needs a new state file (`LAB_STATE_FILE`) or a fresh Docker
volume.

</details>

## The attacker

### Deterministic assessment of the lab

The default attacker reads OpenAPI, picks the matching check for each collection and tests it as both users, with an
admin check for V1. It covers every collection, every round, in milliseconds and without an LLM. It saves one finding
per collection.

```bash
.venv/bin/python scripts/run_lab_assessment.py --target http://localhost:8000
```

The dashboard's **Assess once** tab does the same. Choose **Auto-detect API**, **VAmPI attacker** or **Custom API
assessment**; picking the wrong type gives an error before anything runs.

### LLM-sampled checks on the lab

You can also have an LLM re-test a random sample of collections. It gets the same users and operation, but decides and
sends the requests itself through the MCP tool. Its verdict still comes from the HTTP response, not from what it says.

In **Assess once**, set **LLM-sampled checks** above `0` and pick an **Ollama model**, or use the API:

```bash
curl -X POST http://localhost:8765/api/run -H 'Content-Type: application/json' \
  -d '{"target": "http://localhost:8000", "mode": "custom", "model": "qwen2.5", "llm_sample": 10}'
```

A sample of 5–20 is usually enough to confirm both methods agree. The dashboard caps it at 50, because testing every
collection in a huge lab would take hours to re-prove the same 8 flaws. Results show as
`LLM-driven check: <template> (<collection>)` next to the deterministic ones and never overwrite them (`kind: llm`,
saved under `lab-llm`).

### VAmPI benchmark

Eight modules based on the OWASP API Security Top 10:

- **3 deterministic**, which find flaws present in both VAmPI instances.
- **5 LLM-driven** (mass assignment, user/password enumeration, SQL injection and two BOLA attacks), which flip between
  the vulnerable (port 5002) and secure (port 5001) instances when they run successfully.

Every round resets VAmPI's demo database through `/createdb` and checks its logins and test data first. **Only use it on
disposable VAmPI instances, since the reset deletes their data.** `--no-reset` skips the reset but keeps the checks. If
something is missing, the run stops with an error instead of giving misleading results.

<details>
<summary><b>Reading VAmPI results</b></summary>

- Runs can take several minutes because the LLM modules run one after another.
- Server errors, rate limits, malformed tool results and database failures count as inconclusive, never as defended. An
  LLM check is also inconclusive if the model never sends the attack, so look at its evidence.
- VAmPI's secure mode doesn't fix every weakness tested.
- Treat this as a fixed regression suite: start from a clean database and record the model, version and verdicts. The
  [November run](runs/2026-11-15_vampi-regression.md) matches this baseline.
- Rounds from before the database reset was added aren't reclassified, so don't use them as security evidence.
- Results are saved in `state/`, not as Markdown reports. The dashboard's **Reset state** clears them, not the target's
  database.
- Lab assessments don't reset the lab's database or policies.

</details>

## The defender

Fixes are real authorization policies for each collection and operation. The API reads `lab-policy/policy.json` on every
item request, so a fix works without a restart. The original vulnerability labels never change.

```bash
mkdir -p lab-policy
docker compose -f compose.lab.yml up -d --build

# Assess as Alice and Bob; no Ollama needed
.venv/bin/python scripts/run_lab_assessment.py --target http://localhost:8000

# Preview the proposed fixes
.venv/bin/python scripts/run_defender.py --target http://localhost:8000

# Apply and verify them
.venv/bin/python scripts/run_defender.py --target http://localhost:8000 \
  --apply --policy-file lab-policy/policy.json
```

<img src="docs/readme/exploit_replay.svg" alt="Animation: Bob reads Alice's document and gets 200, the defender enforces ownership, Bob's replayed request gets 403, and Alice still gets 200" width="100%">

**How a fix is accepted.** The defender first reproduces the issue, then applies the policy. It only counts as fixed if:

- the unauthorized request is now blocked
- legitimate requests still work
- anonymous requests are rejected
- test data is restored

If any check fails, the old policy comes back and the finding stays open. A fixed finding reopens if the flaw returns.
VAmPI fixes are preview-only.

<details>
<summary><b>Policy files and robustness</b></summary>

- Use the same target URL for the assessment and the defender, and run one at a time.
- `ASM_STATE_DIR` changes the output folder. Set it for both commands.
- The native defender uses the policy file on your machine, not the container's `/policy` path. Docker mounts it
  read-only into the API.
- Each lab needs its own policy file. For a fresh experiment, reset both the scenario volume and the policy folder, since
  `down -v` leaves the policy file.
- Writes are locked and atomic. Docker Desktop can briefly hide a file while it's replaced, so reads retry and the
  defender waits a short time before rolling back.
- If a policy file disappears or is malformed, the API returns 503 instead of going back to being vulnerable.
- With the wrong policy file, verification fails. Writing a policy alone never counts as a fix.
- Plans and evidence are saved in `state/defender_plans.json` and shown in `/api/state` and the dashboard.

</details>

## The closed loop

`scripts/run_loop.py`, or **Start loop** in the dashboard, repeats grow → discover → attack → defend → verify:

```bash
.venv/bin/python scripts/run_loop.py --rounds 5 --grow 5 --drift 1 --seed 444
```

| option | meaning | limit |
|---|---|---|
| `--rounds` | how many rounds to run | 1–20 |
| `--grow` | new scenarios per round | 0–50 |
| `--drift` | verified patches to revert each round, from round 2 | 0–20 |
| `--llm-sample` | LLM missions per round, off by default | 0–50 |

- The lab's growth timer pauses during the run, so every change is repeatable.
- Each round records **new exposure** (vulnerable when it first appears), **regressions** (secure last round, vulnerable
  now), found, fixed and open counts, legitimate checks and timings.
- Results go to `runs/<timestamp>_loop/` with raw evidence, and live to `state/loop.json` for the dashboard.
- **Stop** in the dashboard ends the loop between collections.
- A missing `--policy-file` starts empty. Never *delete* the file while the lab is running, or it returns 503. Empty it
  instead.

The dashboard also offers `POST /api/loop` (`rounds`, `grow_per_round`, `drift`, `llm_sample`, `phase_delay`, `seed`) and
`POST /api/defend` for a single defender pass. Both only accept the lab as a target. In Docker, the agent container
mounts `lab-policy/` read-write for this.

## The dashboard

```bash
.venv/bin/python gui/server.py             # → http://localhost:8765
```

It's designed for a classroom projector, so anyone can see which phase is running, what was found, what was fixed and
that legitimate use still works.

- **Top bar:** pick the target.
- **Run console:** **Closed loop**, **Assess once** or **Defend once**.
- **Loop ring:** lights up each phase as it runs. Pacing holds phases on screen and isn't counted in the timings.
- **Collection lamps:** Waiting, Probing, Breached (red), Fixed by defender (green, shield), Secure (green outline) or
  Unclear (amber), with "new" and "reverted" notches. Click one for its before/after HTTP evidence.
- **Round scoreboard:** Found, Fixed, New exposure, Regressions and totals.
- **Lab controls** has the growth settings, and **Guide** explains every term.

Design records: [`docs/PRODUCT.md`](docs/PRODUCT.md), [`docs/JOURNEY.md`](docs/JOURNEY.md), [`docs/DESIGN.md`](docs/DESIGN.md).

<details>
<summary><b>Watch growth without attacking</b></summary>

With the dashboard running, start a discovery-only watcher:

```bash
.venv/bin/python scripts/run_scout.py --target http://localhost:8000 --interval 5
```

Or in Docker:

```bash
docker compose build agent
docker compose run --rm --no-deps agent python3 scripts/run_scout.py \
  --target http://growing-api:8000 --interval 5
```

The Attack Surface table and scout events update live, with no attacks or findings. Stop the watcher (Ctrl+C) before
running an assessment, because the dashboard keeps one surface snapshot. Both Compose files must use the same project
name, so don't pass different `-p` values.

</details>

## Running a live experiment

This runs one full sequence on the live lab, without Ollama: watch it grow, assess, defend and reassess.

1. Start Docker Desktop and prepare the project:

   ```bash
   cd agentic-asm
   python3 -m venv .venv  # only if the virtual environment does not exist
   .venv/bin/python -m pip install -r requirements.txt -r lab/requirements.txt
   mkdir -p lab-policy
   ```

2. Start the lab and dashboard:

   ```bash
   LAB_GROWTH_SECONDS=3 LAB_MAX_COLLECTIONS=15 docker compose -f compose.lab.yml up -d --build
   docker compose up -d --build --no-deps agent
   ```

   This adds a collection every 3 seconds and stops at 15. Existing collections and patches are kept. Don't remove
   "orphan" containers: the two Compose files share one project on purpose.

3. Record the experiment:

   ```bash
   .venv/bin/python scripts/run_live.py --target http://localhost:8000 \
     --observe-seconds 25 --apply --policy-file lab-policy/policy.json
   ```

   Results are saved in a timestamped folder under `runs/` (Dubai time) with `SUMMARY.md`, `metrics.json` and raw
   evidence. Stop any scout watcher first. The lab can keep growing during and after the run.

<details>
<summary><b>Run the stages one by one</b></summary>

```bash
.venv/bin/python scripts/run_lab_assessment.py --target http://localhost:8000
.venv/bin/python scripts/run_defender.py --target http://localhost:8000
.venv/bin/python scripts/run_defender.py --target http://localhost:8000 \
  --apply --policy-file lab-policy/policy.json
.venv/bin/python scripts/run_lab_assessment.py --target http://localhost:8000
```

The second command previews the fixes and the third applies them. These update the dashboard, but only `scripts/run_live.py`
creates this kind of run folder and summary. Past round totals stay as they were.

</details>

<details>
<summary><b>Pause or reset the lab</b></summary>

Pause growth without deleting anything (repeat step 2 to resume):

```bash
LAB_GROWTH_SECONDS=0 LAB_MAX_COLLECTIONS=0 docker compose -f compose.lab.yml up -d
```

To start over without a restart, use **Reset to 0** in the dashboard's **Lab controls**. It clears every collection,
reseeds to `LAB_INITIAL_COLLECTIONS` and keeps your growth settings. It also empties the policy file
(`"clear_policy": true`), because collections are renumbered and an old fix could otherwise apply to a new one.

The API call below leaves the policy file alone, so empty it yourself if you want a clean slate:

```bash
curl -X POST http://localhost:8765/api/lab-reset \
  -H 'Content-Type: application/json' -d '{"target": "http://localhost:8000"}'
```

</details>

## Following an API through its versions

`scripts/run_versions.py` compares each version of an API with the one before, attacks its endpoints as two users, and repairs
broken ones with a rule in a proxy in front of the API (the guard). A rule is kept only if the attack then fails and normal
use still works, and old repairs are tested again in every version. It is separate from the course system above. [`HANDOFF.md`](HANDOFF.md) explains it in plain words,
with results and limits.

```bash
.venv/bin/python scripts/run_versions.py                  # built-in practice shop, versions 1 to 5; no Docker or Ollama
.venv/bin/python scripts/run_versions.py --matcher trained   # add our trained model (experimental)
```

The trained Matcher needs `requirements-ml.txt` and the `research/models/m1/text-model/` folder, which is too large for git.
Without them the simple rules are used. In the dashboard, see the **Matcher** and **Version loop** tabs.

## Metrics

| metric | definition |
|---|---|
| Surface size | Collections and endpoint/method pairs in two OpenAPI snapshots; the pairs include login and health routes |
| Observed growth rate | New endpoint/method pairs per minute during the observation window |
| Assessment outcomes | Vulnerable, defended and inconclusive collections, before and after. `patched` is the part of `defended` that is secure because of a verified fix |
| Remediation rate | Initially vulnerable findings with a verified fix **and** a secure reassessment, out of all initially vulnerable ones. N/A if there were none |
| Defender outcomes | Policies applied, fixes verified, failures and rollbacks |
| Remaining / unresolved | Still vulnerable / missing or inconclusive. Unresolved never counts as fixed |
| Legitimate-operation preservation | Two checks per collection: owner actions for B1–B7, admin actions for V1. Missing evidence counts as a failure. Older JSON keys keep the `owner_` prefix |
| Per-template results | Tested, vulnerable, repaired and remediation rate for each type |
| New exposure during agents | Collections and flaws that first appear in the reassessment, kept out of the remediation rate |
| Regressions | Findings that were defended and became vulnerable |
| Phase durations | Seconds for each phase, not the repair time of each finding |

Live runs never read the answer key, so they don't claim precision, recall or exact detection time. The harness below
does compare against known labels.

## Evaluation harness

```bash
.venv/bin/python -m pip install -r requirements.txt -r lab/requirements.txt
.venv/bin/python scripts/run_harness.py --output reports/lab-validation.json
.venv/bin/python -m unittest discover -s tests -v
```

The harness builds a throwaway lab, grows it from 2 to 32 collections, then runs one assessment and one defender pass. It
compares the results with the private labels and exits with an error on failure. It never touches your running
containers, scenarios or dashboard history.

<details>
<summary><b>What it checks</b></summary>

- **Harness:** secure controls, both ownership directions, new and retained routes, labels hidden from the public schema,
  ground truth unchanged by repairs, and saved routes and policies after a restart.
- **Output:** checks, evidence, classification counts, discovery delays, defender time and remediation rate, as JSON.
- **Tests:** all eight types in vulnerable and secure modes, rollback, wrong or malformed policies, regressions and new
  unpatched collections. `tests/test_loop.py` covers the closed loop.
- It uses real FastAPI routing and timers through ASGI TestClient, not network sockets.

```bash
# Larger run; the timeout must be longer than the growth time
.venv/bin/python scripts/run_harness.py --collections 20 --growth-seconds 0.1 \
  --timeout 15 --seed 445 --output reports/lab-validation-20.json
```

</details>

This shows that **controlled growth and policy fixes work for the supported authorization flaws**. It doesn't prove
arbitrary vulnerability discovery, unlimited scale, LLM reasoning quality or source-code repair.

## Roadmap and limitations

| area | done | next |
|---|---|---|
| **Growing lab** | timed growth, restarts, hidden ground truth, secure and vulnerable mix | more resource schemas and vulnerability classes |
| **General attacker** | LLM cross-check on a random sample, with one prompt and grader for all 8 templates | exhaustive version, change detection, reusable checks, choosing its own scope |
| **Defender** | policy fixes with exploit replay and legitimate-user checks | source patches, VAmPI fixes, broader adapters |
| **Closed loop** | repeated rounds with growth and drift | permission changes and removals |
| **Evaluation** | harness with timed growth and known labels | broader detection metrics, varied business logic, scale testing, VAmPI comparison, crAPI |

**Current limitations**

- The attacker tests 8 known flaws with two users. It doesn't discover unknown ones, and neither does the LLM sample.
- Fixes enforce predefined policies and don't change source code.
- Growth picks from a fixed catalog and doesn't invent new business logic.
- The VAmPI pipeline only attacks. The defender, loop and harness run on the lab.

## Project layout

```
README.md, HANDOFF.md   start here; HANDOFF.md explains the version loop

The system
  agents/        scout, planner, operator (VAmPI), lab_operator (LLM sample), watcher, analyst, responder
  core/          orchestrator (attacker, defender and loop rounds), lab checks and policy, templates, metrics, state
  evolve/        version loop: spec comparison, Matcher, attack, repair, guard
  gui/           the dashboard: Flask server + one self-contained index.html
  lab/           the growing FastAPI lab (its own Dockerfile and requirements)
  tools/         the MCP http_request server the LLM agents call

Running and testing it
  scripts/       every command: run_attacker, run_defender, run_loop, run_live, run_scout, run_harness,
                 run_lab_assessment, run_versions, smoke_agent. Run them from this folder.
  tests/         unittest suites
  runs/          recorded live runs with raw evidence

Research
  research/devlab/       practice shop with five versions, for development only
  research/ml/           training code for the Matcher
  research/models/       the trained models
  research/evaluation/   tools for a hand-labelled Matcher test (not run yet)
  research/results/      saved measurements and version loop runs

Documents
  docs/          product and design records, related work, council verdict
  docs/course/   final report and presentations
  docs/design/   dashboard design history (mocks and reviews)
```

## Contributing

- `state/` and `reports/` are git-ignored, so they never need committing or cause merge conflicts.
- Run one assessment or state writer at a time, because file locks only work within one process.
- For a team, require a pull request before merging to `main` (**Settings → Branches → Add rule**).

## Team

COE444 course project, Team 1, American University of Sharjah. The final report is
[`COE444-Agentic-ASM-Final-Report-Team1.docx`](docs/course/COE444-Agentic-ASM-Final-Report-Team1.docx).

<a href="https://github.com/COE444-Course-Project/Agentic-ASM/graphs/contributors"><img src="https://contrib.rocks/image?repo=COE444-Course-Project/Agentic-ASM" alt="Contributors to Agentic ASM"></a>

[py-badge]: https://img.shields.io/badge/python-3.13-3776AB?logo=python&logoColor=white
[py]: https://www.python.org/downloads/
[fastapi-badge]: https://img.shields.io/badge/FastAPI-lab-009688?logo=fastapi&logoColor=white
[fastapi]: https://fastapi.tiangolo.com/
[langgraph-badge]: https://img.shields.io/badge/LangGraph-ReAct%20agents-1C3C3C?logo=langchain&logoColor=white
[langgraph]: https://github.com/langchain-ai/langgraph
[ollama-badge]: https://img.shields.io/badge/Ollama-qwen2.5-000000?logo=ollama&logoColor=white
[ollama]: https://ollama.com/library/qwen2.5
[mcp-badge]: https://img.shields.io/badge/MCP-http__request%20tool-5b3fc0
[mcp]: https://modelcontextprotocol.io/
[docker-badge]: https://img.shields.io/badge/Docker-Compose-2496ED?logo=docker&logoColor=white
[docker]: https://docs.docker.com/compose/
[commit-badge]: https://img.shields.io/github/last-commit/COE444-Course-Project/Agentic-ASM?logo=git&logoColor=white
[commits]: https://github.com/COE444-Course-Project/Agentic-ASM/commits/main
[activity-badge]: https://img.shields.io/github/commit-activity/y/COE444-Course-Project/Agentic-ASM?logo=git&logoColor=white
[activity]: https://github.com/COE444-Course-Project/Agentic-ASM/graphs/commit-activity
[contrib-badge]: https://img.shields.io/github/contributors/COE444-Course-Project/Agentic-ASM?logo=github&logoColor=white
[contributors]: https://github.com/COE444-Course-Project/Agentic-ASM/graphs/contributors
[tests-badge]: https://img.shields.io/badge/tests-unittest-5b3fc0?logo=python&logoColor=white
[vampi-badge]: https://img.shields.io/badge/benchmark-VAmPI-8b6fe0
[vampi]: https://github.com/erev0s/VAmPI
[fix-badge]: https://img.shields.io/badge/remediation-100%25-2E7D32
[legit-badge]: https://img.shields.io/badge/legitimate%20checks-284%2F284-2E7D32
[vampi-result-badge]: https://img.shields.io/badge/VAmPI-8%2F8%20vulnerable%20found-2E7D32
[course-badge]: https://img.shields.io/badge/AUS-COE444-5b3fc0
