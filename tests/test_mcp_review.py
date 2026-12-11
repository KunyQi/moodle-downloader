"""Regression checks for explicitly configured MCP scopes and source recovery."""
from __future__ import annotations

import io
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from moodle_scraper import mcp_server as mcp
from moodle_scraper.library import LibraryError, LibraryService
from moodle_scraper.study.index import build_index, save_index


def request(identifier: int, name: str = "index_status", arguments: dict | None = None) -> dict:
    return {"jsonrpc": "2.0", "id": identifier, "method": "tools/call",
            "params": {"name": name, "arguments": arguments or {}}}


@pytest.mark.parametrize("corrupt", [False, True])
def test_explicit_unreadable_legacy_index_never_scans_cwd_or_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, corrupt: bool,
) -> None:
    selected = tmp_path / "selected.json"
    if corrupt:
        selected.write_text("{broken JSON", encoding="utf-8")
    unrelated = tmp_path / "unselected agent cwd"
    unrelated.mkdir()
    (unrelated / "private.txt").write_text("Not selected for this connector", encoding="utf-8")
    monkeypatch.chdir(unrelated)
    def forbidden(*_args, **_kwargs):
        pytest.fail("Invalid explicit --index must not scan any fallback directory")
    monkeypatch.setattr(mcp, "_scan", forbidden)
    with pytest.raises(LibraryError) as error:
        mcp.load_server_index(index_path=selected)
    assert error.value.code == "index_unavailable"
    output = io.StringIO()
    mcp.serve(index_path=selected, root=unrelated, stdin=io.StringIO(json.dumps(request(1, arguments={"refresh": True})) + "\n"), stdout=output)
    reply = json.loads(output.getvalue())
    assert reply["result"]["isError"]
    assert reply["result"]["structuredContent"]["error"] == "index_unavailable"


@pytest.mark.parametrize("mode", ["library", "index"])
@pytest.mark.parametrize("corrupt", [False, True])
def test_initially_unavailable_source_recovers_after_the_configured_file_is_repaired(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str, corrupt: bool,
) -> None:
    materials = tmp_path / "materials"
    (materials / "Physics").mkdir(parents=True)
    (materials / "Physics/notes.txt").write_text("Only this selected material", encoding="utf-8")
    source = tmp_path / "app" / ("library.json" if mode == "library" else "index.json")
    source.parent.mkdir()
    if corrupt:
        source.write_text("{broken JSON", encoding="utf-8")
    def forbidden(*_args, **_kwargs):
        pytest.fail("Recovery must not authorize cwd")
    monkeypatch.setattr(mcp, "_scan", forbidden)
    lines = [json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize"}),
             json.dumps(request(2)), json.dumps(request(3))]
    class Incoming(io.StringIO):
        count = 0
        def readline(self, size: int = -1) -> str:
            self.count += 1
            if self.count == 3:
                if mode == "library":
                    source.unlink(missing_ok=True)
                    LibraryService(source, default_root=materials).refresh()
                else:
                    save_index(build_index(materials), source)
            return super().readline(size)
    output = io.StringIO()
    options = {"library_path": source} if mode == "library" else {"index_path": source}
    mcp.serve(stdin=Incoming("\n".join(lines) + "\n"), stdout=output, **options)
    replies = [json.loads(line) for line in output.getvalue().splitlines()]
    assert [reply["id"] for reply in replies] == [1, 2, 3]
    assert replies[1]["result"]["isError"]
    assert replies[1]["result"]["structuredContent"]["error"] == mode + "_unavailable"
    assert not replies[2]["result"].get("isError")
    assert replies[2]["result"]["structuredContent"]["materials"] == 1


@pytest.mark.parametrize("arguments", [
    ["--library"], ["--root"], ["--index"], ["--index-path"],
    ["--library", ""], ["--root", " "], ["--index", ""], ["--index-path", ""],
    ["--library", "--root", "materials"], ["--libray", "selected.json"],
    ["--unknown"], ["selected.json"], ["--lib", "selected.json"],
    ["--library", "selected.json", "--root", "materials"],
])
def test_bad_scope_arguments_exit_before_any_fallback(arguments: list[str]) -> None:
    for parser in (mcp._parse_argv, mcp._parse_library_arg):
        with pytest.raises(SystemExit) as error:
            parser(arguments)
        assert error.value.code == 2


def test_documented_scope_arguments_keep_no_argument_and_root_index_compatibility() -> None:
    assert mcp._parse_argv([]) == (None, None)
    assert mcp._parse_library_arg([]) is None
    assert mcp._parse_argv(["--root", "materials"]) == (None, "materials")
    assert mcp._parse_argv(["--index-path", "old.json", "--root", "materials"]) == ("old.json", "materials")
    assert mcp._parse_library_arg(["--library=app/library.json"]) == "app/library.json"


def test_source_launcher_bad_scope_does_not_serve_cwd_documents(tmp_path: Path) -> None:
    (tmp_path / "private.txt").write_text("Do not scan agent cwd for a broken option", encoding="utf-8")
    entry = Path(mcp.__file__).with_name("mcp_entry.py")
    result = subprocess.run([sys.executable, "-B", str(entry), "--library"], cwd=tmp_path,
        input=json.dumps(request(1)) + "\n", capture_output=True, text=True, encoding="utf-8", timeout=20,
        env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"))
    assert result.returncode == 2 and not result.stdout
    assert "expected one argument" in result.stderr and "Traceback" not in result.stderr
