# Colophon

[中文](README.zh-CN.md) · [Checks and limits](docs/checks.md) · [Skill](skills/colophon/SKILL.md)

**Static release auditing and ordered list regression**

Verify SHA-256 manifests, trace affected pages and compare visible rows in order across filter transitions and restoration.

[Ordered rows and test plans](skills/colophon/references/browser.md#check-a-reversible-filter)

## Two viewports · Correct counts, wrong order

In a [browser regression test](tests/test_browser.py) at 390 and 1366 pixels, the filter and item count recovered but two rows returned in reverse order. Both viewports flagged the mismatch without including row text in the report.

## Release regression · 8/8 faulty archives blocked

All [nine test ZIPs](tests/test_release.py) passed archive integrity checks. Colophon accepted a reordered release and blocked eight faulty deliveries, including a same-size image swap, a missing unlinked file and a broken cross-page fragment.

## Project installation

```sh
npx --yes skills@1.11.0 add S1e1K/colophon -p -a codex --copy -y
```

Start a new session in the project. For Claude Code replace `codex` with `claude-code`.

Invoke `$colophon` with the approved build, final ZIP and deployment prefix. Static checks run offline with the Python 3.10+ standard library.

## Release workflow

Run from the repository root. Keep the approval manifest outside the public build.

```sh
python skills/colophon/scripts/check.py dist --save approved.json
python skills/colophon/scripts/check.py delivery.zip --verify approved.json --brief
python skills/colophon/scripts/check.py delivery.zip --against dist --verify approved.json --focus retest
```

[Static checks](docs/checks.md) cover paths, links, fragments and asset references. For trusted builds, optional [Playwright regression tests](skills/colophon/references/browser.md) compare selection state and visible counts across entry, transition and restoration, including transparency inherited from ancestor compositing. Review dynamic routes, server behavior and accessibility separately.

## Two layers of verification

[lychee](https://github.com/lycheeverse/lychee) and [htmltest](https://github.com/wjdp/htmltest) cover links and static pages. [webapp-testing](https://github.com/anthropics/skills/blob/main/skills/webapp-testing/SKILL.md) provides browser testing workflows. Colophon couples release verification with optional browser checks of both control state and visible content.

© [XKX](https://kexiangxiong.com)
