"""Shared CLI parsing is safe, local and leaves unspecified preferences alone."""
from __future__ import annotations

from pathlib import Path
import sys
from types import ModuleType

import pytest

from moodle_scraper.cli import main, parse_arguments
from moodle_scraper.i18n import get_language, set_language


@pytest.fixture(autouse=True)
def restore_cli_language():
    previous = get_language()
    yield
    set_language(previous)


@pytest.mark.parametrize("value,expected", [("low", 6), ("standard", 24), ("high", 48), ("1", 1), ("13", 13), ("64", 64)])
def test_job_presets_and_custom_values(value: str, expected: int) -> None:
    assert parse_arguments(["--jobs", value]).workers == expected
    assert parse_arguments(["--workers", value]).workers == expected


def test_omitted_preferences_are_not_overrides() -> None:
    args = parse_arguments([])
    assert args.workers is args.file_extensions is args.file_keywords is args.save_dir is args.config_path is args.browser is None
    assert args.tui is None and not args.show_config and not args.assume_yes


def test_explicit_type_groups_and_custom_extensions_are_preserved() -> None:
    args = parse_arguments(["--types", "pdf,ppt,word,.zip,.pdf"])
    assert args.file_extensions == [".pdf", ".ppt", ".pptx", ".doc", ".docx", ".zip"]
    assert parse_arguments(["--types", ".ppt"]).file_extensions == [".ppt"]
    assert parse_arguments(["--types", "PowerPoint，.md"]).file_extensions == [".ppt", ".pptx", ".md"]


def test_keywords_and_explicit_unrestricted_names() -> None:
    assert parse_arguments(["--keywords", "lecture，Notes"]).file_keywords == ["lecture", "Notes"]
    assert parse_arguments(["--all-names"]).file_keywords == []
    with pytest.raises(SystemExit) as error:
        parse_arguments(["--keywords", "lecture", "--all-names"])
    assert error.value.code == 2


def test_multiple_course_ids_are_stable_and_deduplicated() -> None:
    assert parse_arguments(["95383,98120,95383"]).course_id == "95383,98120"
    assert parse_arguments(["--courses", "95383，98120"]).course_id == "95383,98120"


@pytest.mark.parametrize("arguments", [
    ["0"], ["-1"], ["1234567890123"], ["abc"], ["９５３８３"], ["1,,2"],
    ["1", "--courses", "2"], ["1", "--discover", "1-2"], ["--jobs", "0"],
    ["--jobs", "65"], ["--jobs", "quick"], ["--types", ""], ["--types", "pdf,"],
    ["--types", "*"], ["--types", "."], ["--keywords", ",，"], ["--output", ""],
    ["--discover", "2-1"],
])
def test_invalid_inputs_fail_before_workflow_import(monkeypatch: pytest.MonkeyPatch, arguments: list[str]) -> None:
    monkeypatch.setitem(sys.modules, "moodle_scraper.__main__", None)
    with pytest.raises(SystemExit) as error:
        main(arguments)
    assert error.value.code == 2


def test_explicit_config_must_exist_and_be_valid_toml(tmp_path: Path) -> None:
    broken = tmp_path / "invalid.toml"
    broken.write_text("[invalid", encoding="utf-8")
    for path in (tmp_path / "missing.toml", broken):
        with pytest.raises(SystemExit) as error:
            parse_arguments(["--config", str(path)])
        assert error.value.code == 2


def test_output_must_not_be_an_existing_file(tmp_path: Path) -> None:
    source = tmp_path / "lecture.pdf"
    source.write_bytes(b"original")
    with pytest.raises(SystemExit) as error:
        parse_arguments(["-o", str(source)])
    assert error.value.code == 2 and source.read_bytes() == b"original"


def test_help_uses_selected_config_language_without_loading_ui(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    path = tmp_path / "english.toml"
    path.write_text('[ui]\nlanguage = "en"\n', encoding="utf-8")
    monkeypatch.setitem(sys.modules, "moodle_scraper.__main__", None)
    with pytest.raises(SystemExit) as error:
        main(["--config", str(path), "--help"])
    assert error.value.code == 0
    text = capsys.readouterr().out
    assert "Files at a time" in text and "--all-names" in text
    assert path.read_text(encoding="utf-8") == '[ui]\nlanguage = "en"\n'


def test_dispatch_passes_explicit_overrides_without_internal_parser_fields(monkeypatch: pytest.MonkeyPatch) -> None:
    workflow = ModuleType("moodle_scraper.__main__")
    received: list[dict[str, object]] = []

    def run(**options: object) -> int:
        received.append(options)
        return 7

    workflow.main = run
    monkeypatch.setitem(sys.modules, workflow.__name__, workflow)
    assert main(["95383", "--jobs", "low", "--types", "pdf,ppt", "--all-names", "-o", "materials",
                 "--browser", "auto", "--show-config", "--yes"]) == 7
    assert received[0]["course_id"] == "95383" and received[0]["workers"] == 6
    assert received[0]["browser"] == "" and received[0]["save_dir"] == "materials"
    assert received[0]["file_keywords"] == []
    assert received[0]["file_extensions"] == [".pdf", ".ppt", ".pptx"]
    assert received[0]["show_config"] is True and received[0]["assume_yes"] is True
    assert "course_ids" not in received[0]
