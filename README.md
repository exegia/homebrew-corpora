<p align="center">
  <img src="docs/git-banner.png" alt="corpora logo">
</p>

# corpora/cli

**Docs:** [docs.exegia.co/cli](https://docs.exegia.co/cli): install, every command, and what each option does.

The local worker protocol for the desktop app is documented in
[Sidecar protocol v1](docs/sidecar-protocol-v1.md). `corpora sidecar --protocol 1`
and `corpora convert` implement its first EPUB-to-Text-Fabric job. The
`corpora-core` converters are separate executables and are not bundled with this
package; the sidecar advertises EPUB conversion only when both EPUB tools are
available on `PATH` or configured with their `CORPORA_*_BIN` variables.

Prepare texts for **C-USX (Corpora’s extended USX)** and link exact passages
across works. C-USX is the direction for document interchange; reference linking
is available today. `corpora convert` writes Text-Fabric bundles with the
`corpora-core` converters.

![GitHub Release](https://img.shields.io/github/v/release/exegia/homebrew-corpora?sort=semver&display_name=tag&style=for-the-badge&color=%23d2a24c)
![GitHub Actions Workflow Status](https://img.shields.io/github/actions/workflow/status/exegia/homebrew-corpora/release.yml?style=for-the-badge)
![Static Badge](https://img.shields.io/badge/license-MIT-black?style=for-the-badge)
![Static Badge](https://img.shields.io/badge/homebrew-exegia%2Fcorpora%2Fcli-black?style=for-the-badge)

![Create a manual link with Python, retrieve its exact passage with the CLI, and reject a stale revision](docs/corpora-references.gif)

`corpora` is the command-line and terminal-UI layer over
[corpora-core](https://github.com/exegia/corpora-core): it converts sources,
validates the result and browses it through Context-Fabric, all by running
core's own tools. `corpora tui` opens the same features as a terminal app, and
`corpora rex` runs them in [Rex](https://www.superlogical.com/rex) panes.
Its reference commands use
[corpora-linking](https://github.com/exegia/corpora-linking), the independent,
open-source Python package. Both automatic citations and reader-created links
use the same version-aware reference model.

**What works now:** create manual links through the Python package; check their
JSON and retrieve exact text selections through the released CLI. Corpora’s
Python integration can bind anchors and export approved links into supplied
C-USX documents.

**What comes next:** a document-to-C-USX CLI conversion path and a convenient
release of the new `references select` and `references create` commands
implemented on this branch. PDF/EPUB/HTML-to-C-USX conversion is not yet a
released CLI command.

## Installation

Install with [Homebrew](https://brew.sh) — one command, no separate tap step:
Homebrew taps [`exegia/corpora`](https://github.com/exegia/homebrew-corpora)
on the way in.

```bash
brew install exegia/corpora/cli
```

Verify the install:

```bash
corpora --help
```

<img src="docs/corpora-help.svg" alt="corpora --help output" width="760">

### Without Homebrew

On machines without Homebrew (Linux, or macOS where you'd rather not use a
formula), install with the one-liner:

1. It builds `corpora-cli` into its own virtualenv under `~/.corpora`.
2. Resolves its dependencies (Typer, Rich, corpora-linking) from PyPI.
3. Links the same command into `~/.local/bin`.

```bash
curl -fsSL https://raw.githubusercontent.com/exegia/homebrew-corpora/main/install.sh | bash
```

### Pin a release, or remove it later

```bash
curl -fsSL https://raw.githubusercontent.com/exegia/homebrew-corpora/main/install.sh | bash -s -- --version vX.Y.Z
```

```bash
curl -fsSL https://raw.githubusercontent.com/exegia/homebrew-corpora/main/install.sh | bash -s -- --uninstall
```

`python3.13` is required; `uv` is used when present (faster resolver), else
the `venv` module + `pip`. Relocate with `CORPORA_HOME` / `CORPORA_BIN`.

## Start with reference linking

The released Homebrew CLI includes these offline commands:

```bash
corpora references check reference.json
corpora references retrieve target.json --snapshot target-snapshot.json
```

A reference connects a source selection to a target selection or work. It keeps
a stable ID, relationship, creator and exact document versions. Retrieval checks
the selected quote and context at the original Unicode character offsets. If
an anchor is stale or ambiguous, it fails instead of choosing another passage.

This branch also adds `references select` and `references create` for manual
linking from snapshots. They need the next CLI release; `check` and `retrieve`
are already released.

For a complete copy-and-run example that creates a link with Python and retrieves
it through the CLI, see [the reference linking demo](docs/reference-linking.md).
The GIF above shows real command results using synthetic, offline text snapshots.

## C-USX direction

C-USX carries document text plus explicit reference boundaries and links. The
Python integration preserves matching reference IDs when exporting approved
links into C-USX. The database remains authoritative for working references;
resolution, review and publication are separate states.

Creating a local link does **not** approve it or publish it into C-USX. Native
PDF/EPUB/HTML locations and original-to-converted mappings belong to the
conversion/service integration, outside the reusable linking core. See
[the Python integration documentation](https://github.com/exegia/corpora-py/tree/main/specs/reference-linking)
for supported adapters and the opt-in API configuration.

## Conversion and corpus workflow

```text
Commands: convert  validate  show  schema  reconcile  tui  rex  references
```

### Convert

Converts an EPUB, TEI or PDF source to a Text-Fabric bundle directory. The work
is done by the separate [corpora-core](https://github.com/exegia/corpora-core)
converters, which this package and the Homebrew formula do **not** install. Put
them on `PATH` or point the matching variable at each executable:

| Source | Tools needed | Variables |
| --- | --- | --- |
| EPUB (`.epub`) | `corpora-epub-check`, `epub-to-tf` | `CORPORA_EPUB_CHECK_BIN`, `CORPORA_EPUB_TO_TF_BIN` |
| TEI (`.xml`, `.tei`, or a directory) | `tei-to-tf` | `CORPORA_TEI_TO_TF_BIN` |
| PDF (`.pdf`) | `pdf-to-tf`, `corpora-pdf-extract` | `CORPORA_PDF_TO_TF_BIN`, `CORPORA_PDF_EXTRACT_BIN` |

```bash
corpora convert book.epub -o book-tf
corpora convert long-book.epub -o long-tf --max-slots 20000000 --repair
corpora convert edition.xml -o edition-tf -- --choice edited
corpora convert scan.pdf -o scan-tf -- --languages eng+heb
```

| Argument / option | Description |
| --- | --- |
| `source` | Path to an EPUB, a TEI file or directory, or a PDF. |
| `-f`, `--format` | `epub`, `tei` or `pdf`. Inferred from the file extension when omitted. |
| `-o`, `--output` | New output directory (default: `./<slugified-source-name>-tf`). An existing path is refused. |
| `--repair` | EPUB only: use the core converter's audited repair policy. |
| `--max-slots` | EPUB and TEI: character-slot limit. EPUB defaults to 8,000,000 with no fixed ceiling; TEI uses the core converter's default. |
| `-- OPTIONS` | TEI and PDF only: everything after `--` is passed to `tei-to-tf` or `pdf-to-tf` unchanged. |

The bundle path is the only line on standard output; progress and the
converter's own output go to standard error. Exit codes: 0 converted, 1 the
conversion failed (including a PDF below the core score gate), 2 a bad request
or missing core tools, 130 cancelled. EPUB archives may be up to 500 MiB.

> **Changed in the corpora-core migration.** `convert` no longer writes a
> `.corpus` archive, and plain text, Markdown, HTML and ZIP sources are no
> longer accepted. The `--name`, `--description`, `--category` and `--force`
> options were removed.

<img src="docs/corpora-convert-help.svg" alt="corpora convert --help output" width="760">

`corpora convert-epub SOURCE --output DIR` remains as the EPUB-only form of the
same command.

<img src="docs/corpora-convert-epub-help.svg" alt="corpora convert-epub --help output" width="760">

### Validate

Checks that Text-Fabric and Context-Fabric can both load a corpus and agree
about it. The check is corpora-core's `corpora-validate`, found through
`CORPORA_VALIDATE_BIN` or on `PATH`.

Use `corpora doc4cf validate-tei BUNDLE -o REPORT` for an offline feature
coverage check. Use `markdown`, `site`, or `inventory` in place of
`validate-tei` to export a reference or a JSON inventory. Install the
isolated core worker on `PATH` or set `CORPORA_DOC4CF_BIN` to its executable.

```bash
corpora validate book-tf           # a bundle directory from `corpora convert`
corpora validate book.zip          # or a .zip / .corpus / .cusx / .ctei archive
corpora validate book-tf --json    # the verdict as one JSON object on stdout
```

A bundle directory is staged as a ZIP of its `.tf` files first. Exit codes: 0
valid, 1 not valid (or the validator crashed), 2 a bad request, a refusal from
core (an unsupported or oversized archive) or a missing validator.

<img src="docs/corpora-validate.svg" alt="corpora validate output">

`validate` answers "is the corpus internally sound?". Whether it faithfully
represents the document it was converted from is what `schema` and `reconcile`
check ([#41](https://github.com/exegia/homebrew-corpora/issues/41)).

### Show

Browses a corpus through Context-Fabric: the section tree and node types, the
passages under a section, or one node.

```bash
corpora show book-tf                       # manifest, sections and node types
corpora show book-tf --ref "chapter_1"     # the passages under a section
corpora show book-tf --node 105            # one node: features and context
corpora show book-tf --sections --parent "chapter_1" --limit 20   # page through a level
corpora show book-tf --versions            # the version history
corpora show book-tf --ref "chapter_1" --text-format text-orig-full
corpora show book-tf --ref "chapter_1" --offset 50 --limit 25 --json
```

The reads are corpora-core's (`corpus_validate.read_archive`). Core has no
command for them yet, so they run under the Python interpreter of the
environment that owns `corpora-validate`; set `CORPORA_CORE_PYTHON` when that
cannot be worked out. `--json` prints core's result as one JSON object. Exit
codes are as for `validate`.

### Terminal app

```bash
corpora tui
```

Opens Convert, Validate and Browse screens in the terminal. The app is an
[NSH](https://nsh.dev) app shipped inside this package; it runs the commands
above and shows their results. NSH itself is separate: install it and put `nsh`
on `PATH` (or set `CORPORA_NSH_BIN`), otherwise `corpora tui` exits 2 and says
so. Paths typed in the app are read against the directory it was started in.

### Rex panes

Inside a [Rex](https://www.superlogical.com/rex) terminal, commands can run in
panes and tabs of their own:

```bash
corpora rex run validate book-tf                       # a pane below; waits; exits with its status
corpora rex run --where right convert book.epub -o book-tf
corpora rex run --where window --no-wait show book-tf  # a new tab, without waiting
corpora rex workspace                                  # a tab: the terminal app beside a shell
corpora rex scripts                                    # where the Lua scripts live
```

`rex run` prints one JSON object (`block_id`, `exit_code` when it waited, and
`mac`, the Mac-app actions that were accepted). The scripts drive the Rex Mac
app through its own actions: a new tab is brought forward with
`session.select`, and a failed command's tab is flagged with
`client.tab.unread` (its pane is zoomed too). With no app attached, the server
does the focusing instead. In the terminal app, tick **Run in a Rex pane** to run conversions and
validation this way.

The scripts are plain `rex do` scripts (`run.lua`, `workspace.lua`), and
`actions.lua` adds command-palette actions (`corpora_workspace`,
`corpora_convert`, `corpora_validate`, `corpora_show`). Load it from your Rex
configuration, then run `rex config reload`:

```lua
-- corpora_command = "/opt/homebrew/bin/corpora"  -- if `corpora` is not on the panes' PATH
dofile("/path/printed/by/corpora rex scripts/actions.lua")
rex.bind("shift+cmd+k", "corpora_workspace")
```

### Schema

- Parses the schema of a document and outputs it as a JSON schema.
- Normalises the source document into a reference schema — levels, units,
  labels, and the opening word shingles used for alignment;

```zsh
corpora schema book.epub
```

### Reconcile

```zsh
corpora reconcile book-tf --schema book.schema.json --yes
```

- Locates those shingles in the archive's Text-Fabric slot stream and reports missing
  units, extra units, boundary drift, length/label mismatches and reordering
  (`RC001`–`RC008`), with optional append-only `.tf` patches for missing
  structure.
- The two sides name their structural levels differently (a Markdown or
  OCR'd-PDF reference yields `h1`/`h2`).
- Declares its own `@sectionTypes`, so reconciliation bridges them first and
  compares **every mapped level pairwise** — a missing or drifted _part_ is
  reported, not just chapter-level trouble.

```bash
# explicit mapping, reference side on the left
corpora reconcile book-tf --schema book.schema.json \
    --map h1=book --map h2=chapter

# or persist the confirmed mapping next to the corpus for CI
corpora reconcile book-tf --schema book.schema.json \
    --map-file book.levelmap.json
```

With no `--map`, the mapping is inferred from depth alignment, unit counts
and anchor concordance, printed with its evidence, and must be confirmed —
pass `--yes` in scripts and CI.

> **Removed with corpora-py.** `corpora library` (`list`, `show`, and the
> locked `publish`/`download`/`delete`) is gone: shared storage belongs to the
> Corpora API now. `corpora show` replaces `library show` for local bundles
> and archives. The `corpora-api` and `cf-mcp` commands were entry points of
> the corpora-py dependency, so releases without it install only `corpora`.

## Credits

- **[Cody Kingham](https://github.com/Context-Fabric/context-fabric)** — for
  [Context Fabric](https://github.com/Context-Fabric/context-fabric), the engine
  that loads and queries every corpus this CLI validates and browses.
- **[Will McGugan](https://github.com/textualize/rich)** — for
  [Rich](https://github.com/textualize/rich), which every line this CLI prints
  goes through.

## License

[MIT](/LICENSE)
