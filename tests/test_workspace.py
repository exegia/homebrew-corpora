"""`corpora tui` and `corpora rex`: launching the optional NSH app and Rex scripts.

NSH and Rex are stand-in scripts that record how they were called, so the
tests pin the launch contract (arguments, environment, exit codes) without
either tool installed.
"""

import json
import os
from pathlib import Path

import pytest

from corpora_cli import cli, workspace

RECORDER = """#!/bin/sh
{
  printf 'argv:'; for a in "$@"; do printf '\\t%s' "$a"; done; printf '\\n'
  printf 'cwd_env:%s\\n' "$CORPORA_TUI_CWD"
  printf 'path_head:%s\\n' "${PATH%%:*}"
} > "$FAKE_TOOL_LOG"
exit "${FAKE_TOOL_EXIT:-0}"
"""


def _tool(path: Path) -> Path:
    path.write_text(RECORDER, encoding="utf-8")
    path.chmod(0o700)
    return path


def _log(path: Path) -> dict[str, str]:
    return dict(line.split(":", 1) for line in path.read_text().splitlines())


@pytest.fixture
def log(tmp_path, monkeypatch) -> Path:
    path = tmp_path / "tool.log"
    monkeypatch.setenv("FAKE_TOOL_LOG", str(path))
    for name in [n for n in os.environ if n.startswith(("CORPORA_", "REX_"))]:
        monkeypatch.delenv(name)
    return path


class TestTui:
    def test_runs_the_staged_app_on_the_terminal_target(self, log, tmp_path, monkeypatch):
        monkeypatch.setenv("CORPORA_NSH_BIN", str(_tool(tmp_path / "nsh")))
        monkeypatch.setenv("CORPORA_TUI_DIR", str(tmp_path / "app"))
        monkeypatch.chdir(tmp_path)

        assert cli.main(["tui"]) == 0

        recorded = _log(log)
        entry = tmp_path / "app" / "App.tsx"
        assert recorded["argv"].split("\t")[1:] == ["run", str(entry), "--target", "tui"]
        # The app's sources are copied out of the package, without build state.
        assert entry.is_file()
        assert (tmp_path / "app" / "nsh.json").is_file()
        assert (tmp_path / "app" / "src" / "commands.ts").is_file()
        assert not (tmp_path / "app" / ".nsh").exists()
        # It is told where it was started, and finds this corpora first.
        assert Path(recorded["cwd_env"]).resolve() == tmp_path.resolve()
        assert recorded["path_head"] == str(workspace.corpora_command().parent)

    def test_the_apps_exit_status_is_the_commands(self, log, tmp_path, monkeypatch):
        monkeypatch.setenv("CORPORA_NSH_BIN", str(_tool(tmp_path / "nsh")))
        monkeypatch.setenv("CORPORA_TUI_DIR", str(tmp_path / "app"))
        monkeypatch.setenv("FAKE_TOOL_EXIT", "3")

        assert cli.main(["tui"]) == 3

    def test_without_nsh_it_exits_2_and_says_what_to_install(self, log, monkeypatch, capsys):
        monkeypatch.setenv("CORPORA_NSH_BIN", "/nonexistent/nsh")

        assert cli.main(["tui"]) == 2

        assert "nsh.dev" in capsys.readouterr().err

    def test_the_app_may_only_run_corpora(self):
        manifest = json.loads((workspace.TUI_SOURCE / "nsh.json").read_text())

        assert manifest["capabilities"]["process"]["execute"] == ["corpora"]


class TestRex:
    @pytest.fixture
    def rex(self, log, tmp_path, monkeypatch) -> Path:
        monkeypatch.setenv("CORPORA_REX_BIN", str(_tool(tmp_path / "rex")))
        monkeypatch.setenv("REX_BLOCK", "block:test")
        monkeypatch.chdir(tmp_path)
        return log

    def _args(self, log: Path) -> tuple[list[str], dict]:
        argv = _log(log)["argv"].split("\t")[1:]
        assert argv[0] == "do"
        assert argv[2] == "--args"
        return argv, json.loads(argv[3])

    def test_run_hands_the_command_to_the_run_script(self, rex, tmp_path):
        assert cli.main(["rex", "run", "--where", "right", "validate", "book-tf", "--json"]) == 0

        argv, payload = self._args(rex)
        assert argv[1] == str(workspace.REX_SCRIPTS / "run.lua")
        command = [str(workspace.corpora_command()), "validate", "book-tf", "--json"]
        assert payload["argv"][-4:] == command
        assert payload["where"] == "right"
        assert payload["wait"] is True
        assert payload["label"] == "corpora validate"
        assert Path(payload["cwd"]).resolve() == tmp_path.resolve()

    def test_core_tool_variables_travel_with_the_pane_command(self, rex, monkeypatch):
        # A pane starts from the Rex server's environment, not this one.
        monkeypatch.setenv("CORPORA_VALIDATE_BIN", "/opt/core/corpora-validate")

        assert cli.main(["rex", "run", "--no-wait", "validate", "book-tf"]) == 0

        _, payload = self._args(rex)
        assert payload["wait"] is False
        assert payload["argv"][0] == "/usr/bin/env"
        assert "CORPORA_VALIDATE_BIN=/opt/core/corpora-validate" in payload["argv"]
        assert payload["argv"][-2:] == ["validate", "book-tf"]

    def test_the_panes_exit_status_is_the_commands(self, rex, monkeypatch):
        monkeypatch.setenv("FAKE_TOOL_EXIT", "1")

        assert cli.main(["rex", "run", "validate", "book-tf"]) == 1

    def test_workspace_opens_the_terminal_app_beside_a_shell(self, rex):
        assert cli.main(["rex", "workspace"]) == 0

        argv, payload = self._args(rex)
        assert argv[1] == str(workspace.REX_SCRIPTS / "workspace.lua")
        assert payload["tui"][-1] == "tui"

    def test_outside_a_rex_session_it_exits_2(self, rex, monkeypatch, capsys):
        monkeypatch.delenv("REX_BLOCK")

        assert cli.main(["rex", "run", "validate", "book-tf"]) == 2

        assert "Rex session" in capsys.readouterr().err

    def test_without_rex_it_exits_2(self, rex, monkeypatch, capsys):
        monkeypatch.setenv("CORPORA_REX_BIN", "/nonexistent/rex")

        assert cli.main(["rex", "workspace"]) == 2

        assert "rex" in capsys.readouterr().err

    def test_scripts_prints_where_the_lua_files_are(self, capsys):
        assert cli.main(["rex", "scripts"]) == 0

        directory = Path(capsys.readouterr().out.strip())
        for script in ("run.lua", "workspace.lua", "actions.lua"):
            assert (directory / script).is_file()
