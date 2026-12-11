"""Headless keyboard and worker tests for the full-screen terminal app."""
from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterator
from pathlib import Path
from threading import Event
from unittest.mock import Mock

import pytest
from textual.widgets import DataTable, Input, ProgressBar

from pdf_fixtures import make_pdf_bytes

from moodle_scraper.__main__ import _download_course_by_id
from moodle_scraper import auth
from moodle_scraper.auth import AuthManager
from moodle_scraper.config import AppConfig
from moodle_scraper.downloader import Downloader
from moodle_scraper.http import FakeHttpClient, HttpDownloadTarget, HttpResponse
from moodle_scraper.i18n import get_language, set_language
from moodle_scraper.scanner import CourseInfo, Resource
from moodle_scraper.tui import DownloaderApp, SessionHttpClient, TuiCancelled
from moodle_scraper.ui import RichUI


@pytest.fixture(autouse=True)
def _english_ui() -> Iterator[None]:
    previous = get_language()
    set_language("en")
    yield
    set_language(previous)


async def _until(predicate: Callable[[], bool]) -> None:
    """Wait for the background bridge without depending on worker timing."""
    async def poll() -> None:
        while not predicate():
            await asyncio.sleep(0.01)

    await asyncio.wait_for(poll(), timeout=3)


def test_enter_replaces_splash_and_does_not_answer_the_first_prompt() -> None:
    answers: list[str] = []

    def runner(ui: RichUI) -> int:
        answers.append(ui.prompt("Course ID"))
        return 0

    async def scenario() -> None:
        app = DownloaderApp(AppConfig(language="en"), runner)
        async with app.run_test(size=(90, 30)) as pilot:
            assert app.query_one("#splash").display
            assert not app.query_one("#activity").display
            assert not app.session_started
            assert answers == []
            await pilot.press("enter")
            await _until(lambda: app.waiting)
            assert app.session_started
            assert not app.query_one("#splash").display
            assert app.query_one("#activity").display
            assert answers == []
            await pilot.press(*"95383", "enter")
            await _until(lambda: not app.busy)
            assert answers == ["95383"]

    asyncio.run(scenario())


@pytest.mark.parametrize(
    ("keys", "default", "expected"),
    [(("enter",), True, True), (("n", "enter"), True, False),
     (("enter",), False, False), (("y", "enter"), False, True)],
)
def test_confirmation_uses_the_input_and_default(
    keys: tuple[str, ...], default: bool, expected: bool,
) -> None:
    answers: list[bool] = []

    def runner(ui: RichUI) -> int:
        answers.append(ui.confirm("Download these files?", default=default))
        return 0

    async def scenario() -> None:
        app = DownloaderApp(AppConfig(language="en"), runner)
        async with app.run_test() as pilot:
            await pilot.press("enter")
            await _until(lambda: app.waiting)
            await pilot.press(*keys)
            await _until(lambda: not app.busy)
            assert answers == [expected]

    asyncio.run(scenario())


def test_course_table_arrow_keys_submit_the_selected_course_number() -> None:
    answers: list[str] = []
    courses = [
        CourseInfo(id="95383", name="Physics", url=""),
        CourseInfo(id="98120", name="Calculus", url=""),
    ]

    def runner(ui: RichUI) -> int:
        ui.show_courses(courses, "Your courses")
        answers.append(ui.prompt("Select a course"))
        return 0

    async def scenario() -> None:
        app = DownloaderApp(AppConfig(language="en"), runner)
        async with app.run_test(size=(90, 30)) as pilot:
            await pilot.press("enter")
            await _until(lambda: app.waiting)
            table = app.query_one("#courses", DataTable)
            assert table.display
            assert table.row_count == 2
            table.focus()
            await pilot.press("down", "enter")
            await _until(lambda: not app.busy)
            assert answers == ["2"]

    asyncio.run(scenario())


def test_prompt_remains_usable_after_resizing() -> None:
    answers: list[str] = []

    def runner(ui: RichUI) -> int:
        answers.append(ui.prompt("Course ID"))
        return 0

    async def scenario() -> None:
        app = DownloaderApp(AppConfig(language="en"), runner)
        async with app.run_test(size=(100, 32)) as pilot:
            await pilot.press("enter")
            await _until(lambda: app.waiting)
            for width, height in [(40, 18), (24, 14), (100, 32)]:
                await pilot.resize_terminal(width, height)
                await pilot.pause()
                command = app.query_one("#command", Input)
                assert command.display
                assert command.region.height > 0
                assert command.region.bottom <= app.size.height
                assert app.query_one("#topbar").region.y == 0
            await pilot.press(*"98120", "enter")
            await _until(lambda: not app.busy)
            assert answers == ["98120"]

    asyncio.run(scenario())


def test_blocking_business_work_does_not_block_keyboard_or_resize() -> None:
    started = Event()
    release = Event()

    def runner(ui: RichUI) -> int:
        ui.status("🔍", "Scanning course files")
        started.set()
        release.wait(timeout=5)
        return 0

    async def scenario() -> None:
        app = DownloaderApp(AppConfig(language="en"), runner)
        async with app.run_test(size=(90, 30)) as pilot:
            try:
                await pilot.press("enter")
                await _until(started.is_set)
                assert app.busy
                await pilot.resize_terminal(60, 24)
                await pilot.press("x")
                assert app.query_one("#command", Input).value == "x"
                assert app.size.width == 60
            finally:
                release.set()
            await _until(lambda: not app.busy)

    asyncio.run(scenario())


@pytest.mark.parametrize("keys", [("ctrl+c",), (*"/quit", "enter")])
def test_quit_releases_a_worker_waiting_for_input(keys: tuple[str, ...]) -> None:
    cancelled = Event()

    def runner(ui: RichUI) -> int:
        try:
            ui.prompt("Course ID")
        except KeyboardInterrupt:
            cancelled.set()
            raise
        return 0

    async def scenario() -> None:
        app = DownloaderApp(AppConfig(language="en"), runner)
        async with app.run_test() as pilot:
            await pilot.press("enter")
            await _until(lambda: app.waiting)
            await pilot.press(*keys)
            await _until(cancelled.is_set)
            assert app.exit_requested.is_set()

    asyncio.run(scenario())


def test_real_scan_download_and_summary_update_the_workspace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Exercise the existing HTTP seam and download callback, without a login."""
    monkeypatch.chdir(tmp_path)
    downloading = Event()
    release = Event()

    class GatedClient(FakeHttpClient):
        def get_stream(
            self, url: str, *, timeout: int = 30, chunk_size: int = 8192,
        ) -> Iterator[bytes]:
            downloading.set()
            release.wait(timeout=5)
            yield from super().get_stream(url, timeout=timeout, chunk_size=chunk_size)

    client = GatedClient()
    course_url = "https://moodle.telt.unsw.edu.au/course/view.php?id=95383"
    resource_url = "https://moodle.telt.unsw.edu.au/mod/resource/view.php?id=1"
    html = (
        '<h1 class="page-header-heading">Physics</h1>'
        f'<a href="{resource_url}">Lecture 1</a>'
    )
    client.add_response(course_url, HttpResponse(200, html, course_url))
    client.add_stream(resource_url, [make_pdf_bytes("course-material")])
    config = AppConfig(language="en", max_workers=2)

    def runner(ui: RichUI) -> int:
        return _download_course_by_id(ui, client, "95383", config)

    async def scenario() -> None:
        app = DownloaderApp(config, runner)
        async with app.run_test(size=(90, 30)) as pilot:
            try:
                assert client.request_log == []
                await pilot.press("enter")
                await _until(lambda: app.waiting)
                assert app.query_one("#courses", DataTable).row_count == 1
                assert not downloading.is_set()
                await pilot.press("enter")
                await _until(downloading.is_set)
                progress = app.query_one("#progress", ProgressBar)
                assert app.query_one("#taskbar").display
                assert progress.total == 1
                assert progress.progress == 0
            finally:
                release.set()
            await _until(lambda: not app.busy)
            assert progress.progress == 1
            assert not app.query_one("#taskbar").display
            assert (tmp_path / "downloads" / "Physics_95383" / "Lecture 1.pdf").read_bytes() == make_pdf_bytes("course-material")
            assert config.save_dir == "downloads"
            assert client.request_log.count(("STREAM", resource_url)) == 1

    asyncio.run(scenario())


def test_retry_starts_a_fresh_session_without_replaying_an_old_answer() -> None:
    answers: list[str] = []

    def runner(ui: RichUI) -> int:
        answers.append(ui.prompt("Course ID"))
        return 0

    async def scenario() -> None:
        app = DownloaderApp(AppConfig(language="en"), runner)
        async with app.run_test() as pilot:
            await pilot.press("enter")
            await _until(lambda: app.waiting)
            await pilot.press(*"95383", "enter")
            await _until(lambda: not app.busy)
            await pilot.press(*"/retry", "enter")
            await _until(lambda: app.waiting)
            assert answers == ["95383"]
            assert not app.query_one("#splash").display
            await pilot.press(*"98120", "enter")
            await _until(lambda: not app.busy)
            assert answers == ["95383", "98120"]

    asyncio.run(scenario())


def test_cancelled_selenium_login_closes_the_browser(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    driver = Mock()
    driver.current_url = "https://moodle.telt.unsw.edu.au/login/index.php"
    cancelled = Event()

    def check_cancelled() -> None:
        if cancelled.is_set():
            raise KeyboardInterrupt()

    monkeypatch.setattr(auth, "_detect_browser", lambda browser, **kwargs: ("Edge", driver))
    sleep = Mock(side_effect=lambda interval: cancelled.set())
    monkeypatch.setattr(auth.time, "sleep", sleep)
    manager = AuthManager(AppConfig(), check_cancelled=check_cancelled)

    with pytest.raises(KeyboardInterrupt):
        manager._selenium_login()

    sleep.assert_called_once()
    driver.quit.assert_called_once_with()


def test_cancelled_browser_launch_status_still_closes_the_browser(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    driver = Mock()
    monkeypatch.setattr(auth, "_detect_browser", lambda browser, **kwargs: ("Edge", driver))
    # Preparation now precedes browser creation; cancel the launch status after
    # that first notification to exercise cleanup of an already-created driver.
    manager = AuthManager(AppConfig(), on_status=Mock(side_effect=[None, TuiCancelled()]))

    with pytest.raises(TuiCancelled):
        manager._selenium_login()

    driver.get.assert_not_called()
    driver.quit.assert_called_once_with()


def test_cancelled_preparation_never_creates_a_browser(monkeypatch: pytest.MonkeyPatch) -> None:
    detect = Mock()
    monkeypatch.setattr(auth, "_detect_browser", detect)
    manager = AuthManager(AppConfig(), on_status=Mock(side_effect=TuiCancelled()))
    with pytest.raises(TuiCancelled):
        manager._selenium_login()
    detect.assert_not_called()


def test_cancellation_after_cached_validation_does_not_launch_a_browser(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cancelled = Event()

    def check_cancelled() -> None:
        if cancelled.is_set():
            raise KeyboardInterrupt()

    def validate(client: FakeHttpClient) -> bool:
        cancelled.set()
        return True

    manager = AuthManager(AppConfig(), check_cancelled=check_cancelled)
    monkeypatch.setattr(manager, "_load_cookies", lambda path: {"session": "value"})
    monkeypatch.setattr(manager, "_make_client", lambda cookies: FakeHttpClient())
    monkeypatch.setattr(manager, "_check_client", validate)
    login = Mock()
    monkeypatch.setattr(manager, "_selenium_login", login)

    with pytest.raises(KeyboardInterrupt):
        manager.get_authenticated_client()

    login.assert_not_called()


def test_interrupted_download_removes_its_partial_file(tmp_path: Path) -> None:
    class InterruptedClient(FakeHttpClient):
        def get_stream(
            self, url: str, *, timeout: int = 30, chunk_size: int = 8192,
        ) -> Iterator[bytes]:
            yield b"partial content"
            raise KeyboardInterrupt()

    downloader = Downloader(InterruptedClient(), save_dir=str(tmp_path), max_workers=1)
    with pytest.raises(KeyboardInterrupt):
        downloader.download_all([Resource("Lecture 1", "https://example.com/lecture.pdf")])

    assert not (tmp_path / "Lecture 1.pdf.part").exists()
    assert not (tmp_path / "Lecture 1.pdf").exists()


@pytest.mark.parametrize("stream", [False, True])
def test_closed_session_does_not_start_an_http_request(stream: bool) -> None:
    def check_cancelled() -> None:
        raise TuiCancelled()

    client = FakeHttpClient()
    session = SessionHttpClient(client, check_cancelled)
    with pytest.raises(TuiCancelled):
        if stream:
            list(session.get_stream("https://example.com/lecture.pdf"))
        else:
            session.get("https://example.com/course")

    assert client.request_log == []


def test_stream_cancellation_closes_the_source_before_reading_another_chunk() -> None:
    cancelled = Event()
    closed = Event()
    reads: list[int] = []

    def check_cancelled() -> None:
        if cancelled.is_set():
            raise TuiCancelled()

    class StreamingClient(FakeHttpClient):
        def get_stream(
            self, url: str, *, timeout: int = 30, chunk_size: int = 8192,
        ) -> Iterator[bytes]:
            try:
                reads.append(1)
                yield b"first"
                reads.append(2)
                yield b"second"
            finally:
                closed.set()

    stream = SessionHttpClient(StreamingClient(), check_cancelled).get_stream(
        "https://example.com/lecture.pdf",
    )
    assert next(stream) == b"first"
    cancelled.set()
    with pytest.raises(TuiCancelled):
        next(stream)

    assert closed.is_set()
    assert reads == [1]



@pytest.mark.parametrize("default", [False, True])
def test_plain_confirmation_refuses_eof_instead_of_approving_downloads(default: bool) -> None:
    ui = RichUI(AppConfig())
    ui.prompt = Mock(side_effect=EOFError())
    assert ui.confirm("Download files?", default=default) is False


def test_tui_resource_metadata_is_forwarded_without_losing_type_or_filename() -> None:
    target = HttpDownloadTarget("https://example.com/slides.pptx", "Original slides.pptx", "application/vnd.openxmlformats-officedocument.presentationml.presentation")
    client = Mock()
    client.resolve_resource.return_value = target
    check = Mock()
    result = SessionHttpClient(client, check).resolve_resource("https://example.com/mod/resource/view.php?id=1", timeout=7)
    assert result is target
    client.resolve_resource.assert_called_once_with("https://example.com/mod/resource/view.php?id=1", timeout=7)
    assert check.call_count == 2


@pytest.mark.parametrize("when", ["before", "after"])
def test_tui_metadata_cancellation_blocks_or_discards_the_response(when: str) -> None:
    cancelled = Event()
    client = Mock()

    def resolve(url: str, *, timeout: int = 30) -> HttpDownloadTarget:
        cancelled.set()
        return HttpDownloadTarget(url, "notes.pdf")

    def check() -> None:
        if cancelled.is_set():
            raise TuiCancelled()

    client.resolve_resource.side_effect = resolve
    if when == "before":
        cancelled.set()
    with pytest.raises(TuiCancelled):
        SessionHttpClient(client, check).resolve_resource("https://example.com/mod/resource/view.php?id=1")
    assert client.resolve_resource.call_count == (0 if when == "before" else 1)


def test_tui_metadata_keeps_legacy_clients_compatible() -> None:
    client = FakeHttpClient()
    url = "https://example.com/lecture.pdf"
    assert SessionHttpClient(client, lambda: None).resolve_resource(url) == HttpDownloadTarget(url)
    assert client.request_log == []


def test_plain_preview_uses_target_extension_and_existing_state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from io import StringIO

    from rich.console import Console
    from moodle_scraper import ui as ui_module

    output = StringIO()
    monkeypatch.setattr(ui_module, "console", Console(file=output, width=110, color_system=None))
    ui = RichUI(AppConfig())
    ui.show_scan_results([
        {"name": "Slides [original]", "path": str(tmp_path / "lecture.pptx"), "exists": True},
        {"name": "Notes", "path": str(tmp_path / "notes.pdf"), "exists": False},
    ])
    rendered = output.getvalue()
    assert "Slides [original]" in rendered and "PPTX" in rendered
    assert "Existing (skip)" in rendered and "Pending" in rendered and "PDF" in rendered


def test_plain_settings_show_normalized_runtime_values_without_the_brand_header(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from io import StringIO

    from rich.console import Console
    from moodle_scraper import ui as ui_module

    output = StringIO()
    monkeypatch.setattr(ui_module, "console", Console(file=output, width=500, color_system=None))
    config = AppConfig(save_dir=str(tmp_path / "original materials"), max_workers=13,
                       file_extensions=["PDF", ".pptx", "PDF"], file_keywords=[], browser="edge")
    RichUI(config).show_settings()
    rendered = output.getvalue()
    assert "Settings for this run" in rendered and "13" in rendered
    assert str(tmp_path / "original materials") in rendered
    assert ".pdf, .pptx" in rendered and "Microsoft Edge" in rendered
    assert "Any file name" in rendered and "AU #1" not in rendered
    assert config.file_extensions == ["PDF", ".pptx", "PDF"]


def test_progress_shows_exact_counts_without_eta() -> None:
    from moodle_scraper.ui import _CountsColumn

    ui = RichUI(AppConfig())
    progress = ui.create_progress()
    identifier = progress.add_task("Reading files", total=None)
    column = next(column for column in progress.columns if isinstance(column, _CountsColumn))
    assert column.render(progress.tasks[0]).plain == "…"
    progress.update(identifier, total=7, completed=2)
    assert column.render(progress.tasks[0]).plain == "2 / 7"
    assert not any(type(column).__name__ == "TimeRemainingColumn" for column in progress.columns)


def test_tui_settings_and_preview_use_workspace_without_printing_to_terminal(monkeypatch: pytest.MonkeyPatch) -> None:
    from textual.widgets import RichLog
    from moodle_scraper import ui as ui_module

    monkeypatch.setattr(ui_module.console, "print", Mock(side_effect=AssertionError("No standalone console writes in TUI")))

    def runner(ui: RichUI) -> int:
        ui.show_settings()
        ui.show_scan_results([{"name": "Original slides", "path": "C:/course/slides.pptx", "exists": True}])
        ui.prompt("Continue")
        return 0

    async def scenario() -> None:
        app = DownloaderApp(AppConfig(language="en", max_workers=13, file_keywords=[]), runner)
        async with app.run_test(size=(100, 32)) as pilot:
            await pilot.press("enter")
            await _until(lambda: app.waiting)
            table = app.query_one("#courses", DataTable)
            values = table.get_row_at(0)
            assert len(values) == 4 and values[2] == "PPTX"
            assert str(values[3]) == "Existing (skip)"
            assert not app.query_one("#activity", RichLog).lines
            assert app.query_one("#settings-summary").display
            await pilot.press("enter")
            await _until(lambda: not app.busy)

    asyncio.run(scenario())



def test_service_cancellation_finishes_the_tui_without_leaving_it_busy() -> None:
    from moodle_scraper.application import ApplicationCancelled

    def runner(ui: RichUI) -> int:
        raise ApplicationCancelled()

    async def scenario() -> None:
        app = DownloaderApp(AppConfig(language="en"), runner)
        async with app.run_test() as pilot:
            await pilot.press("enter")
            await _until(lambda: app.session_started and not app.busy)
            assert app._exit_code == 130 and not app.waiting

    asyncio.run(scenario())



def test_startup_folder_choice_is_per_run_and_does_not_start_the_session(tmp_path: Path) -> None:
    from moodle_scraper.tui import DownloadFolderScreen

    initial = AppConfig(save_dir=str(tmp_path / "initial"))
    chosen = tmp_path / "中文 课件 folder"
    observed: list[str] = []

    def runner(ui: RichUI) -> int:
        observed.append(ui.config.save_dir)
        return 0

    async def scenario() -> None:
        app = DownloaderApp(initial, runner)
        async with app.run_test(size=(90, 30)) as pilot:
            await pilot.click("#choose-output")
            assert isinstance(app.screen, DownloadFolderScreen)
            app.screen.query_one("#folder-path", Input).value = str(chosen)
            await pilot.press("enter")
            await pilot.pause()
            assert not isinstance(app.screen, DownloadFolderScreen)
            assert app.config.save_dir == str(chosen.resolve())
            assert not app.session_started and not observed and not chosen.exists()
            assert initial.save_dir == str(tmp_path / "initial")
            await _until(lambda: app.query_one("#command", Input).has_focus)
            await pilot.press("enter")
            await _until(lambda: app.session_started and not app.busy)
            assert observed == [str(chosen.resolve())]
            assert not chosen.exists()

    asyncio.run(scenario())


@pytest.mark.parametrize("invalid", ["empty", "file", "parent_file", "nul"])
def test_startup_folder_validation_and_escape_never_start_login(tmp_path: Path, invalid: str) -> None:
    from textual.widgets import Static
    from moodle_scraper.tui import DownloadFolderScreen

    existing_file = tmp_path / "saved.pdf"
    existing_file.write_text("local file", encoding="utf-8")
    values = {"empty": " ", "file": str(existing_file), "parent_file": str(existing_file / "child"), "nul": "bad\0path"}
    initial = AppConfig(save_dir=str(tmp_path / "original"))

    async def scenario() -> None:
        app = DownloaderApp(initial, lambda ui: pytest.fail("Folder selection must not authenticate"))
        async with app.run_test() as pilot:
            await pilot.click("#choose-output")
            app.screen.query_one("#folder-path", Input).value = values[invalid]
            await pilot.press("enter")
            await pilot.pause()
            assert isinstance(app.screen, DownloadFolderScreen)
            assert str(app.screen.query_one("#folder-error", Static).render())
            assert not app.session_started and app.config.save_dir == initial.save_dir
            await pilot.press("escape")
            await pilot.pause()
            assert not isinstance(app.screen, DownloadFolderScreen)
            assert not app.session_started and app.config.save_dir == initial.save_dir
            await _until(lambda: app.query_one("#command", Input).has_focus)

    asyncio.run(scenario())


def test_startup_directory_buttons_and_input_remain_reachable_at_24_by_14() -> None:
    from textual.widgets import Button
    from moodle_scraper.tui import DownloadFolderScreen

    async def scenario() -> None:
        app = DownloaderApp(AppConfig(), lambda ui: 0)
        async with app.run_test(size=(24, 14)) as pilot:
            for selector in ("#choose-output", "#start-session", "#command"):
                control = app.query_one(selector)
                assert control.display and control.region.width > 0 and control.region.height > 0
                assert control.region.y >= 0 and control.region.bottom <= app.size.height
            app.query_one("#choose-output", Button).focus()
            await pilot.press("enter")
            assert isinstance(app.screen, DownloadFolderScreen)
            for selector in ("#folder-path", "#folder-cancel", "#folder-use"):
                control = app.screen.query_one(selector)
                assert control.region.width > 0 and control.region.height > 0
                assert control.region.y >= 0 and control.region.bottom <= app.size.height
            await pilot.press("escape")
            assert not app.session_started

    asyncio.run(scenario())


def test_active_tui_session_cannot_open_a_destination_chooser() -> None:
    from moodle_scraper.tui import DownloadFolderScreen
    release = Event()
    started = Event()

    def runner(ui: RichUI) -> int:
        started.set()
        release.wait(3)
        return 0

    async def scenario() -> None:
        app = DownloaderApp(AppConfig(), runner)
        async with app.run_test() as pilot:
            try:
                await pilot.press("enter")
                await _until(started.is_set)
                app.action_choose_output()
                assert not isinstance(app.screen, DownloadFolderScreen)
                assert not app.query_one("#startup-actions").display
            finally:
                release.set()
            await _until(lambda: not app.busy)

    asyncio.run(scenario())
