"""Compact reports are projections of the same verdict. All inputs are temporary."""

from collections import Counter
from contextlib import redirect_stdout
from pathlib import Path
import io
import json
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "colophon" / "scripts"))
import check

PAGE = (
    '<html lang="en"><title>Index</title><meta name="description" content="Release">'
    '<meta name="viewport" content="width=device-width"><h1>Review</h1>'
)


class Focus(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.site = self.root / "build"
        self.site.mkdir()
        self.baseline = self.root / "approved.json"
        self.page("index.html")

    def page(self, name, extra=""):
        (self.site / name).write_text(PAGE + extra, encoding="utf8")

    def audit(self, status, *options):
        log = io.StringIO()
        with redirect_stdout(log):
            actual = check.main([str(self.site), *map(str, options)])
        self.assertEqual(actual, status)
        payload = json.loads(log.getvalue())
        self.assertEqual(payload["passed"], status == 0)
        return payload

    def test_group_counts_preserve_verdict_and_first_location(self):
        for i in range(66):
            self.page(f"page{i}.html", f'<img src="missing{i}.png" alt="">')
        (self.site / "catalog.json").write_bytes(b"{}")
        full = self.audit(1, "--json")
        part = self.audit(1, "--brief")
        self.assertLess(len(json.dumps(part)), len(json.dumps(full)) / 5)
        self.assertNotIn("issues", part)
        self.assertEqual((part["errors"], part["warnings"]), (full["errors"], full["warnings"]))
        self.assertEqual(part["issue_count"], len(full["issues"]))
        self.assertEqual(part["retest_count"], len(full["retest_pages"]))
        keys = Counter((x["level"], x["code"]) for x in full["issues"])
        self.assertEqual({(x["level"], x["code"]): x["count"] for x in part["groups"]}, keys)
        self.assertTrue(all("first_path" in g and "message" not in g for g in part["groups"]))

    def test_pagination_has_no_gaps(self):
        for i in range(25):
            self.page(f"{i}.html", '<a href="unavailable.html">Go</a>')
        full = self.audit(1, "--json")
        for code, expected in (("missing", full["issues"]), ("retest", full["retest_pages"])):
            offset = 0
            found = []
            while offset is not None:
                group = self.audit(1, "--focus", code, "--offset", offset)
                self.assertLessEqual(len(group["items"]), 12)
                found.extend(group["items"])
                offset = group["next_offset"]
            self.assertEqual(found, expected)
        self.assertEqual(self.audit(1, "--focus", "anchor")["total"], 0)

    def test_warning_policy_survives_empty_focus(self):
        (self.site / "catalog.json").write_bytes(b"{}")
        self.assertEqual(self.audit(0, "--brief")["warnings"], 1)
        self.assertEqual(self.audit(1, "--focus", "anchor", "--strict")["items"], [])

    def test_incomplete_is_still_incomplete(self):
        data = self.audit(2, "--brief", "--verify", self.baseline)
        self.assertIn("error", data)

    def test_distinct_relocation_remains_a_blocker(self):
        (self.site / "first.svg").write_bytes(b"<svg/>")
        self.audit(0, "--brief", "--save", self.baseline)
        (self.site / "first.svg").rename(self.site / "next.svg")
        group = self.audit(1, "--focus", "relocations", "--verify", self.baseline)
        self.assertEqual(group["items"], [{"from": "first.svg", "to": "next.svg"}])
        self.assertEqual(group["errors"], 2)
        self.assertEqual({r["code"] for r in group["groups"]}, {"removed", "added"})

    def test_ambiguous_relocations_are_not_guessed(self):
        moves = check.relocation_candidates
        self.assertFalse(moves({"a": "x", "b": "x"}, {"c": "x"}))
        self.assertFalse(moves({"a": "x"}, {"b": "x", "c": "x"}))
        self.assertFalse(moves({"a": "x", "b": "y"}, {"a": "y", "b": "x"}))
        self.assertEqual(
            moves({"a": "x", "s": "x"}, {"b": "x", "s": "x"}), [{"from": "a", "to": "b"}]
        )


if __name__ == "__main__":
    unittest.main()
