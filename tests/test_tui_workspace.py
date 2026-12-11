"""Offline behaviour checks for compact metadata and grouped terminal previews."""
from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from textual.widgets import DataTable, ProgressBar, RichLog, Static

from moodle_scraper.__main__ import _sync_courses
from moodle_scraper.config import AppConfig
from moodle_scraper.http import FakeHttpClient, HttpResponse
from moodle_scraper.i18n import get_language, set_language
from moodle_scraper.scanner import CourseInfo
from moodle_scraper.tui import DownloaderApp
from moodle_scraper.ui import RichUI


@pytest.fixture(autouse=True)
def english_messages() -> Iterator[None]:
    previous = get_language()
    set_language("en")
    yield
    set_language(previous)


async def until(predicate: Callable[[], bool]) -> None:
    async with asyncio.timeout(5):
        while not predicate():
            await asyncio.sleep(0.01)


def test_multiple_courses_keep_all_resources_and_confirm_the_same_total(tmp_path: Path) -> None:
    client = FakeHttpClient()
    courses = []
    names = ["Lecture 1.pdf", "Lecture 2.pdf", "Tutorial 2.pdf"]
    for identifier, course, files in [("1", "Physics", names[:1]), ("2", "Calculus", names[1:])]:
        url = f"https://moodle.telt.unsw.edu.au/course/view.php?id={identifier}"
        links = "".join(f'<a href="/mod/resource/view.php?id={identifier}{index}">{name}</a>' for index, name in enumerate(files))
        client.add_response(url, HttpResponse(200, links, url))
        courses.append(CourseInfo(identifier, course, url))
    config = AppConfig(save_dir=str(tmp_path / "materials"), file_keywords=[])

    async def scenario() -> None:
        app = DownloaderApp(config, lambda ui: _sync_courses(ui, client, courses, ui.config))
        async with app.run_test(size=(100, 34)) as pilot:
            await pilot.press("enter")
            await until(lambda: app.waiting)
            table = app.query_one("#courses", DataTable)
            values = "\n".join(str(value) for row in range(table.row_count) for value in table.get_row_at(row))
            assert all(name in values for name in names)
            assert "Physics" in values and "Calculus" in values
            assert table.row_count == 5
            assert "3" in str(app.query_one("#input-context", Static).render())
            assert "3" in str(app.query_one("#list-title", Static).render())
            assert not app.query_one("#taskbar").display
            assert not any(method == "STREAM" for method, _ in client.request_log)
            await pilot.resize_terminal(24, 14)
            await pilot.pause()
            assert len(table.columns) == 2 and table.row_count == 5
            assert table.virtual_size.width <= table.size.width
            await pilot.press("n", "enter")
            await until(lambda: not app.busy)
    asyncio.run(scenario())


def test_configuration_uses_compact_context_without_repeating_it_in_activity(tmp_path: Path) -> None:
    config = AppConfig(save_dir=str(tmp_path / "Course Materials"), max_workers=13, browser="edge",
                       file_extensions=[".pdf", ".zip"], file_keywords=["notes"])
    def runner(ui: RichUI) -> int:
        ui.show_settings()
        ui.prompt("Continue")
        return 0
    async def scenario() -> None:
        app = DownloaderApp(config, runner)
        async with app.run_test(size=(100, 32)) as pilot:
            await pilot.press("enter")
            await until(lambda: app.waiting)
            context = app.query_one("#settings-summary", Static)
            text = str(context.render())
            assert "13" in text and ".zip" in text and "notes" in text
            assert "Microsoft Edge" in str(context.tooltip)
            assert str(tmp_path / "Course Materials") in str(context.tooltip)
            assert not app.query_one("#activity", RichLog).lines
            await pilot.press("enter")
            await until(lambda: not app.busy)
    asyncio.run(scenario())


@pytest.mark.parametrize(("completed", "visible"), [(2, True), (5, False)])
def test_prompt_only_hides_a_finished_progress_bar(completed: int, visible: bool) -> None:
    def runner(ui: RichUI) -> int:
        with ui.create_progress() as progress:
            task = progress.add_task("Download", total=5)
            progress.update(task, completed=completed)
            ui.prompt("Continue")
        return 0
    async def scenario() -> None:
        app = DownloaderApp(AppConfig(), runner)
        async with app.run_test() as pilot:
            await pilot.press("enter")
            await until(lambda: app.waiting)
            assert app.query_one("#taskbar").display is visible
            assert app.query_one("#progress", ProgressBar).progress == completed
            await pilot.press("enter")
            await until(lambda: not app.busy)
    asyncio.run(scenario())


def test_retry_clears_previous_resource_groups_before_the_next_prompt() -> None:
    calls = []
    def runner(ui: RichUI) -> int:
        calls.append(1)
        if len(calls) == 1:
            ui.show_course_destination("Physics", "original materials")
            ui.show_scan_results([{"name": "Lecture.pdf", "exists": False}])
        ui.prompt("Continue")
        return 0
    async def scenario() -> None:
        app = DownloaderApp(AppConfig(), runner)
        async with app.run_test() as pilot:
            await pilot.press("enter")
            await until(lambda: app.waiting)
            assert app.query_one("#courses", DataTable).row_count == 1
            await pilot.press("enter")
            await until(lambda: not app.busy)
            await pilot.press(*"/retry", "enter")
            await until(lambda: app.waiting)
            assert len(calls) == 2 and not app._preview_groups
            assert app.query_one("#courses", DataTable).row_count == 0
            assert not app.query_one("#course-context").display
            assert not app.has_class("has-preview")
            await pilot.press("enter")
            await until(lambda: not app.busy)
    asyncio.run(scenario())
