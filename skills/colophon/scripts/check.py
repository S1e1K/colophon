"""Offline checks for a static site directory or its ZIP. Python 3.10+."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import stat
import sys
import unicodedata
import zipfile
import zlib
from html.parser import HTMLParser
from pathlib import Path, PurePosixPath
from urllib.parse import unquote, urlsplit

MAX_ENTRIES = 20000
MAX_BYTES = 1024**3
MAX_TEXT = 16 * 1024**2
TEXT = set("html htm css js mjs json svg xml txt webmanifest vtt csv".split())
ASSETS = set(
    "avif bmp gif ico jpeg jpg png webp apng woff woff2 otf ttf eot pdf mp3 mp4 m4a wav ogg ogv webm wasm".split()
)
BLOCK = set("private backups backup node_modules __pycache__ coverage history".split())
RESERVED = re.compile(r"con|aux|prn|nul|com[1-9]|lpt[1-9]", re.I)
PRIVATE = re.compile(
    r"-----BEGIN (?:[A-Z ]+ )?PRIVATE KEY-----|(?:sk-(?:ant-)?|github_pat_|gh[pousr]_)[\w-]{20,}"
    r"|\bAKIA[A-Z0-9]{16}\b|file://|[A-Za-z]:[\\/]Users[\\/]|/(?:Users|home)/[^/\s]+/",
    re.I,
)
CSS = re.compile(
    r"""url\(\s*(?:"([^"]*)"|'([^']*)'|([^'")\s]+))\s*\)|@import\s+['"]([^'"]+)['"]""", re.I
)
HTML = {"html", "htm"}


def css_links(text):
    for match in CSS.finditer(re.sub(r"/\*.*?\*/", "", text, flags=re.S)):
        ref = next((v for v in match.groups() if v), "")
        if ref and not ref.startswith("#"):
            yield ref


def candidates(value):
    """Read srcset URL tokens without splitting an embedded data URL at its comma."""
    rest = value
    while rest:
        parts = rest.lstrip(", \t\r\n").split(None, 1)
        if not parts:
            break
        yield parts[0].rstrip(",")
        rest = parts[1] if len(parts) > 1 else ""
        if not parts[0].endswith(","):
            rest = rest.partition(",")[2]


class Page(HTMLParser):
    def __init__(self, report):
        super().__init__()
        self.report = report
        self.ids, self.refs, self.meta = set(), [], {}
        self.title = self.tag = self.lang = ""
        self.h1 = False
        self.base = False

    def issue(self, code, message, warning=False):
        self.report(code, message, self.getpos()[0], warning)

    def handle_starttag(self, tag, attrs):
        self.tag = tag
        a = {k: v or "" for k, v in attrs}
        if tag == "html":
            self.lang = a.get("lang", "")
        if tag == "h1":
            self.h1 = True
        if tag == "meta":
            self.meta[a.get("name", "").lower()] = a.get("content", "")
        if tag == "img" and "alt" not in a:
            self.issue(
                "alt", "Missing alt attribute. Use an empty value for decorative images.", True
            )
        if tag == "base" and "href" in a:
            self.issue("base", "Check base-relative links against the deployment URL")
            self.base = True
        if a.get("id"):
            if a["id"] in self.ids:
                self.issue("duplicate-id", "Duplicate page ID")
            self.ids.add(a["id"])
        if tag == "a" and a.get("name"):
            self.ids.add(a["name"])
        if tag == "a" and "href" in a and a["href"].strip() in ("", "#"):
            self.issue("empty-link", "Empty link target", True)
        if tag in ("img", "script", "iframe", "source") and "src" in a and not a["src"].strip():
            self.issue("empty-src", "Empty resource URL")
        for key in ("href", "src", "poster", "action", "formaction"):
            if a.get(key):
                self.refs.append((a[key], self.getpos()[0], key))
        for url in candidates(a.get("srcset", "")):
            self.refs.append((url, self.getpos()[0], "srcset"))
        for url in css_links(a.get("style", "")):
            self.refs.append((url, self.getpos()[0], "style"))

    def handle_endtag(self, tag):
        self.tag = ""

    def handle_data(self, data):
        if self.tag == "title":
            self.title += data
        if self.tag == "style":
            self.refs.extend((u, self.getpos()[0], "style") for u in css_links(data))

    def finish(self):
        self.close()
        for present, key in [
            (self.title.strip(), "title"),
            (self.lang.strip(), "lang"),
            ("width" in self.meta.get("viewport", "").lower(), "viewport"),
            (self.meta.get("description", "").strip(), "description"),
            (self.h1, "h1"),
        ]:
            if not present:
                self.report("metadata", "Check " + key, None, True)


def linked(info):
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & 0x400)


def entries(path):
    """Yield names and lazy file openers. Never extract an archive or descend into links."""
    info = path.lstat()
    if linked(info):
        raise ValueError("Root cannot be a link or reparse point")
    if stat.S_ISDIR(info.st_mode):
        stack = [path]
        while stack:
            folder = stack.pop()
            for p in folder.iterdir():
                name = p.relative_to(path).as_posix()
                info = p.lstat()
                if linked(info) or not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode)):
                    raise ValueError("Link or special file found")
                if stat.S_ISDIR(info.st_mode):
                    yield name, 0, None
                    if not p.name.startswith(".") and p.name.lower() not in BLOCK:
                        stack.append(p)
                else:
                    yield name, info.st_size, lambda p=p: p.open("rb")
    elif stat.S_ISREG(info.st_mode):
        with zipfile.ZipFile(path) as archive:
            for item in archive.infolist():
                mode = stat.S_IFMT(item.external_attr >> 16)
                if (
                    item.flag_bits & 1
                    or mode not in (0, stat.S_IFDIR if item.is_dir() else stat.S_IFREG)
                    or item.orig_filename != item.filename
                    or (item.is_dir() and item.file_size)
                ):
                    raise ValueError("Encrypted entry, unsafe name or special file in ZIP")
                yield (
                    item.filename.removesuffix("/"),
                    item.file_size,
                    (None if item.is_dir() else lambda i=item: archive.open(i)),
                )
    else:
        raise ValueError("Expected a build directory or ZIP")


def unique_keys(pairs):
    values = dict(pairs)
    if len(values) != len(pairs):
        raise ValueError("Duplicate manifest key")
    return values


def validate_name(name):
    parts = name.split("/")
    if any(c in name for c in '\\:*?"<>|') or any(ord(c) < 32 for c in name):
        raise ValueError("Unsafe or non-portable path")
    if any(not p or p.endswith((" ", ".")) or RESERVED.fullmatch(p.split(".")[0]) for p in parts):
        raise ValueError("Path traversal, empty segment or reserved filename")
    return parts


def resolve(source, ref, prefix="/"):
    """Resolve a relative web path without the host OS's path normalization."""
    url = urlsplit(ref.strip())
    if url.scheme in ("mailto", "tel", "sms", "data"):
        return None
    if url.scheme or url.netloc:
        host = (url.hostname or "").rstrip(".").lower()
        if (
            url.scheme not in ("", "https", "http")
            or not host
            or url.username is not None
            or host in {"localhost", "0.0.0.0", "::1", "::"}
            or host.endswith(".localhost")
            or host.startswith("127.")
        ):
            raise ValueError("Localhost, embedded credentials or unsupported protocol")
        return None
    path = unquote(url.path, errors="strict")
    fragment = unquote(url.fragment, errors="strict").split(":~:")[0]
    if not path:
        return source, fragment
    if path.startswith("/") and prefix != "/":
        if path == prefix[:-1]:
            path = "/"
        elif path.startswith(prefix):
            path = path[len(prefix) - 1 :]
        else:
            raise ValueError("Link outside the deployment prefix")
    if "\\" in path or "\0" in path:
        raise ValueError("Invalid path characters")
    parts = [] if path.startswith("/") else source.split("/")[:-1]
    for part in path.split("/"):
        if part == "..":
            if not parts:
                raise ValueError("Reference leaves the build root")
            parts.pop()
        elif part not in ("", "."):
            parts.append(part)
    if path.split("/")[-1] in ("", ".", ".."):
        parts.append("index.html")
    return "/".join(parts), fragment


class Audit:
    def __init__(self, prefix="/"):
        self.prefix = prefix
        self.files, self.pages, self.refs = {}, {}, {}
        self.issues = []
        self.total = 0
        self.external = 0
        self.dependents = {}
        self.relocations = []

    def issue(self, name, code, message, line=None, warning=False):
        self.issues.append(
            dict(
                path=name,
                line=line,
                code=code,
                message=message,
                level="warning" if warning else "error",
            )
        )

    def scan(self, root):
        # Reserve implicit parent folders too (ZIPs often omit explicit directories).
        seen, nodes = set(), {}
        for i, (name, size, opener) in enumerate(entries(root), 1):
            parts = validate_name(name)
            if i > MAX_ENTRIES or len(parts) > 80 or len(name) > 1024 or name in seen:
                raise ValueError("Too many entries, path too long or deep, or duplicate entry")
            seen.add(name)
            for j in range(1, len(parts) + 1):
                prefix = "/".join(parts[:j])
                key = unicodedata.normalize("NFC", prefix).casefold()
                node = (prefix, j < len(parts) or opener is None)
                if nodes.setdefault(key, node) != node:
                    raise ValueError("Case, Unicode or file/directory collision")
            marker = name == ".nojekyll" and opener is not None and size == 0
            if not marker and any(p.startswith(".") or p.lower() in BLOCK for p in parts):
                self.issue(
                    name, "private", "Exclude hidden files, dependencies and private folders"
                )
                continue
            if opener is None:
                continue
            ext = PurePosixPath(name).suffix.lower()[1:]
            if marker or name == "CNAME":
                ext = "txt"
            if ext not in TEXT | ASSETS or parts[-1].lower() in {
                "brief.json",
                "credentials.json",
                "package.json",
                "package-lock.json",
                "tsconfig.json",
                "secrets.json",
            }:
                self.issue(name, "unexpected", "Unexpected file. Check the release scope.")
                continue
            if ext in {"json", "csv"}:
                self.issue(name, "data", "Confirm this data is public", warning=True)
            self.total += size
            if self.total > MAX_BYTES or ext in TEXT and size > MAX_TEXT:
                raise ValueError("Build exceeds 1 GiB or a text file exceeds 16 MiB")
            if not size and not marker:
                self.issue(name, "empty", "Empty file")
            digest = hashlib.sha256()
            with opener() as stream:
                if ext in TEXT:
                    raw = stream.read(MAX_TEXT + 1)
                    if len(raw) != size:
                        raise ValueError("Text size changed. Retry from a stable build.")
                    digest.update(raw)
                    self.text(name, ext, raw)
                else:
                    count = 0
                    while chunk := stream.read(1024 * 256):
                        count += len(chunk)
                        if count > size:
                            raise ValueError("File size changed. Retry from a stable build.")
                        digest.update(chunk)
                    if count != size:
                        raise ValueError("File size changed. Retry from a stable build.")
            self.files[name] = digest.hexdigest()
        if "index.html" not in self.files:
            self.issue(
                "index.html",
                "entry",
                "Missing index.html at the root. Select the build directory or repack the ZIP.",
            )
        for source, refs in self.refs.items():
            for ref, line, attr in refs:
                self.link(source, ref, line, attr)

    def text(self, name, ext, raw):
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeError:
            self.issue(name, "encoding", "Expected UTF-8 text")
            return
        if PRIVATE.search(text):
            self.issue(
                name, "sensitive", "Possible local path or credential. Matched text omitted."
            )
        if ext == "css":
            self.refs[name] = [(u, None, "CSS") for u in css_links(text)]
        if ext in HTML:
            page = Page(lambda *args: self.issue(name, *args))
            page.feed(text)
            page.finish()
            self.pages[name] = page
            self.refs[name] = page.refs

    def link(self, source, ref, line, attr):
        try:
            target = resolve(source, ref, self.prefix)
        except (ValueError, UnicodeError):
            self.issue(
                source,
                "url",
                "Check the protocol, host, credentials, base path or traversal",
                line,
            )
            return
        if not target:
            if ref.strip().lower().startswith(("https:", "http:", "//")):
                self.external += 1
            return
        if source in self.pages and self.pages[source].base:
            return
        dest, anchor = target
        if dest not in self.files and dest + "/index.html" in self.files:
            dest += "/index.html"
        if dest != source and attr not in ("action", "formaction"):
            self.dependents.setdefault(dest, set()).add(source)
        if dest not in self.files:
            if attr in {"action", "formaction"}:
                self.issue(
                    source,
                    "endpoint",
                    "Verify the form endpoint against a running backend",
                    line,
                    True,
                )
            else:
                label = (
                    "[redacted]"
                    if PRIVATE.search(dest) or any(ord(c) < 32 for c in dest)
                    else dest[:140]
                )
                self.issue(source, "missing", f"{attr} missing resource {label}", line)
        elif anchor and dest in self.pages and anchor not in self.pages[dest].ids:
            self.issue(source, "anchor", f"Page {dest} has no matching anchor", line)

    def retest(self):
        """Walk backwards through imports, stopping at the first HTML consumer."""
        seeds = {i["path"] for i in self.issues if i["level"] == "error"}
        seen = set(seeds)
        pending = list(seeds)
        while pending:
            path = pending.pop()
            for source in self.dependents.get(path, ()):
                if source not in seen:
                    seen.add(source)
                    if source not in self.pages:
                        pending.append(source)
        return sorted(self.pages.keys() & seen)

    def compare(self, manifest):
        if not isinstance(manifest, dict) or manifest.get("version") != 1:
            raise ValueError("Invalid manifest version")
        if manifest.get("base_path") != self.prefix:
            raise ValueError("Match the reviewed --base-path")
        previous = manifest.get("sha256")
        if not isinstance(previous, dict) or not previous:
            raise ValueError("Missing manifest entries")
        for name, value in previous.items():
            validate_name(name)
            if not isinstance(value, str) or not re.fullmatch("[0-9a-f]{64}", value):
                raise ValueError("Invalid manifest digest")
        self.relocations = relocation_candidates(previous, self.files)
        for name in sorted(self.files.keys() | previous.keys()):
            if name not in self.files:
                self.issue(name, "removed", "Missing from this build")
            elif name not in previous:
                self.issue(name, "added", "New file")
            elif self.files[name] != previous[name]:
                self.issue(name, "changed", "Content differs from the reviewed version")


def relocation_candidates(previous, current):
    """Explain a unique same-content pair without excusing either path change."""

    def by_digest(files, other):
        result = {}
        for name in files.keys() - other.keys():
            result.setdefault(files[name], []).append(name)
        return result

    gone = by_digest(previous, current)
    added = by_digest(current, previous)
    pairs = [
        {"from": paths[0], "to": added[key][0]}
        for key, paths in gone.items()
        if len(paths) == 1 and len(added.get(key, [])) == 1
    ]
    return sorted(pairs, key=lambda r: r["from"])


def compact(summary, focus=None, offset=0):
    """Project the full result after computing all errors, warnings and affected pages."""
    data = dict(summary)
    findings = data.pop("issues")
    pages = data.pop("retest_pages")
    moves = data.pop("relocations")
    grouped = {}
    for item in findings:
        key = (item["level"], item["code"])
        if key not in grouped:
            grouped[key] = {
                "level": key[0],
                "code": key[1],
                "count": 0,
                "first_path": item["path"],
                "first_line": item["line"],
            }
        grouped[key]["count"] += 1
    data.update(
        groups=[grouped[k] for k in sorted(grouped)],
        issue_count=len(findings),
        retest_count=len(pages),
        relocation_count=len(moves),
    )
    if focus:
        if focus == "retest":
            source = pages
        elif focus == "relocations":
            source = moves
        else:
            source = [i for i in findings if i["code"] == focus]
        chunk = source[offset : offset + 12]
        until = offset + len(chunk)
        data.update(
            focus=focus,
            offset=offset,
            total=len(source),
            next_offset=until if until < len(source) else None,
            items=chunk,
        )
    return data


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Colophon · audit a static site directory or ZIP offline"
    )
    parser.add_argument("site", type=Path)
    parser.add_argument("--base-path", default="/", help="mount prefix such as /docs/")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--save", type=Path, help="write a new SHA-256 manifest outside the site")
    group.add_argument("--verify", type=Path, help="compare file contents with a saved manifest")
    parser.add_argument("--strict", action="store_true", help="treat warnings as errors")
    parser.add_argument("--json", action="store_true", help="emit JSON")
    parser.add_argument(
        "--brief", action="store_true", help="compact JSON counts and first locations"
    )
    parser.add_argument(
        "--focus", help="page through one finding code, retest or relocations as JSON"
    )
    parser.add_argument(
        "--offset", type=int, default=0, help="zero-based starting index for --focus"
    )
    args = parser.parse_args(argv)
    if args.offset < 0 or (args.offset and not args.focus):
        parser.error("Use a nonnegative --offset together with --focus")
    if args.focus is not None and not re.fullmatch(r"[a-z][a-z0-9-]{0,47}", args.focus):
        parser.error("Use a finding code, retest or relocations")
    args.json = args.json or args.brief or bool(args.focus)
    audit = Audit(args.base_path)
    try:
        if not re.fullmatch(r"/(?:[\w~-][\w.~-]*/)*", args.base_path):
            raise ValueError("Use a slash-delimited prefix without URLs or parent segments")
        audit.scan(args.site)
        if args.verify:
            if args.verify.stat().st_size > 64 * 1024**2:
                raise ValueError("Manifest too large")
            audit.compare(
                json.loads(args.verify.read_text("utf-8-sig"), object_pairs_hook=unique_keys)
            )
        issues = sorted(
            audit.issues, key=lambda i: (i["path"], i["line"] or 0, i["code"], i["message"])
        )
        errors = sum(i["level"] == "error" for i in issues)
        passed = not errors and not (args.strict and issues)
        if args.save and passed:
            if args.save.resolve().is_relative_to(args.site.resolve()):
                raise ValueError("Keep the manifest outside the build")
            with args.save.open("x", encoding="utf8", newline="\n") as stream:
                json.dump(
                    {"version": 1, "base_path": args.base_path, "sha256": audit.files},
                    stream,
                    sort_keys=True,
                    indent=2,
                    ensure_ascii=False,
                )
                stream.write("\n")
        summary = dict(
            passed=passed,
            files=len(audit.files),
            bytes=audit.total,
            errors=errors,
            warnings=len(issues) - errors,
            external_refs=audit.external,
            retest_pages=audit.retest(),
            relocations=audit.relocations,
            issues=issues,
        )
    except (
        ValueError,
        OSError,
        RuntimeError,
        zipfile.BadZipFile,
        EOFError,
        AssertionError,
        zlib.error,
    ) as error:
        message = (
            str(error)
            if type(error) is ValueError
            else "Unreadable input or manifest, invalid archive or file already exists"
        )
        print(
            json.dumps({"passed": False, "error": message}, ensure_ascii=False)
            if args.json
            else message
        )
        return 2
    if args.brief or args.focus:
        print(
            json.dumps(
                compact(summary, args.focus, args.offset), ensure_ascii=False, separators=(",", ":")
            )
        )
    elif args.json:
        print(json.dumps(summary, ensure_ascii=False))
    else:
        for item in issues:
            loc = item["path"] + (":" + str(item["line"]) if item["line"] else "")
            print(f"{item['level']} [{item['code']}] {loc}  {item['message']}")
        for pair in audit.relocations:
            print(f"Possible move · {pair['from']} → {pair['to']}")
        if summary["retest_pages"]:
            print("Retest · " + ", ".join(summary["retest_pages"]))
        result = "Static checks passed" if passed else "Static checks failed"
        print(
            f"{result} · {len(audit.files)} files · {errors} errors · {len(issues) - errors} warnings · {audit.external} external references not fetched"
        )
    return 0 if passed else 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    sys.exit(main())
