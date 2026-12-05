"""Discovery and execution for the ``corpora-core`` TEI and PDF converters.

EPUB jobs go through `corpora_cli.sidecar` (staging, reservation, atomic
publish). TEI and PDF have no job protocol yet, so `corpora convert` runs the
core command directly and relays what it prints. Like the EPUB tools, these
executables are separate from this package: each is looked up through its
``CORPORA_*_BIN`` variable first, then on ``PATH``.
"""

from __future__ import annotations

import signal
import subprocess
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from corpora_cli.epub_runtime import _executable

# Seconds a converter gets to stop after an interrupt before it is escalated.
_INTERRUPT_GRACE = 10.0
_TERMINATE_GRACE = 5.0


@dataclass(frozen=True)
class PdfRuntime:
    converter: Path
    # None means the caller names the extractor itself (`--extractor`).
    extractor: Path | None


def discover_tei_converter() -> Path | None:
    """Return the core ``tei-to-tf`` command when it can run."""
    return _executable("CORPORA_TEI_TO_TF_BIN", "tei-to-tf")


def discover_doc4cf() -> Path | None:
    """Resolve the separately installed, isolated Doc4CF worker."""
    return _executable("CORPORA_DOC4CF_BIN", "corpora-doc4cf")


def discover_pdf_runtime(*, extractor_supplied: bool = False) -> PdfRuntime | None:
    """Return the core PDF tools only when the conversion can actually start.

    ``pdf-to-tf`` needs the Rust ``corpora-pdf-extract`` binary. Unless the
    caller passes its own ``--extractor``, both must be discoverable.
    """
    converter = _executable("CORPORA_PDF_TO_TF_BIN", "pdf-to-tf")
    if converter is None:
        return None
    if extractor_supplied:
        return PdfRuntime(converter=converter, extractor=None)
    extractor = _executable("CORPORA_PDF_EXTRACT_BIN", "corpora-pdf-extract")
    if extractor is None:
        return None
    return PdfRuntime(converter=converter, extractor=extractor)


def _stop(process: subprocess.Popen[str]) -> None:
    """Stop an interrupted converter: SIGINT, then SIGTERM, then SIGKILL."""
    for send, grace in (
        (lambda: process.send_signal(signal.SIGINT), _INTERRUPT_GRACE),
        (process.terminate, _TERMINATE_GRACE),
    ):
        if process.poll() is not None:
            return
        send()
        try:
            process.wait(timeout=grace)
            return
        except subprocess.TimeoutExpired:
            continue
    process.kill()
    process.wait()


def run_converter(argv: Sequence[str | Path], on_line: Callable[[str], None]) -> int:
    """Run a core converter, relay each output line, and return its exit code.

    The converter's stdout and stderr are merged and handed to `on_line`, so
    nothing it prints can reach this process's stdout (the scripting contract:
    the only stdout of ``corpora convert`` is the result path). An interrupt
    stops the converter before `KeyboardInterrupt` propagates.
    """
    process = subprocess.Popen(  # noqa: S603 - argv is built from resolved paths
        [str(part) for part in argv],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert process.stdout is not None
    try:
        for line in process.stdout:
            on_line(line.rstrip("\n"))
        return process.wait()
    except KeyboardInterrupt:
        _stop(process)
        raise
    finally:
        process.stdout.close()
