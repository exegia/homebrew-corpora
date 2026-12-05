"""`corpora validate` and `corpora show` against stand-in corpora-core tools.

Core's ``corpus-validate`` package is not installed with this CLI. The tests
supply a ``corpora-validate`` script and an interpreter wrapper whose
``corpus_validate`` module records what it was asked, so they pin the boundary
(what is staged, which view is requested, how results and refusals map onto
output and exit codes) without loading Text-Fabric.
"""

import json
import sys
import zipfile
from pathlib import Path

import pytest

from corpora_cli import cli, core_archive

VALIDATOR = """
import json, pathlib, sys, zipfile
path, name = pathlib.Path(sys.argv[1]), sys.argv[sys.argv.index("--name") + 1]
data = path.read_bytes()
if data.startswith(b"too-large"):
    print(json.dumps({"error": "Archive exceeds 3000000 bytes", "code": "archive_too_large"}))
    sys.exit(2)
if data.startswith(b"crash"):
    print("Traceback: loader exploded", file=sys.stderr)
    sys.exit(1)
members = sorted(zipfile.ZipFile(path).namelist())
valid = "otype.tf" in members
print("loader chatter that is not JSON")
print(json.dumps({
    "valid": valid, "path": name, "corpus": name.rsplit(".", 1)[0],
    "checks": {"text_fabric_load": valid, "shipped_cfm_load": None},
    "reasons": [] if valid else ["No otype.tf in archive"],
    "stats": {"max_slot": 3}, "members": members,
}))
"""

FAKE_CORE = """
import io, zipfile
class ArchiveReadNotFound(ValueError):
    code = "not_found"
def read_archive(data, view, **params):
    print("text-fabric chatter on stdout")
    members = sorted(zipfile.ZipFile(io.BytesIO(data)).namelist())
    if view == "node" and params["node"] == 999:
        raise ArchiveReadNotFound("No such node")
    if view == "index":
        return {
            "toc": None,
            "sections": {"levels": ["chapter"], "items": [
                {"title": "Chapter 1", "ref": "ch 1",
                 "children": [{"title": "1:1", "ref": "ch 1 1"}]},
            ]},
            "node_types": [{"type": "word", "count": 3, "avg_slots": 1.0, "is_slot": True}],
            "members": members,
        }
    if view == "sections":
        return {"parent": params.get("parent"), "params": params, "total": 9, "items": [
            {"title": "1:1", "ref": "ch 1 1", "otype": "verse", "child_count": 0, "words": 7}]}
    if view == "versions":
        return {"versions": [{"id": "packaged", "label": "v1.0", "title": "Converted",
                              "at": "", "current": True}]}
    if view == "content":
        return {"ref": params.get("ref"), "params": params, "total": 7,
                "passages": [{"node": 4, "ref": "ch 1 1", "text": "In the beginning"}]}
    return {"node": params["node"], "otype": "word", "first_slot": 1, "last_slot": 1,
            "section_ref": "ch 1 1", "text": "In", "features": {"lemma": "in"},
            "context": [{"node": 9, "otype": "chapter", "ref": "ch 1"}]}
"""


def _script(path: Path, body: str, interpreter: str = "/usr/bin/env python3") -> Path:
    path.write_text(f"#!{interpreter}\n{body}", encoding="utf-8")
    path.chmod(0o700)
    return path


@pytest.fixture
def core(tmp_path, monkeypatch) -> Path:
    """Install a stand-in validator and core interpreter; return the tool dir."""
    tools = tmp_path / "core"
    (tools / "site" / "corpus_validate").mkdir(parents=True)
    (tools / "site" / "corpus_validate" / "__init__.py").write_text(FAKE_CORE, encoding="utf-8")
    monkeypatch.setenv("CORPORA_VALIDATE_BIN", str(_script(tools / "corpora-validate", VALIDATOR)))
    python = _script(
        tools / "core-python",
        f'PYTHONPATH="{tools / "site"}" exec "{sys.executable}" "$@"\n',
        interpreter="/bin/sh",
    )
    monkeypatch.setenv("CORPORA_CORE_PYTHON", str(python))
    return tools


@pytest.fixture
def bundle(tmp_path) -> Path:
    """A converter-shaped bundle: manifest.json beside a tf directory."""
    root = tmp_path / "book-tf"
    (root / "tf" / ".cfr").mkdir(parents=True)
    (root / "tf" / "otype.tf").write_text("@node\n", encoding="utf-8")
    (root / "tf" / "text.tf").write_text("@node\n", encoding="utf-8")
    (root / "tf" / ".cfr" / "cache.bin").write_bytes(b"runtime cache")
    (root / "manifest.json").write_text(
        json.dumps({"format": "corpora-epub-to-tf/2", "source": {"sha256": "abc"}}),
        encoding="utf-8",
    )
    return root


class TestValidate:
    def test_a_bundle_directory_is_staged_as_a_zip_of_its_tf_files(self, core, bundle, capsys):
        assert cli.main(["validate", str(bundle), "--json"]) == 0

        result = json.loads(capsys.readouterr().out)
        assert result["valid"] is True
        assert result["path"] == "book-tf.zip"
        # Only the .tf files: no runtime cache, no manifest.
        assert result["members"] == ["otype.tf", "text.tf"]

    def test_renders_the_verdict_and_checks_on_stderr(self, core, bundle, capsys):
        assert cli.main(["validate", str(bundle)]) == 0

        captured = capsys.readouterr()
        assert captured.out == ""
        assert "Validation: valid" in captured.err
        assert "text_fabric_load" in captured.err

    def test_an_archive_is_passed_to_core_as_it_is(self, core, tmp_path, capsys):
        archive = tmp_path / "plain.zip"
        with zipfile.ZipFile(archive, "w") as zf:
            zf.writestr("readme.txt", "not a corpus")

        assert cli.main(["validate", str(archive)]) == 1

        captured = capsys.readouterr()
        assert "INVALID" in captured.err
        assert "No otype.tf in archive" in captured.err

    def test_a_refusal_from_core_is_exit_2_and_one_json_error(self, core, tmp_path, capsys):
        archive = tmp_path / "huge.corpus"
        archive.write_bytes(b"too-large")

        assert cli.main(["validate", str(archive), "--json"]) == 2

        captured = capsys.readouterr()
        assert json.loads(captured.out) == {
            "error": "Archive exceeds 3000000 bytes",
            "code": "archive_too_large",
        }
        assert "Archive exceeds" in captured.err

    def test_a_crashed_validator_is_exit_1(self, core, tmp_path, capsys):
        archive = tmp_path / "bad.zip"
        archive.write_bytes(b"crash")

        assert cli.main(["validate", str(archive)]) == 1

        assert "loader exploded" in capsys.readouterr().err

    def test_a_directory_without_text_fabric_is_refused(self, core, tmp_path, capsys):
        assert cli.main(["validate", str(tmp_path)]) == 2
        assert "not a Text-Fabric bundle" in capsys.readouterr().err

    def test_missing_target_errors(self, core, tmp_path, capsys):
        assert cli.main(["validate", str(tmp_path / "nope")]) == 2

        captured = capsys.readouterr()
        assert captured.out == ""
        assert "not found" in captured.err

    def test_missing_target_is_one_json_error_with_json(self, core, tmp_path, capsys):
        assert cli.main(["validate", str(tmp_path / "nope"), "--json"]) == 2

        result = json.loads(capsys.readouterr().out)
        assert result["code"] == "not_found"
        assert "not found" in result["error"]

    def test_missing_validator_exits_2_with_install_guidance(self, bundle, monkeypatch, capsys):
        monkeypatch.setenv("CORPORA_VALIDATE_BIN", "/nonexistent/corpora-validate")

        assert cli.main(["validate", str(bundle), "--json"]) == 2

        captured = capsys.readouterr()
        assert json.loads(captured.out)["code"] == "core_unavailable"
        assert "corpora-core" in captured.err


class TestShow:
    def test_prints_the_bundle_manifest_sections_and_node_types(self, core, bundle, capsys):
        assert cli.main(["show", str(bundle)]) == 0

        captured = capsys.readouterr()
        assert "corpora-epub-to-tf/2" in captured.out
        assert "Chapter 1" in captured.out
        assert "word (slot)" in captured.out
        # Loader chatter never reaches stdout.
        assert "chatter" not in captured.out

    def test_json_is_the_index_with_the_bundle_manifest(self, core, bundle, capsys):
        assert cli.main(["show", str(bundle), "--json"]) == 0

        result = json.loads(capsys.readouterr().out)
        assert result["manifest"]["format"] == "corpora-epub-to-tf/2"
        assert result["sections"]["levels"] == ["chapter"]
        assert result["members"] == ["otype.tf", "text.tf"]

    def test_ref_reads_the_content_view_with_paging(self, core, bundle, capsys):
        args = ["show", str(bundle), "--ref", "ch 1", "--offset", "5", "--limit", "1"]

        assert cli.main([*args, "--json"]) == 0
        assert json.loads(capsys.readouterr().out)["params"] == {
            "ref": "ch 1",
            "offset": 5,
            "limit": 1,
        }

        assert cli.main(args) == 0
        captured = capsys.readouterr()
        assert "In the beginning" in captured.out
        assert "6 of 7 passages shown" in captured.err

    def test_sections_pages_through_one_level(self, core, bundle, capsys):
        args = ["show", str(bundle), "--sections", "--parent", "ch 1", "--limit", "1"]

        assert cli.main([*args, "--json"]) == 0
        assert json.loads(capsys.readouterr().out)["params"] == {
            "parent": "ch 1",
            "offset": 0,
            "limit": 1,
        }

        assert cli.main(args) == 0
        captured = capsys.readouterr()
        assert "verse" in captured.out
        assert "1 of 9 sections shown" in captured.err

    def test_versions_prints_the_history(self, core, bundle, capsys):
        assert cli.main(["show", str(bundle), "--versions"]) == 0

        rendered = capsys.readouterr().out
        assert "v1.0" in rendered
        assert "Converted" in rendered

    def test_text_format_is_passed_to_the_content_view(self, core, bundle, capsys):
        args = ["show", str(bundle), "--ref", "ch 1", "--text-format", "text-orig-plain"]

        assert cli.main([*args, "--json"]) == 0

        assert json.loads(capsys.readouterr().out)["params"]["fmt"] == "text-orig-plain"

    def test_parent_needs_sections(self, core, bundle, capsys):
        assert cli.main(["show", str(bundle), "--parent", "ch 1"]) == 2
        assert "--sections" in capsys.readouterr().err

    def test_node_prints_features_and_context(self, core, bundle, capsys):
        assert cli.main(["show", str(bundle), "--node", "4"]) == 0

        rendered = capsys.readouterr().out
        assert "lemma" in rendered
        assert "chapter" in rendered

    def test_a_read_core_refuses_is_exit_2(self, core, bundle, capsys):
        assert cli.main(["show", str(bundle), "--node", "999", "--json"]) == 2

        captured = capsys.readouterr()
        assert json.loads(captured.out) == {"error": "No such node", "code": "not_found"}

    def test_ref_and_node_are_exclusive(self, core, bundle, capsys):
        args = ["show", str(bundle), "--ref", "ch 1", "--node", "4"]

        assert cli.main(args) == 2
        assert capsys.readouterr().out == ""

        assert cli.main([*args, "--json"]) == 2
        assert json.loads(capsys.readouterr().out)["code"] == "bad_options"

    def test_a_missing_corpus_is_one_json_error_with_json(self, core, tmp_path, capsys):
        assert cli.main(["show", str(tmp_path / "nope"), "--json"]) == 2

        assert json.loads(capsys.readouterr().out)["code"] == "not_found"

    def test_missing_reader_exits_2(self, bundle, monkeypatch, capsys):
        monkeypatch.setenv("CORPORA_CORE_PYTHON", "/nonexistent/python")

        assert cli.main(["show", str(bundle)]) == 2

        assert "CORPORA_CORE_PYTHON" in capsys.readouterr().err


class TestDiscovery:
    def test_the_reader_interpreter_comes_from_the_validator_shebang(self, tmp_path, monkeypatch):
        # As pip and uv write console scripts: the first line names the
        # environment's interpreter. (A link keeps the path free of spaces,
        # which a `#!` line cannot carry.)
        interpreter = tmp_path / "python"
        interpreter.symlink_to(sys.executable)
        validator = _script(tmp_path / "corpora-validate", "", interpreter=str(interpreter))
        monkeypatch.setenv("CORPORA_VALIDATE_BIN", str(validator))
        monkeypatch.delenv("CORPORA_CORE_PYTHON", raising=False)

        assert core_archive.discover_core_python() == interpreter

    def test_a_shell_wrapper_validator_names_no_interpreter(self, tmp_path, monkeypatch):
        wrapper = _script(tmp_path / "corpora-validate", "exec true\n", interpreter="/bin/sh")
        monkeypatch.setenv("CORPORA_VALIDATE_BIN", str(wrapper))
        monkeypatch.delenv("CORPORA_CORE_PYTHON", raising=False)

        assert core_archive.discover_core_python() is None
