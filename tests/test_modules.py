"""Static module graph checks use only a trusted parser and never load the build."""

import io
import json
import shutil
import sys
import tempfile
import unittest
import zipfile
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "colophon" / "scripts"))
import check

NODE = shutil.which("node")
DOC = (
    '<html lang="en"><title>Local</title><meta name="description" content="Site">'
    '<meta name="viewport" content="width=device-width"><h1>Static</h1>'
)
ENTRY = '<script type="module" src="./js/entry.js"></script>'


class Modules(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.home = Path(d.name).resolve()
        self.build = self.home / "build"
        self.build.mkdir()
        self.put("index.html", DOC + ENTRY)

    def put(self, path, body):
        p = self.build / path
        p.parent.mkdir(exist_ok=True, parents=True)
        p.write_bytes(body.encode("utf8"))

    def run_cli(self, *args, node=NODE, site=None):
        cmd = [str(site or self.build), "--json", *map(str, args)]
        if node:
            cmd.extend(["--modules", str(node)])
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = check.main(cmd)
        return code, json.loads(buf.getvalue())

    def test_optional_and_never_chosen_from_the_build(self):
        self.put("js/entry.js", 'import "./missing.js"')
        self.put("node.exe", "untrusted")
        with patch("subprocess.run", side_effect=AssertionError("launched")):
            self.assertEqual(self.run_cli(node="node")[0], 2)
            self.assertEqual(self.run_cli(node=self.build / "node.exe")[0], 2)
            self.assertNotIn("modules", self.run_cli(node=None)[1])

    def test_parser_failure_is_incomplete_without_diagnostics(self):
        self.put("js/entry.js", "load()")
        with patch("subprocess.run", side_effect=OSError("private line")):
            code, result = self.run_cli(node=Path(NODE) if NODE else self.home / "node")
        self.assertEqual(code, 2)
        self.assertNotIn("private line", str(result))

    def test_bounds_apply_before_starting_the_parser(self):
        unit = check.Modules()
        unit.size = 32 * 1024**2
        self.assertRaises(ValueError, unit.add, "x")
        unit = check.Modules()
        for _ in range(2048):
            unit.add("void 0")
        self.assertRaises(ValueError, unit.add, "x")

    @unittest.skipUnless(NODE, "Optional Node parser")
    def test_transitive_and_cyclic_no_runtime_or_false_edges(self):
        self.put(
            "js/entry.js",
            r"""import "./nest/a.mjs?v=4"
            export { sum } from "./nest/a.mjs"
            import "./nest/a.mjs#one"
            throw new Error("No execution")
            const x = "import './fake.js'";
            /* export * from "./not-a-file" */
            if (false) import("./dynamic.js")
            """,
        )
        self.put("js/nest/a.mjs", 'import "../entry.js"; export const sum = 3;')
        self.put("ignored.js", 'import "./unused.js";')
        self.put("legacy.js", "not module syntax")
        code, report = self.run_cli("--strict")
        self.assertEqual((code, report["modules"]["checked"]), (0, 2), report)
        self.put("js/nest/a.mjs", 'export * from "../../chunks/old name.js";')
        code, report = self.run_cli()
        self.assertEqual((code, report["retest_pages"]), (1, ["index.html"]))
        self.assertEqual([x["path"] for x in report["issues"]], ["js/nest/a.mjs"])
        self.assertIn("chunks/old name.js", str(report["issues"]))

    @unittest.skipUnless(NODE, "Optional Node parser")
    def test_shared_chunk_in_archive_and_previous_users(self):
        self.put("js/entry.js", 'import "./shared.js";')
        self.put("js/shared.js", "export {}")
        self.put("info.html", DOC + '<script type="MODULE">export * from "./js/shared.js"</script>')
        archive = self.home / "approved.zip"
        with zipfile.ZipFile(archive, "w") as z:
            for p in self.build.rglob("*"):
                if p.is_file():
                    z.write(p, p.relative_to(self.build).as_posix())
        self.assertEqual(self.run_cli(site=archive)[0], 0)
        self.put("js/entry.js", "void 0")
        self.put("info.html", DOC)
        (self.build / "js/shared.js").unlink()
        code, report = self.run_cli("--against", archive)
        self.assertEqual(code, 1)
        self.assertEqual(report["retest_pages"], ["index.html", "info.html"])
        self.assertNotIn("js/shared.js", report["untraced"])

    @unittest.skipUnless(NODE, "Optional Node parser")
    def test_inline_local_base_external_and_mounted(self):
        self.put(
            "index.html",
            DOC + '<base href="/p/sub/"><script type="module">'
            'import "./x.js"; import "https://example.invalid/skip.js";'
            '</script><script type="module" src="x.js">import "./ignored.js"</script>',
        )
        self.put("sub/x.js", r'export * from "\u002e/y.js";')
        code, report = self.run_cli("--base-path", "/p/")
        self.assertEqual(code, 1)
        self.assertEqual(report["external_refs"], 1)
        self.assertEqual([x["path"] for x in report["issues"]], ["sub/x.js"])
        self.put("sub/y.js", "export default 1;")
        self.assertEqual(self.run_cli("--base-path", "/p/")[0], 0)

    @unittest.skipUnless(NODE, "Optional Node parser")
    def test_no_import_map_assumption(self):
        self.put("index.html", DOC + '<script type="importmap">{}</script>' + ENTRY)
        self.put("js/entry.js", 'import "pkg";')
        code, report = self.run_cli("--strict")
        self.assertEqual(code, 1)
        self.assertEqual(report["modules"]["import_map_pages"], 1)
        self.assertEqual([x["code"] for x in report["issues"]], ["module-map"])
        self.put("index.html", DOC + ENTRY)
        code, report = self.run_cli()
        self.assertEqual(code, 1)
        self.assertEqual([x["code"] for x in report["issues"]], ["module-name"])

    @unittest.skipUnless(NODE, "Optional Node parser")
    def test_invalid_module_is_one_blocker_and_exposes_no_code(self):
        self.put("js/entry.js", "export const = 'private snippet';")
        code, report = self.run_cli()
        self.assertEqual(code, 1)
        self.assertNotIn("private snippet", str(report))
        self.assertEqual([x["code"] for x in report["issues"]], ["module-syntax"])

    @unittest.skipUnless(NODE, "Optional Node parser")
    def test_parser_never_evaluates_build_or_environment_hooks(self):
        trigger = self.home / "should-not-exist"
        hook = self.home / "hook.cjs"
        target = json.dumps(str(trigger))
        hook.write_text(
            "require('node:fs').writeFileSync(" + target + ", 'hook');", encoding="utf8"
        )
        self.put("js/entry.js", "process.exit(4); throw Error('never execute');")
        with patch.dict("os.environ", {"NODE_OPTIONS": "--require " + json.dumps(str(hook))}):
            code, report = self.run_cli()
        self.assertFalse(trigger.exists())
        self.assertEqual(code, 0, report)
