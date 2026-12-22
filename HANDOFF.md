# Multi-version API security: what this branch is

Branch `m0-matcher`, December 2026. The first part is for people. The part called "For your Claude agent" has the exact
details an agent needs to continue the work.

## The idea in one minute

APIs change all the time. When a new version comes out, developers add new endpoints and sometimes forget the access check
the old ones had.

> Version 1 has `GET /orders/{orderId}`, and only the owner of an order may read it.
> Version 2 adds `GET /invoices/{invoiceId}`. An invoice shows the same order, but nobody added the check.
> Now Bob can read Alice's order through her invoice.

This branch adds a system that follows an API from version to version and does four things by itself:

1. **Finds what is new** by comparing the two OpenAPI files.
2. **Attacks it** as two normal users. Can Bob read or change something that belongs to Alice?
3. **Repairs it** with a rule in a *guard*, a small server that stands in front of the API. The API's own code is not touched.
4. **Checks the repair.** The same attack must now fail, and normal users must still get everything they had. If either
   check fails, the rule is taken out again.

On every later version it also replays all the old attacks, to see whether the old repairs still hold.

## Where the machine learning is

The **Matcher** answers one question: *which old data does this new endpoint reach?* It is easy when the field is called
`orderId`. It is hard when a developer called it `ordNum`. Simple rules find the easy ones. A text model that we trained
on a public collection of 1,283 API files finds many of the others.

It sits before the attack and before the repair, and helps both:

- **Attack:** it says which of Alice's values to put in a field with a strange name.
- **Repair:** it says whose ownership check to reuse.

The Matcher only suggests. A flaw is reported only when the attack really worked.

## What we built

| Part | What it is | Where |
|---|---|---|
| M0 | The Matcher: simple rules, plus a model we trained | `evolve/matching/`, `ml/`, `models/m1/` |
| M1 | A practice shop API with 4 versions and 10 planted flaws | `devlab/` |
| M2 | The guard and its rules | `evolve/guard.py` |
| Loop | Joins them: find, attack, repair, check, repeat | `evolve/version_loop.py`, `run_versions.py` |
| Dashboard | Two new tabs, **Matcher** and **Version loop** | `gui/` |

The original course system (`agents/`, `core/`, `lab/`, `orchestrator.py`) is unchanged and still works.

## Results

**Practice shop, 4 versions, 10 planted flaws**

| Matcher | Flaws found | Repaired | False alarms | Normal use |
|---|---|---|---|---|
| Off | 9 of 10 | 9 | 0 | all served |
| Rules only | 9 of 10 | 9 | 0 | all served |
| Rules and trained model | **10 of 10** | 10 | 0 | all served |

The one that only the trained model finds is `POST /return-quotes`, where the order number is called `ordNum`.

**VAmPI, a public vulnerable API that we did not write.** We gave it one settings file and no special code. On the
vulnerable copy it found and repaired 3 flaws: reading another user's book secret, changing another user's password, and
an open debug page. On the secure copy it reported only the debug page, which really is open there too.

**The trained model by itself**, on links the simple rules miss, from 69 API providers it had never seen (1 is perfect):

| Method | Score |
|---|---|
| Comparing the wording only | 0.30 |
| Adding up the same clues without training | 0.62 |
| Our trained model | **0.74** |

## What these results do not show

Please read this before you put any number in the paper.

- **We wrote the practice shop ourselves**, and we knew what the system looks for. It proves that the system works. It is
  not evidence for a paper.
- **The trained model made the difference on one endpoint out of ten.** That is an example, not a measured benefit. The
  plain two-user attack found the other nine without it.
- **The 0.74 was measured on answers made automatically from the API files.** Nobody has checked the Matcher against
  answers written by people.
- **VAmPI has only one version**, so it tests the attack and the repair, but not the version part or the Matcher.
- The system looks for two kinds of flaw: reaching someone else's data (BOLA), and using a page meant for another role
  (BFLA). It finds role flaws only on endpoints that the settings file lists. It does not look for injection, weak
  passwords or anything else. VAmPI's other known flaws are not reported.
- "Not attacked" and "not decided" do not mean safe. The summary lists those endpoints separately.

## Try it

You need Python 3.11 or newer. The zip holds this guide, the branch (`m0-matcher.bundle`) and the trained model
(`text-model/`). The model is too large for git, so it always has to be copied in by hand.

Put the unzipped `m0-matcher-handoff` folder next to your copy of the project. Then, inside the project:

```bash
git fetch ../m0-matcher-handoff/m0-matcher.bundle m0-matcher:m0-matcher
git switch m0-matcher
cp -R ../m0-matcher-handoff/text-model models/m1/text-model
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt -r requirements-ml.txt
.venv/bin/python run_versions.py
```

On Windows, use `.venv\Scripts\python` and `.venv\Scripts\pip`, and copy the folder in Explorer.

The last command runs all four versions in a few seconds. To see the difference without the Matcher:

```bash
.venv/bin/python run_versions.py --matcher none
```

For the dashboard, start it, open http://localhost:8765, choose the **Version loop** tab and press **Run 4 versions**:

```bash
.venv/bin/python gui/server.py
```

Without the `text-model` folder everything still runs. It uses the simple rules and says so.

## What comes next

1. **More real targets with several versions.** This matters most. Someone other than us should choose or write them.
2. **Measure the Matcher where it counts:** how many more flaws are found, and how much sooner, with it than without it.
   With a limit on requests, going to the right endpoint first should matter more than it does now.
3. **Labels made by people**, at least a small set, to check the 0.74. Only 11 public pairs of API versions are usable
   under our current rules, so this needs a decision first (see `results/m0/README.md`).
4. **A smarter order of attack** that learns which endpoints are worth trying first (M4 in the design).

---

# For your Claude agent

Read this part, then `docs/superpowers/specs/2026-12-22-multi-version-matcher-design.md` (the approved design) and
`results/m0/README.md` (all Matcher measurements and how to rebuild the model).

## Rules for working on this branch

- Do not edit the course system (`agents/`, `core/`, `lab/`, `orchestrator.py`). Everything new sits beside it.
- `evolve/` must never import `devlab/`, `evaluation/` or `ml/`. A test checks this. Only tests may read
  `devlab/truth.py`, because it holds the answers.
- Never tune the practice shop so that the Matcher looks better, and never use its results as paper evidence.
- Do not choose model settings on the 69 validation providers. They have already been scored.
- Never report an endpoint as safe unless an attack on it was really refused.
- Every finding records what triggered it. `matcher` means the plain two-user check could not have built that request.
- Run the system only against APIs you are allowed to attack. It changes data and resets it.

## Flow of one version (`VersionLoop.version` in `evolve/version_loop.py`)

1. `index_spec` reads the OpenAPI file. `surface` compares it with the previous version and gives new and changed endpoints.
2. `Explorer` (`evolve/attack.py`) signs in as each person, reads everything they can list, and records which values are theirs.
3. `_recheck` replays every old attack through the guard. A repair that no longer holds puts its endpoint back in the queue.
4. The Matcher links the new endpoints to resources of earlier versions, at most 3 links each. The first version has no
   earlier resources, so it is skipped there.
5. For each endpoint, `Explorer.attempts` builds requests with one person's values and `Judge.run` sends them as the
   other person. The plain request goes first, then one per link if the link gives a different request. Verdicts are
   `violated`, `blocked` or `inconclusive`. For writes, the owner's view before and after is compared and the API is reset.
6. Endpoints listed under `restricted` in the fixture get a role check instead.
7. `Responder.repair` (`evolve/repair.py`) tries rules one at a time. A rule stays only if every attack is blocked through
   the guard and normal use is still served. Otherwise the previous rules are put back.

## The guard (`evolve/guard.py`)

A WSGI proxy that reads `rules.json` on every request. It fails closed: unknown endpoints, the reset endpoint, a broken
rules file and a failed owner lookup are all refused.

| Rule | Meaning |
|---|---|
| `caller_is` | The value in the request must be the caller's own id |
| `owner_in_reply` | The reply names its owner, who must be the caller (reads only) |
| `owner_of` | Look up the object at another endpoint and compare its owner. Uses the `lookup` person if there is one |
| `in_own_list` | The object must appear in the caller's own list |
| `role` | The caller must have one of the given roles |

## File map

| File | Holds |
|---|---|
| `evolve/spec_index.py`, `resources.py`, `names.py`, `version_diff.py` | Reading specs, resources, names, new endpoints |
| `evolve/matching/` | `rules.py`, `embedding.py`, `learned.py`, `hybrid.py` (rules first, then the model) |
| `evolve/target.py` | One running API: sign-in, requests, reset, request log |
| `evolve/attack.py`, `repair.py`, `guard.py`, `version_loop.py` | Attack and verdict, repair, guard, loop |
| `run_versions.py` | Command line, saved runs, summary |
| `devlab/` | Practice shop, its fixture and answers, and `vampi.json`, the fixture for VAmPI |
| `ml/` | Weak labels, fine-tuning, training. Needed only to rebuild the model |
| `evaluation/` | Tools for the hand-labelled test, which has not been run |
| `gui/server.py`, `gui/matcher_panel.py`, `gui/static/index.html` | `/api/matcher` and `/api/versions`, and their tabs |

## Commands

```bash
.venv/bin/pip install -r lab/requirements.txt   # only the tests of the course lab need this
.venv/bin/python -m unittest discover -s tests
.venv/bin/python run_versions.py --matcher trained
.venv/bin/python run_versions.py --serve 9000
```

`--matcher` takes `none`, `rules` or `trained`. `--serve` keeps the guard running in front of the last version, so you can
attack it by hand. Each run saves `summary.json`, `SUMMARY.md`, `rules.json` and `requests.jsonl` in
`runs/<time>_versions-<name>/`. Tokens are saved only as a keyed hash and passwords are removed.

VAmPI, with the two containers from `docker-compose.yml` running (5001 is the secure copy, 5002 the vulnerable one):

```bash
.venv/bin/python run_versions.py --fixture devlab/vampi.json --url http://localhost:5002
```

## Adding another API

Write a fixture like `devlab/fixture.json`, then pass one `--url` per version, oldest first. No code is needed.

| Key | Meaning |
|---|---|
| `name`, `spec` | A name, and the address of the OpenAPI JSON |
| `whoami` | An endpoint that says who the caller is, with the field for the id and, if there is one, the role |
| `login` | Sign-in endpoint and token field. Leave it out if each identity has a fixed `token` |
| `identities` | At least two normal users who each own some data |
| `lookup` | Optional person who may read everything. Lets the guard find an owner the caller cannot see |
| `reset` | Optional request that restores the data. **Without it, nothing that changes data is tested** |
| `restricted` | Endpoints that only some roles may use, for example `{"GET /reports": ["staff"]}` |

## The trained model

`models/m1/model.json` is a logistic regression over 15 signals. One of them comes from `models/m1/text-model/`, a
fine-tuned `all-MiniLM-L6-v2` (87 MB, not in git). `model.json` stores one hash over its weights, vocabulary and settings.
If any of those files is different, the model is refused and the simple rules are used.

Known mistakes: `sortOrder` is wrongly linked to orders, and `buyerId` is not linked to customers. In the loop the model's
threshold is 0 and each endpoint gets at most 3 links, because a wrong link costs a few requests and a missed one can hide
a flaw. In the Matcher tab it uses its normal threshold, so there it does not show the `ordNum` link.

## Where the code differs from the design

- The approved plan did M0 first and asked for a hand-labelled test before going on. We went on without that test.
- Most of M3 (the full loop) is built. M4 (learned order, LLM for uncertain links) is not.
- A repair is written per endpoint. Each rule records where it came from, but there is no separate store of templates.
- The guard has five kinds of rule and tries them in a fixed order. No LLM writes rules.
