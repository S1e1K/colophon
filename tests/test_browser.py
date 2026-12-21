"""Offline browser bridge. Most contract checks need no browser installation."""

from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
import io
import json
import os
import sys
import tempfile
import unittest
import zipfile
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "colophon" / "scripts"))
import browser
import check

DOC = (
    '<html lang="zh"><title>本地</title><meta name="description" content="站点">'
    '<meta name="viewport" content="width=device-width"><h1>检查</h1>'
)


def round_trip():
    return {"page": "index.html", "cycle": {
        "attribute": "checked",
        "initial": {"control": "#all", "content": {"article": 2}},
        "alternate": {"control": "#one", "content": {"article": 1}},
    }}


class BrowserInputs(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name).resolve()
        self.build = self.root / "build"
        self.build.mkdir()
        self.page = self.build / "index.html"
        self.page.write_bytes(DOC.encode())
        self.plan = self.root / "plan.json"
        self.spec = SimpleNamespace(site=self.build, trusted_scripts=True, plan=self.plan)

    def test_no_scripts_or_playwright_required_to_validate_the_plan(self):
        audit, _ = browser.snapshot(self.build, "/")
        self.plan.write_bytes(b'[{"page":"index.html","steps":[{"visible":"h1"}]}]')
        self.assertEqual(browser.cases(self.spec, audit)[0]["page"], "index.html")
        self.spec.trusted_scripts = False
        self.assertRaises(ValueError, browser.cases, self.spec, audit)

    def test_cycle_reuses_entry_state_and_rejects_partial_checks(self):
        audit, _ = browser.snapshot(self.build, "/")
        def parse(row):
            self.plan.write_text(json.dumps([row]), encoding="utf-8")
            return browser.cases(self.spec, audit)[0]["steps"]
        steps = parse(round_trip())
        self.assertEqual([s.get("phase") or s.get("click") for s in steps],
                         ["initial", "#one", "alternate", "#all", "restored"])
        self.assertEqual(steps[0], dict(steps[-1], phase="initial"))
        for field, value in [("control", " #all "), ("content", {"aside": 1}),
                             ("content", {"article": 2}), ("content", {"article": False})]:
            row = round_trip()
            row["cycle"]["alternate"][field] = value
            self.assertRaises(ValueError, parse, row)
        for bad in [dict(round_trip(), steps=[]), {"attribute": "checked"}]:
            self.assertRaises(ValueError, parse, bad)
        row = round_trip()
        row["cycle"]["attribute"] = "value"
        self.assertRaises(ValueError, parse, row)
        del row["cycle"]["attribute"]
        self.assertRaises(ValueError, parse, row)

    def test_equal_counts_require_ordered_distinct_rows(self):
        row = round_trip()
        start, other = row["cycle"]["initial"], row["cycle"]["alternate"]
        other["content"] = {"article": 2}
        start["rows"] = {"article": ["A", "B"]}
        for spec in (None, {}, {"wrong": ["C", "D"]}, {"article": ["X"]},
                     {"article": ["A", "B"]}, {"article": ["", "C"]}):
            other["rows"] = spec
            self.assertRaises(ValueError, browser.expand_cycle, row)
        other["rows"] = {"article": ["B", "A"]}
        steps = browser.expand_cycle(row)["steps"]
        self.assertEqual(steps[-1]["rows"], start["rows"])

    def test_build_cannot_specify_its_own_actions(self):
        audit, _ = browser.snapshot(self.build, "/")
        path = self.build / "foreign.json"
        path.write_bytes(b'[{"page":"index.html","steps":[{"click":"button"}]}]')
        self.spec.plan = path
        with self.assertRaisesRegex(ValueError, "outside"):
            browser.cases(self.spec, audit)

    def test_no_open_ended_commands_or_arbitrary_keyboard_input(self):
        audit, _ = browser.snapshot(self.build, "/")
        for bad in [
            {"eval": "snippet"},
            {"press": "x"},
            {"go": "https://example.invalid/", "equals": "yes"},
            {"click": "a", "visible": "b"},
            {"text": "h2"},
            {"visible": ""},
        ]:
            self.plan.write_text(
                json.dumps([dict(page="index.html", steps=[bad])]), encoding="utf-8"
            )
            with self.assertRaises(ValueError):
                browser.cases(self.spec, audit)

    def test_recheck_manifest_before_browser(self):
        manifest = self.root / "pinned"
        with redirect_stdout(io.StringIO()):
            self.assertEqual(check.main([str(self.build), "--save", str(manifest)]), 0)
        browser.snapshot(self.build, "/", manifest)
        self.page.write_bytes(DOC.replace("站点", "站台").encode())
        with patch.object(browser, "inspect", side_effect=AssertionError("launched")):
            self.assertRaises(ValueError, browser.snapshot, self.build, "/", manifest)
            self.assertRaises(ValueError, browser.snapshot, self.build, "/other/", manifest)

    def test_compares_file_digests_between_audit_and_capture(self):
        read = check.entries
        first = True

        def swap(path):
            nonlocal first
            if not first:
                self.page.write_bytes(DOC.replace("站点", "站台").encode())
            first = False
            yield from read(path)

        with patch.object(check, "entries", side_effect=swap):
            self.assertRaisesRegex(ValueError, "changed", browser.snapshot, self.build, "/")

    def test_no_reopening_hidden_entries_or_oversized_content(self):
        hidden = self.build / ".hidden"
        hidden.write_bytes(b"not a web resource")
        self.assertRaises(ValueError, browser.snapshot, self.build, "/")
        hidden.unlink()
        with patch.object(browser, "MEMORY", 2):
            self.assertRaises(ValueError, browser.snapshot, self.build, "/")

    def test_offline_origin_cannot_be_overridden(self):
        bodies = {"index.html": b"", "dir/index.html": b"", "file name.js": b""}

        def local(url):
            return browser.location(url, "/a/", bodies)

        base = browser.ORIGIN + "/a/"
        self.assertEqual(local(base), "index.html")
        self.assertEqual(local(base + "dir"), "dir/index.html")
        self.assertEqual(local(base + "file%20name.js?t=1"), "file name.js")
        for target in (
            "https://outside.invalid/a/",
            "file:///a/",
            base + "%2e%2e/key",
            "https://colophon.invalid@other.invalid/a/",
            browser.ORIGIN + "/else/",
        ):
            self.assertIsNone(local(target))

    def test_directory_and_zip_supply_the_same_bytes(self):
        zipname = self.root / "batch.zip"
        with zipfile.ZipFile(zipname, "w") as z:
            z.write(self.page, self.page.name)
        self.assertEqual(browser.snapshot(self.build, "/")[1], browser.snapshot(zipname, "/")[1])

    def test_paired_comparison_separates_identity_from_behavior(self):
        row = dict(page="index.html", width=390, height=844, steps=1, findings=[])
        current = dict(passed=True, browser_passed=True, checks=[dict(row)])
        reference = dict(passed=True, browser_passed=True, checks=[dict(row)])
        got = browser.compare(current, reference, {"mark.svg": "abc"}, {"mark.svg": "def"})
        self.assertTrue(got["browser_passed"])
        self.assertFalse(got["passed"])
        self.assertEqual(got["different_files"], 1)
        self.assertTrue(got["checks"][0]["baseline_clean"])
        reference["checks"][0]["findings"] = [{"code": "previous"}]
        reference["passed"] = False
        self.assertFalse(browser.compare(current, reference, {}, {})["checks"][0]["baseline_clean"])
        reference["checks"][0]["height"] = 900
        self.assertRaisesRegex(ValueError, "Unmatched", browser.compare, current, reference, {}, {})

    def test_only_concrete_joint_observations(self):
        audit, _ = browser.snapshot(self.build, "/")

        def prepare(expect):
            self.plan.write_bytes(
                json.dumps([{"page": "index.html", "steps": [{"state": expect}]}]).encode()
            )
            return browser.cases(self.spec, audit)

        self.assertTrue(prepare({"#status": 1, ".unavailable": 0}))
        for bad in ({}, [], {"abc": True}, {"button": -1}, {"a": "1"}, {"b": 0.5}, {"": 1}):
            self.assertRaises(ValueError, prepare, bad)

    def test_absent_page_does_not_silently_reduce_coverage(self):
        audit, bodies = browser.snapshot(self.build, "/")
        args = SimpleNamespace(base_path="/", verify=None, trusted_scripts=False)
        import time

        result = browser.result_for(
            (audit, bodies),
            [{"page": "absent.html", "steps": []}],
            [(320, 480)],
            SimpleNamespace(version="test"),
            args,
            Exception,
            time.monotonic() + 2,
        )
        self.assertFalse(result["passed"])
        self.assertEqual(result["checks"][0]["findings"][0]["code"], "page-absent")

    def test_viewport_bounds(self):
        self.assertEqual(browser.dimensions(None, None), [(390, 844), (1366, 900)])
        self.assertEqual(browser.dimensions(None, ["320x568", "320x800"]), [(320, 568), (320, 800)])
        for views in (["1x1"], ["500x400", "500x400"], ["1024x800"] * 5, ["x"], ["3800x9080"]):
            self.assertRaises(ValueError, browser.dimensions, None, views)

    def test_invalid_plan_is_incomplete_and_does_not_emit_private_text(self):
        self.plan.write_bytes(b'[{"page":"index.html","steps":[{"press":"private-text"}]}]')
        result = io.StringIO()
        with redirect_stdout(result):
            code = browser.main([str(self.build), "--trusted-scripts", "--plan", str(self.plan)])
        self.assertEqual(code, 2)
        self.assertFalse(json.loads(result.getvalue())["passed"])
        self.assertNotIn("private-text", result.getvalue())


if os.environ.get("COLOPHON_TEST_CHROME") == "1":

    class Chromium(unittest.TestCase):
        def test_same_count_wrong_order_at_return(self):
            with tempfile.TemporaryDirectory() as d:
                root = Path(d)
                build = root / "site"
                build.mkdir()
                plan = root / "plan.json"
                row = round_trip()
                row["cycle"]["initial"]["rows"] = {"article": ["A-private", "B-private"]}
                row["cycle"]["alternate"].update(content={"article": 2},
                                                rows={"article": ["C-private", "D-private"]})
                page = DOC + (
                    '<input type="radio" id="all" name="g" checked>'
                    '<input type="radio" id="one" name="g">'
                    '<article id="x">A-private</article><article hidden>hidden</article>'
                    '<article id="y">B-private</article>'
                    '<script>one.onclick=()=>{x.innerText="C-private";y.innerText="D-private"};'
                    'document.querySelector("#all").onclick=()=>{x.innerText="B-private";'
                    'y.innerText="A-private"}</script>'
                )
                (build / "index.html").write_text(page, encoding="utf8")
                plan.write_text(json.dumps([row]), encoding="utf8")
                log = io.StringIO()
                with redirect_stdout(log):
                    code = browser.main([str(build), "--trusted-scripts", "--plan", str(plan)])
                self.assertEqual(code, 1, log.getvalue())
                self.assertNotIn("-private", log.getvalue())
                checks = json.loads(log.getvalue())["checks"]
                self.assertEqual({r["width"] for r in checks}, {390, 1366})
                for r in checks:
                    self.assertEqual(r["cycle"], dict(initial=True, alternate=True, restored=False))
                    self.assertEqual(r["findings"][0]["observation"],
                                     dict(controls=True, content=True, rows=False))

        def test_transparent_ancestor_hides_both_controls_and_content(self):
            from playwright.sync_api import sync_playwright
            with sync_playwright() as pw:
                driver = pw.chromium.launch(headless=True, channel="chrome")
                try:
                    page = driver.new_page()
                    page.set_content('<div id="outer"><div><input id="a" type="checkbox" checked>'
                                     '<input id="b" type="checkbox"><article>Text</article></div></div>')
                    step = dict(attribute="checked", on="#a", off="#b", state={"article": 1})
                    for opacity, ok in [(1, True), (0, False), (0.4, True)]:
                        page.evaluate("n => document.getElementById('outer').style.opacity=n", opacity)
                        self.assertEqual(page.evaluate(browser.OBSERVE_CYCLE, step),
                                         dict(controls=ok, content=ok))
                        self.assertTrue(page.evaluate(browser.STATE, {"article": int(ok)}))
                finally:
                    driver.close()

        def test_return_can_fail_in_either_controls_or_content(self):
            with tempfile.TemporaryDirectory() as d:
                root = Path(d)
                build = root / "site"
                build.mkdir()
                plan = root / "plan.json"
                plan.write_text(json.dumps([round_trip()]), encoding="utf8")
                for restore, controls in [("one.checked=true;more.hidden=false", False),
                                          ("more.hidden=true", True)]:
                    page = DOC + (
                        '<input type="radio" id="all" name="g" checked>'
                        '<input type="radio" id="one" name="g">'
                        '<article>A</article><article id="more">B</article>'
                        '<script>one.onclick=()=>more.hidden=true;'
                        'document.querySelector("#all").onclick=()=>{' + restore + '}</script>'
                    )
                    (build / "index.html").write_text(page, encoding="utf8")
                    log = io.StringIO()
                    with redirect_stdout(log):
                        code = browser.main([str(build), "--trusted-scripts", "--plan",
                                             str(plan), "--viewport", "390x844"])
                    self.assertEqual(code, 1, log.getvalue())
                    row = json.loads(log.getvalue())["checks"][0]
                    self.assertEqual(row["cycle"], dict(initial=True, alternate=True, restored=False))
                    self.assertEqual(row["findings"][0]["observation"],
                                     dict(controls=controls, content=not controls))

        def test_paired_clipping_and_selected_state(self):
            with tempfile.TemporaryDirectory() as d:
                base = Path(d)
                old, new = base / "old", base / "new"
                old.mkdir()
                new.mkdir()
                # The highlighted control is correct in both builds. The list is not.
                page = DOC + (
                    "<style>.groups{overflow:hidden;} .groups p{margin:0}</style>"
                    '<div class="groups"><p>preserve this line</p></div>'
                    '<button aria-pressed="true">all</button><article>A</article><article>B</article>'
                )
                (old / "index.html").write_text(page, encoding="utf-8")
                changed = page.replace(
                    "overflow:hidden;", "overflow:hidden;width:12px;white-space:nowrap;"
                )
                (new / "index.html").write_text(
                    changed.replace("<article>B", "<article hidden>B"), encoding="utf-8"
                )
                plan = base / "plan.json"
                plan.write_bytes(
                    json.dumps(
                        [
                            {
                                "page": "index.html",
                                "steps": [
                                    {"state": {"button[aria-pressed=true]": 1, "article": 2}}
                                ],
                            }
                        ]
                    ).encode()
                )
                output = io.StringIO()
                with redirect_stdout(output):
                    code = browser.main(
                        [
                            str(new),
                            "--against",
                            str(old),
                            "--trusted-scripts",
                            "--plan",
                            str(plan),
                            "--viewport",
                            "390x844",
                        ]
                    )
                result = json.loads(output.getvalue())
                self.assertEqual(code, 1, result)
                self.assertTrue(result["reference"]["passed"])
                self.assertTrue(result["checks"][0]["baseline_clean"])
                self.assertEqual(
                    {x["code"] for x in result["checks"][0]["findings"]},
                    {"step-failed", "text-clipped"},
                )
                self.assertNotIn("preserve this line", str(result))

        def test_live_zip_keyboard_resize_and_delayed_result(self):
            with tempfile.TemporaryDirectory() as d:
                root = Path(d)
                build = root / "test.zip"
                spec = root / "test.json"
                html = DOC + (
                    '<button id="go">go</button><p id="result">wait</p>'
                    "<style>@media(max-width:500px){body{width:780px}}</style>"
                    '<script>document.querySelector("#go").onclick=()=>setTimeout(()=>'
                    'document.querySelector("#result").textContent="done",120)</script>'
                )
                with zipfile.ZipFile(build, "w") as z:
                    z.writestr("index.html", html)
                steps = [
                    {"focus": "#go"},
                    {"press": "Enter"},
                    {"text": "#result", "equals": "done"},
                ]
                spec.write_bytes(json.dumps([{"page": "index.html", "steps": steps}]).encode())
                output = io.StringIO()
                with redirect_stdout(output):
                    code = browser.main([str(build), "--trusted-scripts", "--plan", str(spec)])
                self.assertEqual(code, 1, output.getvalue())
                report = json.loads(output.getvalue())
                self.assertEqual(report["static_errors"], 0)
                small, wide = report["checks"]
                self.assertEqual({f["code"] for f in small["findings"]}, {"horizontal-overflow"})
                self.assertEqual(wide["findings"], [])
                self.assertEqual(small["attempted"], 3)
