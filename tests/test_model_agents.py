"""The model behind the agents: bad replies are counted and never crash a run, a missing model stops it,
and every run records which model made it. A fake Ollama answers here, so no model is needed."""
import json
from pathlib import Path
import random
import sys
import tempfile
import unittest
from unittest.mock import patch

import httpx

from evolve.agents.defender import RuleSpec, candidates
from evolve.attack import Explorer
from evolve.guard import Guard, Rule, Rules
from evolve.spec_index import index_spec
from evolve.target import Target
from gui import server
from research.devlab.app import create_app
from scripts import run_memos, run_versions
from scripts.attack_proposer import LocalModel, ModelError

FIXTURE = json.loads((Path(__file__).resolve().parent.parent / "research" / "devlab" / "fixture.json").read_text())
GOOD = {"picks": {"picks": []}, "routes": {"routes": []},
        "rules": {"rules": [{"check": "owner_in_reply", "field": "customer"}]}}
JUNK = [None, 5, "", "x", [], {}, [None], {"a": 1}, True, "GET /orders/{orderId}", "DELETE /orders/{orderId}", "[]", "a[].b", "{", "\x00"]


def target(version, log=None):
    return Target(json.loads(json.dumps(FIXTURE)),
                  httpx.Client(transport=httpx.WSGITransport(create_app(version)), base_url="http://api"), log)


def kind(prompt):
    return next(k for k in GOOD if f'"{k}"' in prompt)


def fake_ollama(replies=None, installed=("qwen2.5:latest",), status=200, prompts=None):
    """replies: what to say per kind of question, as text or as data."""
    def handle(request):
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": n, "digest": "abc123"} for n in installed]})
        asked = json.loads(request.content)
        prompt = asked["messages"][0]["content"]
        if prompts is not None:
            prompts.append((kind(prompt), asked))
        said = {**GOOD, **(replies or {})}[kind(prompt)]
        return httpx.Response(status, json={"message": {"content": said if isinstance(said, str) else json.dumps(said)},
                                            "prompt_eval_count": 10, "eval_count": 2})
    return httpx.MockTransport(handle)


def loop(replies=None, versions=(1, 2), **more):
    model = LocalModel(transport=fake_ollama(replies, **more))
    with tempfile.TemporaryDirectory() as folder:
        results, _ = run_versions.run(lambda log: [target(v, log) for v in versions], "rules", Path(folder) / "run",
                                      lambda text: None, agents=run_versions.build_agents(model)[1])
        saved = json.loads((Path(folder) / "run" / "summary.json").read_text())
        text = (Path(folder) / "run" / "SUMMARY.md").read_text()
    return results, saved, text


class BadReplyTests(unittest.TestCase):
    def test_replies_of_the_wrong_shape_are_counted_and_do_not_stop_the_run(self):
        for name, agent in (("rules", "defender"), ("picks", "mapper"), ("routes", "bypass")):
            for bad in ("not json", "[]", "null", {name: None}, {name: 5}, {name: "x"}, {}):
                with self.subTest(kind=name, reply=bad):
                    # a bypass hunt only starts after a repair, so the defender stays good there
                    results, saved, _ = loop({name: bad}, versions=(1,))
                    self.assertGreater(saved["model"]["agents"][agent]["bad_replies"], 0)
                    self.assertTrue(results[0].findings)

    def test_items_of_the_wrong_shape_are_dropped_and_good_ones_kept(self):
        rules = [None, 5, {"check": 1}, {"check": "owner_of", "where": "path", "field": "orderId", "source": None, "result": "customer"},
                 {"check": "owner_in_reply", "field": 7}, {"check": "owner_in_reply", "field": "customer"}]
        results, saved, _ = loop({"rules": {"rules": rules}}, versions=(1,))
        self.assertTrue(results[0].findings[0].repaired)
        self.assertEqual(saved["model"]["agents"]["defender"]["bad_items"], 5)

    def test_random_rules_never_crash_the_run(self):
        rng = random.Random(444)
        names = ["caller_is", "owner_in_reply", "owner_of", "in_own_list", "role", None, 3]
        rules = [{"check": rng.choice(names), **{k: rng.choice([*JUNK, "path", "reply", "body", "orderId", "customer"])
                                                for k in ("where", "field", "source", "result")}} for _ in range(300)]
        results, _, _ = loop({"rules": {"rules": rules}}, versions=(1,))
        self.assertTrue(results[0].findings)


class RuleSourceTests(unittest.TestCase):
    """A rule's source is a request the guard sends itself, partly as staff. It may only be a read that the API offers."""
    def rules(self, *specs):
        t = target(3)
        explorer = Explorer(t, index_spec(t.spec()).operations)
        attempt = explorer.attempts(explorer.operations["GET /orders/{orderId}"], "alice", None)[0]
        proposer = type("P", (), {"propose": lambda self, context: list(specs)})()
        return candidates(proposer, explorer, attempt, None, "order")

    def test_a_source_that_changes_data_or_does_not_exist_is_dropped(self):
        for source in ("DELETE /orders/{orderId}", "POST /orders/{orderId}/cancel", "GET /made-up/{id}", "GET /orders", ""):
            self.assertEqual(self.rules(RuleSpec("owner_of", "path", "orderId", source, "customer")), [], source)
        for source in ("POST /reset", "GET /orders/{orderId}", "GET /made-up"):
            self.assertEqual(self.rules(RuleSpec("in_own_list", "path", "orderId", source, "[].id")), [], source)

    def test_another_parameter_name_still_means_the_same_endpoint(self):
        [rule] = self.rules(RuleSpec("owner_of", "path", "orderId", "GET /orders/{id}", "customer"))
        self.assertEqual(rule.source, "GET /orders/{orderId}")


class GuardFuzzTests(unittest.TestCase):
    def test_any_rule_that_can_be_built_refuses_strangers_without_crashing(self):
        t = target(1)
        operations, rng = index_spec(t.spec()).operations, random.Random(444)
        built = 0
        with tempfile.TemporaryDirectory() as folder:
            rules = Rules(Path(folder) / "rules.json")
            guard = httpx.Client(transport=httpx.WSGITransport(Guard(t, operations, rules)), base_url="http://guard")
            words = [*JUNK, "orderId", "customer", "id", "GET /orders/{a}/{b}", "GET /made-up", "nope", "GET  "]
            for _ in range(3000):
                values = [rng.choice(["path", "query", "body", "reply", *JUNK]), *(rng.choice(words) for _ in range(3))]
                try:
                    rule = Rule("GET /orders/{orderId}", rng.choice(["caller_is", "owner_in_reply", "owner_of", "in_own_list"]), *values)
                except ValueError:
                    continue
                built += 1
                rules.write([rule])
                reply = guard.get("/orders/ord-7f3a", headers=t.headers("bob"))
                self.assertIn(reply.status_code, (400, 401, 403, 502, 503), rule)
        self.assertGreater(built, 100)

    def test_looking_up_an_owner_never_changes_data(self):
        t = target(4)
        with tempfile.TemporaryDirectory() as folder:
            rules = Rules(Path(folder) / "rules.json")
            guard = httpx.Client(transport=httpx.WSGITransport(Guard(t, index_spec(t.spec()).operations, rules)), base_url="http://guard")
            before = t.send("alice", "GET", "/addresses").data
            for rule in (Rule("GET /addresses/{addressId}", "owner_of", "path", "addressId", "DELETE /addresses/{addressId}", "customer"),
                         Rule("GET /addresses/{addressId}", "in_own_list", "path", "addressId", "DELETE /addresses/adr-11", "[].id")):
                rules.write([rule])
                self.assertEqual(guard.get("/addresses/adr-11", headers=t.headers("alice")).status_code, 403)
            self.assertEqual(t.send("alice", "GET", "/addresses").data, before)

    def test_a_rule_field_that_is_not_text_is_refused(self):
        for bad in (5, None, ["path"], {"a": 1}):
            with self.assertRaises(ValueError):
                Rule("GET /orders/{orderId}", "owner_in_reply", field=bad)


class MissingModelTests(unittest.TestCase):
    def test_a_model_that_is_off_stops_before_the_run(self):
        def refuse(request):
            raise httpx.ConnectError("refused")
        with self.assertRaisesRegex(ModelError, "Is Ollama running"):
            run_versions.build_agents(LocalModel(transport=httpx.MockTransport(refuse)))

    def test_a_model_that_is_not_installed_stops_before_the_run(self):
        with self.assertRaisesRegex(ModelError, "ollama pull qwen2.5"):
            run_versions.build_agents(LocalModel(transport=fake_ollama(installed=("llama3.2:latest",))))

    def test_a_model_that_fails_during_the_run_stops_it(self):
        with self.assertRaisesRegex(ModelError, "500"):
            loop(status=500)

    def test_a_model_that_is_too_slow_stops_the_run(self):
        def slow(request):
            if request.url.path == "/api/tags":
                return httpx.Response(200, json={"models": [{"name": "qwen2.5:latest"}]})
            raise httpx.ReadTimeout("slow")
        with self.assertRaisesRegex(ModelError, "MODEL_TIMEOUT"):
            LocalModel(transport=httpx.MockTransport(slow)).ask("mapper", "hello", "picks")


    def test_the_commands_and_the_dashboard_say_so(self):
        missing = ModelError("the model qwen2.5 is not installed")
        for script, argv in ((run_versions, ["--agents"]), (run_memos, ["--agents"]), (run_versions, ["--matcher", "agent"])):
            broken = patch("scripts.attack_proposer.LocalModel.check", side_effect=missing)
            with self.subTest(argv=argv), broken, tempfile.TemporaryDirectory() as folder, \
                    patch.object(sys, "argv", ["x", *argv, "--output", str(Path(folder) / "run")]):
                with self.assertRaisesRegex(SystemExit, "Stopped: the model qwen2.5 is not installed"):
                    script.main()
                self.assertFalse((Path(folder) / "run").exists())
        with patch("scripts.attack_proposer.LocalModel.check", side_effect=missing):
            server._agentic_worker("practice", "agents") if server.versions_lock.acquire(blocking=False) else self.fail("busy")
        self.assertEqual(server._agents_run["error"], str(missing))

    def test_agents_and_a_matcher_cannot_be_combined(self):
        for script in (run_versions, run_memos):
            with patch.object(sys, "argv", ["x", "--agents", "--matcher", "rules"]), patch("sys.stderr"), self.assertRaises(SystemExit) as stop:
                script.main()
            self.assertEqual(stop.exception.code, 2)


class RecordTests(unittest.TestCase):
    def test_a_run_records_the_model_its_settings_and_its_use(self):
        _, saved, text = loop()
        model = saved["model"]
        self.assertEqual((model["name"], model["digest"], model["temperature"], model["seed"]), ("qwen2.5", "abc123", None, None))
        defender = model["agents"]["defender"]
        self.assertEqual((defender["input_tokens"], defender["output_tokens"]), (defender["calls"] * 10, defender["calls"] * 2))
        self.assertIn("Model: qwen2.5", text)

    def test_settings_reach_the_model(self):
        prompts = []
        LocalModel(temperature=0.0, seed=7, transport=fake_ollama(prompts=prompts)).ask("mapper", '"picks"', "picks")
        self.assertEqual(prompts[0][1]["options"], {"temperature": 0.0, "seed": 7})

    def test_a_rules_run_records_that_no_model_was_used(self):
        with tempfile.TemporaryDirectory() as folder:
            run_versions.run(lambda log: [target(1, log)], "rules", Path(folder) / "run", lambda text: None)
            self.assertIsNone(json.loads((Path(folder) / "run" / "summary.json").read_text())["model"])


class FirstVersionTests(unittest.TestCase):
    def test_mapper_and_attacker_are_asked_about_a_single_version(self):
        prompts = []
        _, saved, _ = loop(versions=(4,), prompts=prompts)
        agents = saved["model"]["agents"]
        self.assertGreater(agents["mapper"]["calls"], 0)
        self.assertGreater(agents["attacker"]["calls"], 0)
        self.assertTrue(all("Known resources: []" not in asked["messages"][0]["content"] for _, asked in prompts))

    def test_their_guess_finds_a_flaw_there(self):
        class Picks:
            def propose(self, op, resources):
                from evolve.agents.attacker import Pick
                return [Pick("ordNum", "order")] if op.key == "POST /return-quotes" else []
        agents = run_versions.build_agents(LocalModel(transport=fake_ollama()))[1]
        agents.mapper.proposer = Picks()
        with tempfile.TemporaryDirectory() as folder:
            results, _ = run_versions.run(lambda log: [target(4, log)], "rules", Path(folder) / "run", lambda text: None, agents=agents)
        self.assertIn("POST /return-quotes", [f.operation for f in results[0].findings])

    def test_the_rules_side_gets_the_same_information(self):
        with tempfile.TemporaryDirectory() as folder:
            results, _ = run_versions.run(lambda log: [target(4, log)], "rules", Path(folder) / "run", lambda text: None)
        self.assertTrue(results[0].links)


if __name__ == "__main__":
    unittest.main()
