# Colophon

[中文](README.zh-CN.md) · [Checks and limits](docs/checks.md) · [Skill](skills/colophon/SKILL.md)

I want the last thing I look at before sending a site to be the thing I’m about to send.

Colophon reads the final ZIP against the static build you reviewed. It can tell you when a picture has changed under the same name, which links no longer work, and which pages share the stylesheet you just touched.

## Install in this project

```sh
npx --yes skills@1.11.0 add S1e1K/colophon -p -a codex --copy -y
```

Open the project in a new session. Give Colophon the public build folder or ZIP and, when available, the approved manifest. It starts with a short report and follows the affected pages. No account or network is needed for the checks. The checker uses Python 3.10+ and the standard library.

Update with `npx --yes skills@1.11.0 update colophon -p -y`. For both of my tools, see the [XKX catalog](https://github.com/S1e1K/countersign#one-catalog).

## At the point of delivery

From the repository root, freeze the exact build under review. Keep its manifest outside the release.

```sh
python skills/colophon/scripts/check.py dist --save approved.json
python skills/colophon/scripts/check.py delivery.zip --verify approved.json --brief
```

Repacking unchanged files is fine. A changed byte or a renamed path needs a second look. Use `--focus retest` with the same verification flags for the affected pages. A clean result covers the static files. Test live forms, scripts and deployment behavior on the running site.

[Run the release checks](docs/checks.md#reproduce-the-release-experiment) · [Read the tests](tests/test_release.py)

© [XKX](https://kexiangxiong.com)
