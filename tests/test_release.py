"""End-to-end release checks. Each mutation goes through the real command line."""

import json
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

CLI = Path(__file__).resolve().parents[1] / "skills" / "colophon" / "scripts" / "check.py"
HEAD = '<html lang="en"><title>Site</title><meta name="viewport" content="width=device-width"><meta name="description" content="Index"><h1>Site</h1>'
FILES = {
    "index.html": (
        HEAD + '<link href="/guide/css/main.css" rel="stylesheet"><a href="pages/#read">Read</a>'
    ).encode(),
    "pages/index.html": (HEAD + '<p id="read"><img alt="" src="../logo.svg"></p>').encode(),
    "css/main.css": b"body{background:url(../logo.svg)}",
    "logo.svg": b'<svg xmlns="http://www.w3.org/2000/svg"><title>A</title></svg>',
    "extra.txt": b"text\n",
}


class Release(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        for name, blob in FILES.items():
            f = self.path / "dist" / name
            f.parent.mkdir(exist_ok=True, parents=True)
            f.write_bytes(blob)
        self.check("dist", "--save", "baseline.json", status=0)

    def check(self, *args, status):
        p = subprocess.run(
            [sys.executable, "-B", str(CLI), *args, "--base-path", "/guide/", "--json"],
            cwd=self.path,
            encoding="utf-8",
            capture_output=True,
            timeout=10,
        )
        self.assertEqual(p.returncode, status, p.stderr + p.stdout)
        return {item["code"] for item in json.loads(p.stdout)["issues"]}

    def pack(self, files):
        with zipfile.ZipFile(self.path / "out.zip", "w", zipfile.ZIP_DEFLATED) as z:
            for name, blob in reversed(files.items()):
                z.writestr(name, blob)
        with zipfile.ZipFile(self.path / "out.zip") as z:
            self.assertIsNone(z.testzip())

    def test_repacking_keeps_release(self):
        self.pack(FILES)
        self.assertEqual(self.check("out.zip", "--verify", "baseline.json", status=0), set())

    def test_valid_zip_can_contain_the_wrong_site(self):
        mutations = [
            (
                "same size asset",
                {"logo.svg": FILES["logo.svg"].replace(b">A<", b">B<")},
                "changed",
            ),
            ("missing unlinked file", {"extra.txt": None}, "removed"),
            ("missing linked asset", {"logo.svg": None}, "missing"),
            ("case mismatch", {"logo.svg": None, "Logo.svg": FILES["logo.svg"]}, "missing"),
            ("cross-page fragment", {"pages/index.html": HEAD.encode()}, "anchor"),
            ("extra public file", {"new.txt": b"new"}, "added"),
            ("unexpected private file", {".env": b"not public"}, "private"),
            ("escaping subpath", {"index.html": HEAD.encode() + b'<a href="/other/">'}, "url"),
        ]
        for title, patch, code in mutations:
            with self.subTest(title):
                self.pack({k: v for k, v in (FILES | patch).items() if v is not None})
                self.assertIn(code, self.check("out.zip", "--verify", "baseline.json", status=1))


if __name__ == "__main__":
    unittest.main()
