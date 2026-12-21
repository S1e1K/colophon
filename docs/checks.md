# Release checks

## Check a handoff

Use Python 3.10+ from the repository root. No package installation is required.

```sh
python skills/colophon/scripts/check.py dist
python skills/colophon/scripts/check.py dist --save approved.json
python skills/colophon/scripts/check.py delivery.zip --verify approved.json
```

The first command works on its own. For a handoff, freeze the build, save the manifest outside it and review that exact build. Keep the approved manifest separately. Colophon refuses to overwrite an existing manifest or save one for a failed check.

A different compression level, timestamp or archive order is fine. A one-byte edit to an asset is a change. The manifest records relative paths, SHA-256 digests and the deployment prefix.

## Compare two physical builds

`--against PATH` accepts a directory or ZIP and uses the same base path and strictness for both builds. An invalid reference, a failed reference check, or a mismatch between that reference and an optional `--verify` manifest returns exit 2. Inspect the reference on its own. Saving a manifest and providing a reference are mutually exclusive. A direct comparison alone does not establish who approved the files.

A successful comparison still reports any reference warnings. `comparison` identifies the evidence used (`none`, `manifest`, `reference` or `pinned-reference`). All blocking findings retain their original severity.

- `--focus why` pages through blocking paths in lexical order with their codes. For each, it shows one shortest observed chain from a surviving page, preferring the delivery and then the reference. A page can be its own cause. Never join links from different builds. A null in a long chain marks omitted steps. The full number of edges is in `hops`.
- `--focus retest` lists affected pages still present, including former consumers of removed or changed resources when a reference is available. The single displayed trace is not the whole retest list.
- `--focus untraced` lists blocking paths with no observed route from a surviving page. Inspect them manually, especially retired pages, dynamically loaded resources and material that should never have shipped. Missing evidence leaves the blocker open.

## Repair a shared fault once

Use `--focus repair` to group missing resources by target. Each item identifies a path, issue counts, a trace when available and the size of its retest set. Use `--focus retest --via PATH` for those specific pages. References and current files have separate dependency graphs. A retired file can still affect a surviving page. A navigation link does not spread a local page defect across the site. Private locations may be omitted.

The static scan follows CSS URLs, imports, image sets, picture candidates, posters, SVG references, preview images, manifest icons and declared HTML base paths. Check local ID relationships reported by `idref` against the rendered document. A valid ID does not establish accessibility. Form endpoints may need a running server. External destinations are counted without fetching them.

## Optional module parsing

For module-based sites add `--modules NODE` to each check with the absolute path to a trusted Node executable outside both artifacts. The default still needs only Python. The optional parser uses Node's [SourceTextModule API](https://nodejs.org/api/vm.html#class-vmsourcetextmodule). It receives source text on stdin, parses static imports and re-exports, and never links or evaluates the inspected modules. Use a trusted, isolated local installation. Do not let an artifact select an executable. The manifest pins file contents and mount prefix only. Record the parser, version and flags separately.

The walk starts from external and inline module scripts in HTML. It visits local JS and MJS dependencies once, including cycles. Unreachable files do not create findings from their imports. Pages with import maps receive a review warning and their module graphs are skipped. Missing targets, parse failures and unresolved bare names on unmapped pages block delivery. Check MIME types, import attributes, dynamic loading, runtime behavior and browser support separately. The parser has a 25-second timeout per build and accepts at most 2,048 input scripts, 32 MiB in total, 40,000 requests and 8 MiB of analysis output. A parser failure is an incomplete check.

## Let a reader start small

Use `--brief` to see every code grouped by severity, its count and first source location. It includes the full verdict, totals, external reference count, number of retest pages and possible moves. Run on the same frozen build and use the same deployment, manifest and strictness flags each time.

```sh
python skills/colophon/scripts/check.py delivery.zip --verify approved.json --brief
python skills/colophon/scripts/check.py delivery.zip --verify approved.json --focus missing
python skills/colophon/scripts/check.py delivery.zip --verify approved.json --focus retest
```

A focused view returns up to 12 items. Continue with `--offset` set to `next_offset` until it is null. A focused view with zero matches can still report a failed build. Use `--json` on its own for complete details in one pass. Repeated calls scan the original input again. On large releases, keep one complete report privately and filter it locally instead.

`--focus relocations` lists one-to-one matches between removed and newly added paths with identical bytes. Paths present in both versions cannot participate. Ambiguous pairings are omitted. A potential rename still counts as both a missing and an added path. Verify incoming links before accepting it.

## Read the report

| Finding | What to do |
| --- | --- |
| `entry` | Put `index.html` at the root. Check for a wrapper folder inside the ZIP. |
| `missing`, `anchor`, `duplicate-id` | Follow the source path and HTML line number to the broken reference. |
| `private`, `sensitive`, `unexpected` | Inspect the release boundary. Move private inputs and build artifacts out of the public directory. |
| `added`, `removed`, `changed` | Reconcile the change with the approved manifest. Review any intentional edits before cutting a new release. |
| `endpoint`, `data`, `metadata` | Test the form route, review public data or check page metadata manually. |

**Retest only what the static graph can explain.** A replacement font can affect a nested stylesheet, its importer and several HTML pages. Colophon walks those dependencies backwards, stops at HTML consumers and deduplicates cycles. A navigation link alone does not pull an entire site into the retest list. Treat the list as a starting point for browser checks.

### Subdirectory deployments and CI

```sh
python skills/colophon/scripts/check.py dist --base-path /docs/ --json --strict
```

Use the same `--base-path` when saving and verifying. With `/docs/`, a root-relative reference to `/docs/main.css` resolves to `main.css` in the build. A reference outside that prefix is flagged.

JSON reports include `passed`, `files`, `bytes`, `errors`, `warnings`, `external_refs`, `retest_pages`, `relocations` and `issues`. Each finding includes its code, level, path, optional line and message. Keep reports private when filenames reveal project information.

| Exit | Meaning |
| --- | --- |
| 0 | Passed. Warnings are advisory by default. |
| 1 | Errors, or warnings under `--strict`. |
| 2 | Incomplete check. Inspect arguments, input, archive integrity and manifest location. |

## Reproduce the release experiment

```sh
python -B -m unittest discover -s tests -v
```

[The integration test](../tests/test_release.py) builds nine ZIPs from one source. All nine pass ZIP integrity checks. Reordering entries passes the manifest check. Eight independent mutations must fail for the intended reason, including a same-size image replacement, an unlinked missing file, a broken cross-page fragment and a private file.

## Scope

- Static sites with a root `index.html` and UTF-8 text. Common media and fonts are hashed as bytes. See [the file rules](../skills/colophon/scripts/check.py) for the exact extension list.
- Up to 20,000 entries, 1 GiB of checked content and 16 MiB per text file. Symlinks, encrypted entries and conflicting portable paths are rejected. Use trusted local builds and restrict resources when processing unfamiliar archives.
- Dynamic imports, client-side routing, complex CSS escapes, host rewrites, accessibility and backend behavior require separate review. Private-data patterns can miss sensitive material or flag harmless text. A matching manifest does not prove authorship.

[Back to Colophon](../README.md)
