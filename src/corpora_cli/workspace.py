"""Launchers for the terminal app (NSH) and the Rex pane scripts.

Neither tool is bundled or required: `corpora tui` needs ``nsh`` and
`corpora rex` needs ``rex`` and a Rex session, and each says so with exit 2
when it is missing. The app and the scripts themselves ship in this package
(`corpora_cli/tui`, `corpora_cli/rex`).
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from importlib import metadata
from pathlib import Path

from corpora_cli.epub_runtime import _executable

PACKAGE_DIR = Path(__file__).resolve().parent
TUI_SOURCE = PACKAGE_DIR / "tui"
REX_SCRIPTS = PACKAGE_DIR / "rex"

# Variables a Rex pane does not inherit from this process (it starts from the
# Rex server's environment), so they are passed on the command line.
_FORWARDED_PREFIX = "CORPORA_"


class ToolMissingError(Exception):
    """An optional tool this command drives is not installed or not usable."""


def corpora_command() -> Path:
    """Return the `corpora` executable this process was started as."""
    candidate = Path(sys.argv[0])
    if candidate.name == "corpora" and candidate.is_file():
        return candidate.resolve()
    beside = Path(sys.executable).parent / "corpora"
    if beside.is_file():
        return beside
    found = shutil.which("corpora")
    if found:
        return Path(found)
    raise ToolMissingError("the corpora command is not on PATH.")


def _version() -> str:
    try:
        return metadata.version("corpora-cli")
    except metadata.PackageNotFoundError:
        return "dev"


def tui_workdir() -> Path:
    """Return the directory the app runs from, outside the installed package.

    NSH writes its build state (``.nsh/``) beside the app, and an installed
    package directory may be read-only, so the app's sources are copied to a
    per-version cache directory first.
    """
    base = os.environ.get("CORPORA_TUI_DIR")
    if base:
        return Path(base).expanduser()
    cache = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    return cache / "corpora" / f"tui-{_version()}"


def stage_tui(target: Path | None = None) -> Path:
    """Copy the app's sources into its working directory and return it."""
    target = target or tui_workdir()
    target.mkdir(parents=True, exist_ok=True)
    shutil.copytree(
        TUI_SOURCE,
        target,
        dirs_exist_ok=True,
        ignore=shutil.ignore_patterns(".nsh", "__pycache__", "node_modules"),
    )
    return target


def tui_argv(app_dir: Path) -> list[str]:
    nsh = _executable("CORPORA_NSH_BIN", "nsh")
    if nsh is None:
        raise ToolMissingError(
            "the terminal app needs NSH (https://nsh.dev): install it and put `nsh` on "
            "PATH, or set CORPORA_NSH_BIN."
        )
    return [str(nsh), "run", str(app_dir / "App.tsx"), "--target", "tui"]


def tui_environment() -> dict[str, str]:
    """The app's environment: this `corpora` first on PATH, and where it was started."""
    env = dict(os.environ)
    env["PATH"] = f"{corpora_command().parent}{os.pathsep}{env.get('PATH', '')}"
    env["CORPORA_TUI_CWD"] = str(Path.cwd())
    return env


def run_tui() -> int:
    """Run the terminal app in this terminal and return its exit status."""
    argv = tui_argv(stage_tui())
    return subprocess.call(argv, env=tui_environment())  # noqa: S603 - resolved paths


def _rex() -> Path:
    rex = _executable("CORPORA_REX_BIN", "rex")
    if rex is None:
        raise ToolMissingError(
            "this command drives Rex (https://www.superlogical.com/rex): `rex` is not on PATH."
        )
    if not (os.environ.get("REX_BLOCK") or os.environ.get("REX_SESSION")):
        raise ToolMissingError(
            "not inside a Rex session: run this from a Rex terminal, or set REX_SESSION."
        )
    return rex


def _forwarded_environment() -> list[str]:
    return [
        f"{name}={value}"
        for name, value in sorted(os.environ.items())
        if name.startswith(_FORWARDED_PREFIX) and value
    ]


def pane_argv(arguments: list[str]) -> list[str]:
    """The command a Rex pane runs for ``corpora <arguments>``."""
    forwarded = _forwarded_environment()
    command = [str(corpora_command()), *arguments]
    return ["/usr/bin/env", *forwarded, *command] if forwarded else command


def _rex_do(script: str, arguments: dict[str, object]) -> int:
    rex = _rex()
    argv = [str(rex), "do", str(REX_SCRIPTS / script), "--args", json.dumps(arguments)]
    # The script prints one JSON object; it is this command's stdout.
    return subprocess.call(argv)  # noqa: S603 - resolved paths


def run_in_pane(
    arguments: list[str],
    *,
    where: str = "below",
    label: str | None = None,
    wait: bool = True,
    timeout: float | None = None,
    cwd: Path | None = None,
) -> int:
    """Run ``corpora <arguments>`` in a new Rex pane; return its exit status."""
    payload: dict[str, object] = {
        "argv": pane_argv(arguments),
        "where": where,
        "label": label or f"corpora {arguments[0]}",
        "cwd": str(cwd or Path.cwd()),
        "wait": wait,
    }
    if timeout is not None:
        payload["timeout"] = timeout
    return _rex_do("run.lua", payload)


def open_workspace(cwd: Path | None = None) -> int:
    """Open a Rex tab with the terminal app beside a shell."""
    return _rex_do(
        "workspace.lua",
        {"tui": pane_argv(["tui"]), "cwd": str(cwd or Path.cwd())},
    )
