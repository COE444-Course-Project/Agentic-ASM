# Agentic loop: language-model agents in each role

A design for turning the version loop into a set of grounded AI agents, and for
measuring them against the rule-only version we already have.

Written 2026-12-22. This is a design to review, not built yet.

## Why

The system is called Agentic-ASM, but very little of it uses AI. In the course
system only the attacker calls a model. The planner, analyst and defender are
fixed rules. The new version loop is all rules apart from the optional Matcher.

The paper brief asks for AI agents that attack and defend, compared against the
same pipeline with no AI. So two things are true at once: we want real agents,
and the rule-only loop we already built becomes the baseline those agents are
measured against. Nothing we have done is wasted.

## The one rule that keeps the agents honest

The model proposes, and plain code decides.

Every agent returns a suggestion. A claim like "this is a leak" or "this repair
works" is accepted only when our existing deterministic checks prove it with
real HTTP traffic. No number we report ever comes from the model's own words.
This is what keeps each agent grounded and keeps the evidence trustworthy. We
already have this checking code: the Judge in `evolve/attack.py` and the
accept-or-rollback logic in `evolve/repair.py`.

## The four agents

Each agent has one job and one way to be checked.

### Mapper
- Sees: one new endpoint's name, parameters, description and schema, plus the
  resources seen in earlier versions.
- Returns: up to three guesses, each saying which resource the endpoint reaches,
  which owner value to try, and who should be allowed in.
- Tools: the Matcher (rules, plus the optional trained model) becomes a tool the
  Mapper can call rather than the whole answer.
- Checked by: the attack that follows either works or it does not. A wrong guess
  costs a few requests and nothing else.

### Attacker
- Sees: one endpoint, the Mapper's guesses, and what Bob and Alice each own.
- Returns: a short sequence of requests to try, including attacks that take more
  than one step (read something as Bob, then use a value from it to reach
  Alice's object).
- Tools: the HTTP client, through the same MCP `http_request` tool the current
  operator uses.
- Checked by: the Judge compares what came back against Alice's real data.

### Defender
- Sees: one proven attack, the endpoint, and what normal use looks like.
- Returns: one guard rule (an ownership check, a role check, or a field
  allowlist).
- Checked by: replay the attack, which must now fail, and replay normal use,
  which must still pass. Same accept-or-rollback as today.

### Bypass hunter
- Sees: an accepted repair, the endpoint, its sibling endpoints, and the next
  version's new endpoints.
- Returns: other requests that might reach the same data another way.
- Checked by: the Judge, like the Attacker.

The Bypass hunter is the one closest to the paper's main question: after a leak
is fixed, how often does a later version open another path to the same data?

## The baseline is built in

Three of these four jobs already have a rule-only version in the code: the
Matcher for the Mapper, the Explorer and Judge for the Attacker, and the
proposals logic for the Defender. The Bypass hunter is only half there. Today
the loop re-runs the old attacks on each new version and catches a repair that
stopped working, but it does not search sibling paths for a brand-new route to
the same data. So the rule-only bypass hunter is a smaller thing than the agent,
and we say so when we compare them.

With that noted, the comparison needs no second system. The loop runs one of two
ways:

- `--agents off`: today's rules decide everything.
- `--agents on`: the model proposes, the same rules verify.

Both go through the identical checks, so a flaw found by one and missed by the
other is a real difference, not a difference in how we scored it.

## What we measure (maps to the brief's experiments)

- E1, the repair loop: flaws found, flaws repaired, normal requests wrongly
  denied, and cost in tokens, time and requests. Rules against agents, on each
  target.
- E4, ablation: turn off one agent at a time and re-run, to see what each one is
  worth.
- E5, robustness: repeat with different models. The agents must let the model be
  swapped, which the brief wants anyway.

## Which app to test on

### The growing API we built: yes, as the controlled test
It is well suited for part of this and weak for another part, so be honest about
both.

Good: it hides its answers, so we can measure recall exactly. It grows and
versions, so it tests the version question. It is ours and safe to attack, and
it is cheap to run.

Weak: it is generated from eight flaw templates with regular paths, so the rules
already do very well on it (nine of ten in the practice shop). There is little
room for AI to beat rules here, because the lab was built to be found by rules.

Use it as the backbone for the loop, the version experiments (E2) and the
ablations (E4), where exact labels matter most.

### One real app, for external validity
A regular lab cannot show that AI helps on messy real APIs. We need at least one
real target.

- VAmPI: already in the repo, runs in Docker, realistic enough. It has one
  version and today we only attack it. Cheapest real target to start with.
- BAC-Bench: 46 real access flaws in six real applications, each with the
  official patch, an attack script, a normal-use test and a Docker environment.
  This is the serious comparison. Its repository states no licence, so we ask the
  authors before copying anything in. Each flaw is one fixed version, so it tests
  repair-and-verify, not the version question.
- Later, the brief names real version histories (the WebFuzzing Dataset and
  APIs.guru) for the base rate and E2. Part of that work is assigned to someone
  outside the student team, so we do not build it here.

Recommendation: keep the growing API as the controlled backbone, add VAmPI as
the first real target now, and plan BAC-Bench as the real rules-against-agents
comparison once the licence question is settled.

## Local limits

One model is installed (qwen2.5, 7B) on a 16 GB machine. It runs but is small
and slow. So:

- Keep prompts short and sample rather than try everything when a target is
  large. The current `agents/lab_operator.py` already samples.
- Make the model a setting, not a hard-wired choice, so bigger or hosted models
  can be tried for E5.
- Expect the rule-only baseline to stay far faster and cheaper. That is part of
  the result, not a problem to hide.

## Honest risks

- On the regular lab, AI may not beat the rules. A fair outcome is rules winning
  on the regular target and agents winning on a messy real one. Both are results
  the paper can use.
- The multi-step attacker is where AI could genuinely beat rules, and also the
  hardest to keep grounded and the slowest. Build it carefully.
- A 7B local model is weak. Results will move with the model (E5), so no single
  run settles anything.

## Build order

1. Attacker. Most likely to beat the rules, and it feeds the other three.
2. Bypass hunter. Closest to the paper's main question.
3. Defender.
4. Mapper, with the Matcher folded in as a tool.

Each step ends with the same two-way run (rules against agents) on the growing
API, so we see its effect before moving on.
