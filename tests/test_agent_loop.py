"""The four agents driving the whole loop, with fake proposers in place of a model.
The model proposes; the existing deterministic checks accept or reject every proposal."""
import json
import tempfile
import unittest
from pathlib import Path

import httpx

from research.devlab.app import create_app
from evolve.agents.attacker import AgentAttacker, AgentMatcher, Pick
from evolve.agents.bundle import Agents
from evolve.agents.bypass import Route
from evolve.agents.defender import RuleSpec
from evolve.spec_index import index_spec
from evolve.target import Target
from evolve.version_loop import VersionLoop

FIXTURE = json.loads((Path(__file__).resolve().parent.parent / "research" / "devlab" / "fixture.json").read_text())


def target(app, log=None):
    return Target(json.loads(json.dumps(FIXTURE)),
                  httpx.Client(transport=httpx.WSGITransport(app), base_url="http://api"), log)


class FakeLinks:
    """A mapper or attacker that returns fixed field-to-resource picks per endpoint."""
    def __init__(self, picks=None):
        self.picks = picks or {}

    def propose(self, op, resources):
        return self.picks.get(op.key, [])


class FakeDefender:
    """Offers a few plausible rules for an order flaw, the way a model would from the context.
    The Responder keeps the first that verifies and rolls the rest back."""
    def propose(self, context):
        if context["resource"] != "order" or not context["sent"]:
            return []
        s = context["sent"][0]
        return [RuleSpec("owner_in_reply", field="customer"),
                RuleSpec("owner_of", s["where"], s["field"], "GET /orders/{orderId}", "customer"),
                RuleSpec("in_own_list", s["where"], s["field"], "GET /orders", "[].id")]


class FakeBypass:
    def __init__(self, routes=None):
        self.routes = routes or {}

    def propose(self, resource, endpoints):
        return self.routes.get(resource, [])


def bundle(mapper=None, attacker=None, defender=None, bypass=None):
    return Agents(mapper=AgentMatcher(mapper or FakeLinks()),
                  attacker=AgentAttacker(attacker or FakeLinks()),
                  defender=defender or FakeDefender(),
                  bypass=bypass or FakeBypass())


def run(agents, versions=range(1, 4)):
    with tempfile.TemporaryDirectory() as d:
        loop = VersionLoop(Path(d) / "rules.json", agents.mapper, agents=agents)
        results = loop.run(target(create_app(v)) for v in versions)
    return results


class AgentLoopTests(unittest.TestCase):
    def findings(self, results):
        return {f.operation: f for r in results for f in r.findings}

    def test_defender_agent_repairs_a_generic_order_flaw(self):
        found = self.findings(run(bundle()))
        self.assertIn("GET /orders/{orderId}", found)
        self.assertTrue(found["GET /orders/{orderId}"].repaired)

    def test_a_malformed_rule_leaves_the_flaw_unrepaired(self):
        class Broken:
            def propose(self, context):
                return [RuleSpec("not_a_real_check")]
        found = self.findings(run(bundle(defender=Broken())))
        self.assertIn("GET /orders/{orderId}", found)
        self.assertFalse(found["GET /orders/{orderId}"].repaired)

    def test_a_malformed_source_is_dropped_and_a_good_rule_still_repairs(self):
        # The model can propose a source the guard cannot run ("orders" has no method,
        # "GET /orders" has no {parameter}). These are dropped, the run never crashes, and
        # the well-formed fallback rule still repairs the flaw.
        class BrokenSource:
            def propose(self, context):
                if context["resource"] != "order" or not context["sent"]:
                    return []
                s = context["sent"][0]
                return [RuleSpec("in_own_list", s["where"], s["field"], "orders", "[].id"),
                        RuleSpec("owner_of", s["where"], s["field"], "GET /orders", "customer"),
                        RuleSpec("owner_in_reply", field="customer")]
        found = self.findings(run(bundle(defender=BrokenSource())))
        self.assertIn("GET /orders/{orderId}", found)
        self.assertTrue(found["GET /orders/{orderId}"].repaired)

    def test_attacker_agent_finds_an_oddly_named_field_the_mapper_missed(self):
        # mapper links nothing; the attacker proposes ordNum -> order
        agents = bundle(attacker=FakeLinks({"POST /return-quotes": [Pick("ordNum", "order")]}))
        found = self.findings(run(agents))
        self.assertIn("POST /return-quotes", found)

    def test_bypass_agent_finds_another_route_after_a_repair(self):
        # nobody links return-quotes; once "order" is repaired, the bypass agent names it
        agents = bundle(bypass=FakeBypass({"order": [Route("POST /return-quotes", "ordNum", "order")]}))
        found = self.findings(run(agents))
        self.assertIn("GET /orders/{orderId}", found)      # repaired first, generically
        self.assertIn("POST /return-quotes", found)        # then caught as a bypass

    def test_without_the_bypass_agent_the_odd_field_is_not_reached(self):
        # same as above but no bypass and no attacker link: return-quotes is never attacked
        found = self.findings(run(bundle()))
        self.assertNotIn("POST /return-quotes", found)


if __name__ == "__main__":
    unittest.main()
