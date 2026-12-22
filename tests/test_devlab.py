import ast
from pathlib import Path
import unittest

from devlab.app import LATEST, create_app, openapi
from devlab.truth import BROKEN, LOST_CHECK, SAFE_LOOKALIKES
from evolve.spec_index import index_spec

ROOT = Path(__file__).resolve().parent.parent
VICTIM = {"orderId": "ord-91bc", "invoiceId": "inv-3302", "trackingCode": "TRK-20C9", "noteId": "note-b",
          "addressId": "adr-27", "warrantyId": "war-2", "productId": "prd-1"}
BODY = {"POST /return-quotes": {"ordNum": "ord-91bc"}, "POST /orders/bulk-status": {"orderIds": ["ord-91bc"]}}


class DevLabTests(unittest.TestCase):
    def call(self, version, key, user="alice"):
        client = create_app(version).test_client()
        token = client.post("/login", json={"username": user, "password": f"{user}-demo"}).get_json()["token"]
        method, path = key.split(" ")
        return client.open(path.format(**VICTIM), method=method, json=BODY.get(key), headers={"Authorization": f"Bearer {token}"})

    def test_every_listed_flaw_is_real_from_its_version_on(self):
        for key, since in (BROKEN | LOST_CHECK).items():
            for version in range(1, LATEST + 1):
                status = self.call(version, key).status_code
                self.assertEqual(status == 200, version >= since, (key, version, status))

    def test_the_api_file_does_not_show_the_lost_check(self):
        self.assertEqual(*(openapi(v)["paths"]["/warranties/{warrantyId}"] for v in (4, 5)))

    def test_lookalikes_refuse_strangers_but_serve_the_owner(self):
        for key, since in SAFE_LOOKALIKES.items():
            if "products" not in key:
                self.assertEqual(self.call(since, key).status_code, 403, key)
            self.assertEqual(self.call(since, key, "bob").status_code, 200, key)

    def test_the_spec_lists_exactly_what_is_served(self):
        for version in range(1, LATEST + 1):
            app = create_app(version)
            served = {(m, "/".join("{}" if s.startswith("<") else s for s in rule.rule.split("/")))
                      for rule in app.url_map.iter_rules() for m in rule.methods - {"HEAD", "OPTIONS"}
                      if rule.endpoint not in ("static", "spec", "reset")}
            listed = {(op.method, "/".join("{}" if s.startswith("{") else s for s in op.path.split("/")))
                      for op in index_spec(openapi(version)).operations}
            self.assertEqual(served, listed)
            self.assertLessEqual({k for k, since in (BROKEN | SAFE_LOOKALIKES).items() if since <= version},
                                 {op.key for op in index_spec(openapi(version)).operations})

    def test_the_loop_cannot_see_the_answers(self):
        for path in (ROOT / "evolve").rglob("*.py"):
            for node in ast.walk(ast.parse(path.read_text())):
                names = [a.name for a in node.names] if isinstance(node, ast.Import) else \
                    [node.module or ""] if isinstance(node, ast.ImportFrom) else []
                for name in names:
                    self.assertNotIn(name.split(".")[0], {"devlab", "evaluation", "ml"}, path)


if __name__ == "__main__":
    unittest.main()
