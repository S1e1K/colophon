# Local browser checks

Use a trusted copy. The script uses the locally installed Python Playwright library with WebSocket routing and a local Chromium browser. It never installs dependencies, extracts the archive, starts a local server or writes screenshots. Without these dependencies, use a permitted local browser workflow or report the untested paths.

1. Inspect the static report first. Verify a trusted manifest when available. Never run unknown code. A matching manifest is a content check only.
2. Run `python -B <skill>/scripts/browser.py BUILD_OR_ZIP --all-pages`. Chrome is the default. Use `--channel msedge` or `--channel chromium` for a different installed browser. Select `--base-path` consistently. Use `--verify MANIFEST` to stop before the browser opens on any digest mismatch. Omit verification only for a separate test of a trusted, intentionally different build.
3. By default page scripts are disabled. Enable `--trusted-scripts` only on a trusted artifact for requested runtime checks. To exercise real controls, supply a private plan outside the build with `--plan FILE` in place of `--all-pages`. Check both the reviewed version and the delivery on the same plan. Capture results by build and compare.

For two **trusted** artifacts add `--against APPROVED` to the delivery check. Identical plans run first on the reference, then the delivery in new contexts. A missing planned page is reported. With `--all-pages`, both use the union of page names. Check `baseline_clean` for each matching test. A new failure after a clean comparison is evidence for review. A baseline failure makes attribution uncertain. `different_files` records identity drift. The top-level verdict also requires identical files, even for a harmless whitespace change. `browser_passed` reports only the selected browser checks. Combining `--verify` with `--against` requires both builds to match the pinned manifest before opening the browser.
4. Report widths, tested actions, their exact outcomes, and remaining manual checks. Keep an interaction that could create external effects out of the plan.

## Check a reversible filter

Use `{"page":"…","cycle":{"attribute":"…","initial":…,"alternate":…}}` instead of a steps case. Each state contains a unique CSS selector under `control` and a map of visible counts under `content`. Use the same content selectors with different counts or ordered text in each state. Include the groups that must disappear. Choose `aria-pressed`, `aria-selected` or `checked` for native radio or checkbox inputs.

For exact row checks, add `rows` to both states. Map a nonempty subset of the content selectors to expected text arrays, with the same selector keys in both states. Each array must have the declared count and at most 100 entries. Each string must be nonblank and at most 300 characters. Select individual labels inside a list. The checker compares trimmed HTML `innerText` in DOM order, preserving duplicates, case and internal whitespace. Use stable, distinguishing labels from an approved source. CSS visual order, identical labels and non-text identity require separate checks.

The same observation evaluates controls, visible counts and optional rows. On timeout, `observation.content` reports count agreement and `observation.rows` reports ordered text agreement where available. The report omits expected and actual row text. Keep the plan private.

At entry, after switching and after switching back, the active control must be true, its counterpart false and the counts correct at the same time. Report `initial`, `alternate` and `restored` separately at each width. A missing phase was never reached. A failed phase may include a follow-up `observation` of whether controls and content matched just after timeout. A late change cannot turn a timeout into a pass.

## Plan

A plan is a JSON array. Each object has a `page` (the exact relative HTML filename) and an ordered `steps` list. Use the explicit requirements and actual controls to write it. A selector must resolve to the intended element. A failed step stops that sequence. The remaining sequences still run.

| Step keys | Observation or permitted interaction |
| --- | --- |
| `visible` or `hidden` | Selector. Hidden includes absent. |
| `state` | Map of 1–12 CSS selectors to their expected visible element counts. All must match in the same observation. Include both the active control and its dependent content. |
| `text`, `equals` | Selector and expected visible text, ignoring leading and trailing whitespace. |
| `focus` or `focused` | Focus a control, or check that it actually owns focus. |
| `press` | Enter, Escape, Space, Tab, Shift+Tab or an arrow key. |
| `click` | Selector of a local control. |
| `go`, `equals` | Assert the current URL path or hash. Use `path` or `hash` and the expected value without the fragment delimiter. |

Exercise the initial state, an alternate state and a return to the initial state. Repeat all three on every required viewport. A state check counts matching elements with nonempty geometry, visible CSS visibility and nonzero opacity on both the element and its ancestor chain. It does not establish whether an element is covered by another. Text clipped by a local hidden-overflow container is flagged for visual review. Intentional clipping, transforms and assistive-only text may need separate interpretation. Very large documents produce a scope notice after 10,000 text nodes.

## Limits

- Up to 12 page tests, 20 steps each and four viewports. Without a plan or `--all-pages`, pass repeated `--page FILE` flags or test the root index. Defaults are 390×844 and 1366×900 CSS pixels. Repeat `--viewport WIDTHxHEIGHT` for exact sizes or `--width N` for custom widths at height 900.
- Files are checked again in memory, up to 64 MiB. Each test and width gets a fresh context on a synthetic origin. Only local GET and HEAD resources are fulfilled. Remote requests, sockets, dialogs, downloads and popups are reported. Service workers are blocked. Treat this as a test arrangement, never a security boundary for untrusted content.
- Step 0 is page load. Inspect horizontal overflow, broken images, page errors and failed steps with the affected page and width. Full visual design, all possible states, assistive technology, server behavior, caching, downloads, uploads and live third-party services need separate review.
- Exit 0 means the selected checks passed. Exit 1 means findings. Exit 2 means incomplete. Run the static release gate separately with all required flags.
