# Colophon

[中文](README.zh-CN.md) · [Checks and limits](docs/checks.md) · [Skill](skills/colophon/SKILL.md)

I want the last thing I look at before sending a site to be the thing I’m about to send.

Colophon reads the final ZIP against the static build you reviewed. It can tell you when a picture has changed under the same name, which links no longer work, and which pages share the stylesheet you just touched.

## Install in this project

```sh
npx --yes skills@1.11.0 add S1e1K/colophon -p -a codex --copy -y
```

Open the project in a new session. Give Colophon the public build folder or ZIP and, when available, the approved manifest. It starts with a short report and follows the affected pages. No account or network is needed for the checks. The checker uses Python 3.10+ and the standard library.

## At the point of delivery

From the repository root, freeze the exact build under review. Keep its manifest outside the release.

```sh
python skills/colophon/scripts/check.py dist --save approved.json
python skills/colophon/scripts/check.py delivery.zip --verify approved.json --brief
```

Repacking unchanged files is fine. A changed byte or a renamed path needs a second look. Use `--focus retest` with the same verification flags for the affected pages. A clean result covers the static files. Test live forms, scripts and deployment behavior on the running site.

[Run the release checks](docs/checks.md#reproduce-the-release-experiment) · [Read the tests](tests/test_release.py)

## Where did this file appear?

A picture disappears from the ZIP. The stylesheet that used it has been edited too. The new build alone can no longer tell me which page to open.

```sh
python skills/colophon/scripts/check.py delivery.zip --against dist --verify approved.json --focus why
```

Bring the reviewed directory or ZIP along. Colophon checks it against the manifest, then traces the two builds separately. Use `--focus retest` for all affected pages and `--focus untraced` for blockers without a known page. Omit `--verify` for a direct comparison without an approval record.

## Check the way back

A filter can look right while the list underneath stays wrong. A [round trip](skills/colophon/references/browser.md#check-a-reversible-filter) checks both at entry, after a switch and on return. Run the same plan against the approved build and the ZIP at phone and desktop widths.

© [XKX](https://kexiangxiong.com)
