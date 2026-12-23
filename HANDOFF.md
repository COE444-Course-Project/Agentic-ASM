# Multi-version API security: what this branch is

Branch `dynamic-agents`, December 2026. The first part is for people. The part called "For your Claude agent" has the exact
details an agent needs to continue the work.

## The short version

- We built a system that follows an API from version to version, attacks each version, repairs what is broken and
  checks whether old repairs still work.
- **It works as a prototype.** It is tested on a small shop we wrote and on one public API (VAmPI).
- **It is not a research result yet.** It has not run on a real API with several versions, and our trained model has shown
  only a small benefit so far.
- We found a question that the four closest papers we read do not answer, and a public set of real flaws to test it on.

## The idea in one minute

APIs change all the time. When a new version comes out, developers add new endpoints and sometimes forget the access check
the old ones had. For example:

> Version 1 has `GET /orders/{orderId}`, and only the owner of an order may read it.
> Version 2 adds `GET /invoices/{invoiceId}`. An invoice shows the same order, but nobody added the check.
> Now Bob can read Alice's order through her invoice.

For each new version, the system:

1. **Finds what is new** by comparing the two OpenAPI files.
2. **Attacks every endpoint it can** as two normal users. Can Bob read or change something that belongs to Alice?
3. **Repairs what is broken** with a rule in a *guard*, a small server that stands in front of the API. The API's own code is not
   touched.
4. **Checks the repair.** The same attack must now fail, and normal users must still get everything they had. If either
   check fails, the rule is taken out again.
5. **Replays all the old attacks**, to see whether the old repairs still work. If one does not, it makes a new repair.

You have to give it a settings file first: two test accounts, how to reset the data, and which pages only some roles may
open. After that it runs without help.

## Where the machine learning is

The **Matcher** answers one question: *which old data does this new endpoint reach?* It is easy when the field is called
`orderId`. It is hard when a developer called it `ordNum`. Simple rules find the easy ones. For the others we trained a text
model on a public collection of API files.

It helps the **attack**: it says which of Alice's values to put in a field with a strange name. We also expected it to
help the repair, by saying whose ownership check to reuse. **So far it does not:** with and without the Matcher, the system
chose the same repair for every flaw that both found.

The Matcher only suggests. A flaw is reported only when the attack really worked.

The trained model is **off by default**. Our design said to use it only after it passed a test on examples checked by
people, and that test has not been done. Turn it on with `--matcher trained`.

## What we built

| Part | What it is | Where |
|---|---|---|
| M0 | The Matcher: simple rules, plus a model we trained | `evolve/matching/`, `research/ml/`, `research/models/m1/` |
| M1 | A practice shop API with 5 versions | `research/devlab/` |
| M2 | The guard and its rules | `evolve/guard.py` |
| Loop | Joins them: find, attack, repair, check, repeat | `evolve/version_loop.py`, `scripts/run_versions.py` |
| Dashboard | Two new tabs, **Matcher** and **Version loop** | `gui/` |

The original course system (`agents/`, `core/`, `lab/`, `orchestrator.py`) is unchanged and still works. It is a separate
system: the VAmPI results in the README (8 of 8) belong to it, not to this branch.

## Results

The saved runs are in `research/results/version-loop/`.

**Practice shop.** Versions 1 to 4 add 10 planted flaws. Version 5 adds no endpoints. It renames a field that our repairs depend
on, and one old endpoint loses its check without any sign of it in the API file.

| Matcher | Planted flaws found | Lost check found | Old repairs that survived version 5 | Made again | False alarms | Requests |
|---|---|---|---|---|---|---|
| Off | 9 of 10 | yes | 3 of 9 | 6 of 6 | 0 | 6,720 |
| Rules only (default) | 9 of 10 | yes | 3 of 9 | 6 of 6 | 0 | 6,716 |
| Rules and trained model | 10 of 10 | yes | 3 of 10 | 7 of 7 | 0 | 7,988 |

- All flaws that were found were repaired, and all normal requests were still answered.
- The repairs that broke in version 5 did not let the attacker back in. They locked the real owner out, because the guard refuses
  when it cannot tell whose data it is.
- The trained model found one more flaw, `POST /return-quotes`, where the order number is called `ordNum`. It did not find
  the other flaws any sooner, and it needed 19% more requests.

**VAmPI, a public vulnerable API that we did not write.** On the vulnerable copy it found and repaired 3 flaws: reading another
user's book secret, changing another user's password, and an open debug page. On the secure copy it reported only the debug
page, which really is open there too. Our settings file lists that page as "admin only", so the system was told where to
look for that one.

**The trained model by itself**, on links the simple rules miss, from 69 API providers it had never seen. The score is average
precision, where 1 is perfect:

| Method | Score |
|---|---|
| Comparing the wording only | 0.30 |
| Adding up the same clues without training | 0.62 |
| Our trained model | **0.74** |

## What these results do not show

Please read this before you put any number in the paper.

- **We wrote the practice shop ourselves**, and we knew what the system looks for. It shows that the system works. It is not
  evidence for a paper. That includes "3 of 9 repairs survived": we chose what version 5 changes.
- **The `ordNum` example is weaker than it looks.** To train the model, we made up short names such as `ordId` and `refCode`,
  and that method can produce exactly `ordNum`. So the model may have seen this kind of name before. Without made-up
  abbreviations the trained model still beats the untrained clues, by 0.10.
- **The 0.74 was measured on answers made automatically from the API files.** Nobody has checked the Matcher against
  answers written by people. The design says such answers may never support a claim in the paper.
- **VAmPI has only one version**, so it tests the attack and the repair, but not the version part or the Matcher.
- **An attack that works is not always a mistake.** Some data is shared on purpose. A person has to decide that, and can list
  such endpoints under `shared` in the settings file.
- The system looks for two kinds of flaw: reaching someone else's data (BOLA), and using a page meant for another role
  (BFLA). It finds role flaws only on endpoints that the settings file lists. It does not look for injection, weak
  passwords or anything else. VAmPI's other known flaws are not reported.
- "Not attacked" and "not decided" do not mean safe. The summary lists those endpoints separately.

## Is this a real contribution?

We put this question to a panel of five AI reviewers with different roles, and then to five more who checked their answers.
The full verdict is in `docs/council-verdict.md`. In short: the engineering is good and works, the possible use is real, and
**it is not yet a contribution for a journal paper**. The trained model should not be the headline.

What could be one is the answer to this question:

> After a leak is repaired, how often do later versions of an API open another way to the same data, and what catches it?

We read the four closest papers we could find, all from 2026. None of them follows an API through several versions
(`docs/related-work.md` has the comparison). This was a short search, not a full literature review.

**Why it could matter in practice:** a team could run this before every release. It shows proven leaks, blocks them until the
code is fixed, and tells the team when an old fix stops working.

## What comes next

1. **Run it on real applications.** The BAC-Bench collection has 46 real access flaws from six open-source applications, with the
   official fixes and working attacks. Other people found and labelled them, so nobody has to label anything by hand.
   Setting the applications up is real work, and we have not tried it yet. Some may have no OpenAPI file. Start with one
   application and three of its versions.
2. **Set a limit.** If fewer than about five applications can be made to work, aim for a tool paper instead of TDSC.
3. **Compare with something.** At least: AuthProbe on the same applications, and simply repeating all access tests at every release.
4. **Decide about the Matcher.** Measure it again on the real applications. If it does not find more flaws, or find them
   sooner, it should become a small part of the paper.
5. **Tell the professor** that the hand-labelled test was skipped, and that the research question has become sharper.

## Try it

You need Python 3.11 or newer. The code is on GitHub, on the branch `dynamic-agents`. The zip holds this guide and the trained
model (`text-model/`), which is too large for git and has to be copied in by hand.

Put the unzipped `m0-matcher-handoff` folder next to your copy of the project. Then, inside the project:

```bash
git fetch origin
git switch dynamic-agents
git pull
cp -R ../m0-matcher-handoff/text-model research/models/m1/text-model
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt -r requirements-ml.txt
.venv/bin/python scripts/run_versions.py
```

On Windows, use `.venv\Scripts\python` and `.venv\Scripts\pip`, and copy the folder in Explorer.

The last command runs all five versions in a few seconds. To add the trained model:

```bash
.venv/bin/python scripts/run_versions.py --matcher trained
```

For the dashboard, start it, open http://localhost:8765, choose the **Version loop** tab and press **Run 5 versions**:

```bash
.venv/bin/python gui/server.py
```

Without the `text-model` folder everything still runs. It uses the simple rules and says so.

---

# For your Claude agent

Read this part, then `docs/superpowers/specs/2026-12-22-multi-version-matcher-design.md` (the approved design) and
`research/results/m0/README.md` (all Matcher measurements and how to rebuild the model).

## Rules for working on this branch

- Do not edit the course system (`agents/`, `core/`, `lab/`, `orchestrator.py`). Everything new sits beside it.
- The README's "Project layout" section says what each folder is for. Notes written before the files were sorted into folders
  (`docs/superpowers/`, `docs/design/`, `runs/`) still use the old paths, such as `devlab/` for `research/devlab/`.
- `evolve/` must never import `research/devlab/`, `research/evaluation/` or `research/ml/`. A test checks this. Only tests may read
  `research/devlab/truth.py`, because it holds the answers.
- Never tune the practice shop so that the Matcher looks better, and never use its results as paper evidence.
- Do not choose model settings on the 69 validation providers. They have already been scored.
- Never report an endpoint as safe unless an attack on it was really refused.
- `research/models/m1` has not passed the hand-labelled gate in section 4 of the design. Do not make it the default before it does.
- Every finding records what triggered it. `matcher` means the plain two-user check could not have built that request.
- Run the system only against APIs you are allowed to attack. It changes data and resets it.

## Flow of one version (`VersionLoop.version` in `evolve/version_loop.py`)

1. `index_spec` reads the OpenAPI file. `surface` compares it with the previous version and gives new and changed endpoints.
2. `Explorer` (`evolve/attack.py`) signs in as each person, reads everything they can list, and records which values are theirs.
3. `_recheck` replays every old attack through the guard. A repair that no longer holds puts its endpoint back in the queue.
4. Every endpoint without a working repair is attacked in every version, also when its part of the API file did not change:
   the server can lose a check without showing it. New and changed endpoints go first.
5. The Matcher links endpoints to resources of earlier versions, at most 3 links each. The first version has no earlier
   resources, so there it links to the version's own. The rules and the agents get the same list.
6. For each endpoint, `Explorer.attempts` builds requests with one person's values and `Judge.run` sends them as the
   other person. The plain request goes first, then one per link if the link gives a different request. Verdicts are
   `violated`, `blocked` or `inconclusive`. If a request has two ids, each is also tried alone (`crossed`). For writes, the
   owner's view before and after is compared and the API is reset.
7. Endpoints listed under `restricted` in the fixture get a role check instead.
8. `Responder.repair` (`evolve/repair.py`) tries single rules, then pairs of rules. They stay only if every attack is blocked
   through the guard and normal use is still served. Otherwise the previous rules are put back.

`Finding.before` says what was known: empty (new flaw), `safe` (an earlier version refused this), `repaired` (the old repair broke)
or `found` (known, never repaired). `old_repairs_leaking` counts broken repairs that let the attack through. The others lock
the owner out.

## The guard (`evolve/guard.py`)

A WSGI proxy that reads `rules.json` on every request. It fails closed: unknown endpoints, the reset endpoint, a broken
rules file and a failed owner lookup are all refused. If a rule reads the body, only JSON of the expected shape is accepted.

| Rule | Meaning |
|---|---|
| `caller_is` | The value in the request must be the caller's own id |
| `owner_in_reply` | The reply names its owner, who must be the caller (reads only) |
| `owner_of` | Look up the object at another endpoint and compare its owner. Uses the `lookup` person if there is one |
| `in_own_list` | The object must appear in the caller's own list |
| `role` | The caller must have one of the given roles |

On reads, staff who could already open everyone's objects keep that access (`Rule.roles`).

## File map

| File | Holds |
|---|---|
| `evolve/spec_index.py`, `resources.py`, `names.py`, `version_diff.py` | Reading specs, resources, names, new endpoints |
| `evolve/matching/` | `rules.py`, `embedding.py`, `learned.py`, `hybrid.py` (rules first, then the model) |
| `evolve/target.py` | One running API: sign-in, requests, reset, request log |
| `evolve/attack.py`, `repair.py`, `guard.py`, `version_loop.py` | Attack and verdict, repair, guard, loop |
| `scripts/run_versions.py` | Command line, saved runs, summary |
| `research/devlab/` | Practice shop, its fixture and answers, and `vampi.json`, the fixture for VAmPI |
| `research/ml/` | Weak labels, fine-tuning, training. Needed only to rebuild the model |
| `research/evaluation/` | Tools for the hand-labelled test, which has not been run |
| `gui/server.py`, `gui/matcher_panel.py`, `gui/static/index.html` | `/api/matcher` and `/api/versions`, and their tabs |

## Commands

```bash
.venv/bin/pip install -r lab/requirements.txt   # only the tests of the course lab need this
.venv/bin/python -m unittest discover -s tests
.venv/bin/python scripts/run_versions.py --matcher trained   # default: rules
.venv/bin/python scripts/run_versions.py --serve 9000
```

`--matcher` takes `none`, `rules` or `trained`. `--serve` keeps the guard running in front of the last version, so you can
attack it by hand. Each run saves `summary.json`, `SUMMARY.md`, `rules.json` and `requests.jsonl` in
`runs/<time>_versions-<name>/`. Tokens are saved only as a keyed hash and passwords are removed.

VAmPI, with the two containers from `docker-compose.yml` running (5001 is the secure copy, 5002 the vulnerable one):

```bash
.venv/bin/python scripts/run_versions.py --fixture research/devlab/vampi.json --url http://localhost:5002
```

## Adding another API

Write a fixture like `research/devlab/fixture.json`, then pass one `--url` per version, oldest first. No code is needed.

| Key | Meaning |
|---|---|
| `name`, `spec` | A name, and the address of the OpenAPI JSON |
| `whoami` | An endpoint that says who the caller is, with the field for the id and, if there is one, the role |
| `login` | Sign-in endpoint and token field. Leave it out if each identity has a fixed `token` |
| `identities` | At least two normal users who each own some data |
| `lookup` | Optional person who may read everything. Lets the guard find an owner the caller cannot see. The guard acts as this person, so use an account that can only read |
| `reset` | Optional request that restores the data. **Without it, nothing that changes data is tested** |
| `restricted` | Endpoints that only some roles may use, for example `{"GET /reports": ["staff"]}` |
| `shared` | Endpoints that show data to everyone on purpose, for example `["GET /projects/{projectId}"]`. They are not attacked |

## The trained model

`research/models/m1/model.json` is a logistic regression over 15 signals. One of them comes from `research/models/m1/text-model/`, a
fine-tuned `all-MiniLM-L6-v2` (87 MB, not in git). `model.json` stores one hash over its weights, vocabulary and settings.
If any of those files is different, the model is refused and the simple rules are used.

Known mistakes: `sortOrder` is wrongly linked to orders, and `buyerId` is not linked to customers. In the loop the model's
threshold is 0 and each endpoint gets at most 3 links, because a wrong link costs a few requests and a missed one can hide
a flaw. In the Matcher tab it uses its normal threshold, so there it does not show the `ordNum` link that the loop finds.

## Where the code differs from the design

- The design did not re-test unchanged endpoints that were never repaired. The code does, because a lost check would go unseen.
  Experiment E3 was meant to measure the requests this saves, so it needs a new plan.
- The approved plan did M0 first and asked for a hand-labelled test before going on. We went on without that
  test, so the trained model is optional.
- Most of M3 (the full loop) is built. M4 (learned order, LLM for uncertain links) is not.
- A repair is written per endpoint. Each rule records where it came from, but there is no separate store of templates.
- The guard has five kinds of rule and tries them in a fixed order. No LLM writes rules.
