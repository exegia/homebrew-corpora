"""Presentation layer for the ``corpora`` CLI — theme, consoles, reporters.

Everything the terminal sees is decided here so `corpora_cli.cli` can stay
about the pipeline: the accent/semantic palette, the emoji vocabulary, the
two consoles (stdout for command output, stderr for narration), and the
palette bridge that repaints Typer's rich help.

The rules the rest of the package relies on:

- Accent ``#D2A24C`` marks *structure* — headings, argument names, help
  sections. Semantics get colour of their own: green
  success, yellow warning, blue info, red error.
- Nothing here is required for the CLI to work. Rich drops colour on a
  non-tty and honours ``NO_COLOR``, so piped and CI output stays the same
  greppable text it has always been.
"""

from __future__ import annotations

import sys
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager, redirect_stdout
from typing import Any

from rich import box
from rich.console import Console, RenderableType
from rich.table import Table
from rich.text import Text
from rich.theme import Theme
from rich.tree import Tree

ACCENT = "#D2A24C"

THEME = Theme(
    {
        # Structure: the brand accent, never used to mean "good" or "bad".
        "accent": ACCENT,
        "heading": f"bold {ACCENT}",
        "arg": ACCENT,
        # Semantics.
        "success": "green",
        "warning": "yellow",
        "info": "blue",
        "error": "bold red",
        "muted": "dim",
        "code": "grey85 on grey15",
        # Rich's own style names, repainted in the CLI's palette.
        "prompt.choices": ACCENT,
        "prompt.default": "dim",
        "prompt.invalid": "red",
    }
)

# One emoji per status so a scrolled-back run reads by shape, not by colour
# (which is gone the moment the output is piped to a file).
OK = "✅"
WARN = "⚠️"
ERR = "❌"
INFO = "ℹ️"
RUN = "⚙️"
TITLE = "📖"
PUBLISH = "🚀"
SECTIONS = "🧭"
PASSAGE = "📄"

# stderr=True resolves sys.stderr per print, so pytest's capsys still
# captures; highlight=False keeps Rich from colouring numbers inside log
# lines, soft_wrap keeps paths greppable on one line.
err = Console(stderr=True, highlight=False, soft_wrap=True, theme=THEME)
out = Console(highlight=False, soft_wrap=True, theme=THEME)


def log(message: str, style: str | None = None) -> None:
    """Narrate to stderr.

    The style rides on a `Text`, not on the print call: a styled ``print``
    tints everything it emits — including the live task list Rich redraws
    underneath it — and the message is wrapped verbatim, so user data that
    happens to contain "[" is never read as markup.
    """
    err.print(Text(message, style=style or ""))


def note(message: str) -> None:
    log(message, style="muted")


def info(message: str) -> None:
    log(f"{INFO} {message}", style="info")


def success(message: str, *, emoji: str = OK) -> None:
    """Green, with ✅ unless the command has a sign of its own (🚀, 🗑️, 📥)."""
    log(f"{emoji} {message}", style="success")


def warn(message: str) -> None:
    log(f"{WARN} warning: {message}", style="warning")


def error(message: str) -> None:
    log(f"{ERR} error: {message}", style="error")


def install_traceback() -> None:
    """Render uncaught exceptions through Rich.

    Failures the CLI knows about print one red line (``error: …``); this is
    for the ones nobody planned for — a converter bug, a malformed archive —
    where the frames are the whole point of the output. Locals stay hidden
    on purpose: a storage token in scope would otherwise land in the user's
    scrollback and, from there, in a bug report.
    """
    from rich.traceback import install

    install(console=err, show_locals=False, width=None, word_wrap=True)


def fail(message: str) -> SystemExit:
    """Report a usage error and build the `SystemExit` that ends the run.

    Exit 2 is the request being wrong — a path that isn't there, a format
    that can't be guessed, a command that isn't yours to run — as distinct
    from exit 1, work that was attempted and failed. Click already uses 2
    for its own usage errors; this keeps the rest of the CLI honest
    about the same line.

    The message is printed here rather than carried on the exception:
    ``SystemExit("…")`` would have Python print it raw, after Rich is out of
    the picture, and it would be the one uncoloured line in the CLI.
    """
    error(message)
    return SystemExit(2)


# ── typer help ───────────────────────────────────────────────────────────────
# Typer renders help through Rich itself (panelled options, wrapped text);
# the module-level style constants in `typer.rich_utils` are how its palette
# is repainted in ours. They are internal API, so every assignment is
# guarded: a Typer that renames one simply keeps its default for that piece
# rather than breaking the CLI.

_TYPER_HELP_STYLES: dict[str, str] = {
    "STYLE_OPTION": f"bold {ACCENT}",
    "STYLE_ARGUMENT": f"bold {ACCENT}",
    "STYLE_COMMAND": f"bold {ACCENT}",
    "STYLE_SWITCH": f"bold {ACCENT}",
    "STYLE_METAVAR": "dim",
    "STYLE_METAVAR_SEPARATOR": "dim",
    "STYLE_USAGE": f"bold {ACCENT}",
    # Readable body text: Typer dims all help text by default.
    "STYLE_HELPTEXT": "",
    "STYLE_OPTION_DEFAULT": "dim",
    "STYLE_REQUIRED_SHORT": "bold red",
    "STYLE_REQUIRED_LONG": "bold red",
}


def style_typer_help() -> None:
    """Repaint Typer's rich help in the CLI's accent palette."""
    try:
        from typer import rich_utils
    except ImportError:  # pragma: no cover - typer always present in practice
        return
    for constant, style in _TYPER_HELP_STYLES.items():
        if hasattr(rich_utils, constant):
            setattr(rich_utils, constant, style)


# ── tables, trees, spinners ──────────────────────────────────────────────────
# Cell contents are wrapped in `Text` on the way in: corpus data (passages,
# manifest values, filenames) is not markup and a stray "[" must not be
# read as a style tag.


def heading(text: str, *, gap: int = 2) -> None:
    """Print an accent heading to stdout, with blank lines above it.

    The space belongs to the heading rather than the caller: every block in
    the output is introduced the same way, so they stay evenly separated
    however they are combined. Two blank lines by default — a table runs
    right up against the next heading with only one — and the first heading
    of a command's output passes ``gap=1``.
    """
    out.line(gap)
    out.print(Text(text, style="heading"))


def table(*headers: str, justify: Sequence[str] | None = None) -> Table:
    """A borderless table with an accent header rule.

    Columns are given a two-space gutter and the rows a half-line of air:
    terminal output is read in a glance, and cramped columns are the first
    thing to make one unreadable.
    """
    built = Table(
        box=box.SIMPLE_HEAD,
        pad_edge=False,
        show_edge=False,
        header_style="heading",
        padding=(0, 2),
    )
    for index, header in enumerate(headers):
        built.add_column(
            header,
            justify=justify[index] if justify else "left",  # type: ignore[arg-type]
            overflow="fold",
        )
    return built


def key_value_table(mapping: Mapping[str, Any], *, key_header: str, value_header: str) -> Table:
    built = table(key_header, value_header)
    built.columns[0].style = "accent"
    built.columns[0].no_wrap = True
    for key, value in mapping.items():
        built.add_row(Text(str(key)), Text(str(value)))
    return built


def passage_table(passages: Sequence[Any]) -> Table:
    """Passages as corpora-core's content view returns them, or plain strings.

    Dicts carry ``ref``/``text`` — the ref column keeps every passage
    addressable (``corpora show … --ref <ref>`` again, deeper). A
    plain-string sequence renders without the ref column.
    """
    rows: list[tuple[str, str]] = []
    for passage in passages:
        if isinstance(passage, Mapping):
            text = str(passage.get("text") or "")
            if text:
                rows.append((str(passage.get("ref") or ""), text))
        elif str(passage):
            rows.append(("", str(passage)))
    with_refs = any(ref for ref, _ in rows)
    if with_refs:
        built = table("ref", "passage")
        built.columns[0].style = "accent"
        built.columns[0].no_wrap = True
    else:
        built = table("#", "passage", justify=("right", "left"))
        built.columns[0].style = "muted"
    for index, (ref, text) in enumerate(rows, start=1):
        built.add_row(Text(ref) if with_refs else Text(str(index)), Text(text))
    return built


def node_type_table(rows: Sequence[Mapping[str, Any]]) -> Table:
    """Per-otype stats — the ``node_types`` list corpora-core's index view
    returns (``type``/``count``/``avg_slots``/``is_slot``).

    The slot type is the corpus's atom (usually words); everything else
    spans slots, and the average span is what tells a book from a verse at
    a glance.
    """
    built = table("node type", "count", "avg span", justify=("left", "right", "right"))
    built.columns[0].style = "accent"
    for row in rows:
        name = str(row.get("type") or "")
        if row.get("is_slot"):
            name = f"{name} (slot)"
        count = row.get("count")
        avg = row.get("avg_slots")
        built.add_row(
            Text(name),
            Text(f"{count:,}" if isinstance(count, int) else str(count or "")),
            Text("—" if row.get("is_slot") else str(avg if avg is not None else "")),
        )
    return built


def print_validation(summary: Mapping[str, Any], console: Console | None = None) -> None:
    """Render a validation summary as a verdict panel on stderr.

    The panel border carries the verdict colour and the first line the
    verdict text ("Validation: valid" / "Validation: INVALID"), so a piped,
    colourless run still reads unambiguously. Stats become a key/value
    table; failure reasons are listed inside the panel, each with ❌.
    """
    from rich.console import Group
    from rich.panel import Panel

    valid = bool(summary.get("valid"))
    verdict_style = "success" if valid else "error"
    parts: list[RenderableType] = [
        Text(
            f"{OK} Validation: valid" if valid else f"{ERR} Validation: INVALID",
            style=verdict_style,
        )
    ]
    stats = summary.get("stats") or {}
    if stats:
        parts.append(key_value_table(stats, key_header="stat", value_header="value"))
    checks = summary.get("checks") or {}
    if checks:
        # corpora-core reports each loader check as passed, failed, or not
        # applicable to this archive (None).
        marks = {True: OK, False: ERR, None: "—"}
        parts.append(
            key_value_table(
                {name: marks.get(result, str(result)) for name, result in checks.items()},
                key_header="check",
                value_header="result",
            )
        )
    for reason in summary.get("reasons") or []:
        parts.append(Text(f"{ERR} reason: {reason}", style="error"))
    target = console or err
    target.print(
        Panel(
            Group(*parts),
            title=Text("corpus validation", style="heading"),
            border_style=verdict_style,
            box=box.ROUNDED,
            expand=False,
            padding=(0, 2),
        )
    )


def section_tree(items: Sequence[Mapping[str, Any]]) -> Tree:
    """Two-level section index — the shape corpora-core's index view returns.

    The root is hidden: the caller has already printed the heading.
    """
    tree = Tree("sections", hide_root=True, guide_style="muted")
    for item in items:
        node = tree.add(Text(str(item.get("title") or item.get("ref") or ""), style="accent"))
        for child in item.get("children") or []:
            node.add(Text(str(child.get("title") or child.get("ref") or "")))
        if item.get("truncated"):
            # The index caps children per node; the ellipsis says "there is
            # more" without pretending to know how much.
            node.add(Text("…", style="muted"))
    return tree


def block(renderable: Any, console: Console | None = None) -> None:
    """Print a table or tree that has no heading, with air above it.

    Blocks that *do* have a heading get their space from `heading`; between
    them the output keeps exactly one blank line either way.
    """
    target = console or out
    target.line()
    target.print(renderable)


def command_hint(command: str, console: Console | None = None) -> None:
    """A follow-up command the reader can copy, set off like a code block.

    Guidance, not output — it goes to stderr by default so piping a
    command's real output never picks up the hint. The block background is
    what says "this is a command"; piped and NO_COLOR output degrades to
    the bare command line, still copyable.
    """
    from rich.padding import Padding

    target = console or err
    target.line()
    target.print(Padding(Text(command, style="code"), (0, 2), style="code", expand=False))


@contextmanager
def spinner(message: str) -> Iterator[None]:
    """Spin on a live terminal while a blocking call runs.

    Either way stdout is quarantined for the duration — the backends and
    text-fabric chatter on it, and only a command's real result may reach
    stdout (Rich's Live does the quarantining itself, by reprinting the
    chatter above the spinner).
    """
    if err.is_terminal:
        with err.status(Text(message, style="accent"), spinner="dots", spinner_style=ACCENT):
            yield
    else:
        with redirect_stdout(sys.stderr):
            yield
