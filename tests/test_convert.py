"""`corpora convert` against stand-in corpora-core commands.

The real converters live in `exegia/corpora-core` and are not installed with
this package, so each test points the CLI at a small script through the same
``CORPORA_*_BIN`` variables a user would set. The scripts record their argv
and honour a marker in the source bytes to pick an exit code.
"""

import json
import os
from pathlib import Path

import pytest

from corpora_cli.cli import main
from test_sidecar import CHECKER, CONVERTER

# A core TEI/PDF command: `TOOL SOURCE --output DIR [options]`. It prints a
# JSON summary on stdout, as the real ones do, which must never reach the
# CLI's stdout.
CORE_TOOL = """
import json, os, pathlib, sys
with open(os.environ["FAKE_TOOL_LOG"], "a", encoding="utf-8") as log:
    log.write(json.dumps([pathlib.Path(sys.argv[0]).name, *sys.argv[1:]]) + "\\n")
source = pathlib.Path(sys.argv[1])
output = pathlib.Path(sys.argv[sys.argv.index("--output") + 1])
data = b"" if source.is_dir() else source.read_bytes()
print(json.dumps({"tool": "summary"}))
for marker, code in ((b"usage", 2), (b"gated", 3), (b"failed", 1)):
    if data.startswith(marker):
        if marker == b"gated":
            output.mkdir()
            (output / "conversion-report.md").write_text("gated")
        print("converter said why", file=sys.stderr)
        sys.exit(code)
output.mkdir()
(output / "tf").mkdir()
(output / "tf" / "otype.tf").write_text("node\\t1\\n", encoding="utf-8")
"""

MISSING = "/nonexistent/corpora-core-tool"


def _script(path: Path, body: str) -> Path:
    path.write_text(f"#!/usr/bin/env python3\n{body}", encoding="utf-8")
    path.chmod(0o700)
    return path


def _calls(log: Path) -> list[list[str]]:
    return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]


@pytest.fixture
def core(tmp_path, monkeypatch) -> Path:
    """Install every stand-in core tool and return the argv log path."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "tools.log"
    monkeypatch.setenv("FAKE_TOOL_LOG", str(log))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    monkeypatch.setenv(
        "CORPORA_EPUB_CHECK_BIN", str(_script(bin_dir / "corpora-epub-check", CHECKER))
    )
    monkeypatch.setenv("CORPORA_EPUB_TO_TF_BIN", str(_script(bin_dir / "epub-to-tf", CONVERTER)))
    monkeypatch.setenv("CORPORA_TEI_TO_TF_BIN", str(_script(bin_dir / "tei-to-tf", CORE_TOOL)))
    monkeypatch.setenv("CORPORA_PDF_TO_TF_BIN", str(_script(bin_dir / "pdf-to-tf", CORE_TOOL)))
    monkeypatch.setenv(
        "CORPORA_PDF_EXTRACT_BIN", str(_script(bin_dir / "corpora-pdf-extract", "raise SystemExit"))
    )
    return log


@pytest.fixture
def no_core(tmp_path, monkeypatch) -> None:
    """Make every core tool undiscoverable, whatever the machine has installed."""
    for name in (
        "CORPORA_EPUB_CHECK_BIN",
        "CORPORA_EPUB_TO_TF_BIN",
        "CORPORA_TEI_TO_TF_BIN",
        "CORPORA_PDF_TO_TF_BIN",
        "CORPORA_PDF_EXTRACT_BIN",
    ):
        monkeypatch.setenv(name, MISSING)
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))


class TestEpub:
    def test_runs_the_core_job_pipeline_and_prints_only_the_bundle_path(
        self, tmp_path, core, capsys
    ):
        source = tmp_path / "book.epub"
        source.write_bytes(b"valid EPUB")
        output = tmp_path / "book-tf"

        assert main(["convert", str(source), "-o", str(output)]) == 0

        captured = capsys.readouterr()
        assert captured.out.strip() == str(output)
        assert "validating: Checking the EPUB" in captured.err
        assert (output / "tf" / "otype.tf").is_file()
        assert [call[0] for call in _calls(core)] == ["corpora-epub-check", "epub-to-tf"]

    def test_default_output_is_a_slugified_directory_in_cwd(
        self, tmp_path, core, capsys, monkeypatch
    ):
        source = tmp_path / "My Great Book.epub"
        source.write_bytes(b"valid EPUB")
        monkeypatch.chdir(tmp_path)

        assert main(["convert", str(source)]) == 0

        assert capsys.readouterr().out.strip().endswith("my-great-book-tf")
        assert (tmp_path / "my-great-book-tf").is_dir()

    @pytest.mark.parametrize(
        ("args", "expected"), [([], "8000000"), (["--max-slots", "20000000"], "20000000")]
    )
    def test_passes_the_slot_limit_and_repair_to_the_core_tools(
        self, tmp_path, core, args, expected
    ):
        source = tmp_path / "long.epub"
        source.write_bytes(b"valid EPUB")

        assert main(["convert", str(source), "-o", str(tmp_path / "out"), "--repair", *args]) == 0

        calls = _calls(core)
        for call in calls:
            assert call[call.index("--max-slots") + 1] == expected
        assert "--repair" in calls[-1]

    def test_blocked_epub_is_a_failed_conversion(self, tmp_path, core, capsys):
        source = tmp_path / "broken.epub"
        source.write_bytes(b"invalid EPUB")
        output = tmp_path / "out"

        assert main(["convert", str(source), "-o", str(output)]) == 1

        captured = capsys.readouterr()
        assert captured.out == ""
        assert "EPUB_XML" in captured.err
        assert not output.exists()

    def test_existing_output_is_refused(self, tmp_path, core, capsys):
        source = tmp_path / "book.epub"
        source.write_bytes(b"valid EPUB")
        output = tmp_path / "out"
        output.mkdir()
        (output / "keep.txt").write_text("keep me")

        assert main(["convert", str(source), "-o", str(output)]) == 2

        assert "already exists" in capsys.readouterr().err
        assert (output / "keep.txt").read_text() == "keep me"

    def test_extra_converter_options_are_refused(self, tmp_path, core, capsys):
        source = tmp_path / "book.epub"
        source.write_bytes(b"valid EPUB")

        with pytest.raises(SystemExit) as excinfo:
            main(["convert", str(source), "-o", str(tmp_path / "out"), "--", "--choice", "edited"])

        assert excinfo.value.code == 2
        assert "no extra converter options" in capsys.readouterr().err

    def test_missing_core_tools_exit_2_with_install_guidance(self, tmp_path, no_core, capsys):
        source = tmp_path / "book.epub"
        source.write_bytes(b"valid EPUB")

        assert main(["convert", str(source), "-o", str(tmp_path / "out")]) == 2

        message = capsys.readouterr().err
        assert "not installed" in message
        assert "corpora-core" in message


class TestTei:
    def test_runs_tei_to_tf_and_keeps_its_output_off_stdout(self, tmp_path, core, capsys):
        source = tmp_path / "edition.xml"
        source.write_text("<TEI/>")
        output = tmp_path / "edition-tf"

        assert main(["convert", str(source), "-o", str(output)]) == 0

        captured = capsys.readouterr()
        assert captured.out.strip() == str(output)
        assert '{"tool": "summary"}' in captured.err
        assert _calls(core) == [["tei-to-tf", str(source), "--output", str(output)]]

    def test_forwards_the_slot_limit_and_options_after_a_double_dash(self, tmp_path, core):
        source = tmp_path / "edition.tei"
        source.write_text("<TEI/>")
        output = tmp_path / "out"
        args = ["--max-slots", "5000000", "--", "--choice", "edited", "--notes", "include"]

        assert main(["convert", str(source), "-o", str(output), *args]) == 0

        assert _calls(core)[0][4:] == [
            "--max-slots",
            "5000000",
            "--choice",
            "edited",
            "--notes",
            "include",
        ]

    def test_a_directory_is_converted_as_a_tei_collection(self, tmp_path, core, capsys):
        collection = tmp_path / "Letters 1850"
        collection.mkdir()
        output = tmp_path / "out"

        assert main(["convert", str(collection), "-o", str(output)]) == 0

        assert _calls(core)[0][:2] == ["tei-to-tf", str(collection)]

    def test_a_directory_is_refused_for_other_formats(self, tmp_path, core, capsys):
        with pytest.raises(SystemExit) as excinfo:
            main(["convert", str(tmp_path), "--format", "pdf"])

        assert excinfo.value.code == 2
        assert "only supported for TEI" in capsys.readouterr().err

    @pytest.mark.parametrize(("marker", "expected"), [(b"failed", 1), (b"usage", 2)])
    def test_converter_exit_codes_follow_the_cli_contract(
        self, tmp_path, core, capsys, marker, expected
    ):
        source = tmp_path / "edition.xml"
        source.write_bytes(marker)

        assert main(["convert", str(source), "-o", str(tmp_path / "out")]) == expected

        captured = capsys.readouterr()
        assert captured.out == ""
        assert "converter said why" in captured.err

    def test_existing_output_is_refused_before_the_converter_runs(self, tmp_path, core, capsys):
        source = tmp_path / "edition.xml"
        source.write_text("<TEI/>")
        output = tmp_path / "out"
        output.mkdir()

        with pytest.raises(SystemExit) as excinfo:
            main(["convert", str(source), "-o", str(output)])

        assert excinfo.value.code == 2
        assert "must be a new directory" in capsys.readouterr().err
        assert not core.exists()

    def test_repair_is_epub_only(self, tmp_path, core, capsys):
        source = tmp_path / "edition.xml"
        source.write_text("<TEI/>")

        with pytest.raises(SystemExit) as excinfo:
            main(["convert", str(source), "-o", str(tmp_path / "out"), "--repair"])

        assert excinfo.value.code == 2
        assert "EPUB sources only" in capsys.readouterr().err

    def test_missing_converter_exits_2_with_install_guidance(self, tmp_path, no_core, capsys):
        source = tmp_path / "edition.xml"
        source.write_text("<TEI/>")

        assert main(["convert", str(source), "-o", str(tmp_path / "out")]) == 2

        message = capsys.readouterr().err
        assert "tei-to-tf" in message
        assert "corpora-core" in message


class TestPdf:
    def test_runs_pdf_to_tf_with_the_discovered_extractor(self, tmp_path, core, capsys):
        source = tmp_path / "scan.pdf"
        source.write_bytes(b"%PDF-1.7")
        output = tmp_path / "scan-tf"

        assert main(["convert", str(source), "-o", str(output), "--", "--languages", "eng"]) == 0

        assert capsys.readouterr().out.strip() == str(output)
        extractor = os.environ["CORPORA_PDF_EXTRACT_BIN"]
        assert _calls(core) == [
            [
                "pdf-to-tf",
                str(source),
                "--output",
                str(output),
                "--extractor",
                str(Path(extractor).resolve()),
                "--languages",
                "eng",
            ]
        ]

    def test_a_caller_supplied_extractor_is_not_overridden(self, tmp_path, core, monkeypatch):
        monkeypatch.setenv("CORPORA_PDF_EXTRACT_BIN", MISSING)
        source = tmp_path / "scan.pdf"
        source.write_bytes(b"%PDF-1.7")
        args = ["--", "--extractor", "/opt/core/corpora-pdf-extract"]

        assert main(["convert", str(source), "-o", str(tmp_path / "out"), *args]) == 0

        assert _calls(core)[0][4:] == ["--extractor", "/opt/core/corpora-pdf-extract"]

    def test_a_gated_pdf_fails_and_keeps_the_converter_report(self, tmp_path, core, capsys):
        source = tmp_path / "scan.pdf"
        source.write_bytes(b"gated")
        output = tmp_path / "out"

        assert main(["convert", str(source), "-o", str(output)]) == 1

        captured = capsys.readouterr()
        assert captured.out == ""
        assert "below the conversion threshold" in captured.err
        assert str(output) in captured.err
        assert (output / "conversion-report.md").is_file()

    def test_slot_limit_is_refused(self, tmp_path, core, capsys):
        source = tmp_path / "scan.pdf"
        source.write_bytes(b"%PDF-1.7")

        with pytest.raises(SystemExit) as excinfo:
            main(["convert", str(source), "-o", str(tmp_path / "out"), "--max-slots", "10"])

        assert excinfo.value.code == 2
        assert "EPUB and TEI sources only" in capsys.readouterr().err

    def test_missing_extractor_exits_2_with_install_guidance(
        self, tmp_path, core, monkeypatch, capsys
    ):
        monkeypatch.setenv("CORPORA_PDF_EXTRACT_BIN", MISSING)
        source = tmp_path / "scan.pdf"
        source.write_bytes(b"%PDF-1.7")

        assert main(["convert", str(source), "-o", str(tmp_path / "out")]) == 2

        assert "corpora-pdf-extract" in capsys.readouterr().err
        assert not core.exists()
