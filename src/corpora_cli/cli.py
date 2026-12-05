"""``corpora`` — terminal CLI for conversion, validation and reference linking.

``convert`` hands the work to the separate **corpora-core** converters
(`epub-to-tf`, `tei-to-tf`, `pdf-to-tf` and their Rust checkers) and
publishes the Text-Fabric bundle directory they write. Those executables are
not bundled with this package: each is found through its ``CORPORA_*_BIN``
variable or on ``PATH`` (see `corpora_cli.epub_runtime` and
`corpora_cli.core_tools`). EPUB sources run through the sidecar's job
pipeline; TEI and PDF sources run the core command directly.

``validate`` and ``show`` come from core's ``corpus-validate`` package
(`corpora_cli.core_archive`): validation through its ``corpora-validate``
command, and the Context-Fabric read views (sections, passages, nodes)
through its reader. Both accept a bundle directory or an archive.

The command surface is a Typer app rendered through Rich — panelled help
with the accent palette, verdict panels for validation, tables and a section
tree for corpus exploration (see `corpora_cli.ui`) — and stays line-oriented
and scriptable: plain subcommands, with ``--json`` on ``validate`` and
``show``. ``corpora tui`` opens the interactive terminal app, an NSH app
(`corpora_cli/tui`) that drives these same commands.

Usage::

    corpora convert mobydick.epub -o mobydick-tf
    corpora convert edition.xml -o edition-tf -- --choice edited
    corpora convert scan.pdf -- --languages eng+heb
    corpora validate mobydick-tf
    corpora show mobydick-tf --ref "chapter_1"
    corpora schema mobydick.epub -o mobydick.schema.json
    corpora reconcile mobydick-tf --schema mobydick.schema.json --yes
    corpora tui

``schema`` and ``reconcile`` answer a different question than ``validate``:
not "is the archive internally sound?" but "does it faithfully represent the
document it was converted from?" (issue #41). ``schema`` normalises the
source document into a reference schema; ``reconcile`` aligns that schema
with the archive's Text-Fabric sections — bridging the two sides' level
names with an explicit or inferred ``--map`` — and reports what the
conversion lost.

Exit codes: 0 success; 1 work that was attempted and failed — a failed
conversion, a PDF below the score gate, a corpus that fails validation, a
core tool that crashed; 2 a request that was wrong — an unreadable source,
an unsupported format, an existing output, missing corpora-core tools, a
read core refuses, Click's own usage errors, and a bare `corpora`; 130 a
cancelled conversion.

Scripting contract: the only stdout of ``convert`` is the result path
(``corpus=$(corpora convert ...)``); logs and decoration go to stderr.
``show`` prints its tables to stdout — they *are* the command's output —
and degrades to plain text when piped (Rich drops colour on a non-tty;
``NO_COLOR`` is honoured). With ``--json``, ``validate`` and ``show`` print
exactly one JSON object on stdout, errors included.
"""

from __future__ import annotations

import contextlib
import gc
import json
import queue
import re
import sys
import tempfile
import uuid
import zipfile
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Any

import typer

try:
    # Typer >= 0.24 vendors Click; the app's commands raise *these* exception
    # classes, so the standalone `click` package (a different module even
    # when installed) must not be the one caught here.
    from typer._click import exceptions as click_exceptions
    from typer._click.core import Context as ClickContext
except ImportError:  # pragma: no cover - older Typer with real Click
    from click import Context as ClickContext  # type: ignore[assignment]
    from click import exceptions as click_exceptions  # type: ignore[no-redef]
from corpora_cli import core_archive, core_tools, ui, workspace
from corpora_cli.epub_runtime import DEFAULT_MAX_SLOTS
from corpora_cli.references import app as references_app
from corpora_cli.sidecar import EpubJobManager, JobError
from corpora_cli.sidecar import serve as serve_sidecar

ui.style_typer_help()

app = typer.Typer(
    name="corpora",
    help="Convert EPUB, TEI and PDF sources into Text-Fabric bundles with the "
    "corpora-core converters, then validate, browse and link them.",
    rich_markup_mode="rich",
    add_completion=True,
    # Uncaught exceptions are handled by `ui.install_traceback` (locals
    # hidden); Typer's own pretty-exceptions layer would double-render them.
    pretty_exceptions_enable=False,
    context_settings={"help_option_names": ["-h", "--help"]},
)

app.add_typer(references_app)


@app.command(context_settings={"allow_extra_args": True, "ignore_unknown_options": True})
def doc4cf(
    ctx: typer.Context,
    operation: Annotated[
        str, typer.Argument(help="inventory, validate-tei, site, markdown, or analyze")
    ],
    source: Annotated[
        Path, typer.Argument(exists=True, file_okay=False, help="TF directory or converted bundle")
    ],
    output: Annotated[Path, typer.Option("--output", "-o", help="New artifact directory")],
) -> None:
    """Inspect a corpus or export its reference with the core Doc4CF worker."""
    tool = core_tools.discover_doc4cf()
    if tool is None:
        raise typer.BadParameter("Install corpora-doc4cf or set CORPORA_DOC4CF_BIN")
    tf = source / "tf" if (source / "tf" / "otype.tf").is_file() else source
    code = core_tools.run_converter(
        [tool, operation, tf, output, *ctx.args], lambda line: typer.echo(line, err=True)
    )
    if code:
        raise typer.Exit(code)
    typer.echo(output)


class ConvertFormat(StrEnum):
    """Source formats corpora-core can convert to Text-Fabric."""

    EPUB = "epub"
    TEI = "tei"
    PDF = "pdf"


_EXTENSION_FORMATS: dict[str, ConvertFormat] = {
    ".epub": ConvertFormat.EPUB,
    ".tei": ConvertFormat.TEI,
    ".xml": ConvertFormat.TEI,
    ".pdf": ConvertFormat.PDF,
}

# Formats the retired corpora-py pipeline converted; corpora-core has no
# converter for them.
_RETIRED_EXTENSIONS = frozenset(
    {".html", ".htm", ".xhtml", ".txt", ".text", ".md", ".markdown", ".zip"}
)

_CORE_TOOLS_HINT = (
    "  Install the corpora-core converters (https://github.com/exegia/corpora-core) "
    "and put them on PATH, or set the matching CORPORA_*_BIN variable."
)

# Exit codes of the core TEI/PDF commands that need their own handling.
_CORE_USAGE_ERROR = 2
_PDF_GATED = 3


class SchemaFormat(StrEnum):
    """Reference formats `corpora_cli.reconcile.docschema` can extract."""

    AUTO = "auto"
    EPUB = "epub"
    XML = "xml"
    MARKDOWN = "markdown"


def _human_size(size_bytes: int) -> str:
    if size_bytes < 1024 * 1024:
        return f"{size_bytes / 1024:.1f} KB"
    return f"{size_bytes / (1024 * 1024):.1f} MB"


def _release_command_resources() -> None:
    """Release resources held by the third-party corpus loaders.

    Text-Fabric and Context-Fabric do not currently expose a common close
    lifecycle. Context-Fabric's mmap-backed API also contains reference cycles,
    so merely returning from a command leaves its mapped files open until
    Python happens to collect them. The CLI is an invocation boundary rather
    than a long-lived corpus session; collect here so repeated in-process
    ``main()`` calls (as used by the test suite and embedding callers) have
    the same resource behavior as separate CLI processes.
    """
    gc.collect()


def _slugify(name: str) -> str:
    """Kebab-case a display name for the default output filename.

    Mirrors the server's result-filename slugging (`jobs._slugify`) without
    importing `jobs` — that module spins up the `JobManager` thread pool at
    import time, which a one-shot CLI has no use for.
    """
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def _infer_format(source: Path, declared: ConvertFormat | str | None) -> ConvertFormat:
    if declared:
        return ConvertFormat(declared)
    if source.is_dir():
        return ConvertFormat.TEI
    suffix = source.suffix.lower()
    if suffix in _RETIRED_EXTENSIONS:
        raise ui.fail(
            f"'{source.name}' is no longer a supported source — corpora convert "
            "handles EPUB, TEI and PDF (plain text, Markdown, HTML and ZIP "
            "sources were retired with the move to corpora-core)."
        )
    inferred = _EXTENSION_FORMATS.get(suffix)
    if inferred is None:
        known = ", ".join(sorted(_EXTENSION_FORMATS))
        raise ui.fail(
            f"cannot infer a source format from '{source.name}' — "
            f"pass --format (recognized extensions: {known})."
        )
    return inferred


# ── convert / validate ───────────────────────────────────────────────────────


def _default_output(source: Path) -> Path:
    stem = _slugify(source.stem if source.is_file() else source.name) or "corpus"
    return Path.cwd() / f"{stem}-tf"


def _run_epub_job(source: Path, output: Path, repair: bool, max_slots: int) -> None:
    """Run one EPUB job through the sidecar's manager and exit with its outcome."""
    manager = EpubJobManager()
    request_id = "cli-" + uuid.uuid4().hex
    try:
        accepted = manager.start(
            request_id,
            str(source.expanduser().absolute()),
            str(output.expanduser().absolute()),
            repair,
            max_slots,
        )
    except JobError as error:
        ui.error(error.message)
        if error.code == "runtime_unavailable":
            ui.note(_CORE_TOOLS_HINT)
        invalid_request = {
            "runtime_unavailable",
            "invalid_input",
            "invalid_output",
            "output_exists",
            "input_too_large",
        }
        raise typer.Exit(2 if error.code in invalid_request else 1) from error

    def show_event(event: dict[str, Any]) -> None:
        if event["type"] == "progress":
            ui.note(f"{event['phase']}: {event['message']}")
        elif event["type"] == "diagnostic":
            location = event.get("location", {})
            member = location.get("member")
            suffix = f" ({member})" if member else ""
            message = f"{event['code']}: {event['message']}{suffix}"
            (ui.error if event["severity"] == "error" else ui.warn)(message)

    def wait_for_result() -> dict[str, Any]:
        while True:
            try:
                event = manager.events.get(timeout=0.1)
            except queue.Empty:
                continue
            if event.get("job_id") != accepted["job_id"]:
                continue
            if event["type"] == "finished":
                return event
            show_event(event)

    try:
        result = wait_for_result()
    except KeyboardInterrupt:
        manager.cancel(accepted["job_id"])
        result = wait_for_result()

    if result["outcome"] == "succeeded":
        print(result["outputs"][0]["path"])
        raise typer.Exit(0)
    if result["outcome"] == "cancelled":
        raise typer.Exit(130)
    error = result.get("error", {})
    ui.error(str(error.get("message", "The EPUB conversion failed.")))
    raise typer.Exit(1)


def _run_core_converter(argv: list[str | Path], output: Path, label: str) -> None:
    """Run a core TEI/PDF converter and exit with the CLI's exit-code contract.

    The converter owns its output directory: on a failure it may leave a
    report there on purpose (a gated PDF, a failed verification), so nothing
    is removed here. What is left behind is reported instead.
    """
    try:
        code = core_tools.run_converter(argv, ui.note)
    except KeyboardInterrupt:
        if output.exists():
            ui.warn(f"interrupted: incomplete output left at {output}")
        raise typer.Exit(130) from None
    if code == 0:
        print(output)
        raise typer.Exit(0)
    if output.exists():
        ui.note(f"  the converter left its output at {output}")
    if code == _PDF_GATED and label == "PDF":
        ui.error("The PDF scored below the conversion threshold; no Text-Fabric was written.")
        raise typer.Exit(1)
    if code == _CORE_USAGE_ERROR:
        ui.error(f"The {label} converter rejected the request.")
        raise typer.Exit(2)
    ui.error(f"The {label} conversion failed.")
    raise typer.Exit(1)


@app.command(context_settings={"allow_extra_args": True})
def convert(
    ctx: typer.Context,
    source: Annotated[
        Path,
        typer.Argument(
            help="Path to an EPUB, a TEI file or directory, or a PDF.", show_default=False
        ),
    ],
    source_format: Annotated[
        ConvertFormat | None,
        typer.Option(
            "--format",
            "-f",
            help="Source format (inferred from the file extension when omitted).",
            show_default=False,
        ),
    ] = None,
    output: Annotated[
        Path | None,
        typer.Option(
            "--output",
            "-o",
            help="New output directory for the Text-Fabric bundle "
            "(default: ./<slugified-source-name>-tf).",
            show_default=False,
        ),
    ] = None,
    repair: Annotated[
        bool,
        typer.Option("--repair", help="EPUB only: use the core converter's audited repair policy."),
    ] = False,
    max_slots: Annotated[
        int | None,
        typer.Option(
            "--max-slots",
            min=1,
            help="EPUB and TEI: character-slot limit "
            f"(EPUB default {DEFAULT_MAX_SLOTS:,}; TEI default is the core converter's).",
            show_default=False,
        ),
    ] = None,
) -> None:
    """Convert an EPUB, TEI or PDF source into a Text-Fabric bundle.

    The work is done by the separate corpora-core converters. Options after
    `--` are passed to the TEI or PDF converter unchanged, for example
    `corpora convert scan.pdf -- --languages eng+heb`.
    """
    source = source.expanduser()
    if not source.exists():
        raise ui.fail(f"source not found: {source}")
    resolved_format = _infer_format(source, source_format)
    if source.is_dir() and resolved_format is not ConvertFormat.TEI:
        raise ui.fail(f"a directory source is only supported for TEI: {source}")
    passthrough = list(ctx.args)
    target = (output.expanduser() if output else _default_output(source)).absolute()

    if resolved_format is ConvertFormat.EPUB:
        if passthrough:
            raise ui.fail(
                "EPUB conversion takes no extra converter options — use --repair and --max-slots."
            )
        _run_epub_job(source, target, repair, max_slots or DEFAULT_MAX_SLOTS)
        return

    if repair:
        raise ui.fail("--repair applies to EPUB sources only.")
    if target.exists():
        raise ui.fail(f"{target} already exists — the output must be a new directory.")

    if resolved_format is ConvertFormat.TEI:
        converter = core_tools.discover_tei_converter()
        if converter is None:
            ui.error("The TEI conversion tool (tei-to-tf) is not installed.")
            ui.note(_CORE_TOOLS_HINT)
            raise typer.Exit(2)
        argv: list[str | Path] = [converter, source.absolute(), "--output", target]
        if max_slots is not None:
            argv += ["--max-slots", str(max_slots)]
        _run_core_converter([*argv, *passthrough], target, "TEI")
        return

    if max_slots is not None:
        raise ui.fail("--max-slots applies to EPUB and TEI sources only.")
    runtime = core_tools.discover_pdf_runtime(extractor_supplied="--extractor" in passthrough)
    if runtime is None:
        ui.error("The PDF conversion tools (pdf-to-tf, corpora-pdf-extract) are not installed.")
        ui.note(_CORE_TOOLS_HINT)
        raise typer.Exit(2)
    argv = [runtime.converter, source.absolute(), "--output", target]
    if runtime.extractor is not None:
        argv += ["--extractor", runtime.extractor]
    _run_core_converter([*argv, *passthrough], target, "PDF")


@app.command("convert-epub")
def convert_epub(
    source: Annotated[Path, typer.Argument(help="Path to a local EPUB file.", show_default=False)],
    output: Annotated[
        Path,
        typer.Option(
            "--output",
            help="New output directory for the Text-Fabric bundle.",
            show_default=False,
        ),
    ],
    repair: Annotated[
        bool,
        typer.Option("--repair", help="Use the core converter's audited EPUB repair policy."),
    ] = False,
    max_slots: Annotated[
        int,
        typer.Option(
            "--max-slots",
            min=1,
            help="Character-slot limit; raise it for very long books (no fixed ceiling).",
        ),
    ] = DEFAULT_MAX_SLOTS,
) -> None:
    """Convert a local EPUB to a validated Text-Fabric bundle (same as `convert`)."""
    _run_epub_job(source, output, repair, max_slots)


@app.command()
def sidecar(
    protocol: Annotated[
        int,
        typer.Option("--protocol", help="Sidecar protocol version."),
    ] = 1,
) -> int:
    """Serve local EPUB jobs to a desktop client over newline-delimited JSON."""
    if protocol != 1:
        message = {
            "protocol": 1,
            "type": "protocol_error",
            "code": "incompatible_protocol",
            "message": "Protocol version 1 is required.",
        }
        sys.stdout.buffer.write(json.dumps(message, separators=(",", ":")).encode() + b"\n")
        sys.stdout.buffer.flush()
        return 2
    return serve_sidecar()


_JSON_OPTION = typer.Option(
    "--json", help="Print the result as one JSON object on standard output."
)


def _emit_json(payload: dict[str, Any]) -> None:
    print(json.dumps(payload, ensure_ascii=False))


@contextlib.contextmanager
def _core_errors(as_json: bool):
    """Map corpora-core failures onto the CLI's exit-code contract.

    Missing tools and requests core refuses are the request being wrong
    (exit 2); core running and failing is work that failed (exit 1). With
    ``--json`` the error is also the command's one stdout line, so a caller
    such as the TUI never has to parse stderr.
    """

    def report(message: str, code: str, exit_code: int) -> typer.Exit:
        ui.error(message)
        if code == "core_unavailable":
            ui.note(_CORE_TOOLS_HINT)
        if as_json:
            _emit_json({"error": message, "code": code})
        return typer.Exit(exit_code)

    try:
        yield
    except core_archive.CoreUnavailableError as exc:
        raise report(str(exc), "core_unavailable", 2) from exc
    except core_archive.CoreRequestError as exc:
        raise report(str(exc), exc.code or "refused", 2) from exc
    except core_archive.CoreFailureError as exc:
        raise report(str(exc), "core_failed", 1) from exc


def _refuse(message: str, code: str, as_json: bool) -> typer.Exit:
    """A request this command can refuse on its own: exit 2, like `ui.fail`.

    With ``--json`` the refusal is also the one JSON object on stdout, the
    same shape core's refusals take, so a caller parses every failure alike.
    """
    ui.error(message)
    if as_json:
        _emit_json({"error": message, "code": code})
    return typer.Exit(2)


@app.command()
def validate(
    corpus: Annotated[
        Path,
        typer.Argument(
            help="A Text-Fabric bundle directory, or a .zip/.corpus/.cusx/.ctei archive.",
            show_default=False,
        ),
    ],
    as_json: Annotated[bool, _JSON_OPTION] = False,
) -> None:
    """Check that Text-Fabric and Context-Fabric can load a bundle or archive.

    Runs corpora-core's `corpora-validate`. A bundle directory is staged as
    a ZIP of its .tf files first.
    """
    target = corpus.expanduser()
    if not target.exists():
        raise _refuse(f"corpus not found: {target}", "not_found", as_json)
    with _core_errors(as_json):
        summary = core_archive.validate(target)
    if as_json:
        _emit_json(summary)
    else:
        ui.print_validation(summary)
    if not summary.get("valid"):
        raise typer.Exit(1)


@app.command()
def show(
    corpus: Annotated[
        Path,
        typer.Argument(
            help="A Text-Fabric bundle directory, or a .zip/.corpus archive.", show_default=False
        ),
    ],
    ref: Annotated[
        str,
        typer.Option(help="Section reference whose passages to print.", show_default=False),
    ] = "",
    node: Annotated[
        int | None,
        typer.Option(min=1, help="Node number to inspect.", show_default=False),
    ] = None,
    sections: Annotated[
        bool,
        typer.Option("--sections", help="List sections a page at a time (see --parent)."),
    ] = False,
    parent: Annotated[
        str,
        typer.Option(help="With --sections: list the sections under this one.", show_default=False),
    ] = "",
    versions: Annotated[
        bool, typer.Option("--versions", help="Print the corpus's version history.")
    ] = False,
    text_format: Annotated[
        str,
        typer.Option(
            "--text-format",
            help="With --ref: a Text-Fabric text format, such as text-orig-full.",
            show_default=False,
        ),
    ] = "",
    offset: Annotated[int, typer.Option(min=0, help="First passage or section to print.")] = 0,
    limit: Annotated[
        int, typer.Option(min=1, max=500, help="Most passages or sections to print.")
    ] = 50,
    as_json: Annotated[bool, _JSON_OPTION] = False,
) -> None:
    """Browse a corpus through Context-Fabric: sections, passages and nodes.

    Without options it prints the section tree and node types. `--ref`
    prints the passages under a section; `--node` prints one node's
    features and context; `--sections` pages through a level of sections;
    `--versions` prints the version history. The reads come from
    corpora-core.
    """
    target = corpus.expanduser()
    if not target.exists():
        raise _refuse(f"corpus not found: {target}", "not_found", as_json)
    chosen = [bool(ref), node is not None, sections, versions]
    if sum(chosen) > 1:
        raise _refuse(
            "pass only one of --ref, --node, --sections and --versions.", "bad_options", as_json
        )
    if parent and not sections:
        raise _refuse("--parent goes with --sections.", "bad_options", as_json)
    if text_format and not ref:
        raise _refuse("--text-format goes with --ref.", "bad_options", as_json)

    if versions:
        with _core_errors(as_json):
            history = core_archive.read(target, "versions")
        if as_json:
            _emit_json(history)
            return
        listing = ui.table("version", "title", "date", "current")
        for entry in history.get("versions") or []:
            cells = (entry.get("label"), entry.get("title"), entry.get("at"))
            listing.add_row(
                *(str(cell or "") for cell in cells), ui.OK if entry.get("current") else ""
            )
        ui.heading(f"{ui.TITLE} versions", gap=1)
        ui.out.print(listing)
        return

    if sections:
        with _core_errors(as_json):
            page = core_archive.read(
                target, "sections", parent=parent or None, offset=offset, limit=limit
            )
        if as_json:
            _emit_json(page)
            return
        rows = page.get("items") or []
        listing = ui.table("ref", "title", "type", "children", "slots")
        listing.columns[0].style = "accent"
        for row in rows:
            cells = ("ref", "title", "otype", "child_count", "words")
            listing.add_row(*(str(row.get(cell, "")) for cell in cells))
        ui.heading(f"{ui.SECTIONS} {parent or 'sections'}", gap=1)
        ui.out.print(listing)
        total = page.get("total")
        if isinstance(total, int) and total > offset + len(rows):
            ui.note(f"… {offset + len(rows)} of {total} sections shown")
        return

    if node is not None:
        with _core_errors(as_json):
            detail = core_archive.read(target, "node", node=node)
        if as_json:
            _emit_json(detail)
            return
        _print_node(detail)
        return

    if ref:
        with _core_errors(as_json):
            content = core_archive.read(
                target, "content", ref=ref, fmt=text_format or None, offset=offset, limit=limit
            )
        if as_json:
            _emit_json(content)
            return
        passages = content.get("passages") or []
        ui.heading(f"{ui.PASSAGE} {ref}", gap=1)
        ui.out.print(ui.passage_table(passages))
        total = content.get("total")
        if isinstance(total, int) and total > offset + len(passages):
            ui.note(f"… {offset + len(passages)} of {total} passages shown")
        return

    with _core_errors(as_json):
        index = core_archive.read(target, "index")
    manifest = _bundle_manifest(target)
    if as_json:
        _emit_json({"manifest": manifest, **index})
        return
    if manifest:
        scalars = {
            key: value
            for key, value in manifest.items()
            if isinstance(value, (str, int, float, bool)) and str(value)
        }
        ui.heading(f"{ui.TITLE} manifest", gap=1)
        ui.out.print(ui.key_value_table(scalars, key_header="field", value_header="value"))
    # `sections` is `{"levels": [...], "items": [...]}`; each item carries
    # `title`/`ref` and one level of `children`.
    sections: dict[str, Any] = index.get("sections") or {}
    items = sections.get("items") or []
    ui.heading(f"{ui.SECTIONS} sections", gap=1 if not manifest else 2)
    ui.out.print(ui.section_tree(items))
    node_types = index.get("node_types") or []
    if node_types:
        ui.heading(f"{ui.RUN} structure")
        ui.out.print(ui.node_type_table(node_types))
    if items and items[0].get("ref"):
        # Point at the next step: reading a section's passages.
        ui.command_hint(f'corpora show {corpus} --ref "{items[0]["ref"]}"')


def _bundle_manifest(target: Path) -> dict[str, Any]:
    """Return a bundle directory's own ``manifest.json``, when it has one."""
    if not target.is_dir():
        return {}
    for candidate in (target / "manifest.json", target.parent / "manifest.json"):
        if candidate.is_file():
            try:
                data = json.loads(candidate.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return {}
            return data if isinstance(data, dict) else {}
    return {}


def _print_node(detail: dict[str, Any]) -> None:
    summary = {
        "node": detail.get("node"),
        "type": detail.get("otype"),
        "slots": f"{detail.get('first_slot')}–{detail.get('last_slot')}",
        "section": detail.get("section_ref") or "",
        "text": detail.get("text") or "",
    }
    ui.heading(f"{ui.PASSAGE} node {detail.get('node')}", gap=1)
    ui.out.print(ui.key_value_table(summary, key_header="field", value_header="value"))
    features = detail.get("features") or {}
    if features:
        ui.heading(f"{ui.RUN} features")
        ui.out.print(ui.key_value_table(features, key_header="feature", value_header="value"))
    context = detail.get("context") or []
    if context:
        ui.heading(f"{ui.SECTIONS} context")
        table = ui.table("node", "type", "ref", justify=("right", "left", "left"))
        for parent in context:
            cells = (parent.get("node", ""), parent.get("otype", ""), parent.get("ref", ""))
            table.add_row(*(str(cell) for cell in cells))
        ui.out.print(table)


# ── terminal app and Rex panes ───────────────────────────────────────────────

rex_app = typer.Typer(
    name="rex",
    help="Run corpora in Rex panes and tabs (needs a Rex terminal).",
    no_args_is_help=True,
)
app.add_typer(rex_app)


class PaneWhere(StrEnum):
    BELOW = "below"
    RIGHT = "right"
    WINDOW = "window"


@contextlib.contextmanager
def _optional_tool():
    """A missing optional tool (NSH, Rex) is a request that cannot run: exit 2."""
    try:
        yield
    except workspace.ToolMissingError as exc:
        ui.error(str(exc))
        raise typer.Exit(2) from exc


@app.command()
def tui() -> None:
    """Open the terminal app: convert, validate and browse corpora interactively.

    The app is an NSH app shipped with this package; NSH itself is separate.
    """
    with _optional_tool():
        raise typer.Exit(workspace.run_tui())


@rex_app.command("run", context_settings={"allow_extra_args": True, "ignore_unknown_options": True})
def rex_run(
    ctx: typer.Context,
    command: Annotated[
        str,
        typer.Argument(help="The corpora command to run: convert, validate, show, ..."),
    ],
    where: Annotated[
        PaneWhere, typer.Option(help="Open the pane below, to the right, or in a new tab.")
    ] = PaneWhere.BELOW,
    label: Annotated[str, typer.Option(help="The pane's label.", show_default=False)] = "",
    wait: Annotated[
        bool, typer.Option("--wait/--no-wait", help="Wait for the command to exit.")
    ] = True,
    timeout: Annotated[
        float | None,
        typer.Option(min=1, help="Seconds to wait before giving up.", show_default=False),
    ] = None,
) -> None:
    """Run a corpora command in a new Rex pane and report how it ended.

    Prints one JSON object with the pane's block id and, with --wait, the
    command's exit status, which is also this command's. A pane whose command
    failed is zoomed and its tab marked unread.

        corpora rex run validate book-tf
        corpora rex run --where right convert book.epub -o book-tf
    """
    with _optional_tool():
        raise typer.Exit(
            workspace.run_in_pane(
                [command, *ctx.args],
                where=where.value,
                label=label or None,
                wait=wait,
                timeout=timeout,
            )
        )


@rex_app.command("workspace")
def rex_workspace() -> None:
    """Open a Rex tab with the terminal app beside a shell."""
    with _optional_tool():
        raise typer.Exit(workspace.open_workspace())


@rex_app.command("scripts")
def rex_scripts() -> None:
    """Print the directory of the Rex Lua scripts and actions shipped here."""
    print(workspace.REX_SCRIPTS)


# ── schema / reconcile ───────────────────────────────────────────────────────
# Source-fidelity checks (issue #41): `schema` extracts a reference schema
# from the original document, `reconcile` aligns it with a converted
# archive's Text-Fabric sections. Both are stdlib-only
# (`corpora_cli.reconcile`) so they work on archives the heavy loaders
# cannot open.


@app.command(
    help="Extract a reference schema (levels, units, word shingles) from "
    "a source document, for `corpora reconcile`."
)
def schema(
    document: Annotated[
        Path,
        typer.Argument(help="Source document (epub, tei/xml, markdown, txt).", show_default=False),
    ],
    schema_format: Annotated[
        SchemaFormat,
        typer.Option(
            "--format",
            "-f",
            help="Reference format (inferred from the extension when omitted).",
        ),
    ] = SchemaFormat.AUTO,
    levels: Annotated[
        str,
        typer.Option(
            help="Comma-separated level names, outermost first (overrides detection).",
            show_default=False,
        ),
    ] = "",
    output: Annotated[
        Path | None,
        typer.Option(
            "--output",
            "-o",
            help="Schema JSON path (default: ./<stem>.schema.json).",
            show_default=False,
        ),
    ] = None,
    force: Annotated[
        bool, typer.Option("--force", help="Overwrite the output file if it already exists.")
    ] = False,
) -> None:
    from xml.etree import ElementTree

    from corpora_cli.reconcile import docschema

    document = document.expanduser()
    if not document.is_file():
        raise ui.fail(f"document not found: {document}")
    target = output.expanduser() if output else (Path.cwd() / f"{document.stem}.schema.json")
    if target.exists() and not force:
        raise ui.fail(f"{target} already exists — pass --force to overwrite.")

    level_names = [part.strip() for part in levels.split(",") if part.strip()]
    try:
        extracted = docschema.extract(str(document), schema_format.value, level_names)
    except docschema.SchemaError as exc:
        raise ui.fail(str(exc)) from exc
    except (ElementTree.ParseError, zipfile.BadZipFile, OSError) as exc:
        ui.error(f"cannot read {document.name}: {exc}")
        raise typer.Exit(1) from exc

    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(extracted, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    title = extracted.get("title") or "(untitled)"
    ui.success(f"Schema: {extracted['source']} [{extracted['format']}] — {title}")
    ui.note(f"  levels: {' > '.join(extracted['levels'])}")
    for level, count in extracted["unit_counts"].items():
        ui.note(f"  {level}: {count} unit(s)")
    ui.note(f"  total words: {extracted['total_words']:,}")
    print(target)


def _locate_tf_dir(corpus: Path, extract_root: Path) -> Path:
    """Find the directory holding ``otype.tf`` — inside `corpus` if it is a
    directory, else inside the archive extracted to `extract_root`."""
    if corpus.is_dir():
        root = corpus
    else:
        try:
            with zipfile.ZipFile(corpus) as archive:
                archive.extractall(extract_root)
        except zipfile.BadZipFile as exc:
            raise ui.fail(f"{corpus} is neither a .tf directory nor a readable archive.") from exc
        root = extract_root
    if (root / "otype.tf").is_file():
        return root
    hits = sorted(root.rglob("otype.tf"), key=lambda p: len(p.parts))
    if not hits:
        raise ui.fail(f"no otype.tf found under {corpus} — not a Text-Fabric corpus.")
    return hits[0].parent


@app.command(
    help="Compare a converted corpus against its source document's "
    "reference schema and report what the conversion lost."
)
def reconcile(
    corpus: Annotated[
        Path,
        typer.Argument(
            help="A .corpus archive, a Text-Fabric .zip, or a directory of .tf files.",
            show_default=False,
        ),
    ],
    schema_path: Annotated[
        Path,
        typer.Option(
            "--schema",
            help="Reference schema JSON from `corpora schema`.",
            show_default=False,
        ),
    ],
    level_map: Annotated[
        list[str] | None,
        typer.Option(
            "--map",
            metavar="REF=CORPUS",
            help="Alias one reference level to one corpus section type "
            "(e.g. --map h1=book --map h2=chapter); repeatable. All mapped "
            "levels are compared pairwise. Without it the mapping is "
            "inferred and must be confirmed.",
            show_default=False,
        ),
    ] = None,
    map_file: Annotated[
        str,
        typer.Option(
            help="Persisted level mapping (JSON): read when it exists (unless "
            "--map is given), and the confirmed mapping is written back to it.",
            show_default=False,
        ),
    ] = "",
    yes: Annotated[
        bool,
        typer.Option(
            "--yes",
            "-y",
            help="Accept the inferred level mapping without prompting (for scripts and CI).",
        ),
    ] = False,
    level: Annotated[
        str,
        typer.Option(
            help="Corpus section type to compare (single-level escape hatch).",
            show_default=False,
        ),
    ] = "",
    ref_level: Annotated[
        str,
        typer.Option(
            help="Reference level to compare (single-level escape hatch).",
            show_default=False,
        ),
    ] = "",
    label_feature: Annotated[
        str,
        typer.Option(
            help="Node feature holding the section label (default: the matching sectionFeature).",
            show_default=False,
        ),
    ] = "",
    tolerance: Annotated[
        int,
        typer.Option(help="Slot offset tolerated before a boundary counts as drifted."),
    ] = 3,
    report_path: Annotated[
        str,
        typer.Option(
            "--report", help="Write the Markdown report to this path.", show_default=False
        ),
    ] = "",
    json_out: Annotated[
        str,
        typer.Option(
            "--json", help="Write the machine-readable result to this path.", show_default=False
        ),
    ] = "",
    patch_dir: Annotated[
        str,
        typer.Option(
            help="Write append-only .tf patches for missing units to this directory.",
            show_default=False,
        ),
    ] = "",
    quiet: Annotated[
        bool, typer.Option("--quiet", "-q", help="Suppress the report on stdout.")
    ] = False,
) -> None:
    from corpora_cli import reconcile as reconcile_mod

    corpus = corpus.expanduser()
    if not corpus.exists():
        raise ui.fail(f"corpus not found: {corpus}")
    schema_file = schema_path.expanduser()
    if not schema_file.is_file():
        raise ui.fail(
            f"schema file not found: {schema_file} — create it with `corpora schema <document>`."
        )

    def confirm(rows: list[dict], unmapped_ref: list[str], unmapped_cor: list[str]) -> bool:
        ui.info("Inferred level mapping:")
        table = ui.table("reference", "corpus", "evidence")
        for row in rows:
            table.add_row(row["ref"], row["corpus"], reconcile_mod.format_evidence(row))
        ui.block(table, ui.err)
        for name in unmapped_ref:
            ui.warn(f"unmapped reference level: {name}")
        for stype in unmapped_cor:
            ui.warn(f"unmapped corpus section type: {stype}")
        if yes:
            ui.note("Proceeding (--yes).")
            return True
        if not sys.stdin.isatty():
            return False
        from rich.prompt import Confirm

        return Confirm.ask("Proceed with this mapping?", console=ui.err)

    with tempfile.TemporaryDirectory(prefix="corpora-reconcile-") as tmp:
        tf_dir = _locate_tf_dir(corpus, Path(tmp))
        options = reconcile_mod.Options(
            corpus_dir=str(tf_dir),
            schema_path=str(schema_file),
            map_pairs=level_map or [],
            map_file=map_file,
            level=level,
            ref_level=ref_level,
            label_feature=label_feature,
            tolerance=tolerance,
            report_path=report_path,
            json_path=json_out,
            patch_dir=patch_dir,
        )
        try:
            result = reconcile_mod.run(options, confirm)
        except reconcile_mod.MappingError as exc:
            raise ui.fail(str(exc)) from exc

    if not quiet:
        print(result.report, end="")
    errors = sum(1 for finding in result.findings if finding["severity"] == "error")
    if errors:
        ui.log(f"{ui.ERR} Reconciliation: FAIL ({errors} error finding(s))", style="error")
    else:
        ui.success("Reconciliation: PASS")
    if result.exit_code:
        raise typer.Exit(result.exit_code)


# ── entry point ──────────────────────────────────────────────────────────────


def _print_overview() -> None:
    """Render the top-level help to stderr — used when a bare ``corpora`` runs.

    Typer's rich help writes straight to its own stdout console rather than
    into Click's formatter buffer, so the redirect — not the ``get_help``
    return value — is what lands it on stderr.
    """
    command = typer.main.get_command(app)
    # A bare Context skips the command's context_settings, which is where
    # the -h alias lives — pass them through so the overview matches --help.
    with ClickContext(command, info_name="corpora", **command.context_settings) as ctx:
        with contextlib.redirect_stdout(sys.stderr):
            command.get_help(ctx)


def main(argv: list[str] | None = None) -> int:
    # An unexpected exception is a bug report: render it with frames and
    # source rather than a bare Python traceback (`corpora_cli.ui`).
    ui.install_traceback()
    resolved = list(sys.argv[1:] if argv is None else argv)
    # Bare `corpora` prints the overview and exits 2 like any other bad
    # usage — Click would print a terse "Missing command" instead.
    if not resolved:
        _print_overview()
        return 2
    try:
        # standalone_mode=False keeps Click from calling sys.exit itself, so
        # the exit-code contract in this module's docstring stays in one
        # place. Click hands a command's `typer.Exit` back as the *return
        # value* in this mode (it only raises in standalone mode);
        # `ui.fail` usage errors (SystemExit 2) propagate untouched.
        result = app(args=resolved, prog_name="corpora", standalone_mode=False)
    except click_exceptions.UsageError as exc:
        # Click's own parse failures (unknown command, bad option, missing
        # argument), rendered through the CLI's palette.
        ui.error(exc.format_message())
        if exc.ctx is not None:
            ui.note(exc.ctx.get_usage())
            ui.note(f"Try '{exc.ctx.command_path} {exc.ctx.help_option_names[0]}' for help.")
        raise SystemExit(2) from exc
    except typer.Exit as exc:  # --help and completion exits
        return int(exc.exit_code or 0)
    except (KeyboardInterrupt, typer.Abort):
        # Ctrl-C is an answer, not a crash — no traceback for it.
        ui.log(f"{ui.WARN} interrupted.", style="warning")
        return 130
    finally:
        _release_command_resources()
    if result == 130:
        # Click swallows a KeyboardInterrupt inside a command and hands back
        # 130 instead of re-raising, so the interrupt note prints here.
        ui.log(f"{ui.WARN} interrupted.", style="warning")
        return 130
    return int(result) if isinstance(result, int) else 0


if __name__ == "__main__":
    raise SystemExit(main())
