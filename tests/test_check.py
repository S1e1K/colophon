"""Functional tests with ephemeral files and no network calls."""

import io
import json
import stat
import sys
import tempfile
import unittest
import zipfile
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "colophon" / "scripts"))
import check

HEAD = """<!doctype html><html lang="zh"><title>验收</title>
<meta name="viewport" content="width=device-width">
<meta name="description" content="工作页"><h1 id="标题">标题</h1>"""


class Delivery(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.site = self.base / "dist"
        self.site.mkdir()
        self.zip = self.base / "release.zip"
        self.saved = self.base / "check.json"
        self.put("index.html", HEAD)

    def put(self, name, data):
        f = self.site / name
        f.parent.mkdir(exist_ok=True, parents=True)
        f.write_bytes(data.encode() if isinstance(data, str) else data)

    def run_check(self, *options, status=0, source=None):
        output = io.StringIO()
        with redirect_stdout(output):
            actual = check.main([str(source or self.site), "--json", *map(str, options)])
        result = json.loads(output.getvalue())
        self.assertEqual(actual, status, result)
        self.assertEqual(result["passed"], not status)
        return result

    def issues(self, **options):
        return {i["code"] for i in self.run_check(status=1, **options)["issues"]}

    def archive(self):
        with zipfile.ZipFile(self.zip, "w", zipfile.ZIP_DEFLATED) as out:
            for f in self.site.rglob("*"):
                if f.is_file():
                    out.write(f, f.relative_to(self.site).as_posix())

    def test_dir_and_zip_agree_then_detect_delta(self):
        self.put("gone.png", b"abc")
        self.run_check("--save", self.saved)
        self.archive()
        self.run_check("--verify", self.saved, source=self.zip)
        (self.site / "gone.png").unlink()
        self.put("new.webp", b"b")
        self.put("index.html", HEAD + "改动")
        self.archive()
        result = self.run_check("--verify", self.saved, source=self.zip, status=1)
        self.assertEqual({i["code"] for i in result["issues"]}, {"removed", "changed", "added"})

    def test_save_never_overwrites_or_enters_site(self):
        self.run_check("--save", self.site / "manifest.json", status=2)
        self.saved.write_bytes(b"keep")
        self.run_check("--save", self.saved, status=2)
        self.assertEqual(self.saved.read_bytes(), b"keep")

    def test_blocked_build_cannot_set_baseline(self):
        self.put("brief.json", "{}")
        self.run_check("--save", self.saved, status=1)
        self.assertFalse(self.saved.exists())

    def test_links_and_nested_index(self):
        self.put(
            "index.html",
            HEAD + '<a href="read/?q=x#%E6%A0%87%E9%A2%98">a</a><a href="read">b</a>',
        )
        self.put(
            "read/index.html", HEAD + '<a href="../#标题">a</a><img alt="" src="/a%20b.png">'
        )
        self.put("a b.png", "img")
        self.run_check()

    def test_missing_anchor_duplicate_id_and_case(self):
        self.put("index.html", HEAD + '<p id="标题"><a href="#missing"><img src="A.png" alt="">')
        self.put("a.png", "a")
        self.assertEqual(self.issues(), {"duplicate-id", "missing", "anchor"})

    def test_css_srcset_and_video(self):
        self.put(
            "index.html",
            HEAD
            + """<style>.a{background:url('gone.png')}</style>
        <p style="background:url(no.webp)"><video poster="absent.jpg"></video>
        <source srcset="data:image/png;base64,AA 1x, missing.png 2x">""",
        )
        self.put(
            "styles/main.css", '/*url(ignored)*/ @import "vars.css";p{background:url(../ok.svg)}'
        )
        self.put("ok.svg", "<svg/>")
        result = self.run_check(status=1)
        self.assertEqual(result["errors"], 5)
        self.assertTrue(all(i["code"] == "missing" for i in result["issues"]))

    def test_external_and_form_boundaries(self):
        self.put(
            "index.html", HEAD + '<form action="/api/contact"><a href="https://example.org/">'
        )
        result = self.run_check()
        self.assertEqual((result["external_refs"], result["warnings"]), (1, 1))
        self.run_check("--strict", status=1)

    def test_no_query_or_credential_output(self):
        self.put(
            "index.html",
            HEAD
            + '<a href="gone?token=do-not-echo"><a href="https://user:do-not-echo@example.invalid/">',
        )
        self.put("app.js", "const key='sk-" + "X" * 28 + "';")
        result = self.run_check(status=1)
        self.assertNotIn("do-not-echo", str(result))
        self.assertNotIn("X" * 28, str(result))
        self.assertIn("sensitive", {i["code"] for i in result["issues"]})

    def test_local_and_parent_references(self):
        for url in ("http://localhost:8888/", "//127.0.0.1", "/%2e%2e/x", "javascript:void(0)"):
            self.put("index.html", HEAD + f'<a href="{url}">')
            self.assertIn("url", self.issues())

    def test_files_not_for_visitors(self):
        for name in (
            ".env",
            "private/a.txt",
            "code.py",
            "app.js.map",
            "old.zip",
            "db.sqlite",
            "credentials.json",
        ):
            self.put(name, b"hidden")
        self.archive()
        self.assertEqual(self.issues(source=self.zip), {"private", "unexpected"})

    def test_zip_paths_never_extracted(self):
        for names in (("../gone",), ("X/a", "x/b"), ("x", "x/a"), ("/index.html",), ("c:/file",)):
            with zipfile.ZipFile(self.zip, "w") as z:
                for name in names:
                    z.writestr(name, "1")
            self.run_check(status=2, source=self.zip)
        self.assertFalse((self.base / "gone").exists())

    def test_foreign_zip_with_literal_backslash(self):
        # Windows ZipInfo normalizes backslashes on write. Simulate a foreign writer.
        with zipfile.ZipFile(self.zip, "w") as out:
            out.writestr("file/x", b"abc")
        raw = self.zip.read_bytes()
        self.assertEqual(raw.count(b"file/x"), 2)
        self.zip.write_bytes(raw.replace(b"file/x", b"file\\x"))
        self.run_check(status=2, source=self.zip)

    def test_deploy_prefix(self):
        self.put("index.html", HEAD + '<img alt="" src="/docs/assets/1.png"><a href="/docs/">')
        self.put("assets/1.png", "a")
        self.run_check("--base-path", "/docs/")
        self.put("index.html", HEAD + '<a href="/docs-other/">')
        self.run_check("--base-path", "/docs/", status=1)
        self.run_check("--base-path", "/../", status=2)

    def test_two_reports_cannot_disagree_about_mount(self):
        self.run_check("--base-path", "/docs/", "--save", self.saved)
        self.run_check("--verify", self.saved, status=2)

    def test_many_images_and_binary_delta(self):
        paths = [f"图片/{i}.webp" for i in range(60)]
        for name in paths:
            self.put(name, b"\x89\x00\x02")
        self.put("index.html", HEAD + "".join(f'<img alt="" src="{n}">' for n in paths))
        self.run_check("--save", self.saved)
        self.put(paths[-1], b"\x89\x00\x03")
        self.archive()
        result = self.run_check("--verify", self.saved, source=self.zip, status=1)
        self.assertEqual(
            [(i["path"], i["code"]) for i in result["issues"]], [(paths[-1], "changed")]
        )

    def test_link_entry(self):
        item = zipfile.ZipInfo("index.html")
        item.create_system = 3
        item.external_attr = (stat.S_IFLNK | 0o777) << 16
        with zipfile.ZipFile(self.zip, "w") as z:
            z.writestr(item, "elsewhere")
        self.run_check(status=2, source=self.zip)

    def test_limits_and_encoding(self):
        with patch.object(check, "MAX_TEXT", 3):
            self.run_check(status=2)
        self.put("index.html", b"\xff")
        self.assertEqual(self.issues(), {"encoding"})

    def test_bad_archive_and_manifest(self):
        self.zip.write_bytes(b"no")
        self.run_check(source=self.zip, status=2)
        self.saved.write_text('{"sha256":{},"version":1}', encoding="utf8")
        self.run_check("--verify", self.saved, status=2)

    def test_manifest_repeated_keys(self):
        self.run_check("--save", self.saved)
        old = self.saved.read_text(encoding="utf8")
        self.saved.write_text('{"version":2,' + old[1:], encoding="utf8")
        self.run_check("--verify", self.saved, status=2)

    def test_retest_follows_css_cycles_without_flooding_navigation(self):
        self.put("index.html", HEAD + '<a href="about/">About</a>')
        self.put("about/index.html", HEAD + '<link rel="stylesheet" href="../a.css">')
        self.put("a.css", '@import "b.css"')
        self.put("b.css", '@import "a.css";h1{background:url(bg.png)}')
        self.put("bg.png", b"1")
        self.run_check("--save", self.saved)
        self.put("bg.png", b"2")
        report = self.run_check("--verify", self.saved, status=1)
        self.assertEqual(report["retest_pages"], ["about/index.html"])

    def test_pages_metadata_is_not_a_blanket_hidden_file_exception(self):
        self.put(".nojekyll", b"")
        self.put("CNAME", "example.org")
        self.run_check()
        self.put(".nojekyll", "secret")
        self.assertIn("private", self.issues())

    def test_metadata_and_unsupported_base(self):
        self.put("index.html", '<base href="/x/"><img src="a"><a href="#">')
        result = self.run_check(status=1)
        self.assertEqual(result["warnings"], 7)
        self.assertEqual(result["errors"], 1)


if __name__ == "__main__":
    unittest.main()
