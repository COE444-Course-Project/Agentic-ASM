"""The version loop against the growing lab, run inside the test."""
import json
from pathlib import Path
import tempfile
import unittest

from fastapi.testclient import TestClient
import httpx

from evolve.matching.rules import RuleMatcher
from evolve.target import Target, TargetError
from evolve.version_loop import VersionLoop
from lab.app import Settings, create_app
from scripts import agentic_targets

ALICE, BOB = ({"name": who, "token": who} for who in ("alice", "bob"))
LEAKS = {"B1": "GET /documents/{id}", "B2": "POST /exports", "B3": "GET /projects/{project_id}/files/{file_id}",
         "B5": "PATCH /documents/{id}", "B7": "GET /organisations/{org_id}/invoices/{id}", "V1": "POST /admin/users/{id}/disable"}


class InProcess(httpx.BaseTransport):
    def __init__(self, client):
        self.client = client

    def handle_request(self, request):
        reply = self.client.request(request.method, request.url.raw_path.decode(), headers=dict(request.headers), content=request.read())
        return httpx.Response(reply.status_code, headers={"content-type": reply.headers.get("content-type", "")}, content=reply.content)


class LabCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def targets(self, *templates, leaky=1.0, collections=1, growth_seconds=0):
        name = "-".join(templates) + str(leaky)
        app = create_app(Settings(state_file=self.folder / f"{name}.json", policy_file=self.folder / "policy.json", growth_seconds=growth_seconds,
                                  initial_collections=collections, max_collections=15, template_ids=templates, vulnerability_probability=leaky))
        client = TestClient(app)
        return agentic_targets.growing_targets("http://lab", None, InProcess(client))

    def attack(self, *templates, **settings):
        [target] = self.targets(*templates, **settings)
        return VersionLoop(self.folder / "rules.json", RuleMatcher()).version(target)


class GrowingLabTests(LabCase):
    def test_each_leak_is_found(self):
        for template, leak in LEAKS.items():
            with self.subTest(template=template):
                found = [f.operation.replace("/api/collection_0001", "") for f in self.attack(template).findings]
                self.assertEqual(found, [leak])

    def test_a_safe_lab_gives_no_findings(self):
        for template in (*LEAKS, "B4", "B6"):
            with self.subTest(template=template):
                self.assertEqual(self.attack(template, leaky=0.0).findings, [])

    def test_known_gaps(self):
        """Batch reads that check only the first id, and share links, need attacks the loop does not have yet."""
        for template in ("B4", "B6"):
            with self.subTest(template=template):
                self.assertEqual(self.attack(template).findings, [])

    def test_a_lab_that_would_empty_itself_or_grow_is_refused(self):
        for settings in ({"collections": 0}, {"growth_seconds": 60}):
            with self.subTest(settings), self.assertRaisesRegex(TargetError, "LAB_INITIAL_COLLECTIONS=15 LAB_GROWTH_SECONDS=0"):
                list(self.targets("B1", **settings))


def neighbours(request):
    """Lists private notes next to coupons that anyone may read. Note 1 and coupon 1 have nothing to do with each other."""
    who = request.headers.get("authorization", "Bearer alice").removeprefix("Bearer ")
    path, number = request.url.path, {"alice": 1, "bob": 2}[who]
    schema = {"type": "object", "properties": {"id": {"type": "integer"}, "text": {"type": "string"}}}
    def operation(*names):
        return {"get": {"parameters": [{"name": n, "in": "path", "required": True, "schema": {"type": "integer"}} for n in names],
                        "responses": {"200": {"description": "", "content": {"application/json": {"schema": schema}}}}}}
    if path == "/openapi.json":
        return httpx.Response(200, json={"openapi": "3.0.0", "info": {"title": "t", "version": "1"}, "paths": {
            "/shop/notes": operation(), "/shop/coupons/{id}": operation("id")}})
    if path == "/me":
        return httpx.Response(200, json={"id": who})
    if path == "/shop/notes":
        return httpx.Response(200, json=[{"id": number, "owner": who, "text": f"private to {who}"}])
    return httpx.Response(200, json={"id": int(path.rsplit("/", 1)[1]), "text": f"coupon text {path[-1]}"})


class GuessedIdTests(LabCase):
    def test_a_public_object_with_a_guessed_id_is_not_a_leak(self):
        fixture = {"name": "t", "spec": "/openapi.json", "whoami": {"path": "/me", "id_field": "id"}, "identities": [ALICE, BOB]}
        target = Target(fixture, httpx.Client(transport=httpx.MockTransport(neighbours), base_url="http://t"))
        result = VersionLoop(self.folder / "rules.json", None).version(target)
        self.assertEqual(result.findings, [])
        self.assertIn("GET /shop/coupons/{id}", result.unclear)


if __name__ == "__main__":
    unittest.main()
