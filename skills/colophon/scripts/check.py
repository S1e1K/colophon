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
HTML = {"html", "htm"}
# Consume whole strings before looking for functions. A literal "url(...)" is not a fetch.
_QUOTE = r""""(?:[^"\\]|\\.)*(?:"|\Z)|'(?:[^'\\]|\\.)*(?:'|\Z)"""
_CSS = re.compile(
    r"/\*.*?(?:\*/|\Z)|(?P<import>@import)(?![\w-])"
    r"|(?<![\w-])url\(\s*(?P<url>" + _QUOTE + r"""|(?:[^'"()\\\s]|\\.)+)\s*\)"""
    r"|(?P<string>" + _QUOTE + r")|(?P<set>(?<![\w-])(?:-webkit-)?image-set\()"
    r"|(?P<symbol>[(),;{}])|(?P<other>[\w-]+|\S)",
    re.I | re.S,
)
_ESCAPE = re.compile(r"\\(?:([a-fA-F0-9]{1,6})(?:\r\n|\s)?|(\r\n|[\n\r\f])|(.))", re.S)


def css_value(token):
    def unescape(m):
        if m[1]:
            value = int(m[1], 16)
            return (
                chr(value) if 0 < value <= 0x10FFFF and not 0xD800 <= value <= 0xDFFF else "\ufffd"
            )
        return m[3] or ""

    if token[:1] in ('"', "'"):
        token = token[1:-1]
    return _ESCAPE.sub(unescape, token)


def css_links(text):
    importing, options = False, []
    for m in _CSS.finditer(text):
        kind = m.lastgroup
        if kind is None:  # comment
            continue
        if kind == "url" or (kind == "string" and (importing or (options and options[-1]))):
            ref = css_value(m[kind])
            if ref and not ref.startswith("#"):
                yield ref
        importing = kind == "import"
        if kind == "set" or m[0] == "(":
            options.append(kind == "set")
        elif m[0] == ")" and options:
            options.pop()


def candidates(value):
    """Accept data URLs containing commas. Walk the attribute once."""
    pos, n = 0, len(value)
    while pos < n:
        while pos < n and (value[pos] == "," or value[pos].isspace()):
            pos += 1
        start = pos
        while pos < n and not value[pos].isspace():
            pos += 1
        ref = value[start:pos].rstrip(",")
        if ref:
            yield ref
        if pos < n and value[pos - 1] != ",":
            depth = 0
            while pos < n:
                char = value[pos]
                pos += 1
                if char == "," and depth == 0:
                    break
                if char == "(":
                    depth += 1
                elif char == ")" and depth:
                    depth -= 1


def manifest_links(text):
    """Parse declared app icons, screenshots, launch paths and shortcuts, never arbitrary data."""

    def reject(_):
        raise ValueError("Invalid manifest number")

    def items(obj, key):
        rows = obj.get(key, [])
        if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
            raise ValueError("Invalid manifest list")
        return rows

    def link(item, field, label):
        value = item.get(field)
        if not isinstance(value, str) or not value.strip():
            raise ValueError("Invalid manifest resource")
        value.encode("utf-8")
        return value, None, label

    obj = json.loads(text, object_pairs_hook=unique_keys, parse_constant=reject)
    if not isinstance(obj, dict):
        raise ValueError("Invalid app manifest")
    if "start_url" in obj:
        yield link(obj, "start_url", "start_url")
    for key in ("icons", "screenshots"):
        for resource in items(obj, key):
            yield link(resource, "src", key)
    for shortcut in items(obj, "shortcuts"):
        yield link(shortcut, "url", "shortcut")
        for icon in items(shortcut, "icons"):
            yield link(icon, "src", "shortcut icon")


ID_LISTS = (
    "aria-labelledby",
    "aria-describedby",
    "aria-controls",
    "aria-details",
    "aria-errormessage",
    "aria-activedescendant",
    "aria-owns",
    "aria-flowto",
)
LABELABLE = {"button", "input", "meter", "output", "progress", "select", "textarea"}
PREVIEWS = {
    "og:image",
    "og:image:url",
    "og:image:secure_url",
    "og:video",
    "og:audio",
    "twitter:image",
    "twitter:image:src",
    "msapplication-tileimage",
}
REFRESH = re.compile(r"""^\s*[\d.]+\s*[;,]\s*(?:url\s*=\s*)?(.*)\s*$""", re.I | re.S)


class Page(HTMLParser):
    def __init__(self, report, modules=None):
        super().__init__()
        self.report = report
        self.modules = modules
        self.inline, self.importmap, self.current_module = [], False, False
        self.ids, self.refs, self.meta = set(), [], {}
        self.title = self.tag = self.lang = ""
        self.h1 = False
        self.base_ref, self.base = None, None
        self.elements, self.id_refs = {}, []

    def issue(self, code, message, warning=False):
        self.report(code, message, self.getpos()[0], warning)

    def handle_starttag(self, tag, attrs):
        self.tag = tag
        a = {k: v or "" for k, v in attrs}
        if self.modules is not None and tag == "script":
            kind = a.get("type", "").strip().lower()
            self.importmap |= kind == "importmap"
            self.current_module = kind == "module" and "src" not in a
        if tag == "html":
            self.lang = a.get("lang", "")
        if tag == "h1":
            self.h1 = True
        if tag == "meta":
            content = a.get("content", "").strip()
            key = a.get("name", "").lower()
            self.meta[key] = content
            if content and (key in PREVIEWS or a.get("property", "").lower() in PREVIEWS):
                self.refs.append((content, self.getpos()[0], "preview"))
            if a.get("http-equiv", "").lower() == "refresh":
                match = REFRESH.match(content)
                if match and match[1]:
                    self.refs.append((match[1].strip().strip("\"'"), self.getpos()[0], "refresh"))
        if tag == "img" and "alt" not in a:
            self.issue(
                "alt", "Missing alt attribute. Use an empty value for decorative images.", True
            )
        if tag == "base" and "href" in a and self.base_ref is None:
            self.base_ref = (a["href"], self.getpos()[0])
        if a.get("id"):
            if a["id"] in self.ids:
                self.issue("duplicate-id", "Duplicate page ID")
            self.ids.add(a["id"])
            self.elements[a["id"]] = (
                "hidden" if tag == "input" and a.get("type", "").lower() == "hidden" else tag
            )
        for key in ID_LISTS:
            for target in a.get(key, "").split():
                self.id_refs.append((key, target, None, self.getpos()[0]))
        if tag == "label" and "for" in a:
            self.id_refs.append(("label[for]", a["for"], LABELABLE, self.getpos()[0]))
        if tag == "input" and "list" in a:
            self.id_refs.append(("input[list]", a["list"], {"datalist"}, self.getpos()[0]))
        if tag in LABELABLE | {"fieldset"} and "form" in a:
            self.id_refs.append(("form owner", a["form"], {"form"}, self.getpos()[0]))
        if tag in ("td", "th", "output"):
            attr = "for" if tag == "output" else "headers"
            for target in a.get(attr, "").split():
                self.id_refs.append(
                    (attr, target, None if tag == "output" else {"th"}, self.getpos()[0])
                )
        if tag == "a" and a.get("name"):
            self.ids.add(a["name"])
        if tag == "a" and "href" in a and a["href"].strip() in ("", "#"):
            self.issue("empty-link", "Empty link target", True)
        if tag in ("img", "script", "iframe", "source") and "src" in a and not a["src"].strip():
            self.issue("empty-src", "Empty resource URL")
        keys = ["href", "src", "poster", "action", "formaction"]
        if tag == "base":
            keys.remove("href")
        if tag == "object":
            keys.append("data")
        if (
            tag in {"image", "use", "feimage", "a", "script", "pattern", "textpath"}
            and "href" not in a
        ):
            keys.append("xlink:href")
        manifest = tag == "link" and "manifest" in a.get("rel", "").lower().split()
        for key in keys:
            if a.get(key):
                role = "manifest" if manifest and key == "href" else key
                if (
                    self.modules is not None
                    and tag == "script"
                    and key == "src"
                    and a.get("type", "").strip().lower() == "module"
                ):
                    role = "module"
                method = a.get("method" if key == "action" else "formmethod", "").lower()
                if (key == "action" and tag == "form" and method in ("", "get")) or (
                    key == "formaction" and method == "get"
                ):
                    role = "get-action"
                self.refs.append((a[key], self.getpos()[0], role))
        for key in ("srcset", "imagesrcset") if tag == "link" else ("srcset",):
            for url in candidates(a.get(key, "")):
                self.refs.append((url, self.getpos()[0], key))
        for url in css_links(a.get("style", "")):
            self.refs.append((url, self.getpos()[0], "style"))

    def handle_endtag(self, tag):
        self.tag = ""

    def handle_data(self, data):
        if self.tag == "script" and self.current_module:
            self.inline.append((self.getpos()[0], self.modules.add(data)))
        if self.tag == "title":
            self.title += data
        if self.tag == "style":
            self.refs.extend((u, self.getpos()[0], "style") for u in css_links(data))

    def finish(self):
        self.close()
        for attr, target, allowed, line in self.id_refs:
            tag = self.elements.get(target)
            if tag is None or (allowed and tag not in allowed and "-" not in tag):
                self.report("idref", f"Check {attr} target in this document", line, True)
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


# Optional parser. Only the fixed snippet below is executed. The inspected
# sources go through stdin into a parser, never into a loader or an evaluator.
MODULE_PARSER = r"""
const {SourceTextModule} = require('node:vm');
const input = JSON.parse(require('node:fs').readFileSync(0, 'utf8'));
if (!SourceTextModule) process.exit(2);
const result = [];
let requests = 0;
for (const text of input) {
    let unit;
    try {
        unit = new SourceTextModule(text);
    } catch (error) {
        if (!(error instanceof SyntaxError)) throw error;
        result.push(null);
        continue;
    }
    const names = unit.moduleRequests === undefined
        ? unit.dependencySpecifiers
        : unit.moduleRequests.map(r => r.specifier);
    requests += names.length;
    if (requests > 40000) process.exit(2);
    result.push([...new Set(names)]);
}
const out = JSON.stringify(result);
if (Buffer.byteLength(out) > 8388608) process.exit(2);
process.stdout.write(out);
"""


def trusted_node(path, *artifacts):
    """Only accept an explicitly chosen runtime, separate from both artifacts."""
    if path is None:
        return None
    if not path.is_absolute():
        raise ValueError("Supply the absolute path to a trusted local Node executable")
    node = path.resolve(strict=True)
    if (
        node.name.lower() not in {"node", "node.exe", "nodejs"}
        or not node.is_file()
        or any(node.is_relative_to(root.resolve()) for root in artifacts if root is not None)
    ):
        raise ValueError("Choose a trusted Node installation outside the builds")
    return node


def parse_modules(node, sources):
    """One bounded parser process per build. Drop environment hooks and never emit diagnostics."""
    import os
    import subprocess

    if not sources:
        return []
    env = {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR") if k in os.environ}
    try:
        p = subprocess.run(
            [
                str(node),
                "--no-warnings",
                "--experimental-vm-modules",
                "--max-old-space-size=256",
                "-e",
                MODULE_PARSER,
            ],
            input=json.dumps(sources, ensure_ascii=False).encode("utf8"),
            cwd=node.parent,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            shell=False,
            timeout=25,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if p.returncode:
            raise ValueError
        rows = json.loads(p.stdout)
        if (
            not isinstance(rows, list)
            or len(rows) != len(sources)
            or any(
                r is not None
                and (not isinstance(r, list) or not all(isinstance(s, str) for s in r))
                for r in rows
            )
        ):
            raise ValueError
        return rows
    except (subprocess.SubprocessError, OSError, ValueError, RecursionError):
        raise ValueError("Module analysis incomplete. Check Node and the module limits.") from None


class Modules:
    """Check static requests only where a module script supplied an entry point."""

    def __init__(self):
        self.sources, self.index, self.entries = [], {}, []
        self.size = 0
        self.stats = dict(checked=0, requests=0, import_map_pages=0)

    def add(self, text, name=None):
        self.size += len(text.encode("utf8"))
        if self.size > 32 * 1024**2 or len(self.sources) >= 2048:
            raise ValueError("Limit optional module analysis to 2048 scripts and 32 MiB")
        if name is not None:
            self.index[name] = len(self.sources)
        self.sources.append(text)
        return len(self.sources) - 1

    def scan(self, audit, node):
        pending = []
        for path, page in audit.pages.items():
            if page.importmap:
                self.stats["import_map_pages"] += 1
                audit.issue(
                    path,
                    "module-map",
                    "Review import maps and module targets separately",
                    warning=True,
                )
            elif page.base is not False:
                pending.extend((path, line, idx) for line, idx in page.inline)
        for page, name in self.entries:
            if not audit.pages[page].importmap:
                pending.append((name, None, self.index.get(name)))
        rows = parse_modules(node, self.sources) if pending else []
        self.sources.clear()
        visited = set()
        while pending:
            source, line, idx = pending.pop()
            if idx is None:
                if source not in visited:
                    audit.issue(
                        source, "module-type", "Review this module's file type", warning=True
                    )
                    visited.add(source)
                continue
            if idx in visited:
                continue
            visited.add(idx)
            self.stats["checked"] += 1
            if rows[idx] is None:
                audit.issue(source, "module-syntax", "Cannot parse module source", line)
                continue
            for request in rows[idx]:
                self.stats["requests"] += 1
                if not request.startswith(("./", "../", "/")) and not re.match(
                    r"^[a-zA-Z][a-zA-Z0-9+.-]*:", request
                ):
                    audit.issue(
                        source, "module-name", "Unmapped module name in a browser build", line
                    )
                    continue
                try:
                    request.encode("utf8")
                except UnicodeError:
                    audit.issue(source, "url", "Invalid module specifier", line)
                    continue
                target = audit.link(source, request, line, "import")
                if target and not target.lower().endswith((".json", ".css")):
                    pending.append((target, None, self.index.get(target)))


class Audit:
    def __init__(self, prefix="/", node=None):
        self.prefix = prefix
        self.node = node
        self.modules = Modules() if node is not None else None
        self.files, self.pages, self.refs = {}, {}, {}
        self.issues = []
        self.total = 0
        self.external = 0
        self.dependents = {}
        self.relocations = []
        self.app_json, self.app_links, self.svg_ids = {}, set(), {}
        self.missing_targets = {}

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
        for name in sorted(self.app_links):
            if name not in self.app_json:
                continue
            refs = self.app_json[name]
            if refs is None:
                self.issue(name, "manifest", "Check the app manifest and its resource fields")
                continue
            for ref, line, attr in refs:
                self.link(name, ref, line, attr)
        self.app_json.clear()
        if self.modules is not None:
            self.modules.scan(self, self.node)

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
        if self.modules is not None and ext in ("js", "mjs"):
            self.modules.add(text, name)
        if ext in HTML or ext == "svg":
            page = Page(
                lambda *args: self.issue(name, *args), self.modules if ext in HTML else None
            )
            page.feed(text)
            if ext in HTML:
                page.finish()
                if page.base_ref is not None:
                    href, line = page.base_ref
                    try:
                        base = resolve(name, href, self.prefix)
                    except (ValueError, UnicodeError):
                        base = None
                    if base is None:
                        self.issue(name, "base", "Check the deployment origin or base path", line)
                        page.base = False
                    else:
                        page.base = base[0]
                self.pages[name] = page
            else:
                page.close()
                self.svg_ids[name] = page.ids
            self.refs[name] = page.refs
        if ext in ("webmanifest", "json"):
            if ext == "webmanifest":
                self.app_links.add(name)
            try:
                self.app_json[name] = list(manifest_links(text))
            except (ValueError, RecursionError):
                self.app_json[name] = None

    def link(self, source, ref, line, attr):
        page = self.pages.get(source)
        if page and (page.base is False or (attr == "href" and ref.strip() == "#")):
            return
        origin = page.base if page and page.base is not None else source
        try:
            target = resolve(origin, ref, self.prefix)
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
        dest, anchor = target
        if dest not in self.files and dest + "/index.html" in self.files:
            dest += "/index.html"
        if attr == "get-action" and not unquote(urlsplit(ref).path).lower().endswith(
            (".htm", ".html")
        ):
            attr = "action"
        if attr == "manifest":
            self.app_links.add(dest)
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
                    if PRIVATE.search("/" + dest) or any(ord(c) < 32 for c in dest)
                    else dest[:140]
                )
                self.issue(source, "missing", f"{attr} missing resource {label}", line)
                if label != "[redacted]" and len(dest) <= 1024:
                    self.missing_targets[id(self.issues[-1])] = dest
            return None
        elif attr == "module" and self.modules is not None:
            self.modules.entries.append((source, dest))
        elif anchor and dest in self.pages and anchor not in self.pages[dest].ids:
            self.issue(source, "anchor", f"Page {dest} has no matching anchor", line)
        elif (
            anchor
            and dest in self.svg_ids
            and not anchor.startswith("svgView(")
            and anchor not in self.svg_ids[dest]
        ):
            self.issue(source, "anchor", f"SVG {dest} has no matching ID", line)
        return dest

    def retest(self, seeds=None, retired=()):
        """Walk backwards through imports, stopping at the first HTML consumer."""
        if seeds is None:
            seeds = {i["path"] for i in self.issues if i["level"] == "error"}
        seen = set(seeds)
        pending = [path for path in seen if path not in self.pages or path in retired]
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


def nearest_pages(audit, surviving):
    """One shortest known path from a surviving HTML page, using just one build."""
    from collections import deque

    forward = {}
    for target, sources in audit.dependents.items():
        for source in sources:
            forward.setdefault(source, []).append(target)
    parent = {page: None for page in sorted(surviving & audit.pages.keys())}
    queue = deque(parent)
    while queue:
        source = queue.popleft()
        for target in sorted(forward.get(source, ())):
            if target not in parent:
                parent[target] = source
                if target not in audit.pages:
                    queue.append(target)
    return parent


def trace_changes(audit, reviewed, issues, strict=False):
    """Avoid building all paths. Return parent pointers and untraced blockers."""
    roots = {}
    for issue in issues:
        if strict or issue["level"] == "error":
            roots.setdefault(issue["path"], set()).add(issue["code"])
    surviving = set(audit.pages)
    paths = {"delivery": nearest_pages(audit, surviving) if roots else {}}
    pages = set(audit.retest(roots))
    if reviewed:
        # Only drift in the approved files may seed the historical dependency graph.
        drift = {p for p, codes in roots.items() if codes & {"changed", "removed"}}
        pages.update(
            surviving.intersection(reviewed.retest(drift, reviewed.pages.keys() - surviving))
        )
        old = nearest_pages(reviewed, surviving)
        paths["reference"] = old
    missing = sorted(p for p in roots if not any(p in graph for graph in paths.values()))
    return sorted(pages), missing, roots, paths


def explain(path, codes, paths):
    """Bound very long import chains and never join edges across builds."""
    for label, graph in paths.items():
        if path not in graph:
            continue
        trail = []
        item = path
        while item is not None:
            trail.append(item)
            item = graph[item]
        trail.reverse()
        length = len(trail)
        shown = trail if length <= 16 else trail[:8] + [None] + trail[-7:]
        return dict(
            path=path,
            codes=sorted(codes),
            build=label,
            chain=shown,
            hops=length - 1,
            truncated=length > 16,
        )
    return dict(path=path, codes=sorted(codes), build=None, chain=[], hops=None, truncated=False)


class Repairs:
    """Group by the file to restore, falling back to the source for redacted locations."""

    def __init__(self, audit, reviewed, issues, strict, paths):
        self.audit, self.reviewed, self.paths = audit, reviewed, paths
        self.moves = {r["from"]: r["to"] for r in audit.relocations}
        self.rows = {}
        for item in issues:
            if not strict and item["level"] != "error":
                continue
            path = audit.missing_targets.get(id(item), item["path"])
            row = self.rows.setdefault(path, {"first": item, "codes": set(), "findings": 0})
            row["codes"].add(item["code"])
            row["findings"] += 1

    def order(self):
        return sorted(self.rows, key=lambda path: (-self.rows[path]["findings"], path))

    def pages(self, path):
        if path not in self.rows:
            raise ValueError("Select an exact blocking path from --focus repair")
        found = set(self.audit.retest([path]))
        if self.reviewed and self.rows[path]["codes"] & {"changed", "removed"}:
            old = self.reviewed.retest([path], {path} if path not in self.audit.pages else ())
            found.update(self.audit.pages.keys() & set(old))
        return sorted(found)

    def describe(self, path):
        row = self.rows[path]
        first = row["first"]
        graphs = (
            self.paths
            if row["codes"] & {"changed", "removed"}
            else {"delivery": self.paths["delivery"]}
        )
        result = explain(path, row["codes"], graphs)
        pages = self.pages(path)
        result.update(
            findings=row["findings"],
            first_path=first["path"],
            first_line=first["line"],
            retest_count=len(pages),
            retest_sample=pages[:4],
        )
        if path in self.moves:
            result["possible_move"] = self.moves[path]
        return result


def compact(summary, focus=None, offset=0, traces=None, repairs=None, via=None):
    """Project the full result after computing all errors, warnings and affected pages."""
    data = dict(summary)
    findings = data.pop("issues")
    pages = data.pop("retest_pages")
    moves = data.pop("relocations")
    untraced = data.pop("untraced", [])
    roots, paths = traces or ({}, {})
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
        untraced_count=len(untraced),
        blocker_path_count=len(roots),
    )
    if focus:
        if focus == "repair":
            source = repairs.order()
        elif focus == "retest":
            source = repairs.pages(via) if via is not None else pages
            if via is not None:
                data["via"] = via
        elif focus == "why":
            source = sorted(roots)
        elif focus == "untraced":
            source = untraced
        elif focus == "relocations":
            source = moves
        else:
            source = [i for i in findings if i["code"] == focus]
        chunk = source[offset : offset + 12]
        if focus == "repair":
            chunk = [repairs.describe(path) for path in chunk]
        elif focus == "why":
            chunk = [explain(path, roots[path], paths) for path in chunk]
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
    parser.add_argument(
        "--against", type=Path, help="compare directly with a reviewed build or ZIP"
    )
    parser.add_argument("--strict", action="store_true", help="treat warnings as errors")
    parser.add_argument(
        "--modules",
        type=Path,
        metavar="NODE",
        help="parse static ES module imports with a trusted absolute Node executable",
    )
    parser.add_argument("--json", action="store_true", help="emit JSON")
    parser.add_argument(
        "--brief", action="store_true", help="compact JSON counts and first locations"
    )
    parser.add_argument(
        "--focus", help="page through a finding code, repair, retest, why, untraced or relocations"
    )
    parser.add_argument("--via", help="limit --focus retest to a path from --focus repair")
    parser.add_argument(
        "--offset", type=int, default=0, help="zero-based starting index for --focus"
    )
    args = parser.parse_args(argv)
    if args.against and args.save:
        parser.error("Choose --against or --save")
    if args.offset < 0 or (args.offset and not args.focus):
        parser.error("Use a nonnegative --offset together with --focus")
    if args.focus is not None and not re.fullmatch(r"[a-z][a-z0-9-]{0,47}", args.focus):
        parser.error("Use a finding code, repair, retest, why, untraced or relocations")
    if args.via is not None and args.focus != "retest":
        parser.error("Use --via with --focus retest")
    args.json = args.json or args.brief or bool(args.focus)
    try:
        node = trusted_node(args.modules, args.site, args.against)
        audit = Audit(args.base_path, node)
        if not re.fullmatch(r"/(?:[\w~-][\w.~-]*/)*", args.base_path):
            raise ValueError("Use a slash-delimited prefix without URLs or parent segments")
        reviewed = None
        manifest = None
        if args.verify:
            if args.verify.stat().st_size > 64 * 1024**2:
                raise ValueError("Manifest too large")
            manifest = json.loads(args.verify.read_text("utf-8-sig"), object_pairs_hook=unique_keys)
            if not isinstance(manifest, dict):
                raise ValueError("Invalid manifest")
        if args.against:
            reviewed = Audit(args.base_path, node)
            reviewed.scan(args.against)
            if manifest is not None:
                reviewed.compare(manifest)
            if any(args.strict or i["level"] == "error" for i in reviewed.issues):
                raise ValueError(
                    "Reference failed checks or differs from the manifest. Audit it separately."
                )
            manifest = dict(version=1, base_path=args.base_path, sha256=reviewed.files)
        audit.scan(args.site)
        if manifest is not None:
            audit.compare(manifest)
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
        pages, untraced, roots, paths = trace_changes(audit, reviewed, issues, args.strict)
        summary = dict(
            comparison=(
                "pinned-reference"
                if args.against and args.verify
                else "reference"
                if args.against
                else "manifest"
                if args.verify
                else "none"
            ),
            reference_warnings=len(reviewed.issues) if reviewed else 0,
            untraced=untraced,
            passed=passed,
            files=len(audit.files),
            bytes=audit.total,
            errors=errors,
            warnings=len(issues) - errors,
            external_refs=audit.external,
            retest_pages=pages,
            relocations=audit.relocations,
            issues=issues,
        )
        if audit.modules is not None:
            summary["modules"] = audit.modules.stats
        if args.brief or args.focus:
            repairs = (
                Repairs(audit, reviewed, issues, args.strict, paths)
                if args.focus == "repair" or args.via is not None
                else None
            )
            report = compact(summary, args.focus, args.offset, (roots, paths), repairs, args.via)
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
        print(json.dumps(report, ensure_ascii=False, separators=(",", ":")))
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
        if untraced:
            print(f"{len(untraced)} blocking paths have no traced page. See --focus untraced.")
        if reviewed and reviewed.issues:
            print(f"Reference has {len(reviewed.issues)} warnings. Review it separately.")
        if audit.modules is not None:
            stats = audit.modules.stats
            print(f"Modules · {stats['checked']} parsed · {stats['requests']} static requests")
        result = "Static checks passed" if passed else "Static checks failed"
        print(
            f"{result} · {len(audit.files)} files · {errors} errors · {len(issues) - errors} warnings · {audit.external} external references not fetched"
        )
    return 0 if passed else 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    sys.exit(main())
