"""Tests for the ``corpora`` terminal CLI (`corpora_cli.cli`).

Request validation, format inference and exit codes, exercised through
`main()` with argv lists, never a subprocess. The conversion paths are in
`tests/test_convert.py`; validation and the Context-Fabric read views are in
`tests/test_core_archive.py`. Both use stand-in corpora-core commands.
"""

import sys

import pytest

from corpora_cli import cli


def _usage_error(excinfo, capsys) -> str:
    """Unpack a usage error: exit 2, message on stderr (`ui.fail`)."""
    assert excinfo.value.code == 2
    return capsys.readouterr().err


def _write_sample(path):
    path.write_text(
        "Sample Title\n\n"
        "Chapter 1\n\n"
        "Hello world this is a paragraph of test content for the cli.\n\n"
        "Another paragraph with more words to convert into an archive.\n"
    )
    return path


class TestConvertRequests:
    def test_rejects_retired_native_backend_option(self, tmp_path, capsys):
        source = tmp_path / "sample.epub"
        source.write_bytes(b"valid EPUB")

        with pytest.raises(SystemExit) as excinfo:
            cli.main(["convert", str(source), "--backend", "native-experimental"])

        assert excinfo.value.code == 2
        assert "No such option: --backend" in capsys.readouterr().err

    @pytest.mark.parametrize("option", ["--name", "--category", "--force"])
    def test_rejects_the_retired_corpus_options(self, tmp_path, capsys, option):
        source = tmp_path / "sample.epub"
        source.write_bytes(b"valid EPUB")

        with pytest.raises(SystemExit) as excinfo:
            cli.main(["convert", str(source), option, "book"])

        assert excinfo.value.code == 2
        assert f"No such option: {option}" in capsys.readouterr().err

    def test_missing_source_errors(self, tmp_path, capsys):
        with pytest.raises(SystemExit) as excinfo:
            cli.main(["convert", str(tmp_path / "nope.epub")])
        assert "not found" in _usage_error(excinfo, capsys)

    @pytest.mark.parametrize("filename", ["notes.txt", "notes.md", "page.html", "dataset.zip"])
    def test_retired_formats_are_refused(self, tmp_path, capsys, filename):
        source = tmp_path / filename
        source.write_bytes(b"content")

        with pytest.raises(SystemExit) as excinfo:
            cli.main(["convert", str(source)])
        message = _usage_error(excinfo, capsys)
        assert "no longer a supported source" in message
        assert "EPUB, TEI and PDF" in message

    def test_retired_format_names_are_not_accepted(self, tmp_path, capsys):
        source = tmp_path / "dataset.zip"
        source.write_bytes(b"content")

        with pytest.raises(SystemExit) as excinfo:
            cli.main(["convert", str(source), "--format", "tf_zip"])
        assert excinfo.value.code == 2
        assert "tf_zip" in capsys.readouterr().err

    def test_unknown_extension_requires_format(self, tmp_path, capsys):
        weird = tmp_path / "book.docx"
        weird.write_bytes(b"whatever")

        with pytest.raises(SystemExit) as excinfo:
            cli.main(["convert", str(weird)])
        assert "--format" in _usage_error(excinfo, capsys)


class TestFormatInference:
    @pytest.mark.parametrize(
        ("filename", "expected"),
        [
            ("book.epub", "epub"),
            ("BOOK.EPUB", "epub"),
            ("work.tei", "tei"),
            ("data.xml", "tei"),
            ("scan.pdf", "pdf"),
        ],
    )
    def test_extension_mapping(self, tmp_path, filename, expected):
        source = tmp_path / filename
        source.write_text("x")
        assert cli._infer_format(source, None).value == expected

    def test_declared_format_wins(self, tmp_path):
        source = tmp_path / "edition.txt"
        source.write_text("x")
        assert cli._infer_format(source, "tei").value == "tei"

    def test_a_directory_is_a_tei_collection(self, tmp_path):
        assert cli._infer_format(tmp_path, None).value == "tei"


class TestRetiredCommands:
    def test_library_is_gone_with_corpora_py(self, capsys):
        with pytest.raises(SystemExit) as excinfo:
            cli.main(["library", "list"])
        assert excinfo.value.code == 2
        assert "No such command" in capsys.readouterr().err


class TestUnexpectedFailures:
    def test_main_installs_the_rich_traceback_handler(self):
        # Anything the CLI does not handle itself should reach the user as a
        # Rich traceback rather than the bare Python one.
        original = sys.excepthook
        try:
            cli.main([])
            assert sys.excepthook is not original
            assert sys.excepthook.__module__ == "rich.traceback"
        finally:
            sys.excepthook = original

    def test_ctrl_c_exits_130_without_a_traceback(self, tmp_path, monkeypatch, capsys):
        corpus = tmp_path / "sample.zip"
        corpus.write_bytes(b"zip")

        def interrupt(_archive):
            raise KeyboardInterrupt

        monkeypatch.setattr(cli.core_archive, "validate", interrupt)

        assert cli.main(["validate", str(corpus)]) == 130
        captured = capsys.readouterr()
        assert "interrupted." in captured.err
        assert "Traceback" not in captured.err


class TestBareInvocation:
    def test_bare_corpora_prints_help(self, capsys):
        # Bare `corpora` prints the overview and exits 2 like any other
        # bad usage.
        assert cli.main([]) == 2
        assert "convert" in capsys.readouterr().err
