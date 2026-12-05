"""Validation and Context-Fabric read views through ``corpora-core``.

Both come from core's ``corpus-validate`` package, which this package does not
bundle:

- **Validation** runs its documented JSON command, ``corpora-validate``
  (``CORPORA_VALIDATE_BIN``, then ``PATH``).
- **Read views** (index, sections, content, node, versions, manifest) are a
  Python API in that package, ``corpus_validate.read_archive``, with no
  command of its own yet. They run in a short worker under the interpreter
  that owns ``corpora-validate``: ``CORPORA_CORE_PYTHON`` when set, otherwise
  the interpreter named on the command's first line.

Core reads archives, not directories. A Text-Fabric bundle directory (what
``corpora convert`` writes) is staged as a ZIP of its ``.tf`` files first, so
a freshly converted bundle can be validated and browsed without packaging it.
"""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from corpora_cli.epub_runtime import _executable

VIEWS = ("manifest", "index", "sections", "content", "node", "versions")

# Runs inside core's interpreter. Loader chatter is kept off stdout so the
# only stdout line is the JSON result; a refused read is exit 2 with a JSON
# error, anything unexpected is exit 1.
_READ_WORKER = """
import contextlib, json, pathlib, sys
path, view, params = sys.argv[1], sys.argv[2], json.loads(sys.argv[3])
try:
    from corpus_validate import read_archive
except ImportError as error:
    print(json.dumps({"error": f"corpus_validate is not importable: {error}", "code": "no_core"}))
    raise SystemExit(2)
try:
    with contextlib.redirect_stdout(sys.stderr):
        result = read_archive(pathlib.Path(path).read_bytes(), view, **params)
except (ValueError, KeyError, OSError) as error:
    code = getattr(error, "code", type(error).__name__)
    print(json.dumps({"error": str(error), "code": str(code)}))
    raise SystemExit(2)
print(json.dumps(result, ensure_ascii=False))
"""


class CoreUnavailableError(Exception):
    """A corpora-core tool this operation needs is not installed."""


class CoreRequestError(Exception):
    """Core refused the request (unsupported format, size limit, bad view)."""

    def __init__(self, message: str, code: str = "") -> None:
        super().__init__(message)
        self.code = code


class CoreFailureError(Exception):
    """Core ran but did not produce a usable answer."""


@dataclass(frozen=True)
class Staged:
    """An archive core can read, and the public name to report for it."""

    path: Path
    name: str


def discover_validator() -> Path | None:
    """Return core's ``corpora-validate`` command when it can run."""
    return _executable("CORPORA_VALIDATE_BIN", "corpora-validate")


def _shebang_interpreter(script: Path) -> Path | None:
    try:
        with script.open("rb") as handle:
            first = handle.readline(4096)
    except OSError:
        return None
    if not first.startswith(b"#!"):
        return None
    parts = first[2:].decode("utf-8", errors="replace").split()
    if not parts or Path(parts[0]).name in {"sh", "bash", "zsh", "env"}:
        return None
    candidate = Path(parts[0])
    return candidate if candidate.is_file() and os.access(candidate, os.X_OK) else None


def discover_core_python() -> Path | None:
    """Return an interpreter that can import core's ``corpus_validate``."""
    configured = _executable("CORPORA_CORE_PYTHON", "")
    if configured is not None:
        return configured
    if os.environ.get("CORPORA_CORE_PYTHON"):
        return None
    validator = discover_validator()
    return _shebang_interpreter(validator) if validator is not None else None


def locate_tf_dir(root: Path) -> Path | None:
    """Find the directory holding ``otype.tf`` at or below `root`."""
    if (root / "otype.tf").is_file():
        return root
    hits = sorted(root.rglob("otype.tf"), key=lambda path: len(path.parts))
    return hits[0].parent if hits else None


@contextmanager
def staged(target: Path) -> Iterator[Staged]:
    """Yield an archive for `target`: itself, or a ZIP of a bundle's ``.tf`` files."""
    if target.is_file():
        yield Staged(path=target, name=target.name)
        return
    tf_dir = locate_tf_dir(target)
    if tf_dir is None:
        raise CoreRequestError(
            f"no otype.tf found under {target} — not a Text-Fabric bundle.", "not_text_fabric"
        )
    name = f"{target.resolve().name or 'corpus'}.zip"
    with tempfile.TemporaryDirectory(prefix="corpora-stage-") as tmp:
        archive_path = Path(tmp) / name
        with zipfile.ZipFile(archive_path, "w", zipfile.ZIP_DEFLATED) as archive:
            for member in sorted(tf_dir.glob("*.tf")):
                archive.write(member, member.name)
        yield Staged(path=archive_path, name=name)


def _last_json(text: str) -> dict[str, Any] | None:
    for line in reversed(text.splitlines()):
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            value = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict):
            return value
    return None


def _run(argv: list[str | Path], label: str) -> dict[str, Any]:
    completed = subprocess.run(  # noqa: S603 - argv is built from resolved paths
        [str(part) for part in argv],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    payload = _last_json(completed.stdout)
    if completed.returncode == 0 and payload is not None:
        return payload
    if completed.returncode == 2 and payload is not None and "error" in payload:
        raise CoreRequestError(str(payload["error"]), str(payload.get("code", "")))
    detail = (completed.stderr or completed.stdout).strip().splitlines()
    tail = f": {detail[-1]}" if detail else ""
    raise CoreFailureError(f"{label} exited with status {completed.returncode}{tail}")


def validate(target: Path) -> dict[str, Any]:
    """Validate an archive or bundle directory with core and return its verdict."""
    validator = discover_validator()
    if validator is None:
        raise CoreUnavailableError("The validation tool (corpora-validate) is not installed.")
    with staged(target) as archive:
        return _run([validator, archive.path, "--name", archive.name], "corpora-validate")


def read(target: Path, view: str, **params: Any) -> dict[str, Any]:
    """Read one Context-Fabric view of an archive or bundle directory."""
    if view not in VIEWS:
        raise CoreRequestError(f"Unsupported corpus view: {view}", "unsupported_view")
    python = discover_core_python()
    if python is None:
        raise CoreUnavailableError(
            "The corpora-core reader is not available: install corpora-validate, "
            "or set CORPORA_CORE_PYTHON to the interpreter of its environment."
        )
    cleaned = {key: value for key, value in params.items() if value is not None}
    with staged(target) as archive:
        return _run(
            [python, "-c", _READ_WORKER, archive.path, view, json.dumps(cleaned)],
            "the corpora-core reader",
        )
