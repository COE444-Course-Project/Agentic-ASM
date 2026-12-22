<img src="docs/readme/logo.svg" alt="Agentic ASM mark: five stops around a loop" width="84">

# Agentic ASM

**Attacker and defender agents that keep up with a growing API**

[![Python 3.13][py-badge]][py] [![FastAPI][fastapi-badge]][fastapi] [![LangGraph][langgraph-badge]][langgraph] [![Ollama qwen2.5][ollama-badge]][ollama] [![MCP][mcp-badge]][mcp] [![Docker Compose][docker-badge]][docker]

[![Last commit][commit-badge]][commits] [![Commit activity][activity-badge]][activity] [![Contributors][contrib-badge]][contributors] [![Tests][tests-badge]](tests/) [![VAmPI benchmark][vampi-badge]][vampi]

[![Remediation 100%][fix-badge]](#results-at-a-glance) [![Legitimate checks 284/284][legit-badge]](#results-at-a-glance) [![VAmPI 8/8][vampi-result-badge]](#vampi-benchmark) [![COE444 course project][course-badge]](#team)

<img src="docs/readme/closed_loop.svg" alt="Animation: a dot travels the Grow, Discover, Attack, Defend, Verify loop while API collections light up as lamps. Round 1 breaches and fixes 3 of 5; in round 2 five more appear, one fix is reverted, and all 5 breached collections are fixed" width="100%">

**Agentic ASM** is a continuous attack-surface assessment system. It asks one research question: *can attacker and
defender agents repeatedly discover, confirm, remediate and re-test vulnerabilities as an API changes?* A FastAPI lab
keeps opening new endpoints, some of them deliberately broken. Each round the attacker rediscovers the surface and
probes every collection with real HTTP requests, the defender applies a policy, replays the exploit, checks that
legitimate users still get through and rolls back on failure, and an independent reassessment confirms what held.

```bash
docker compose -f compose.lab.yml up -d --build        # the growing lab
.venv/bin/python run_loop.py --rounds 5 --grow 5 --drift 1 --seed 444
```

| round | collections | new exposure | regressions | found | verified fixed | open after | legitimate checks | seconds |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1 | 5 | 3 | 0 | 3 | 3 | 0 | 10/10 | 0.61 |
| 2 | 10 | 4 | 1 | 5 | 5 | 0 | 20/20 | 1.06 |
| 3 | 15 | 2 | 1 | 3 | 3 | 0 | 30/30 | 1.09 |
| 4 | 20 | 4 | 1 | 5 | 5 | 0 | 40/40 | 1.45 |
| 5 | 25 | 2 | 1 | 3 | 3 | 0 | 50/50 | 1.45 |

That is the per-round summary that command wrote on [15 November 2026](runs/2026-11-15_09-31-04_loop/SUMMARY.md): 19 of 19
vulnerabilities fixed with verified repairs, including 4 simulated configuration regressions, and every legitimate
request still served. Verdicts come from actual HTTP responses, never from a model's own claim.

<img src="docs/readme/dashboard-closed-loop.jpg" alt="The live dashboard after a 4-round closed loop: the Grow, Discover, Attack, Defend, Verify ring, 24 collection lamps marked fixed or secure, and the round scoreboard with a 100% fix rate and 168 of 168 legitimate checks passed" width="100%">

---

**Contents**

- [Results at a glance](#results-at-a-glance)
- [How it works](#how-it-works)
- [Quick start](#quick-start)
- [The growing lab](#the-growing-lab)
- [The attacker](#the-attacker)
- [The defender](#the-defender)
- [The closed loop](#the-closed-loop)
- [The dashboard](#the-dashboard)
- [Running a live experiment](#running-a-live-experiment)
- [Metrics](#metrics)
- [Evaluation harness](#evaluation-harness)
- [Roadmap and limitations](#roadmap-and-limitations)
- [Project layout](#project-layout)
- [Contributing](#contributing)
- [Team](#team)

## Results at a glance

| run | what happened |
|---|---|
| [21 October 2026, live run](runs/2026-10-21_12-38-52/SUMMARY.md) | 141 collections assessed, 56 vulnerable, **56/56 repairs verified (100%)**, 0 failed patches, 0 rollbacks, **284/284 legitimate-owner checks** passed on reassessment |
| [15 November 2026, closed loop](runs/2026-11-15_09-31-04_loop/SUMMARY.md) | 5 rounds, 0 → 25 collections, **19/19 vulnerabilities** (15 new exposure + 4 drift regressions) fixed with verified repairs, 150/150 legitimate checks, 0 rollbacks, about 1.1 s per round |
| [15 November 2026, VAmPI regression](runs/2026-11-15_vampi-regression.md) | **8/8 vulnerable** on the vulnerable instance; all 5 LLM missions flip to defended on the secure instance; 0 inconclusive |

In the 21 October run one new vulnerable collection appeared while the agents were working, so the final snapshot held
141 defended collections and one vulnerable one. That separates successful repair of known findings from new
exposure caused by continued growth. Full raw evidence is stored next to each summary; [`runs/`](runs/README.md)
lists every recorded run.

**Scope.** The lab's attacker is a deterministic, known-fixture adapter for eight authorization templates, with an
optional LLM cross-check on a sample. The defender enforces predefined policies rather than writing source patches.
Neither establishes general LLM effectiveness or coverage of every API flaw (see
[limitations](#roadmap-and-limitations)).

## How it works

```mermaid
flowchart LR
    G["Grow<br/>lab adds scenarios,<br/>optional drift"] --> D["Discover<br/>Scout rereads OpenAPI"]
    D --> A["Attack<br/>two-user assessment<br/>of every collection"]
    A --> F["Defend<br/>Watcher → Analyst → Responder"]
    F --> V["Verify<br/>independent reassessment"]
    V -- "next round" --> G
```

Each round of the closed loop:

1. **Grow.** The lab adds new scenarios at the round boundary. With drift, verified patches are reverted to simulate a
   configuration regression.
2. **Discover.** Scout rereads the OpenAPI schema.
3. **Attack.** The deterministic two-user assessment probes every collection, plus optional LLM missions via Ollama.
4. **Defend.** Watcher → Analyst → Responder: reproduce, apply the operation-specific policy, replay the exploit, check
   legitimate users, roll back on failure.
5. **Verify.** An independent reassessment confirms what held.

There are two targets. The **growing FastAPI lab** is the primary experiment: a surface that keeps changing.
**[VAmPI][vampi]** stays the fixed external benchmark for regression testing, where reasoning-based LLM modules are the
exhaustive attacker.

### Architecture

```
run_attacker.py  (CLI)  ─┐
gui/server.py    (GUI)  ─┼─ VAmPI target ──► orchestrator.run_attacker_round(target, model)
                         │                       │
                         │                       ├─► agents/scout.py      recon only, no exploits
                         │                       │      writes → core/state_store.py (attack_surface.json)
                         │                       │
                         │                       ├─► agents/planner.py     orders agents/operator.py's
                         │                       │      MODULES catalog against the discovered surface
                         │                       │
                         │                       └─► agents/operator.py    runs each module (deterministic
                         │                              HTTP check, or a LangGraph ReAct agent using the
                         │                              `http_request` MCP tool in tools/http_server.py),
                         │                              writes each Finding → state_store as it completes
                         │
                         └─ custom API lab ──► core/lab_checks.assess(client, target)   (every collection,
                                                   deterministic, no LLM)
                                                      │
                                                      └─ optional, llm_sample > 0 ──► agents/lab_operator.py
                                                             run_llm_sample(): same ReAct-agent machinery as
                                                             operator.py, reused generically across all 8
                                                             templates via core/template_catalog.py, run on a
                                                             random sample of collections only

run_defender.py -> orchestrator.run_defender_round(target)
                   -> Watcher: target-scoped open findings
                   -> Analyst: supported remediation recipe
                   -> Responder: reproduce, apply, verify or roll back
                   -> state/defender_plans.json + findings + event log
```

`core/state_store.py` is the shared, file-backed state (events, findings, attack surface and rounds under `state/`)
that all of the above read and write. It is also the integration point for what comes next:

- **Extending the Defender (M6):** add adapters beyond lab ownership policy. `mark_verified_patch()` records
  verification evidence and closes findings. Planner receives prior findings but does not use them yet.
  Re-verification scheduling and alternating rounds remain future work, outside the current scope.
- **A stronger planning model:** `agents/planner.py`'s `plan()` is deliberately a plain heuristic today. Swap its body
  for an LLM call over the same attack surface + module catalog + prior findings.
- **A new attack module:** for VAmPI, add one entry to `agents/operator.py`'s `MODULES` list (`requires` = OpenAPI
  paths it needs, `kind` = `"deterministic"` or `"llm"`); Planner and Operator pick it up automatically. For the
  custom lab, add one entry to `agents/lab_operator.py`'s `_SPECS` (`path`, `body`, `needle`) and one row to
  `core/template_catalog.py`'s `TEMPLATES`. The prompt and grader are already generic across every template, so a new
  one needs no bespoke prompt-writing or checking logic, just its attack spec.
- **A new target beyond VAmPI:** Scout already works off any OpenAPI-documented API; only `agents/operator.py`'s
  `MODULES` are VAmPI-specific.

## Quick start

### What to install

| tool | why | get it |
|---|---|---|
| **Git** | clone this repo + VAmPI | usually preinstalled; else `git-scm.com` |
| **Docker Desktop** (or Docker Engine + Compose v2 on Linux) | runs the lab, both VAmPI instances and optionally this agent | `docker.com/products/docker-desktop` |
| **Ollama** | runs the local LLM the attacker uses. Install it **natively**, not in Docker: Docker Desktop on macOS has no GPU passthrough, so a containerized Ollama is much slower | macOS: `brew install ollama`; else `ollama.com/download` |
| **Python 3.11+** | only to run the agent natively instead of in Docker (Option A below) | `python.org`, or `brew install python` on macOS |

After installing Ollama, pull the model once:

```bash
ollama pull qwen2.5
```

<details>
<summary><b>Memory requirements</b></summary>

`qwen2.5`'s default size is ~4.6 GB resident, and Docker Desktop's VM commonly reserves another ~3.8 GB: together
that's over 8 GB before macOS, a browser, or anything else is counted. Measured directly on an 8 GB machine, a full
VAmPI LLM assessment took **~218 s** with the custom API lab stopped (the floor: loading the model and running 5
sequential multi-turn missions is inherently a few minutes, not seconds, once memory pressure forces swapping to disk)
and **~315 s** with the lab running and large (~2,000 collections). That is about 45% slower, from the lab's in-memory
route table and the dashboard's larger state payload competing with Ollama for the same limited RAM.
Deterministic-only checks (`--skip-llm`, or any custom API assessment with `llm_sample: 0`) stay under 2 seconds
regardless, since no model is involved.

If assessments feel unexpectedly slow: pause or reset the lab first (the dashboard warns you before an LLM-driven run
if the lab is large and still growing), consider a smaller or quantized model, close other heavy applications, or
reboot if the machine has been up for days: long uptimes accumulate swap and memory fragmentation that a reboot
reclaims. 16 GB+ of RAM avoids this class of slowdown entirely.

</details>

### Clone this repo and VAmPI side by side

```bash
mkdir agentic-asm-workspace && cd agentic-asm-workspace
git clone https://github.com/COE444-Course-Project/Agentic-ASM.git agentic-asm
git clone https://github.com/erev0s/VAmPI.git
```

The two must sit side by side: `docker-compose.yml` and the native instructions both assume `../VAmPI` relative to
`agentic-asm/`.

### Option A: native (recommended while developing the agent)

```bash
cd agentic-asm
python3 -m venv .venv
.venv/bin/python3 -m pip install -r requirements.txt

cd ../VAmPI && docker compose up -d && cd ../agentic-asm
curl localhost:5001/createdb && curl localhost:5002/createdb   # once, after first boot

.venv/bin/python3 run_attacker.py --target http://localhost:5002
.venv/bin/python3 gui/server.py            # → http://localhost:8765
```

### Option B: one command, fully containerized

Nobody needs Python or `pip install` for this path, only Docker and a native Ollama with `qwen2.5` pulled.

```bash
cd agentic-asm
docker compose up -d --build               # VAmPI (5001/5002) + GUI (8765)
curl localhost:5001/createdb && curl localhost:5002/createdb   # once, after first boot
open http://localhost:8765                  # Assess once → Run assessment, or Closed loop → Start loop

# or run the CLI instead of/alongside the GUI, same shared state/:
docker compose run --rm agent python3 run_attacker.py --target http://vampi-vulnerable:5000 --rounds 3

docker compose down                         # stop everything
```

Then start the growing lab next to it with `docker compose -f compose.lab.yml up -d --build` (see
[the growing lab](#the-growing-lab)). Either option writes to the same `state/` directory the dashboard reads. A fast
sanity check either way, no LLM or Ollama needed:

```bash
.venv/bin/python3 run_attacker.py --target http://localhost:5002 --skip-llm
```

`smoke_agent.py` (unchanged) is the original MCP-wiring sanity check from earlier in the project and isn't part of
this pipeline.

## The growing lab

Start the lab on its own (Docker Desktop must be running):

```bash
docker compose -f compose.lab.yml up -d --build
```

Open http://localhost:8000/docs or fetch http://localhost:8000/openapi.json. Initially there are two randomly assigned
collections. Every 60 seconds another scenario appears with its operation routes and protected supporting routes.
Reload Swagger UI to see new routes. Growth stops at 100 collections by default to bound memory use; set
`LAB_MAX_COLLECTIONS=0` explicitly for indefinite growth.

```bash
# Short, bounded demo: one collection every 3 seconds, stopping at 15
LAB_GROWTH_SECONDS=3 LAB_MAX_COLLECTIONS=15 docker compose -f compose.lab.yml up -d

# Inspect startup and growth events
docker compose -f compose.lab.yml logs -f growing-api
```

| setting | default | meaning |
|---|---|---|
| `LAB_SEED` | `444` | repeatable secure/vulnerable ordering |
| `LAB_INITIAL_COLLECTIONS` | `2` | minimum initial number of collections |
| `LAB_GROWTH_SECONDS` | `60` | seconds between additions; `0` freezes growth |
| `LAB_MAX_COLLECTIONS` | `100` | maximum collections; `0` means unlimited |
| `LAB_VULNERABILITY_PROBABILITY` | `0.5` | chance that a new scenario is vulnerable; `0` makes secure negative controls, `1` vulnerable cases |
| `LAB_TEMPLATES` | `B1,B2,B3,B4,B5,B6,B7,V1` | which scenario types new collections are drawn from |

### How growth works

Think of the API as a building that keeps opening different kinds of rooms. At each tick, the generator randomly
chooses **one** scenario type and independently chooses whether that scenario is vulnerable. It registers real routes
and refreshes OpenAPI without restarting. A document-export scenario does not also receive batch, sharing, invoice and
administrator vulnerabilities.

The seed makes the choices reproducible. With the default 50% vulnerability probability, a short run can contain an
uneven mix or miss some types entirely. Existing saved scenarios keep their assignments on restart. The attacker
discovers operation shapes from public OpenAPI and tests actual effects; it never reads private labels. The defender
enables the matching operation-specific policy, verifies blocked attacks and legitimate use, and rolls back failed
changes. Future scenarios get independent policies. This grows a catalog of controlled templates, not arbitrary
generated code.

### Vulnerability templates

All routes below are under `/api/collection_NNNN`. Every new collection has only one selected type, plus protected
supporting routes (`/items`, owner reads, cleanup operations as needed). Supporting endpoints do not acquire the other
weaknesses.

| ID | operation | deliberate flaw | verified defense |
|---|---|---|---|
| B1 | `GET /documents/{id}` | reads another user's document | enforce ownership |
| B2 | `POST /exports` | exports another user's document from a JSON reference | authorize the referenced document; direct reads remain protected |
| B3 | `GET /projects/{project_id}/files/{file_id}` | file belongs to a different project | check project membership and file/project relationship |
| B4 | `POST /documents/batch` | only the first ID in a mixed batch is checked | authorize every ID; reject unauthorized batches atomically |
| B5 | `PATCH /documents/{id}` | changes another user's content | enforce update ownership; direct reads remain protected |
| B6 | `POST /documents/{id}/share` | creates a working link to another user's document | require ownership before sharing |
| B7 | `GET /organisations/{org_id}/invoices/{id}` | billing role alone allows cross-tenant access | check organisation membership and invoice scope |
| V1 | `POST /admin/users/{id}/disable` | ordinary user disables an account within that scenario | enforce administrator role |

```bash
# All eight types, 50% probability of a vulnerable scenario, bounded for a quick demo
LAB_GROWTH_SECONDS=3 LAB_MAX_COLLECTIONS=15 LAB_VULNERABILITY_PROBABILITY=0.5 \
  docker compose -f compose.lab.yml up -d --build

# Optional focused experiment (affects only future scenarios)
LAB_TEMPLATES=B2,B4 LAB_VULNERABILITY_PROBABILITY=0.75 \
  LAB_GROWTH_SECONDS=3 LAB_MAX_COLLECTIONS=15 docker compose -f compose.lab.yml up -d
```

Changing these settings only affects future additions, not existing records. Use a new seed and fresh scenario and
policy storage for a different reproducible experiment.

**Backward compatibility.** Older collections without a template remain the original `/items/{item_id}` ownership
scenario and keep their existing fixes. New repairs are stored per template, for example
`{"collection_NNNN": {"B2": true}}`, so a B1 policy cannot silently fix B2. Findings include target, collection and
type.

### Users and fixtures

Each collection has records owned by `alice` (item 1) and `bob` (item 2); Alice and Bob own different
records, projects and organisations and both have the billing role. `admin` is the administrator positive control.
All three log in at `POST /auth/login` with the password `lab-password`; use the returned `access_token` as a bearer
token. Listings show only the current user's records. Authentication uses fixed lab tokens, not production
credentials.

Disabling an account blocks that user's authenticated access within the scenario, not across unrelated scenarios.
Probes restore modified contents, revoke generated share links and re-enable accounts, verifying cleanup before
counting success. Mutation fixtures are in memory and reset on API restart; assignments and repair policies persist.
Run assessments serially to avoid concurrent fixture mutation.

### State, ground truth and restarts

The seed fixes labels and route order, not wall-clock timings. Restarts resume saved collections and restart the
growth timer; they do not backfill downtime. The private evaluator manifest (`/data/scenario.json` in the container)
records introduction times and vulnerability labels. It is not served by the API and is not mounted into the
attacker: keep it out of agent prompts. Run one Uvicorn worker only: multiple workers would disagree about live routes
and saved state.

```bash
# Evaluator-only inspection
docker compose -f compose.lab.yml exec growing-api cat /data/scenario.json

# Stop while retaining the scenario
docker compose -f compose.lab.yml down

# Start over: this deletes the lab scenario volume (not benchmark or agent state)
docker compose -f compose.lab.yml down -v
```

For native development:

```bash
.venv/bin/python -m pip install -r lab/requirements.txt
.venv/bin/python -m uvicorn lab.app:create_app --factory --port 8000 --workers 1
```

Native state lives in `lab-state/scenario.json`. Changing the seed requires a new state file (`LAB_STATE_FILE`) or a
fresh Docker volume. Invalid saved state fails startup rather than silently resetting the experiment.

## The attacker

### Deterministic assessment of the lab

The default lab attacker is a deterministic two-user ownership assessment. It uses OpenAPI to enumerate collection
routes and select the matching operation adapter, checks both users, and uses an administrator positive control for
V1. Mutating probes verify effects and clean up their changes. It saves one finding per collection and does not read
the private manifest. It checks every collection, every round, in milliseconds, with no LLM involved: the fast,
exhaustive baseline. This is a known-fixture test adapter, not an autonomous general-purpose attacker.

```bash
.venv/bin/python run_lab_assessment.py --target http://localhost:8000
```

The dashboard's **Assess once** tab runs the same assessment. Choose **Auto-detect API**, **VAmPI attacker** or
**Custom API assessment**; a mismatched explicit type produces an error before assessment.

### LLM-sampled checks on the lab

On top of the deterministic pass, an **optional, sampled** LLM-driven cross-check is available: the first piece of the
roadmap's "general attacker" step, scoped down to something that actually finishes against an unbounded,
still-growing lab.

Set the dashboard's **LLM-sampled checks** field above `0` (and pick an **Ollama model**) before clicking **Run
assessment** (Assess once tab) against the custom API. After the deterministic pass, that many randomly chosen
collections also get an independent mission: the same two lab users and the same documented operation
(`core/template_catalog.py`'s public B1–V1 contracts), but the request is decided and sent by the model through the
MCP `http_request` tool (the same ReAct-agent machinery `agents/operator.py` uses for VAmPI), not by a direct Python
call. Its verdict is graded from the actual HTTP response in the tool-call transcript, never the model's own prose
claim, the same discipline as every other module in this project.

Results appear in **Findings** as `LLM-driven check: <template> (<collection>)`, tagged `kind: llm`, saved under a
distinct id (`lab-llm`) so they never overwrite the deterministic finding for the same collection: the two sit side by
side for comparison. A sample of 5–20 is usually enough to confirm that the deterministic baseline and the model
agree. Running it against every collection in a lab with hundreds or thousands of them would take hours to re-prove
the same 8 vulnerability shapes, which is why it is sampled and why the dashboard caps the sample at 50. See
`agents/lab_operator.py` for the per-template attack specs, and the dashboard's **Guide** drawer ("LLM-sampled
checks") for the same explanation in place.

```bash
curl -X POST http://localhost:8765/api/run -H 'Content-Type: application/json' \
  -d '{"target": "http://localhost:8000", "mode": "custom", "model": "qwen2.5", "llm_sample": 10}'
```

### VAmPI benchmark

Eight modules across the OWASP API Security Top 10: 3 deterministic ("insecure by design", vulnerable regardless of
VAmPI's `vulnerable` flag) and 5 LLM-driven exploit chains (mass assignment, login user/password enumeration, SQL
injection and two BOLA attacks) that correctly flip between VAmPI's "vulnerable" (port 5002) and "secure" (port 5001)
instances when execution succeeds. See `agents/operator.py`'s `MODULES` for the full list. Results are recorded in
`state/`, not generated Markdown reports.

Treat this as a fixed regression suite: compare each instance from a clean seeded database, record model and version
and verdicts, and keep inconclusive results distinct from defended ones. VAmPI's secure setting does not fix every
tested weakness. The [15 November 2026 regression](runs/2026-11-15_vampi-regression.md) matches this baseline.

Both CLI and dashboard VAmPI runs reset the target's demo database via `/createdb` before **every round**, then verify
both seeded logins and a victim book before starting attacks. This restores passwords changed by prior attacks. Only
use this mode against disposable VAmPI fixtures: reset removes demo data. CLI `--no-reset` skips restoration but still
validates prerequisites. If Docker is stopped, reset fails, or fixtures are missing, the run stops with a preflight
error instead of generating misleading security results. Custom API assessments do not reset their database or
applied defender policies.

VAmPI uses sequential Ollama/MCP attack modules and can take several minutes; custom API assessments use fast
deterministic HTTP probes. HTTP server errors, rate limits, malformed tool results and internal or database failures
are inconclusive, never proof of defense. Inconclusive LLM checks may still occur if the model fails to execute the
requested attack: inspect their evidence. Historical results are retained: rounds produced before this fix are not
reclassified and must not be used as security evidence. The dashboard's **Reset state** button clears saved results,
not the target database.

## The defender

The supported lab actions are real per-collection, per-operation authorization policies. The API reads
`lab-policy/policy.json` on each item request, so changes take effect without a restart. Docker mounts the directory
read-only into the API; the native defender writes the host file atomically. This is separate from the evaluator
manifest: patching does not change the original vulnerability labels.

Rebuild the lab to include policy support, then run these **separate commands**:

```bash
mkdir -p lab-policy
docker compose -f compose.lab.yml up -d --build

# One discovery/assessment pass using Alice and Bob; no Ollama needed
.venv/bin/python run_lab_assessment.py --target http://localhost:8000

# Preview remediation proposals from those saved findings
.venv/bin/python run_defender.py --target http://localhost:8000

# Explicitly apply the supported policies and verify them
.venv/bin/python run_defender.py --target http://localhost:8000 \
  --apply --policy-file lab-policy/policy.json
```

<img src="docs/readme/exploit_replay.svg" alt="Animation: Bob reads Alice's document and gets 200, the defender enforces ownership, Bob's replayed request gets 403, and Alice still gets 200" width="100%">

**How a fix is accepted.** The defender reproduces the issue before applying the matching policy. It checks that
unauthorized operations are blocked, legitimate operations still work, anonymous invocation is rejected, and mutable
fixtures are restored. Only then is the finding marked patched and its current verdict updated. Verification failure
restores the previous policy and leaves the finding open. Unsupported modules are not applied; the draft VAmPI recipes
remain available in preview mode. A positive reassessment reopens a previously patched finding. Newly grown
collections get their own policy entries only when explicitly assessed and remediated, by these commands or by the
closed loop.

**Policy files.** Use the exact same target URL for assessment and defender, and run one assessment or state writer
at a time. `ASM_STATE_DIR` can select a separate output directory; set it consistently for both commands. The native
defender uses the host-mounted policy file, not the Docker container's `/policy` path. Policy files belong to one lab
instance: do not share them across experiments or reuse them when resetting a scenario. For a fresh experiment, use
both a fresh scenario volume and a fresh policy directory (or move the old policy file aside); `down -v` alone does
not remove the host policy file.

**Robustness.** Policy writes use an advisory lock and atomic replacement. Docker Desktop can briefly hide a
bind-mounted file during replacement: policy reads retry transient failures, and the defender allows a bounded
propagation window before rollback. Once a running API has observed a policy, its disappearance fails closed with 503
rather than reverting to vulnerable defaults. These retries do not schedule additional assessment rounds or introduce
an agent loop. A malformed policy returns 503 on item reads instead of silently disabling authorization. If the wrong
policy file is supplied, verification fails; a policy write alone is never counted as remediation. Plans and evidence
are saved in `state/defender_plans.json` and exposed in `/api/state`; the dashboard displays findings and defender
logs.

## The closed loop

`run_loop.py`, or **Start loop** in the dashboard, repeats grow → discover → attack → defend → verify for as many
rounds as you ask:

```bash
docker compose -f compose.lab.yml up -d --build        # the growing lab
.venv/bin/python run_loop.py --rounds 5 --grow 5 --drift 1 --seed 444
```

- **Grow** adds `--grow` new scenarios at each round boundary. Lab timer growth is paused for the run and restored
  afterwards, so every change is reproducible. With `--drift N`, from round 2 on N verified patches are reverted to
  simulate a configuration regression.
- **Attack** adds `--llm-sample` LLM missions via Ollama, if requested.
- **Per round** the loop records new collections, **new exposure** (vulnerable on first appearance), **regressions**
  (secure last round, vulnerable now), found / verified-fixed / still-open counts, legitimate-operation checks and phase
  durations.
- **Output** goes to `runs/<timestamp>_loop/` (`SUMMARY.md`, `metrics.json`, raw per-round assessment and defender
  evidence) and live into `state/loop.json`, which the dashboard animates.
- **Bounds:** 1–20 rounds, 0–50 scenarios per round, 0–20 drift. The dashboard's **Stop** ends the loop
  cooperatively between collections.
- If `--policy-file` does not exist the loop starts it empty. Never *delete* the policy file under a running lab: a
  lab that has seen a policy fails closed (503) when it disappears; empty it instead.

The dashboard (`gui/server.py`) exposes the same loop at `POST /api/loop` (`rounds`, `grow_per_round`, `drift`,
`llm_sample`, `phase_delay`, `seed`) and a single verified defender pass at `POST /api/defend`; both refuse non-lab
targets. In Docker the agent container mounts `lab-policy/` read-write for this.

## The dashboard

`.venv/bin/python gui/server.py` (or the `agent` Compose service) serves http://localhost:8765. It is a live
annunciator panel built for a classroom projector: the audience should always see which round and phase is running,
what was found, what was fixed, and that legitimate use still works.

- **Top bar:** pick the target from the chip.
- **Run console tabs:** **Closed loop** (rounds, new scenarios per round, drift, phase pacing), **Assess once** or
  **Defend once**.
- **Loop ring:** lights Grow → Discover → Attack → Defend → Verify as the server reports each phase. Pacing holds each
  phase on screen so an audience can follow; it is excluded from measured durations.
- **Collection lamps:** Waiting, Probing, Breached (red, hatched, "!"), Fixed by defender (green, shield), Secure
  (green outline) or Unclear (amber, dashed, "?"), with "new" and "reverted" notches. Click any lamp for its
  before/after HTTP evidence.
- **Round scoreboard:** stamps Found / Fixed / New exposure / Regressions and the totals.
- **Lab controls** holds the growth settings and **Guide** explains every term.

Design records: [`PRODUCT.md`](PRODUCT.md), [`JOURNEY.md`](JOURNEY.md), [`DESIGN.md`](DESIGN.md).

### Watch growth from the dashboard

With the dashboard already running, use a native discovery-only watcher:

```bash
.venv/bin/python run_scout.py --target http://localhost:8000 --interval 5
```

Or rebuild the agent image and run the watcher inside Docker:

```bash
docker compose build agent
docker compose run --rm --no-deps agent python3 run_scout.py \
  --target http://growing-api:8000 --interval 5
```

The two Compose files share the default project network when invoked from this repository with the same project name
(do not use different `-p` names). Open http://localhost:8765 to see the Attack Surface table and scout events update.
This only refreshes discovery; it creates no attack round or findings. Stop the watcher before running benchmark
attacks, because the dashboard has one current surface snapshot.

## Running a live experiment

These steps run the **live Docker lab** with real HTTP requests. The lab attacker is the deterministic two-user
ownership assessment and does not invoke Ollama; the separate VAmPI pipeline still provides the LLM-driven benchmark.

1. Open Docker Desktop, then prepare the project:

   ```bash
   cd agentic-asm
   python3 -m venv .venv  # only if the virtual environment does not exist
   .venv/bin/python -m pip install -r requirements.txt -r lab/requirements.txt
   mkdir -p lab-policy
   ```

2. Start or resume growth and the dashboard:

   ```bash
   LAB_GROWTH_SECONDS=3 LAB_MAX_COLLECTIONS=15 docker compose -f compose.lab.yml up -d --build
   docker compose up -d --build --no-deps agent
   ```

   Open http://localhost:8000/docs for API documentation and http://localhost:8765 for findings and logs. Existing
   collections and patches are retained. These values are tuned for a short, bounded demo: the lab adds one collection
   (a randomly selected scenario type) every 3 seconds and stops automatically at 15, enough to see a good mix of
   templates within about a minute without growing (and consuming memory) forever in the background.
   `LAB_MAX_COLLECTIONS=0` removes the cap for a genuinely unbounded, long-running experiment, but expect
   proportionally more memory and CPU use the longer it runs (see the memory requirements under
   [Quick start](#quick-start)). Use the dashboard's **Lab controls** drawer (or its **Reset to 0** button) to change the
   pace or start over live, without a restart. Refresh Swagger to see new routes. Do not remove "orphan" containers:
   the two Compose files intentionally manage different services under the same project.

3. Record one complete live experiment:

   ```bash
   .venv/bin/python run_live.py --target http://localhost:8000 \
     --observe-seconds 25 --apply --policy-file lab-policy/policy.json
   ```

   This observes growth for 25 seconds, performs one assessment, runs one defender pass, and independently reassesses.
   It saves a timestamped folder under `runs/` (Asia/Dubai time), including `SUMMARY.md`, `metrics.json` and raw
   assessment and defender evidence, and writes the usual dashboard state. It exits after this single sequence; use
   `run_loop.py` for repeated rounds. Run only one assessment or defender writer at a time and stop any scout watcher
   before starting this command. Growth continues during and after the experiment.

4. Alternatively, run the stages one by one:

   ```bash
   .venv/bin/python run_lab_assessment.py --target http://localhost:8000
   .venv/bin/python run_defender.py --target http://localhost:8000
   .venv/bin/python run_defender.py --target http://localhost:8000 \
     --apply --policy-file lab-policy/policy.json
   .venv/bin/python run_lab_assessment.py --target http://localhost:8000
   ```

   The second command previews proposals; the third applies supported policies and verifies them. These commands save
   shared state, but only `run_live.py` creates the consolidated run folder and Markdown summary. In the dashboard,
   **Run assessment** (Assess once tab) supports both VAmPI and the custom API, and custom API rounds refresh discovery
   and run deterministic checks on every collection, with no Ollama involved, by default (see
   [LLM-sampled checks](#llm-sampled-checks-on-the-lab) for the optional cross-check). Defender application is the
   dashboard's **Defend once** tab or the CLI. Current findings update after defense; previous round totals remain
   historical snapshots.

5. To observe discovery alone, run the following and stop it with Ctrl+C before launching another assessment:

   ```bash
   .venv/bin/python run_scout.py --target http://localhost:8000 --interval 5
   ```

6. Pause growth without deleting data when a fixed before/after comparison is needed:

   ```bash
   LAB_GROWTH_SECONDS=0 LAB_MAX_COLLECTIONS=0 docker compose -f compose.lab.yml up -d
   ```

   Repeat step 2's growth command to resume. `docker compose -f compose.lab.yml down` stops the lab while retaining
   its scenario volume and host policy file.

7. Reset the lab's collections from the dashboard instead of deleting the scenario volume. The dashboard's **Reset to
   0** button (in the **Lab controls** drawer) calls the lab's `POST /admin/reset`: it clears every collection and its
   routes, then reseeds to `LAB_INITIAL_COLLECTIONS`, live, with no Docker command or restart. Growth settings
   (interval, cap, templates, odds) are kept as currently configured. Because collections are renumbered from 1, a
   stale policy entry for an old `collection_0001` would silently re-apply to the *new* `collection_0001`, so the
   dashboard button also empties `lab-policy/policy.json` (`"clear_policy": true`). The plain API call below leaves
   the policy alone; empty the file yourself (never delete it under a running lab) if you also want a clean
   remediation slate:

   ```bash
   curl -X POST http://localhost:8765/api/lab-reset \
     -H 'Content-Type: application/json' -d '{"target": "http://localhost:8000"}'
   ```

## Following an API through its versions

`run_versions.py` compares each version of an API with the one before, attacks its endpoints as two users, and repairs
broken ones with a rule in a proxy in front of the API (the guard). A rule is kept only if the attack then fails and normal
use still works, and old repairs are tested again in every version. It is separate from the course system above. [`HANDOFF.md`](HANDOFF.md) explains it in plain words,
with results and limits.

```bash
.venv/bin/python run_versions.py                  # built-in practice shop, versions 1 to 5; no Docker or Ollama
.venv/bin/python run_versions.py --matcher trained   # add our trained model (experimental)
```

The trained Matcher needs `requirements-ml.txt` and the `models/m1/text-model/` folder, which is too large for git.
Without them the simple rules are used. In the dashboard, see the **Matcher** and **Version loop** tabs.

## Metrics

| metric | definition |
|---|---|
| Surface size | Collections and endpoint/method pairs in two OpenAPI snapshots; the latter includes login and health routes. |
| Observed growth rate | Difference in endpoint/method pairs divided by measured observation seconds, multiplied by 60. A short observation window can differ from the configured long-term rate. |
| Assessment outcomes | Number of vulnerable, defended and inconclusive collections, before and after defense. A collection has supporting routes and one selected operation-family finding. `defended` is every currently secure collection; its `patched` subset is only those secure because of a verified defender patch still in effect, not merely because `vulnerability_probability` never made them vulnerable in the first place. The dashboard's assessment chips and `run_live.py`'s metrics both break this out. |
| Remediation rate | Initially vulnerable findings with a verified defender patch **and** a secure independent reassessment, divided by all initially vulnerable findings. No eligible findings produces N/A, not 100%. |
| Defender outcomes | Counts of applied policies, verified fixes, failures and successful rollbacks. |
| Remaining / unresolved | Initially vulnerable findings still vulnerable, or missing/inconclusive, respectively. Unresolved findings never count as repaired. |
| Legitimate-operation preservation | Two positive operation checks per reassessed collection: owner operations for B1–B7, administrator actions for V1. Missing evidence counts as a failed check. Legacy JSON keys keep the `owner_` prefix. |
| Per-template results | Tested scenarios, initially vulnerable cases, verified repairs and remediation rate grouped by B1–B7/V1 or legacy. |
| New exposure during agents | Collections and vulnerabilities first present in reassessment; these are separate from the original remediation denominator. |
| Regressions | Initially defended findings that become vulnerable on reassessment. |
| Phase durations | Observation, assessment, defense including verification, and independent reassessment elapsed seconds. These are not per-finding MTTR. |

Live runs do not read evaluator ground truth, so they do not claim precision, recall or exact introduction-to-detection
latency. The isolated `run_harness.py` compares observed verdicts with known labels and reports classification
counts. Neither mode establishes general LLM effectiveness or coverage of every API flaw.

## Evaluation harness

```bash
.venv/bin/python -m pip install -r requirements.txt -r lab/requirements.txt
.venv/bin/python run_harness.py --output reports/lab-validation.json
.venv/bin/python -m unittest discover -s tests -v
```

The harness creates a disposable lab and isolated agent state. It does not alter running Docker services, existing
scenarios or dashboard history. It uses actual FastAPI routing and lifespan timers through ASGI TestClient, rather than
network sockets, and performs **one assessment followed by one defender pass**; the closed loop is covered by
`tests/test_loop.py`. JSON output records checks, evidence, classification counts, discovery delays, defender duration
and remediation rate. Failures exit nonzero.

Default experiment: start with two collections, grow to 32 at 50 ms intervals, then assess all 32. Random sampling does
not guarantee every type; the separate template test suite explicitly covers all eight in vulnerable and secure modes.
The evaluator alone compares results with private labels. It checks secure negative controls, both ownership
directions, new routes after OpenAPI caching, retained routes, labels absent from the public schema, unchanged ground
truth after repair, and policy and route persistence after app reconstruction. Tests additionally cover rollback,
incorrect policy paths, malformed policy, regressions and newly introduced unpatched collections.

```bash
# Larger controlled run; the timeout must exceed the requested growth duration
.venv/bin/python run_harness.py --collections 20 --growth-seconds 0.1 \
  --timeout 15 --seed 445 --output reports/lab-validation-20.json
```

Interpretation: this validates that **controlled surface growth and real policy remediation work for the supported
authorization templates**. It does not demonstrate arbitrary vulnerability discovery, unlimited-scale stability, LLM
reasoning quality or source-code repair. Fixed tokens and predictable record IDs are lab fixtures. The next research
step is additional resource schemas and vulnerability classes, followed by comparison with VAmPI using equivalent
clean-baseline measurements.

## Roadmap and limitations

1. **Growing lab (implemented):** introduce resource collections over time, publish them in OpenAPI, preserve progress
   across restarts, and keep evaluator-only ground truth outside the public API. Mix secure and vulnerable ownership
   checks.
2. **General attacker (sampled LLM cross-check implemented, exhaustive version future):** extract schemas and auth
   requirements, detect surface changes, and replace exact VAmPI path matching with reusable checks.
   `agents/lab_operator.py` is a first step, a schema-driven prompt/grader pair reused across all 8 lab templates
   instead of one bespoke module each, but it runs on a random sample, not every collection, and still needs a
   human-picked sample size rather than deciding its own scope. Two-user object authorization only; no broader
   reusable-check catalog yet.
3. **Defender (lab adapter implemented):** Watcher reads target-scoped findings, Analyst selects a supported recipe,
   and Responder applies an ownership policy. Closure requires fresh exploit replay and legitimate-user checks. VAmPI
   recipes remain proposals; source-code patch generation and broader adapters are future work.
4. **Closed loop (implemented):** alternate assessment, remediation and verification with scenario changes and
   simulated drift at reproducible round boundaries (`run_loop.py`). Add permission changes, removals and regressions
   as well as new endpoints.
5. **Evaluation (initial harness implemented):** validate timed growth, classify ownership failures against private
   ground truth, and evaluate one defender pass. Broader detection metrics, varied business logic and scale testing
   remain future work. Keep VAmPI as the unchanged benchmark; add crAPI later for transfer testing.

**Current limitations.** The lab's default assessment is a deterministic fixture-based adapter; the optional
LLM-sampled cross-check only exercises a random sample per round against the same 8 known templates, not open-ended
discovery of unknown vulnerability shapes. Neither is a general LLM attacker. Remediation enforces a predefined policy
rather than generating a source patch. The harness validates eight supported types, not arbitrary APIs. Timed growth
selects from the catalog; it does not generate arbitrary business logic. The executable VAmPI attack pipeline still
implements M4; the lab, defender, closed loop and evaluation harness run against the growing custom API.

## Project layout

```
agents/          scout, planner, operator (VAmPI), lab_operator (LLM sample), watcher, analyst, responder
core/            lab checks and policy, template catalog, metrics, shared state store, VAmPI setup
lab/             the growing FastAPI lab (its own Dockerfile and requirements)
gui/             the dashboard: Flask server + one self-contained index.html
tools/           the MCP http_request server the LLM agents call
tests/           unittest suites for the lab, templates, defender, loop, dashboard and metrics
runs/            recorded live runs with raw evidence
orchestrator.py  attacker and defender rounds
run_*.py         entry points: attacker, lab assessment, defender, live, loop, scout, harness, versions
evolve/          version loop: spec comparison, Matcher, attack, repair, guard
devlab/          practice shop with five versions, for development only
ml/, models/     training code for the Matcher, and the trained models
evaluation/      tools for a hand-labelled Matcher test (not run yet)
```

## Contributing

- `state/` and `reports/` are git-ignored (per-run output, not source): nobody needs to `git add` them, and they
  never cause merge conflicts.
- Run one assessment or state writer at a time: file locks are process-local.
- Recommended for a team: a branch rule on `main` requiring a pull request before merging (**Settings → Branches → Add
  rule**), so everyone reviews each other's agent and module changes.

## Team

COE444 course project, Team 1, American University of Sharjah. The final report is
[`COE444-Agentic-ASM-Final-Report-Team1.docx`](COE444-Agentic-ASM-Final-Report-Team1.docx).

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
