"""Launcher errors propagate without loading unused frontends."""
from __future__ import annotations

import runpy
import sys
from pathlib import Path
from types import ModuleType

import pytest

ENTRY = Path(__file__).resolve().parents[1] / "main.py"


def test_importing_launcher_is_inert(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "moodle_scraper.__main__", None)
    runpy.run_path(str(ENTRY), run_name="launcher_import")


def test_failed_cli_exit_code_is_preserved(monkeypatch: pytest.MonkeyPatch) -> None:
    cli = ModuleType("moodle_scraper.__main__")

    def failed(**kwargs: object) -> None:
        raise SystemExit(2)

    cli.main = failed
    monkeypatch.setitem(sys.modules, cli.__name__, cli)
    monkeypatch.setattr(sys, "argv", [str(ENTRY), "--plain"])
    with pytest.raises(SystemExit) as raised:
        runpy.run_path(str(ENTRY), run_name="__main__")
    assert raised.value.code == 2


@pytest.mark.parametrize("arguments", [["--workers", "0"], ["--workers", "65"], ["--browser"], ["--lang"], ["--tui", "--plain"]])
def test_invalid_arguments_fail_before_loading_workflow(monkeypatch: pytest.MonkeyPatch, arguments: list[str]) -> None:
    monkeypatch.setitem(sys.modules, "moodle_scraper.__main__", None)
    launcher = runpy.run_path(str(ENTRY), run_name="launcher_import")
    with pytest.raises(SystemExit) as raised:
        launcher["main"](arguments)
    assert raised.value.code == 2


def test_gui_dispatch_does_not_import_terminal_workflow(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "moodle_scraper.__main__", None)
    desktop = ModuleType("moodle_scraper.gui.__main__")
    received: list[list[str]] = []
    desktop.main = lambda arguments: received.append(arguments) or 7
    monkeypatch.setitem(sys.modules, desktop.__name__, desktop)
    launcher = runpy.run_path(str(ENTRY), run_name="launcher_import")
    assert launcher["main"](["--gui", "--language", "en"]) == 7
    assert received == [["--language", "en"]]
