"""The known results of the practice shop. A change to the loop that finds, repairs or keeps anything else fails here.

If a change is meant to alter them, look at the difference first, then write the new results with:
  python -m tests.test_golden --update
"""
import json
from pathlib import Path
import sys
import tempfile
import unittest

from scripts import run_versions

GOLDEN = Path(__file__).parent / "golden"
FINDING = ("operation", "flaw", "trigger", "resource", "via", "reason", "leaked", "rule", "before")
COUNTS = ("version", "endpoints", "old_repairs", "old_repairs_held", "old_repairs_leaking", "normal_use_served", "normal_use_tried")


def results(saved: dict) -> list[dict]:
    """What must stay the same. Request counts are left out: they may change without any result changing."""
    return [{**{name: v[name] for name in COUNTS}, "passed": sorted(v["passed"]), "unclear": sorted(v["unclear"]),
             "not_tried": sorted(v["not_tried"]),
             "findings": sorted(({name: f[name] for name in FINDING} for f in v["findings"]), key=lambda f: f["operation"])}
            for v in saved["versions"]]


def practice(matcher: str) -> list[dict]:
    with tempfile.TemporaryDirectory() as root:
        folder = Path(root) / "run"
        run_versions.run(run_versions.practice_targets, matcher, folder, lambda text: None)
        return results(json.loads((folder / "summary.json").read_text()))


class GoldenTests(unittest.TestCase):
    maxDiff = None

    def check(self, matcher):
        expected = json.loads((GOLDEN / f"practice-{matcher}.json").read_text())
        for now, before in zip(practice(matcher), expected, strict=True):
            with self.subTest(version=before["version"]):
                self.assertEqual(now, before)

    def test_practice_shop_with_the_rules(self):
        self.check("rules")

    def test_practice_shop_without_a_matcher(self):
        self.check("none")


if __name__ == "__main__":
    if "--update" not in sys.argv:
        unittest.main()
    for name in ("rules", "none"):
        (GOLDEN / f"practice-{name}.json").write_text(json.dumps(practice(name), indent=1) + "\n")
