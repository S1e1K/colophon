"""Reference drift and provenance tests. Synthetic releases use temporary files only."""
import io
import json
import sys
import tempfile
import unittest
import zipfile
from contextlib import redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "colophon" / "scripts"))
import check

PAGE = ('<html lang="en"><title>One</title><meta name="description" content="Release">'
        '<meta name="viewport" content="width=device-width"><h1>One</h1>')


class Trace(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.ref = self.base / "ref"
        self.site = self.base / "live"
        self.pin = self.base / "approved.json"
        for folder in [self.ref, self.site]:
            folder.mkdir()
            (folder / "index.html").write_text(PAGE + '<link rel="stylesheet" href="a.css">')
            (folder / "a.css").write_text('@import "b.css";')
            (folder / "b.css").write_text('h1{background:url(photo.svg)}')
            (folder / "photo.svg").write_bytes(b"<svg/>")

    def cmd(self, code, *args, site=None):
        output = io.StringIO()
        with redirect_stdout(output):
            status = check.main([str(site or self.site), "--json", *map(str, args)])
        self.assertEqual(status, code, output.getvalue()[:300])
        return json.loads(output.getvalue())

    def test_single_command_zip_and_saved_pin(self):
        self.cmd(0, "--save", self.pin, site=self.ref)
        pack = self.base / "site.zip"
        with zipfile.ZipFile(pack, "w") as archive:
            for item in self.site.iterdir():
                archive.write(item, item.name)
        self.assertEqual(self.cmd(0, "--against", self.ref, site=pack)["comparison"], "reference")
        r = self.cmd(0, "--against", self.ref, "--verify", self.pin, site=pack)
        self.assertEqual(r["comparison"], "pinned-reference")
        (self.ref / "photo.svg").write_text("changed")
        self.assertIn("error", self.cmd(2, "--against", self.ref, "--verify", self.pin, site=pack))

    def test_deep_and_cyclic(self):
        for root in (self.ref, self.site):
            (root / "b.css").write_text('@import "a.css";h1{background:url(photo.svg)}')
        (self.site / "photo.svg").write_text("new")
        r = self.cmd(1, "--against", self.ref, "--focus", "why")
        self.assertEqual(r["items"][0]["chain"], ["index.html", "a.css", "b.css", "photo.svg"])
        self.assertEqual(r["items"][0]["build"], "delivery")
        self.assertEqual(r["retest_count"], 1)
        self.assertEqual(r["untraced_count"], 0)

    def test_removed_edge_never_stitches_two_builds(self):
        (self.site / "b.css").write_text("body{}")
        (self.site / "photo.svg").unlink()
        r = self.cmd(1, "--against", self.ref, "--focus", "why")
        got = {v["path"]: v for v in r["items"]}
        self.assertEqual(got["photo.svg"]["build"], "reference")
        self.assertEqual(got["photo.svg"]["chain"], ["index.html", "a.css", "b.css", "photo.svg"])
        self.assertEqual(got["b.css"]["build"], "delivery")
        self.cmd(0, "--save", self.pin, site=self.ref)
        plain = self.cmd(1, "--verify", self.pin, "--focus", "untraced")
        self.assertEqual(plain["items"], ["photo.svg"])

    def test_retired_page_not_a_retest_target(self):
        (self.ref / "old.html").write_text(PAGE + '<img src="old.svg" alt="">')
        (self.ref / "old.svg").write_bytes(b"<svg/>")
        r = self.cmd(1, "--against", self.ref)
        self.assertEqual(r["untraced"], ["old.html", "old.svg"])
        self.assertEqual(r["retest_pages"], [])

    def test_reference_must_pass_checks(self):
        (self.ref / "b.css").unlink()
        self.assertIn("Reference", self.cmd(2, "--against", self.ref)["error"])

    def test_untraced_never_means_approved(self):
        for i in range(14):
            (self.site / f"unlinked{i:02}.svg").write_text("new")
        r = self.cmd(1, "--against", self.ref, "--focus", "untraced")
        self.assertFalse(r["passed"])
        self.assertEqual((r["total"], r["next_offset"]), (14, 12))
        page = self.cmd(1, "--against", self.ref, "--focus", "why", "--offset", "12")
        self.assertEqual(len(page["items"]), 2)
        self.assertIsNone(page["items"][0]["build"])
        self.assertEqual(page["items"][0]["chain"], [])
        self.assertEqual(page["blocker_path_count"], 14)

    def test_long_path_bound(self):
        graph = {str(j): str(j-1) if j else None for j in range(120)}
        r = check.explain("119", {"removed"}, {"reference": graph})
        self.assertEqual((r["hops"], r["truncated"]), (119, True))
        self.assertEqual((r["chain"][0], r["chain"][-1], len(r["chain"])), ("0", "119", 16))

    def test_reference_does_not_mask_delivery_warnings(self):
        (self.site / "data.json").write_text("{}")
        (self.ref / "data.json").write_text("{}")
        self.assertEqual(self.cmd(0, "--against", self.ref)["reference_warnings"], 1)
        self.cmd(2, "--against", self.ref, "--strict")

    def test_audit_uses_one_stable_path_with_multiple_pages(self):
        (self.site / "alt.html").write_text(PAGE + '<img src="photo.svg" alt="">')
        (self.site / "photo.svg").write_text("edited")
        a = self.cmd(1, "--against", self.ref, "--focus", "why")
        b = self.cmd(1, "--against", self.ref, "--focus", "why")
        self.assertEqual(a, b)
        self.assertEqual(a["retest_count"], 2)
        self.assertEqual(a["items"][-1]["chain"], ["alt.html", "photo.svg"])
