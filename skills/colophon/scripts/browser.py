"""Optional, local-only browser checks for a trusted build. Python Playwright is optional."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import time
from pathlib import Path
from urllib.parse import quote, urlsplit

if __name__ == "__main__" and (sys.flags.isolated or getattr(sys.flags, "safe_path", False)):
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import check

ORIGIN = "https://colophon.invalid"
MEMORY = 64 * 1024 * 1024
TYPES = {
    "html": "text/html",
    "htm": "text/html",
    "css": "text/css",
    "svg": "image/svg+xml",
    "js": "text/javascript",
    "mjs": "text/javascript",
    "json": "application/json",
    "webmanifest": "application/manifest+json",
    "ico": "image/x-icon",
    "jpg": "image/jpeg",
    "txt": "text/plain",
    "vtt": "text/vtt",
    "csv": "text/csv",
    "wasm": "application/wasm",
    "mp4": "video/mp4",
    "mp3": "audio/mpeg",
    "webm": "video/webm",
    "pdf": "application/pdf",
}
TYPES.update({e: "image/" + e for e in "avif bmp gif jpeg png webp apng".split()})
TYPES.update({e: "font/" + e for e in "woff woff2 ttf otf".split()})


def require(ok, message):
    if not ok:
        raise ValueError(message)


def snapshot(path, prefix, manifest=None):
    """Recheck every byte before giving a browser a single resource, including ZIP entries."""
    audit = check.Audit(prefix)
    audit.scan(path)
    if manifest is not None:
        require(
            manifest.stat().st_size <= MEMORY
            and not manifest.resolve().is_relative_to(path.resolve()),
            "Choose a separate trusted manifest.",
        )
        audit.compare(json.loads(manifest.read_text("utf8"), object_pairs_hook=check.unique_keys))
    stop = {
        "private",
        "sensitive",
        "unexpected",
        "encoding",
        "entry",
        "changed",
        "removed",
        "added",
    }
    require(
        not any(issue["code"] in stop for issue in audit.issues),
        "Resolve input and private-content findings before browser checks.",
    )
    require(audit.total <= MEMORY, "Choose a build of at most 64 MiB for the browser.")
    bodies = {}
    for name, length, opener in check.entries(path):
        if opener is None:
            continue
        require(
            name in audit.files and name not in bodies and length <= MEMORY,
            "Build changed. Check a frozen copy.",
        )
        with opener() as stream:
            data = stream.read(length + 1)
        require(
            len(data) == length and hashlib.sha256(data).hexdigest() == audit.files[name],
            "File changed. Check a frozen copy.",
        )
        bodies[name] = data
    require(bodies.keys() == audit.files.keys(), "Incomplete snapshot.")
    return audit, bodies


def location(url, prefix, bodies):
    """Map an intercepted URL to exact in-memory bytes. Never open a caller-supplied path."""
    try:
        u = urlsplit(url)
        if u.scheme + "://" + u.netloc != ORIGIN:
            return None
        dest, _ = check.resolve("index.html", u.path, prefix)
    except (ValueError, TypeError, UnicodeError):
        return None
    if dest not in bodies and dest + "/index.html" in bodies:
        dest += "/index.html"
    return dest


# Check a whole expectation in one document observation. One filter can update
# its highlighted control while leaving an old list on screen.
VISIBLE = r"""el => {
    const rect = el.getBoundingClientRect();
    if (!rect.width || !rect.height || getComputedStyle(el).visibility !== 'visible') return false;
    // Opacity composites a whole subtree even when the child's own opacity is 1.
    for (let node = el; node; node = node.parentElement)
        if (getComputedStyle(node).opacity === '0') return false;
    return true;
}"""
STATE = r"""checks => {
    const visible = """ + VISIBLE + r""";
    return Object.entries(checks).every(([selector, expected]) => {
    let count = 0;
    for (const element of document.querySelectorAll(selector)) {
        if (visible(element)) count++;
    }
    return count === expected;
    });
}"""

# Text can be clipped by a section even when document.scrollWidth fits.
# Omit contents and user-supplied selectors from evidence. This is a geometric
# observation for visual review, never proof of an inaccessible interface.
CLIPPED = r"""() => {
    const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    const limits = new Map(), hit = new Set();
    const area = document.createRange();
    let e, examined = 0, partial = 0, outside = 0, first = null;
    while ((e = walker.nextNode())) {
        if (++examined > 10000) return {limited:true, partial, outside, first};
        if (!e.nodeValue.trim()) continue;
        const p = e.parentElement;
        if (!p || p.closest('script, style, noscript, template, [aria-hidden=true], [hidden]')) continue;
        if (getComputedStyle(p).visibility !== 'visible') continue;
        const boxes = [];
        let skip = false;
        for (let a = p; a && a !== document.body; a = a.parentElement) {
            if (!limits.has(a)) {
                const s = getComputedStyle(a);
                const x = ['hidden','clip'].includes(s.overflowX);
                const y = ['hidden','clip'].includes(s.overflowY);
                const ignore = s.opacity === '0' || s.textOverflow === 'ellipsis' ||
                        s.webkitLineClamp !== 'none' && !!s.webkitLineClamp ||
                        s.clipPath !== 'none' || s.clip !== 'auto';
                if (ignore) limits.set(a, false);
                else if ((x || y) && s.display !== 'inline' && s.transform === 'none') {
                    const r = a.getBoundingClientRect();
                    const width = a.clientWidth, height = a.clientHeight;
                    const left = r.left + a.clientLeft, top = r.top + a.clientTop;
                    limits.set(a, width <= 2 && height <= 2 ? false : {
                        x, y, left, top, right: left+width, bottom: top+height,
                        width, height, scrollWidth: a.scrollWidth, scrollHeight: a.scrollHeight
                    });
                } else limits.set(a, null);
            }
            const box = limits.get(a);
            if (box === false) { skip = true; break; }
            if (box) boxes.push(box);
        }
        if (skip || !boxes.length || hit.has(p)) continue;
        area.selectNodeContents(e);
        for (const rect of area.getClientRects()) {
            if (rect.width <= 1 || rect.height <= 1) continue;
            const box = boxes.find(b =>
               b.x && (rect.left < b.left-2 || rect.right > b.right+2) ||
               b.y && (rect.top < b.top-2 || rect.bottom > b.bottom+2));
            if (!box) continue;
            if ((box.x && (rect.left >= box.right || rect.right <= box.left)) ||
                (box.y && (rect.top >= box.bottom || rect.bottom <= box.top))) outside++;
            else partial++;
            if (!first) {
                const {width, height, scrollWidth, scrollHeight} = box;
                first = {width, height, scrollWidth, scrollHeight};
            }
            hit.add(p);
            break;
        }
    }
    return {limited:false, partial, outside, first};
}"""


def expand_cycle(case):
    """A single paired check is reused at entry and after returning."""
    if type(case) is not dict or "cycle" not in case:
        return case
    require(set(case) == {"page", "cycle"}, "Use a cycle or steps, separately.")
    spec = case["cycle"]
    require(type(spec) is dict and set(spec) == {"attribute", "initial", "alternate"},
            "A cycle needs two observable states.")
    attr = spec["attribute"]
    require(attr in ("aria-pressed", "aria-selected", "checked"), "Unknown selection state.")
    start, other = spec["initial"], spec["alternate"]
    for stage in (start, other):
        require(type(stage) is dict and set(stage) in ({"control", "content"},
                                                       {"control", "content", "rows"})
                and type(stage["control"]) is str and stage["control"].strip()
                and len(stage["control"]) <= 300 and type(stage["content"]) is dict,
                "Use a unique control selector and a visible count map.")
    if "rows" in start or "rows" in other:
        for stage in (start, other):
            rows = stage.get("rows")
            require(type(rows) is dict and 1 <= len(rows) <= 12
                    and rows.keys() <= stage["content"].keys()
                    and all(type(values) is list and len(values) == stage["content"][selector]
                            and len(values) <= 100 and all(
                                type(text) is str and text.strip() and len(text) <= 300
                                for text in values) for selector, values in rows.items()),
                    "Provide ordered visible text matching each selected count in both states.")
        require(start["rows"].keys() == other["rows"].keys(), "Use the same row selectors.")
    require(start["control"].strip() != other["control"].strip()
            and start["content"].keys() == other["content"].keys()
            and (start["content"] != other["content"] or start.get("rows") != other.get("rows")),
            "Use distinct controls and different counts or rows for the same selectors.")
    steps = []
    for name, state, off in (("initial", start, other), ("alternate", other, start),
                             ("restored", start, other)):
        if steps:
            steps.append({"click": state["control"]})
        steps.append({"state": state["content"], "phase": name, "attribute": attr,
                      "on": state["control"], "off": off["control"]})
        if "rows" in state:
            steps[-1]["rows"] = state["rows"]
    return {"page":case["page"], "steps":steps, "cycle":True}


def cases(args, audit):
    if args.plan:
        require(args.trusted_scripts, "Only run explicit steps with --trusted-scripts.")
        path = args.plan.resolve()
        require(
            path.is_file()
            and not path.is_relative_to(args.site.resolve())
            and path.stat().st_size <= 65536,
            "Choose a trusted plan outside the build.",
        )
        tests = json.loads(path.read_text("utf-8-sig"), object_pairs_hook=check.unique_keys)
    else:
        pages = sorted(audit.pages) if args.all_pages else args.page or ["index.html"]
        tests = [{"page": path, "steps": []} for path in pages]
    require(type(tests) is list and 1 <= len(tests) <= 12, "Use 1 to 12 page tests.")
    for i, source in enumerate(tests):
        case = expand_cycle(source)
        cycle = case is not source
        tests[i] = case
        require(
            type(case) is dict
            and case.keys() == ({"page", "steps", "cycle"} if cycle else {"page", "steps"})
            and type(case["page"]) is str and case["page"] in audit.pages
            and isinstance(case["steps"], list)
            and len(case["steps"]) <= 20,
            "Check the page and steps in the test plan.",
        )
        for step in case["steps"]:
            if type(step) is dict and (set(step) == {"state"} or cycle and "phase" in step):
                group = step["state"]
                require(
                    type(group) is dict
                    and 1 <= len(group) <= 12
                    and all(
                        type(k) is str and 0 < len(k) <= 300 and type(v) is int and 0 <= v <= 10000
                        for k, v in group.items()
                    ),
                    "Use a map of CSS selectors to visible element counts.",
                )
                continue
            require(
                type(step) is dict
                and len(step) in (1, 2)
                and all(type(v) is str and 0 < len(v) <= 300 for v in step.values()),
                "Use one action or assertion per step.",
            )
            require(
                set(step)
                in (
                    {"click"},
                    {"visible"},
                    {"hidden"},
                    {"text", "equals"},
                    {"press"},
                    {"focus"},
                    {"focused"},
                    {"go", "equals"},
                ),
                "Unknown step type.",
            )
            if "press" in step:
                require(
                    step["press"]
                    in (
                        "Enter",
                        "Escape",
                        "Tab",
                        "Shift+Tab",
                        "Space",
                        "ArrowUp",
                        "ArrowDown",
                        "ArrowLeft",
                        "ArrowRight",
                    ),
                    "Use an allowed navigation key.",
                )
            if "go" in step:
                require(step["go"] in ("path", "hash"), "Check the current path or hash.")
    return tests


# Selectors remain plain arguments. Both controls and all dependent content
# must agree in the same observation, including after the second click.
OBSERVE_CYCLE = r"""step => {
    const matches = """ + STATE + r""";
    const one = name => {
        const nodes = document.querySelectorAll(name);
        if (nodes.length !== 1) return null;
        const el = nodes[0], visible = """ + VISIBLE + r""";
        if (!visible(el)) return null;
        if (step.attribute === 'checked')
            return el.matches('input[type=checkbox],input[type=radio]') ? el.checked : null;
        const value = el.getAttribute(step.attribute);
        return value === 'true' ? true : value === 'false' ? false : null;
    };
    const result = {controls: one(step.on) === true && one(step.off) === false,
                    content: matches(step.state)};
    if (step.rows) {
        const visible = """ + VISIBLE + r""";
        result.rows = Object.entries(step.rows).every(([selector, expected]) => {
            const nodes = Array.from(document.querySelectorAll(selector)).filter(visible);
            return nodes.length === expected.length &&
                nodes.every((el, i) => typeof el.innerText === 'string' &&
                    el.innerText.trim() === expected[i].trim());
        });
    }
    return result;
}"""
CYCLE = "step => {const result = (" + OBSERVE_CYCLE + ")(step); return result.controls && result.content && result.rows !== false;}"


def action(page, step, error):
    """Use locators and exact observations only. Plans cannot supply JavaScript."""
    try:
        if "phase" in step:
            page.wait_for_function(CYCLE, arg=step, timeout=1800)
        elif "state" in step:
            page.wait_for_function(STATE, arg=step["state"], timeout=1800)
        elif "click" in step:
            page.locator(step["click"]).click(timeout=2000)
        elif "press" in step:
            page.keyboard.press(step["press"])
        elif "focus" in step:
            page.locator(step["focus"]).focus(timeout=1600)
        elif "visible" in step:
            page.locator(step["visible"]).wait_for(state="visible", timeout=1600)
        elif "hidden" in step:
            page.locator(step["hidden"]).wait_for(state="hidden", timeout=1600)
        elif "focused" in step:
            return page.locator(step["focused"]).evaluate(
                "e => e === document.activeElement", timeout=1600
            )
        elif "text" in step:
            item = page.locator(step["text"])
            item.wait_for(state="visible", timeout=1600)
            from playwright.sync_api import expect

            pattern = re.compile(r"^\s*" + re.escape(step["equals"]) + r"\s*$")
            expect(item).to_have_text(pattern, use_inner_text=True, timeout=1600)
        else:

            def matches(url):
                parsed = urlsplit(url)
                return (parsed.path if step["go"] == "path" else parsed.fragment) == step["equals"]

            page.wait_for_url(matches, timeout=1600)
        return True
    except (error, AssertionError):
        return False


def inspect(browser, case, width, height, bodies, args, error, deadline):
    """No local server. No persistent browser state or input values in the result."""
    page_name = case["page"]
    context = browser.new_context(
        viewport={"width": width, "height": height},
        offline=True,
        service_workers="block",
        accept_downloads=False,
        java_script_enabled=args.trusted_scripts,
    )
    active = 0
    findings = []
    checkpoints = {}
    seen = set()

    def note(code, **info):
        sig = (
            None
            if code in ("text-clipped", "layout-limit", "horizontal-overflow", "image-failed")
            else active,
            code,
        )
        if sig not in seen:
            seen.add(sig)
            findings.append({"step": active, "code": code, **info})

    def serve(route):
        request = route.request
        dest = location(request.url, args.base_path, bodies)
        if dest is None or request.method not in ("HEAD", "GET"):
            note("request-blocked")
            route.abort()
        elif dest not in bodies:
            note("resource-missing")
            route.fulfill(status=404, body=b"")
        else:
            ext = dest.rsplit(".", 1)[-1].lower()
            mime = TYPES.get(ext, "application/octet-stream")
            if ext in check.TEXT:
                mime += "; charset=utf-8"
            route.fulfill(
                status=200,
                body=bodies[dest] if request.method == "GET" else b"",
                content_type=mime,
                headers={"Cache-Control": "no-store"},
            )

    def deny_socket(sock):
        note("socket-blocked")
        sock.close()

    def observe():
        if not page.url.startswith(ORIGIN + "/"):
            note("navigation-blocked")
            return
        gap = page.evaluate("() => Math.max(0, document.documentElement.scrollWidth - innerWidth)")
        if gap > 1:
            note("horizontal-overflow", pixels=gap)
        cut = page.evaluate(CLIPPED)
        if cut.pop("limited"):
            note("layout-limit")
        if cut["partial"] or cut["outside"]:
            note("text-clipped", **cut)
        count = page.locator("img").evaluate_all(
            "(list) => list.filter(i => i.currentSrc && i.complete && !i.naturalWidth).length"
        )
        if count:
            note("image-failed", count=count)

    try:
        context.route("**/*", serve)
        context.route_web_socket("**/*", deny_socket)
        page = context.new_page()
        page.set_default_timeout(4000)
        page.on("pageerror", lambda _: note("page-error"))
        page.on("popup", lambda pop: (note("popup"), pop.close()))
        page.on("dialog", lambda dialog: (note("dialog"), dialog.dismiss()))
        page.on("download", lambda download: (note("download"), download.cancel()))
        url = ORIGIN + quote(args.base_path) + quote(page_name)
        response = page.goto(url, wait_until="load", timeout=8000)
        if not response or not response.ok:
            note("navigation-failed")
        observe()
        for active, step in enumerate(case["steps"], 1):
            require(time.monotonic() < deadline, "Browser check exceeded its time limit.")
            ok = action(page, step, error)
            if "phase" in step:
                checkpoints[step["phase"]] = ok
            if not ok:
                details = {}
                if "phase" in step:
                    details["phase"] = step["phase"]
                    try:
                        sample = page.evaluate(OBSERVE_CYCLE, step)
                        if type(sample) is dict and all(type(sample.get(k)) is bool
                                                        for k in ("controls", "content")):
                            details["observation"] = {k: sample[k] for k in ("controls", "content")}
                            if "rows" in step and type(sample.get("rows")) is bool:
                                details["observation"]["rows"] = sample["rows"]
                    except error:
                        pass  # Invalid selectors and lost pages have no usable observation.
                note("step-failed", **details)
                break
            observe()
    except error:
        note("browser-error")
    finally:
        context.close()
    return {
        "page": page_name,
        "width": width,
        "height": height,
        "steps": len(case["steps"]),
        "attempted": active,
        "findings": findings,
        **({"cycle": checkpoints} if case.get("cycle") else {}),
    }


def dimensions(widths, views):
    if views:
        require(
            all(re.fullmatch("[0-9]{3,4}x[0-9]{3,4}", s) for s in views),
            "Use WIDTHxHEIGHT in CSS pixels.",
        )
        sizes = [tuple(map(int, v.split("x"))) for v in views]
    elif widths:
        sizes = [(w, 900) for w in widths]
    else:
        sizes = [(390, 844), (1366, 900)]
    require(
        len(set(sizes)) == len(sizes) <= 4
        and all(240 <= w <= 3840 and 240 <= h <= 3840 for w, h in sizes),
        "Choose up to four different viewports in the range 240–3840.",
    )
    return sizes


def result_for(snapshot_data, cases_to_check, views, browser, args, error, deadline):
    audit, bodies = snapshot_data
    stamp = hashlib.sha256(
        json.dumps([args.base_path, audit.files], sort_keys=True, separators=(",", ":")).encode(
            "ascii"
        )
    ).hexdigest()
    rows = []
    for case in cases_to_check:
        for width, height in views:
            require(time.monotonic() < deadline, "Browser check exceeded its time limit.")
            if case["page"] not in audit.pages:
                rows.append(
                    dict(
                        page=case["page"],
                        width=width,
                        height=height,
                        steps=len(case["steps"]),
                        attempted=0,
                        findings=[{"step": 0, "code": "page-absent"}],
                    )
                )
                continue
            rows.append(inspect(browser, case, width, height, bodies, args, error, deadline))
    errors = sum(i["level"] == "error" for i in audit.issues)
    okay = not any(row["findings"] for row in rows)
    return {
        "passed": not errors and okay,
        "browser_passed": okay,
        "snapshot": stamp,
        "manifest_checked": bool(args.verify),
        "static_errors": errors,
        "static_warnings": len(audit.issues) - errors,
        "browser": browser.version,
        "scripts": args.trusted_scripts,
        "checks": rows,
    }


def compare(current, reference, approved, delivery):
    """Pair equal paths, viewports and action plans. A changed file is not a UI diagnosis."""
    drift = sum(
        approved.get(name) != delivery.get(name) for name in approved.keys() | delivery.keys()
    )
    require(len(current["checks"]) == len(reference["checks"]), "Inconsistent browser coverage.")
    for row, prior in zip(current["checks"], reference["checks"]):
        require(
            all(row[k] == prior[k] for k in ("page", "width", "height", "steps")),
            "Unmatched browser rows.",
        )
        # Only classify a new finding after an entirely clean baseline for this scenario.
        row["baseline_clean"] = not prior["findings"]
    current.update(
        reference=reference,
        different_files=drift,
        passed=current["passed"] and reference["passed"] and not drift,
    )
    return current


def run(args):
    from types import SimpleNamespace

    views = dimensions(args.width, args.viewport)
    require(
        re.fullmatch(r"/(?:[\w~-][\w.~-]*/)*", args.base_path), "Use a slash-delimited base path."
    )
    current = snapshot(args.site, args.base_path, args.verify)
    pages = set(current[0].pages)
    if args.against is not None:
        for file in (args.plan, args.verify):
            require(
                file is None or not file.resolve().is_relative_to(args.against.resolve()),
                "Use plans and manifests outside both builds.",
            )
        prior = snapshot(args.against, args.base_path, args.verify)
        pages.update(prior[0].pages)
    tests = cases(args, SimpleNamespace(pages=pages))
    from playwright.sync_api import Error, sync_playwright

    deadline = time.monotonic() + 90
    try:
        with sync_playwright() as runtime:
            browser = runtime.chromium.launch(
                headless=True, channel=args.channel, args=["--disable-background-networking"]
            )
            try:

                def execute(build):
                    return result_for(build, tests, views, browser, args, Error, deadline)

                if args.against is None:
                    return execute(current)
                reference = execute(prior)
                return compare(execute(current), reference, prior[0].files, current[0].files)
            finally:
                browser.close()
    except (Error, AttributeError):
        raise ValueError(
            "Check the local Playwright installation and chosen Chromium channel."
        ) from None


def main(argv=None):
    app = argparse.ArgumentParser(description=__doc__)
    app.add_argument("site", type=Path)
    app.add_argument("--base-path", default="/")
    app.add_argument("--against", type=Path, help="Run the same tests on a trusted reference first")
    app.add_argument(
        "--verify", type=Path, help="Refuse to load bytes that differ from the approved manifest"
    )
    app.add_argument("--channel", choices=["chrome", "msedge", "chromium"], default="chrome")
    sizes = app.add_mutually_exclusive_group()
    sizes.add_argument(
        "--width", action="append", type=int, help="Custom width at 900 CSS pixels high"
    )
    sizes.add_argument(
        "--viewport", action="append", metavar="WIDTHxHEIGHT", help="Exact CSS pixel size"
    )
    app.add_argument(
        "--trusted-scripts",
        action="store_true",
        help="Enable JavaScript for a trusted local build only",
    )
    p = app.add_mutually_exclusive_group()
    p.add_argument("--page", action="append", help="Relative HTML path. Default index.html")
    p.add_argument("--all-pages", action="store_true", help="Check all HTML pages in a small build")
    p.add_argument("--plan", type=Path, help="Authorized local JSON steps outside the site")
    args = app.parse_args(argv)
    try:
        result = run(args)
    except ImportError:
        result = {
            "passed": False,
            "error": "Use a local Python Playwright installation with WebSocket routing.",
        }
    except (
        OSError,
        ValueError,
        RuntimeError,
        KeyError,
        TypeError,
        check.zipfile.BadZipFile,
        EOFError,
        AssertionError,
        check.zlib.error,
    ):
        result = {
            "passed": False,
            "error": "Browser check incomplete. Verify build, manifest, plan and Playwright setup.",
        }
    print(json.dumps(result, ensure_ascii=True, separators=(",", ":")))
    return 2 if result.get("error") else int(not result["passed"])


if __name__ == "__main__":
    sys.exit(main())
