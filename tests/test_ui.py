"""Tests for the Rich presentation layer (`corpora_cli.ui`).

Worth pinning down here: Typer's rich help stays plain text (no ANSI) in
non-terminal output, and corpus data in tables is never read as markup.
"""

import io

from rich.console import Console

from corpora_cli import cli, ui


def _console() -> tuple[Console, io.StringIO]:
    """A console that renders like a terminal but into a buffer."""
    buffer = io.StringIO()
    return (
        Console(
            file=buffer,
            force_terminal=True,
            width=100,
            highlight=False,
            soft_wrap=True,
            theme=ui.THEME,
        ),
        buffer,
    )


class TestHelp:
    def test_help_lists_every_command_without_ansi_when_piped(self, capsys, monkeypatch):
        # Typer force-enables terminal colour on CI (GITHUB_ACTIONS et al.,
        # baked into rich_utils.FORCE_TERMINAL at import); this test is
        # about the *piped* contract, so pin the constant to a plain pipe.
        from typer import rich_utils

        monkeypatch.setattr(rich_utils, "FORCE_TERMINAL", False, raising=False)
        assert cli.main(["--help"]) == 0
        rendered = capsys.readouterr().out
        # The scripting contract: no ANSI leaks into non-terminal output.
        assert "\x1b" not in rendered
        for command in ("convert", "validate", "show", "schema", "reconcile", "tui"):
            assert command in rendered

    def test_bare_overview_lands_on_stderr(self, capsys):
        # A bare `corpora` is bad usage: overview on stderr, exit 2 — stdout
        # stays clean for scripts.
        assert cli.main([]) == 2
        captured = capsys.readouterr()
        assert captured.out == ""
        assert "convert" in captured.err

    def test_typer_palette_is_applied(self):
        from typer import rich_utils

        ui.style_typer_help()
        assert ui.ACCENT in rich_utils.STYLE_OPTION
        assert ui.ACCENT in rich_utils.STYLE_USAGE


class TestTables:
    def test_cell_contents_are_not_read_as_markup(self):
        console, buffer = _console()
        console.print(ui.passage_table(["[bold]not markup[/bold]"]))
        assert "[bold]not markup[/bold]" in buffer.getvalue()

    def test_key_value_table_renders_every_pair(self):
        console, buffer = _console()
        console.print(ui.key_value_table({"name": "Moby Dick"}, key_header="f", value_header="v"))
        output = buffer.getvalue()
        assert "name" in output
        assert "Moby Dick" in output
