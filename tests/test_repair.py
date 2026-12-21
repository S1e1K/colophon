"""One resource may affect many consumers. Never infer agreement from a short repair list."""

from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "colophon" / "scripts"))
import check

PAGE = (
    '<html lang="en"><title>Build</title><meta name="description" content="A site">'
    '<meta name="viewport" content="width=device-width"><h1>Review</h1>'
)


class Repairs(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.site = self.base / "deliver"
        self.put("index.html", PAGE)

    def put(self, path, body, root=None):
        file = (root or self.site) / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(body, encoding="utf-8")

    def run_check(self, *args, status=1, root=None, focus="repair"):
        log = io.StringIO()
        with redirect_stdout(log):
            got = check.main([str(root or self.site), "--focus", focus, *map(str, args)])
        self.assertEqual(got, status, log.getvalue()[:300])
        return json.loads(log.getvalue())

    def archive(self):
        target = self.base / "delivery.zip"
        with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
            for file in sorted(self.site.rglob("*"), reverse=True):
                if file.is_file():
                    archive.write(file, file.relative_to(self.site))
        return target

    def test_one_resource_with_two_import_paths(self):
        for i in range(38):
            self.put(f"read/{i}.html", PAGE + '<link href="../skin/base.css" rel="stylesheet">')
        self.put("skin/base.css", "a{background:url(../media/logo.svg)}")
        self.put("media/logo.svg", '<svg><image href="photo.png?v=5"/></svg>')
        self.put("index.html", PAGE + '<object data="media/photo.png#preview"></object>')
        self.put("other.html", PAGE + '<a href="index.html">Home</a>')
        r = self.run_check()
        self.assertEqual(r, self.run_check(root=self.archive()))
        self.assertEqual((r["total"], r["errors"], r["retest_count"]), (1, 2, 39))
        [row] = r["items"]
        self.assertEqual(row["chain"], ["index.html", "media/photo.png"])
        self.assertEqual((row["retest_count"], len(row["retest_sample"])), (39, 4))
        self.put("media/photo.png", "asset")
        self.assertEqual(self.run_check(status=0)["items"], [])

    def test_via_separates_overlap_and_preserves_verdict(self):
        for i in range(26):
            self.put(
                f"{i}.html",
                PAGE + '<img alt="" src="a.png">' + ('<img alt="" src="b.png">' if i < 2 else ""),
            )
        self.put("index.html", PAGE + '<img alt="" src="b.png">')
        small = self.run_check("--via", "b.png", focus="retest")
        self.assertEqual(small["items"], ["0.html", "1.html", "index.html"])
        self.assertEqual((small["errors"], small["retest_count"]), (29, 27))
        big = self.run_check("--via", "a.png", "--offset", 24, focus="retest")
        self.assertEqual((big["total"], len(big["items"]), big["next_offset"]), (26, 2, None))
        self.assertIn("error", self.run_check("--via", "other.png", focus="retest", status=2))

    def test_consistent_paging_and_ties(self):
        self.put(
            "index.html",
            PAGE
            + "".join(f'<object data="{i}.pdf"></object>' for i in range(25))
            + '<object data="4.pdf"></object>',
        )
        rows = []
        for i in (0, 12, 24):
            part = self.run_check("--offset", i)
            self.assertEqual(part["total"], 25)
            rows.extend(part["items"])
        self.assertEqual(rows[0]["path"], "4.pdf")
        self.assertEqual(len({r["path"] for r in rows}), 25)

    def test_repair_in_reference_even_after_all_links_gone(self):
        ref = self.base / "ref"
        self.put("index.html", PAGE + '<link rel="manifest" href="cfg/app.webmanifest">', ref)
        self.put("cfg/app.webmanifest", '{"icons":[{"src":"../gone.png"}]}', ref)
        self.put("gone.png", "image bytes", ref)
        self.put("new.png", "image bytes")
        rows = {row["path"]: row for row in self.run_check("--against", ref)["items"]}
        self.assertEqual(rows["gone.png"]["build"], "reference")
        self.assertEqual(rows["gone.png"]["possible_move"], "new.png")
        self.assertEqual(
            rows["gone.png"]["chain"], ["index.html", "cfg/app.webmanifest", "gone.png"]
        )
        self.assertEqual(rows["gone.png"]["retest_count"], 1)
        self.assertIsNone(rows["new.png"]["build"])

    def test_missing_and_removed_combine_for_same_path(self):
        ref = self.base / "ref"
        for where in (ref, self.site):
            self.put("index.html", PAGE + '<img src="p.png" alt="">', where)
        self.put("p.png", "image", ref)
        [row] = self.run_check("--against", ref)["items"]
        self.assertEqual((row["codes"], row["findings"]), (["missing", "removed"], 2))

    def test_strict_includes_warning_pages(self):
        self.put("index.html", PAGE + '<img src="ok.png">')
        self.put("ok.png", "image")
        self.assertFalse(self.run_check(status=0)["items"])
        self.assertEqual(self.run_check("--strict")["items"][0]["retest_count"], 1)

    def test_no_secrets_in_locations_or_traces(self):
        self.put(
            "index.html",
            PAGE + '<img alt="" src="/%68ome/private-name/hidden.jpg?tag=do-not-echo">',
        )
        for focus in ("repair", "missing", "why"):
            out = str(self.run_check(focus=focus))
            self.assertNotIn("private-name", out)
            self.assertNotIn("do-not-echo", out)

    def test_svg_anchors_and_manifest_paths_under_mount(self):
        self.put(
            "index.html",
            PAGE + '<svg><use href="/project/img/a.svg#ok" xlink:href="ignore"/></svg>'
            '<link rel="alternate MANIFEST" href="cfg/app.json">',
        )
        self.put(
            "cfg/app.json",
            json.dumps(
                {
                    "icons": [{"src": "../img/p.png"}],
                    "screenshots": [{"src": "screen.jpg"}],
                    "shortcuts": [{"url": "/project/", "icons": [{"src": "quick.png"}]}],
                }
            ),
        )
        self.put("img/a.svg", '<svg><g id="ok"><image xlink:href="p.png"/></g></svg>')
        self.put("ignored.json", '{"icons":[{"src":"irrelevant.png"}]}')
        rows = self.run_check("--base-path", "/project/")["items"]
        self.assertEqual(
            [r["path"] for r in rows], ["img/p.png", "cfg/quick.png", "cfg/screen.jpg"]
        )
        self.assertEqual(rows[0]["findings"], 2)
        self.assertEqual(rows[0]["retest_count"], 1)
        for path in ("img/p.png", "cfg/quick.png", "cfg/screen.jpg"):
            self.put(path, "ok")
        self.run_check("--base-path", "/project/", status=0)
        self.put("img/a.svg", "<svg/>")
        self.assertEqual(
            self.run_check("--base-path", "/project/")["items"][0]["codes"], ["anchor"]
        )

    def test_invalid_declared_manifest_stops_release_only_when_relevant(self):
        self.put("index.html", PAGE + '<link rel="manifest" href="cfg.json">')
        for body in (
            '{"icons":[{}]}',
            "[]",
            '{"icons":"not-array"}',
            '{"icons":[],"icons":[]}',
            '{"start_url":"\\ud800"}',
            "{bad input}",
            '{"x":NaN}',
        ):
            with self.subTest(body=body):
                self.put("cfg.json", body)
                row = self.run_check()["items"][0]
                self.assertEqual(row["codes"], ["manifest"])
                self.assertEqual(row["chain"], ["index.html", "cfg.json"])
        self.put("index.html", PAGE)
        self.run_check(status=0)

    def test_new_media_consumers(self):
        self.put(
            "index.html",
            PAGE + '<object data="paper.pdf"></object>'
            '<link rel="preload" imagesrcset="data:image/gif;base64,AAA 1x, img.png 2x">'
            '<svg><image xlink:href="icons.png"/></svg>',
        )
        self.assertEqual(
            {r["path"] for r in self.run_check()["items"]}, {"paper.pdf", "img.png", "icons.png"}
        )

    def test_css_lexical_context(self):
        s = r"""/*url(dummy)*/ @import/**/'nested.css';
        p::before{content:" \"url(fake)\" /* example */ ";mask:url(#dot)}
        h1{background-image:image-set("a.png" 1x,url('b.png') 2x type("image/png"))}
        a{background:URL(foo\ bar.png)} .banner{background:url("lit/*eral*/file.png")}
        body{--description:"@import 'fake.css'";src:url("yes.woff2")}"""
        self.assertEqual(
            list(check.css_links(s)),
            ["nested.css", "a.png", "b.png", "foo bar.png", "lit/*eral*/file.png", "yes.woff2"],
        )

    def test_directory_and_file_base_do_not_become_fetches(self):
        for base in ("articles/", "articles/now.html", "/guide/articles/"):
            with self.subTest(base=base):
                self.put(
                    "index.html",
                    PAGE + '<base href="' + base + '"><base href="ignore/">'
                    '<img src="art.svg" alt=""><style>p{background:url(art.svg)}</style>',
                )
                self.put("articles/art.svg", "<svg/>")
                self.run_check("--base-path", "/guide/", status=0)
        self.put("index.html", PAGE + '<base href="articles/"><a href="next.html">Next</a>')
        [row] = self.run_check()["items"]
        self.assertEqual(row["path"], "articles/next.html")
        self.assertEqual(row["chain"], ["index.html", "articles/next.html"])

    def test_invalid_or_remote_base_rejects_unknown_scope(self):
        for href in ("../outside/", "https://example.com/app/"):
            self.put("index.html", PAGE + f'<base href="{href}"><img alt="" src="pic.svg">')
            self.assertEqual(self.run_check()["items"][0]["codes"], ["base"])

    def test_fragment_targets_can_be_in_a_different_base_page(self):
        self.put("index.html", PAGE + '<base href="elsewhere.html"><a href="#go">go</a>')
        self.put("elsewhere.html", PAGE + '<p id="go">target</p>')
        self.run_check(status=0)
        self.put("elsewhere.html", PAGE)
        self.assertEqual(self.run_check()["items"][0]["codes"], ["anchor"])

    def test_form_get_pages_and_opaque_backend_are_distinct(self):
        self.put(
            "index.html",
            PAGE + '<form action="pickup.html?q=private"></form>'
            '<form method="post" action="online.html"></form>'
            '<form action="/search"></form>',
        )
        report = self.run_check()
        self.assertEqual((report["errors"], report["warnings"]), (1, 2))
        self.assertEqual(report["items"][0]["path"], "pickup.html")
        self.assertNotIn("q=private", str(report))
        self.put("pickup.html", PAGE)
        self.assertEqual(self.run_check(status=0)["warnings"], 2)

    def test_label_and_aria_targets_are_checked_after_the_page(self):
        labels = (
            '<label for="email">Email</label><input list="names" id="email">'
            '<article aria-labelledby="main note"><p id="note">A</p></article>'
            '<datalist id="names"></datalist><h2 id="main">M</h2>'
        )
        self.put("index.html", PAGE + labels)
        self.run_check("--strict", status=0)
        self.put(
            "index.html",
            PAGE
            + labels.replace("<input ", '<input type="hidden" ')
            .replace('id="main"', 'id="title"')
            .replace("<datalist ", "<div "),
        )
        r = self.run_check("--strict")
        self.assertEqual((r["errors"], r["warnings"], r["items"][0]["codes"]), (0, 3, ["idref"]))

    def test_share_image_and_refresh(self):
        self.put(
            "index.html",
            PAGE + '<meta property="og:image" content="cover.jpg?x=1">'
            '<meta http-equiv="Refresh" content="3; URL=next.html">',
        )
        rows = self.run_check()["items"]
        self.assertEqual({r["path"] for r in rows}, {"cover.jpg", "next.html"})
        self.put("cover.jpg", "ok")
        self.put("next.html", PAGE)
        self.run_check(status=0)

    def test_css_and_svg_shared_across_multiple_layers(self):
        self.put("index.html", PAGE + '<link href="a.css" rel="stylesheet">')
        self.put("a.css", '@import url("b.css");')
        self.put("b.css", '@import "a.css";body{background:url(sprite.svg)}')
        self.put("sprite.svg", '<svg><style>.i{fill:url("t.svg#art")}</style></svg>')
        [row] = self.run_check()["items"]
        self.assertEqual(row["chain"], ["index.html", "a.css", "b.css", "sprite.svg", "t.svg"])


if __name__ == "__main__":
    unittest.main()
