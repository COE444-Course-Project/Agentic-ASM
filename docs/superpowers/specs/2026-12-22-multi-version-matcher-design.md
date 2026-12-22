# Multi-version loop with a learned Matcher: design

Status: approved 22 December 2026; the gate and data split in section 4 were corrected while planning M0
Changed while building: see "Where the code differs from the design" in `HANDOFF.md`
Implements: action list, Phase 2 item 1 (multi-version system). Feeds experiments E1 to E5.

## 1. What we are building and why

The course system repairs flaws by switching on checks already written into its own lab. Nothing learns, and new
endpoints never touch old resources. The paper asks a different question: **does a verified authorization repair stay
valid as an API adds endpoints?**

This design adds a loop that runs over API versions. It remembers each confirmed attack as a template, predicts which
new endpoints reach the same resource, tests them, and extends the repair.

**It succeeds if:**
1. It runs on any target with an OpenAPI file and at least two identities, with only a fixture file (identities, lookup identity)
   and no code written for that target.
2. New endpoints can be linked to earlier resources by path, request, response or endpoint links.
3. Every repair is enforced outside the target's code, verified by replay, and rolled back on failure.
4. Each learned or LLM part can be switched off by configuration, so E4 can measure its value.

**Out of scope:** flaws other than BOLA, BFLA and tenant isolation; source-code patches; dashboard changes; the E1 to
E3 baselines and the full run harness, which get their own designs.

## 2. The loop

```
version t arrives
  1 Scout          parse the OpenAPI file; list added, changed and removed endpoints
  2 Re-verify      replay every accepted repair on endpoints that still exist
  3 Matcher        predict which known resource each added or changed endpoint reaches
  4 Scheduler      order the checks under the request budget
  5 Operator       build the request, send it, judge the real response
  6 Responder      extend the rule, replay the attack, run legitimate requests, keep or roll back
  7 Store          save confirmed attacks as templates and outcomes for the Scheduler
```

- In version 1 the template store is empty. Steps 2 and 3 do nothing, and only the generic checks run.
- **Unmatched endpoints still get the generic two-user checks.** Every finding records what triggered it (`template`
  or `generic`), so the Matcher never gets credit for a flaw the generic check found.
- Changed endpoints are included because a new response field can expose a resource on an old path.
- **Known limit:** an unchanged endpoint that was never repaired is not re-tested. That is where the saving in E3 comes
  from, and also a possible loss of recall, so E3 must measure it against the full re-scan.

**How this maps to the paper's agents.** E4 removes one agent at a time, so each needs a clear job:

| Agent | Job in this design |
|---|---|
| Scout | Step 1 |
| Planner | Steps 3 and 4: Matcher, then Scheduler |
| Operator | Step 5 |
| Watcher | Picks confirmed findings and failed re-verifications for repair |
| Analyst | Proposes the rule: the relation and how to find the owner. Tries fixed options first, then the LLM |
| Responder | Applies, verifies and rolls back |

## 3. Components

New code goes in a new `evolve/` package. The course system stays untouched as the frozen version.

| Unit | Job | Depends on |
|---|---|---|
| `spec_index` | Turn an OpenAPI file into normalized operations and fields | nothing |
| `version_diff` | Added, changed and removed operations | `spec_index` |
| `template_store` | Save and load templates and their evidence | nothing |
| `resources` | Build the resource list from version 1 and extend it with each version | `spec_index` |
| `matcher` | Predict endpoint-to-resource links | `spec_index` |
| `scheduler` | Order checks under a budget | past outcomes |
| `binder` | Turn a match and a template into a real request | identities, object inventory |
| `oracle` | Judge a response: violated, blocked or inconclusive | `binder` |
| `analyst` | Propose a rule for a confirmed finding | `template_store`, `resources` |
| `enforcement` | Reverse proxy that applies the rules | rule file |
| `loop` | Run the seven steps and save the raw record | all of the above |

**Where resources come from.** An identifier in a path (`/orders/{id}`) or an object schema with an identifier field
creates a resource. Only resources that already have a template lead to template checks.

`evaluation/` is separate and is the only code that may read ground truth. `evolve/` never imports it, and a test
enforces this.

### Core data types

```python
Field:     operation, location(path|query|body|response), json_path, name, type, format, description
Resource:  id, name, identifier_fields, evidence_operations
Template:  id, flaw(BOLA|BFLA), resource, relation(owner|role|tenant), operation(read|create|update|delete|execute),
           source_version, evidence_id
Match:     operation, resource, via_field, signal(path|request|response|link), score, matcher_version
Outcome:   match_or_generic, verdict(violated|blocked|inconclusive), requests, tokens, seconds, evidence_id
```

```python
class Matcher(Protocol):
    def match(self, operations: list[Operation], resources: list[Resource]) -> list[Match]: ...
```

`RuleMatcher`, `EmbeddingMatcher` and `LearnedMatcher` all implement this interface. That gives the baseline, the
ablation and the method with no change to the loop.

## 4. The Matcher

**Task.** For each field in a new operation, score every known resource, including "none". The input is the field's
name, type, format and description, its neighbouring fields and the path.

**Three levels, compared on the same data:**
1. **Rules:** shared schema reference, path prefix, and normalized name match such as `orderId` to `Order`.
2. **Untrained embeddings:** similarity from a general pretrained text model. AutoRestTest builds its graph in a
   similar way, so this is a required comparison.
3. **Learned:** first a small classifier over rule and similarity features. A fine-tuned small text encoder follows
   only if the classifier leaves a clear gap.

### Training data

Source: public specs from APIs.guru. Shared references alone are **not enough**. They label operations that return the
same object, but not a plain string field such as `orderId` inside an invoice, which is the paper's running example.
VAmPI's spec has no references at all. We therefore use three kinds of weak label:

| Label | How it is made | Weakness |
|---|---|---|
| Same object | Two operations use the same schema component; its name is hidden | Shared wrappers and error types must be removed |
| Embedded object | `Invoice.order -> Order` is rewritten as a plain identifier field | The rewritten field is synthetic |
| Hidden name | An obvious pair such as `orderId`/`Order` has its name masked or abbreviated | Starts from pairs the rules already find |

**Leakage controls**
- Split by provider, never by endpoint, and keep all versions of an API in one split.
- Keep every non-Azure provider with version history for the gold set. The brief found only 53 such APIs that add
  endpoints, too few to share with training, which needs no history. Azure is used for training only.
- Cap the pairs taken from any provider, because Azure dominates the collection.
- Remove component names, `operationId` and tags from the model input wherever they reveal the label.
- Exclude every API used in E1 to E5 from training and tuning.

### Gold test set

Weak labels train the model; they never support a claim. Two people independently label real version pairs from
held-out providers without seeing any matcher output. They label **every** new operation in each sampled pair, since
labelling only suggested matches would hide the misses. We report their agreement, and a third person settles
disagreements. A pilot sets the final size.

### Go/no-go gate

The learned Matcher is used only if, on the gold set:
- every matcher gets the same budget, an average of 3 matches per new endpoint,
- the recall of rules followed by the learned matcher is at least 5 points above the best of three baselines: rules,
  untrained embeddings, and rules followed by untrained embeddings, and
- the 95% confidence interval of that gain, bootstrapped by API, is above zero.

*Correction:* the approved draft capped the learned matcher at the number of matches the rules propose. If the rules are
precise but miss links, no matcher could win under that cap. A wrong match costs only a few requests, so a shared budget
is fairer.

The 5-point margin and the budget are proposals and must be agreed before anyone sees gold results. **If the gate fails, the loop uses
the best simpler matcher and we report the negative result.** The paper's main claim does not depend on ML winning.

### Role of the LLM

The LLM sees only matches whose score falls in an uncertain band set on development data. It returns a resource, a
field and a relation from fixed lists, and invalid output is discarded. Text inside a spec is untrusted, so the model
gets no tools, tokens or credentials at this step. The Analyst's LLM call follows the same rules, and its proposal still
has to pass replay and the acceptance suite.

## 5. The Scheduler

It estimates how likely each check is to find a flaw, using the relation, signal, match score and HTTP method, and
updates after every real outcome. The first version is Thompson sampling over a small set of groups: simple, and able to
learn from few examples.

- It **orders** checks. Without a budget limit, everything still runs.
- With a limit, untested checks are reported as untested, never as safe.
- Its memory resets at the start of every experiment run, so repeated runs stay independent.
- Comparisons: fixed order, random order, and highest match score first.

## 6. Building and judging the attack

**Object inventory.** The loop calls list and create endpoints as each identity and records which objects each one can
legitimately see. This provides user B's real invoice ID when user A attacks.

**Verdicts**
- **Read:** violated only if A receives data that matches B's own view of the object.
- **Write:** violated only if B, reading afterwards, sees the change. State is then restored.
- **Anything else,** including server errors, missing objects and failed cleanup, is inconclusive and never counts
  as safe.

**BFLA needs extra care.** An ordinary user succeeding on an endpoint does not prove a flaw, because the endpoint may be
meant for them. A BFLA or tenant match counts as a violation only when at least one of these holds:
- the call changes or reveals an object belonging to another user or tenant, or
- a supplied policy statement marks the operation as restricted.

Otherwise it is recorded as `needs_review` and counted as missed in the results.

## 7. Enforcement

A **reverse proxy** sits in front of the target, so it works for Python, Java and Kotlin alike. Targets are reachable
only through it.

A rule holds: operation, relation, where the object identifier is, how to find the owner, and the source template.

| Owner lookup | Example |
|---|---|
| Field in the object | `book.owner` |
| The identifier is the caller | `PUT /users/{username}/password` |
| Follow a link | invoice, then `orderId`, then the owner of that order |
| Membership | the object appears in the caller's own list |

- **Reads** can be checked on the response before it is released.
- **Writes** must be checked before forwarding, using a lookup identity supplied with the target's fixtures. If the
  owner cannot be found first, the rule is not accepted.
- **Batches** are denied if any item fails.

**Security requirements**

| Threat | Requirement |
|---|---|
| Forged or unsigned token | Identity comes from the target's own "who am I" endpoint or the fixture, never from decoding the token alone |
| Target itself accepts forged tokens, as VAmPI does | Outside our scope; reported as a limit, since owner rules cannot fix broken login |
| Path tricks: encoding, case, trailing slash | One normalized form is both checked and forwarded |
| Duplicate JSON keys or parameters, method-override headers | Rejected on protected routes |
| Rule file missing or invalid | Protected routes fail closed |
| Object changes owner between check and use | Documented limit; not solved here |
| Tokens in logs | Stored only as a keyed hash |

**Accepting a repair.** The attack reproduces, the rule is applied, the replay is blocked, and the acceptance suite
passes. Any failure restores the previous rules. The held-out suite is used only by `evaluation/`.

## 8. Targets

**Development lab.** A new small API whose later versions add endpoints that reach *existing* resources through each of
the four signals, with secure look-alikes and unrelated endpoints. The team writes it and uses it for tuning only.

**Evaluation targets.** A person outside the team writes the fixtures, flaws, later private versions and both
legitimate-request suites. The team does not see the flaw list. The three private APIs must live in a separate private
repository, never in this one.

## 9. Errors and records

- A missing or invalid OpenAPI file stops that version with an error. It never becomes an empty surface.
- Each run saves its configuration, seed, code commit, target version, spec hash, model name and digest, matcher
  version, and every request and response with tokens removed.
- Metrics are computed later from these records, never inside the loop.

## 10. Testing

- **Unit:** spec parsing (references, inline schemas, cycles, OpenAPI 2 and 3), version diff, rule evaluation, every owner lookup.
- **Matcher:** all four signals, plus negatives such as a generic `id` or `userId` that must not match everything.
- **Proxy:** one bypass test per threat in section 7, and rollback after a broken legitimate request.
- **End to end:** the running example. `/orders/{id}` is repaired in version 1; `/invoices/{invoiceId}` is found and
  repaired in version 2 through `orderId`.
- **Independence:** `evolve/` cannot import `evaluation/`, and no label appears in agent input.

## 11. Order of work

| Step | Output | Decision it gives us |
|---|---|---|
| M0 | `spec_index`, rule matcher, weak labels, gold pilot, first classifier | Is learned matching worth it? |
| M1 | Version diff and development lab | Can we reproduce the running example? |
| M2 | Proxy and rules | Do repairs work outside our own code? |
| M3 | Template store, binder, oracle and full loop | Does it run on VAmPI and the lab unchanged? |
| M4 | Scheduler and LLM for uncertain matches | Do they earn their place? |

Each step gets its own implementation plan. M2 does not depend on M0, so two people can work in parallel.

## 12. Questions for Dr. Haj Hussein

1. **ML in C1:** is a learned Matcher welcome as part of contribution C1, with the gate in section 4?
2. **Freezing on VAmPI:** the course defender never repaired VAmPI. Freeze the lab loop as the course version, or add
   VAmPI repair first?
3. **Who re-tests:** may the Operator run the first test on a matched endpoint, with the Responder replaying it after
   the repair? The action list gives both to the Responder.
4. **Meaning of "still valid" in P(k):** does it cover only the original endpoint, or every endpoint that reaches the
   resource? We assume the original endpoint, with new ones counted under inherited exposure.
5. **BFLA intent:** what may tell the system that a new endpoint is restricted? Without a policy statement, some BFLA
   flaws cannot be told apart from normal use.
6. **Acceptance suite:** will the outside person extend it for each version's new endpoints? Without that, wrong
   denials there go unnoticed until scoring.

## 13. Main risks

| Risk | Response |
|---|---|
| Rules match as well as ML | The M0 gate finds out early; the loop works either way |
| Generic checks already find most BOLA | Report BOLA and BFLA/tenant separately, and record what triggered each finding |
| Owner cannot be determined | Do not accept the rule; count the flaw as unrepaired |
| Few advisory cases have REST and OpenAPI | Do the target inventory now, alongside M0 |
| Weak labels teach only naming habits | Report results separately for gold cases that name rules miss |

## 14. Related work to check before claiming novelty

- [AutoRestTest](https://arxiv.org/abs/2411.07098): embedding-based operation graph with reinforcement learning, for testing.
- [BOLABuster](https://unit42.paloaltonetworks.com/automated-bola-detection-and-ai/): LLM-based endpoint dependencies for BOLA tests.
- [Cross-Evidence Authorization State Learning](https://arxiv.org/abs/2611.00738): runtime BOLA detection that handles
  authorization changes. Newly found and not in the brief's matrix; read in full.
- [BOLA in the Wild](https://arxiv.org/abs/2605.25865): taxonomy from bug-bounty reports; useful for choosing flaw types.

Our searches found no trained endpoint-to-resource matcher used to carry repairs across versions. They were brief, so
this is not yet a novelty claim.
