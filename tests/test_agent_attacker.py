"""The attacker agent's first slice: a model proposes which field of a new endpoint
reaches which resource, and the existing attack code turns that into a real cross-user
request and judges it. The model only proposes; a leak is reported only when it works."""
import json
import tempfile
import unittest
from pathlib import Path

import httpx

from research.devlab.app import create_app
from evolve.agents.attacker import AgentMatcher, Pick
from evolve.attack import Explorer, Judge
from evolve.resources import build_resources
from evolve.spec_index import index_spec
from evolve.target import Target
from evolve.version_loop import VersionLoop

FIXTURE = json.loads((Path(__file__).resolve().parent.parent / "research" / "devlab" / "fixture.json").read_text())


def target(app, log=None):
    return Target(json.loads(json.dumps(FIXTURE)),
                  httpx.Client(transport=httpx.WSGITransport(app), base_url="http://api"), log)


class FakeProposer:
    """Stands in for the language model, so the tests need no Ollama."""
    def __init__(self, picks):
        self.picks = picks

    def propose(self, op, resources):
        return self.picks.get(op.key, [])


class AgentMatcherTests(unittest.TestCase):
    def setUp(self):
        self.index = index_spec(target(create_app(3)).spec())
        self.resources = build_resources(self.index)
        self.op = next(o for o in self.index.operations if o.key == "POST /return-quotes")

    def test_a_pick_becomes_a_link_from_field_to_resource(self):
        m = AgentMatcher(FakeProposer({"POST /return-quotes": [Pick("ordNum", "order")]}))
        matches = m.match([self.op], self.resources)
        self.assertEqual([(x.operation, x.via_field, x.resource) for x in matches],
                         [("POST /return-quotes", "ordNum", "order")])

    def test_a_field_the_endpoint_does_not_have_is_dropped(self):
        m = AgentMatcher(FakeProposer({"POST /return-quotes": [Pick("madeUpField", "order")]}))
        self.assertEqual(m.match([self.op], self.resources), [])

    def test_a_resource_that_does_not_exist_is_dropped(self):
        m = AgentMatcher(FakeProposer({"POST /return-quotes": [Pick("ordNum", "dragon")]}))
        self.assertEqual(m.match([self.op], self.resources), [])

    def test_no_picks_means_no_links(self):
        self.assertEqual(AgentMatcher(FakeProposer({})).match([self.op], self.resources), [])


class AgentAttackTests(unittest.TestCase):
    def test_the_agents_link_drives_a_real_cross_user_leak(self):
        t = target(create_app(3))
        index = index_spec(t.spec())
        explorer = Explorer(t, index.operations)
        op = explorer.operations["POST /return-quotes"]
        [match] = AgentMatcher(FakeProposer({"POST /return-quotes": [Pick("ordNum", "order")]})).match(
            [op], build_resources(index))
        # the endpoint takes a single id, so the attack is bob sending alice's order id
        full = explorer.attempts(op, "alice", match)[0]
        self.assertEqual(Judge(explorer).run(full, "bob").verdict, "violated")

    def test_the_loop_reports_the_odd_field_flaw_when_the_agent_points_at_it(self):
        with tempfile.TemporaryDirectory() as d:
            loop = VersionLoop(Path(d) / "rules.json",
                               AgentMatcher(FakeProposer({"POST /return-quotes": [Pick("ordNum", "order")]})))
            results = loop.run(target(create_app(v)) for v in range(1, 4))
        found = {f.operation for r in results for f in r.findings}
        self.assertIn("POST /return-quotes", found)


if __name__ == "__main__":
    unittest.main()
