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
            self.issue("alt", "图片缺少 alt，装饰图可用空值", True)
        if tag == "base" and "href" in a:
            self.issue("base", "使用了 base，需按部署地址另验相对链接")
            self.base = True
        if a.get("id"):
            if a["id"] in self.ids:
                self.issue("duplicate-id", "页面内 id 重复")
            self.ids.add(a["id"])
        if tag == "a" and a.get("name"):
            self.ids.add(a["name"])
        if tag == "a" and "href" in a and a["href"].strip() in ("", "#"):
            self.issue("empty-link", "链接没有目标", True)
        if tag in ("img", "script", "iframe", "source") and "src" in a and not a["src"].strip():
            self.issue("empty-src", "资源地址为空")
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
                self.report("metadata", "请核对 " + key, None, True)


def linked(info):
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & 0x400)


def entries(path):
    """Yield names and lazy file openers. Never extract an archive or descend into links."""
    info = path.lstat()
    if linked(info):
        raise ValueError("输入不能是链接或重解析点")
    if stat.S_ISDIR(info.st_mode):
        stack = [path]
        while stack:
            folder = stack.pop()
            for p in folder.iterdir():
                name = p.relative_to(path).as_posix()
                info = p.lstat()
                if linked(info) or not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode)):
                    raise ValueError("包含链接或特殊文件")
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
                    raise ValueError("ZIP 含加密条目、异常名称或特殊文件")
                yield (
                    item.filename.removesuffix("/"),
                    item.file_size,
                    (None if item.is_dir() else lambda i=item: archive.open(i)),
                )
    else:
        raise ValueError("请提供目录或 ZIP")


def unique_keys(pairs):
    values = dict(pairs)
    if len(values) != len(pairs):
        raise ValueError("清单含有重复键")
    return values


def validate_name(name):
    parts = name.split("/")
    if any(c in name for c in '\\:*?"<>|') or any(ord(c) < 32 for c in name):
        raise ValueError("发现不安全或不可移植的路径")
    if any(not p or p.endswith((" ", ".")) or RESERVED.fullmatch(p.split(".")[0]) for p in parts):
        raise ValueError("发现越界、空路径段或保留文件名")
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
            raise ValueError("请移除本机地址、含凭据的链接或不支持的协议")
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
            raise ValueError("链接不在部署前缀下")
    if "\\" in path or "\0" in path:
        raise ValueError("路径含无效字符")
    parts = [] if path.startswith("/") else source.split("/")[:-1]
    for part in path.split("/"):
        if part == "..":
            if not parts:
                raise ValueError("路径越出站点根目录")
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
                raise ValueError("条目数量、路径长度或深度超限，或存在重复条目")
            seen.add(name)
            for j in range(1, len(parts) + 1):
                prefix = "/".join(parts[:j])
                key = unicodedata.normalize("NFC", prefix).casefold()
                node = (prefix, j < len(parts) or opener is None)
                if nodes.setdefault(key, node) != node:
                    raise ValueError("路径存在大小写、Unicode 或文件与目录冲突")
            if any(p.startswith(".") or p.lower() in BLOCK for p in parts):
                self.issue(name, "private", "移出隐藏文件、依赖或非公开目录")
                continue
            if opener is None:
                continue
            ext = PurePosixPath(name).suffix.lower()[1:]
            if ext not in TEXT | ASSETS or parts[-1].lower() in {
                "brief.json",
                "credentials.json",
                "package.json",
                "package-lock.json",
                "tsconfig.json",
                "secrets.json",
            }:
                self.issue(name, "unexpected", "非预期的发布文件，请核对交付范围")
                continue
            if ext in {"json", "csv"}:
                self.issue(name, "data", "人工确认数据可以公开", warning=True)
            self.total += size
            if self.total > MAX_BYTES or ext in TEXT and size > MAX_TEXT:
                raise ValueError("超过 1 GiB 总量或单个文本 16 MiB 的检查上限")
            if not size:
                self.issue(name, "empty", "空文件")
            digest = hashlib.sha256()
            with opener() as stream:
                if ext in TEXT:
                    raw = stream.read(MAX_TEXT + 1)
                    if len(raw) != size:
                        raise ValueError("文本大小变化，请重试")
                    digest.update(raw)
                    self.text(name, ext, raw)
                else:
                    count = 0
                    while chunk := stream.read(1024 * 256):
                        count += len(chunk)
                        if count > size:
                            raise ValueError("文件大小变化，请重试")
                        digest.update(chunk)
                    if count != size:
                        raise ValueError("文件大小变化，请重试")
            self.files[name] = digest.hexdigest()
        if "index.html" not in self.files:
            self.issue(
                "index.html", "entry", "根目录缺少 index.html，请选发布目录或把入口放在 ZIP 顶层"
            )
        for source, refs in self.refs.items():
            for ref, line, attr in refs:
                self.link(source, ref, line, attr)

    def text(self, name, ext, raw):
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeError:
            self.issue(name, "encoding", "文本必须是 UTF-8")
            return
        if PRIVATE.search(text):
            self.issue(name, "sensitive", "疑似含个人路径或凭据，原文已省略")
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
            self.issue(source, "url", "请核对协议、主机、凭据、部署前缀或越界路径", line)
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
        if dest not in self.files:
            if attr in {"action", "formaction"}:
                self.issue(source, "endpoint", "需实测表单服务端路由", line, True)
            else:
                label = (
                    "[已隐藏]"
                    if PRIVATE.search(dest) or any(ord(c) < 32 for c in dest)
                    else dest[:140]
                )
                self.issue(source, "missing", f"{attr} 缺少文件 {label}", line)
        elif anchor and dest in self.pages and anchor not in self.pages[dest].ids:
            self.issue(source, "anchor", f"目标页面 {dest} 无对应锚点", line)

    def compare(self, manifest):
        if not isinstance(manifest, dict) or manifest.get("version") != 1:
            raise ValueError("验收清单版本不匹配")
        if manifest.get("base_path") != self.prefix:
            raise ValueError("请提供与验收时相同的 --base-path")
        previous = manifest.get("sha256")
        if not isinstance(previous, dict) or not previous:
            raise ValueError("验收清单缺失")
        for name, value in previous.items():
            validate_name(name)
            if not isinstance(value, str) or not re.fullmatch("[0-9a-f]{64}", value):
                raise ValueError("清单摘要格式无效")
        for name in sorted(self.files.keys() | previous.keys()):
            if name not in self.files:
                self.issue(name, "removed", "本版缺少该文件")
            elif name not in previous:
                self.issue(name, "added", "新增文件")
            elif self.files[name] != previous[name]:
                self.issue(name, "changed", "内容与验收版不同")


def main(argv=None):
    parser = argparse.ArgumentParser(description="离线检查静态网站目录或 ZIP")
    parser.add_argument("site", type=Path)
    parser.add_argument("--base-path", default="/", help="站点在主机上的部署前缀，如 /docs/")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--save", type=Path, help="新建外部 SHA-256 验收清单")
    group.add_argument("--verify", type=Path, help="与已有清单逐文件比对")
    parser.add_argument("--strict", action="store_true", help="警告也阻止通过")
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    args = parser.parse_args(argv)
    audit = Audit(args.base_path)
    try:
        if not re.fullmatch(r"/(?:[\w~-][\w.~-]*/)*", args.base_path):
            raise ValueError("部署前缀应以 / 开始和结束，不含父目录或网址")
        audit.scan(args.site)
        if args.verify:
            if args.verify.stat().st_size > 64 * 1024**2:
                raise ValueError("清单过大")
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
                raise ValueError("清单请保存在发布目录以外")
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
            str(error) if type(error) is ValueError else "输入或清单不可读、归档损坏或输出已存在"
        )
        print(
            json.dumps({"passed": False, "error": message}, ensure_ascii=False)
            if args.json
            else message
        )
        return 2
    if args.json:
        print(json.dumps(summary, ensure_ascii=False))
    else:
        for item in issues:
            loc = item["path"] + (":" + str(item["line"]) if item["line"] else "")
            print(f"{item['level']} [{item['code']}] {loc}  {item['message']}")
        result = "静态检查通过" if passed else "静态检查未通过"
        print(
            f"{result} · {len(audit.files)} 个文件 · {errors} 个错误 · {len(issues) - errors} 个警告 · {audit.external} 处外链未联网验证"
        )
    return 0 if passed else 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    sys.exit(main())
