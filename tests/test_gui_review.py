"""Queued-result cancellation and desktop command/folder failure regressions."""
from __future__ import annotations

import base64
from collections.abc import Iterator
from copy import deepcopy
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
from threading import Event
import time
from typing import Any

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QUICK_BACKEND", "software")

import pytest

pytest.importorskip("PySide6")
from PySide6.QtCore import QCoreApplication, QEvent, Qt
from PySide6.QtQml import QQmlEngine, QQmlExpression
from PySide6.QtWidgets import QApplication, QFileDialog

from moodle_scraper.application import ApplicationService, CourseScan, ScannedResource
from moodle_scraper.config import AppConfig
from moodle_scraper.gui.__main__ import create_window
from moodle_scraper.gui.controller import DesktopController
from moodle_scraper.gui.language import LanguageController
from moodle_scraper.gui.storage import GuiStore
from moodle_scraper.http import FakeHttpClient, HttpResponse
from moodle_scraper.scanner import CourseInfo, Resource


@pytest.fixture(scope="session")
def qt_app() -> QApplication:
    app = QApplication.instance() or QApplication([])
    app.setQuitOnLastWindowClosed(False)
    return app


def until(app: QApplication, predicate: Any, timeout: float = 4) -> None:
    deadline = time.monotonic() + timeout
    while not predicate():
        app.processEvents()
        if time.monotonic() >= deadline:
            raise AssertionError("Queued result did not finish")
        time.sleep(0.005)
    app.processEvents()


@pytest.fixture()
def desktop(qt_app: QApplication, tmp_path: Path) -> Iterator[tuple[DesktopController, ApplicationService, GuiStore]]:
    store = GuiStore(tmp_path / "app's data", AppConfig(save_dir=str(tmp_path / "materials"),
        cookie_file=str(tmp_path / "missing.json")))
    service = ApplicationService(store.config, store.directory)
    language = LanguageController("en")
    controller = DesktopController(store, language, service=service)
    yield controller, service, store
    controller.shutdown()
    until(qt_app, lambda: not controller.busy)
    controller.deleteLater()
    language.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    qt_app.processEvents()


@pytest.mark.parametrize("operation", ["auth", "check"])
def test_cancelled_queued_auth_result_never_connects(
    qt_app: QApplication, desktop: tuple[DesktopController, ApplicationService, GuiStore],
    monkeypatch: pytest.MonkeyPatch, operation: str,
) -> None:
    controller, service, store = desktop
    release, queued = Event(), Event()
    course = CourseInfo("1", "Offline course", "")

    def authenticate(interactive: bool = True) -> list[CourseInfo]:
        assert release.wait(3)
        service.client = FakeHttpClient()
        return [course]

    monkeypatch.setattr(service, "authenticate", authenticate)
    try:
        if operation == "check":
            Path(store.config.cookie_file).write_text("[]", encoding="utf-8")
            controller.bootstrap()
        else:
            controller.connectMoodle()
        controller._workers[operation].signals.result.connect(lambda *_args: queued.set(), Qt.ConnectionType.DirectConnection)
        release.set()
        assert queued.wait(3)  # Deliberately do not dispatch the UI event queue yet.
        controller.cancelAuthentication()
        until(qt_app, lambda: not controller.busy)
        assert not controller.connected and controller.connectionState == "offline"
        assert service.client is None and controller.page == "home"
        assert controller.noticeKey == "gui.runtime.cancelled"
    finally:
        release.set()


def test_cancelled_queued_retry_scan_never_starts_downloads(
    qt_app: QApplication, desktop: tuple[DesktopController, ApplicationService, GuiStore],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    controller, service, store = desktop
    service.client = FakeHttpClient()
    course = CourseInfo("1", "Offline course", "")
    controller._after_auth([course])
    resource = Resource("Lecture.pdf", "https://example.invalid/lecture.pdf")
    scan = CourseScan(course, str(Path(store.config.save_dir) / "course"),
        [ScannedResource(resource, str(Path(store.config.save_dir) / "course/Lecture.pdf"), False)])
    controller._task_rows = [{"id": "failed-run", "courseId": course.id, "courseName": course.name,
        "state": "failed", "selectedUrls": [resource.url], "failedUrls": [resource.url]}]
    release, queued = Event(), Event()
    downloads: list[bool] = []

    def scan_courses(courses: list[CourseInfo], cancel: Event) -> list[CourseScan]:
        assert release.wait(3)
        return [scan]

    def download_courses(scans: Any, selections: Any, cancel: Event) -> list[Any]:
        downloads.append(cancel.is_set())
        return []

    monkeypatch.setattr(service, "scan_courses", scan_courses)
    monkeypatch.setattr(service, "download_courses", download_courses)
    try:
        controller.retryTask("failed-run")
        controller._workers["retry"].signals.result.connect(lambda *_args: queued.set(), Qt.ConnectionType.DirectConnection)
        release.set()
        assert queued.wait(3)
        controller.cancelAll()
        until(qt_app, lambda: not controller.busy)
        assert not downloads and controller._cancel.is_set() and not controller._retry_download
        assert controller.noticeKey == "gui.runtime.cancelled"
    finally:
        release.set()


def test_cancel_after_retry_ready_before_worker_finished_blocks_auto_start(
    desktop: tuple[DesktopController, ApplicationService, GuiStore], monkeypatch: pytest.MonkeyPatch,
) -> None:
    controller, service, _store = desktop
    service.client = FakeHttpClient()
    controller._set_connection("connected")
    controller._retry_download = True
    controller.cancelAll()
    calls: list[bool] = []
    monkeypatch.setattr(controller, "startDownloads", lambda: calls.append(True))
    controller._on_finished("retry")
    assert not calls and not controller._retry_download and controller._cancel.is_set()


def test_association_write_error_preserves_preview_and_is_visible(
    desktop: tuple[DesktopController, ApplicationService, GuiStore], tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    controller, service, store = desktop
    service.client = FakeHttpClient()
    course = CourseInfo("1", "Offline course", "")
    controller._after_auth([course])
    resource = Resource("Lecture.pdf", "https://example.invalid/lecture.pdf")
    scan = CourseScan(course, str(Path(store.config.save_dir) / "course"),
        [ScannedResource(resource, str(Path(store.config.save_dir) / "course/Lecture.pdf"), False)])
    controller._after_scan([scan])
    previous = deepcopy((controller._course_rows, controller._resource_rows, controller._scans))
    selected = tmp_path / "existing course folder"
    selected.mkdir()
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_args: str(selected))

    def fail_association(*_args: Any, **_kwargs: Any) -> None:
        raise PermissionError("Synthetic mapping write failure")

    monkeypatch.setattr(service, "associate_directory", fail_association)
    controller.associateDirectory(course.id)
    assert (controller._course_rows, controller._resource_rows, controller._scans) == previous
    assert controller.noticeScope == "courses" and controller.noticeLevel == "error"
    assert "Synthetic mapping write failure" in controller.noticeDetail


@pytest.mark.skipif(sys.platform != "win32", reason="PowerShell parsing is Windows-specific")
@pytest.mark.parametrize("frozen", [False, True])
def test_windows_mcp_command_is_valid_powershell_without_execution(
    desktop: tuple[DesktopController, ApplicationService, GuiStore], tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch, frozen: bool,
) -> None:
    controller, _service, _store = desktop
    monkeypatch.setattr(sys, "frozen", frozen, raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "Python folder's copy/python.exe"))
    command = controller.mcpCommand
    assert command.startswith("& '") and "folder''s copy" in command and "app''s data" in command
    binary = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    if not binary.is_file():
        pytest.skip("PowerShell parser is unavailable")
    script = """$reviewTokens=$null; $reviewErrors=$null
[System.Management.Automation.Language.Parser]::ParseInput($env:DOWNLOADER_REVIEW_COMMAND, [ref]$reviewTokens, [ref]$reviewErrors) | Out-Null
if ($reviewErrors.Count -gt 0) { exit 2 }
"""
    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    result = subprocess.run([str(binary), "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
        env=dict(os.environ, DOWNLOADER_REVIEW_COMMAND=command), capture_output=True,
        timeout=15, creationflags=subprocess.CREATE_NO_WINDOW)
    assert result.returncode == 0, result.stderr


def test_posix_mcp_command_round_trips_to_machine_configuration(
    desktop: tuple[DesktopController, ApplicationService, GuiStore], monkeypatch: pytest.MonkeyPatch,
) -> None:
    controller, _service, _store = desktop
    monkeypatch.setattr(sys, "frozen", False, raising=False)
    monkeypatch.setattr(sys, "platform", "linux")
    machine = json.loads(controller.mcpConfig)["mcpServers"]["downloader"]
    assert shlex.split(controller.mcpCommand) == [machine["command"], *machine["args"]]


def test_partial_scan_keeps_available_files_and_qml_details_then_rescan_clears_warning(
    qt_app: QApplication, tmp_path: Path,
) -> None:
    moodle = "https://moodle.telt.unsw.edu.au"
    course = CourseInfo("1", "Original course title", f"{moodle}/course/view.php?id=1")
    failed_page = f"{moodle}/mod/page/view.php?id=4"

    class PartialMoodle(FakeHttpClient):
        page_repaired = False

        def get(self, url: str, *, timeout: int = 30) -> HttpResponse:
            if url == failed_page and not self.page_repaired:
                raise TimeoutError("Offline child-page timeout")
            return super().get(url, timeout=timeout)

    client = PartialMoodle()
    client.add_response(course.url, HttpResponse(200,
        '<a href="/mod/resource/view.php?id=3">Lecture 1</a>'
        '<a href="/mod/page/view.php?id=4">Week 2 readings</a>', course.url))
    client.add_response(failed_page, HttpResponse(200,
        '<a href="/pluginfile.php/4/Lecture%202.pdf">Original attachment</a>', failed_page))
    store = GuiStore(tmp_path / "gui-data", AppConfig(save_dir=str(tmp_path / "materials"),
        cookie_file=str(tmp_path / "missing.json"), file_keywords=[], language="zh"))
    service = ApplicationService(store.config, store.directory, client=client)
    engine, controller, language = create_window(qt_app, store, service, bootstrap=False)
    window = engine.rootObjects()[0]
    try:
        controller._after_auth([course])
        controller.toggleCourse(course.id, True)
        controller.scanSelected()
        until(qt_app, lambda: not controller.busy)
        assert len(controller.resources) == 1 and controller.selectedFiles == 1
        assert all(method != "STREAM" for method, _url in client.request_log)
        assert controller.noticeKey == "gui.runtime.scan_partial"
        failure = controller.scanFailures[0]
        assert failure["scanState"] == "partial_failed" and failure["error"] == "scanner.incomplete"
        assert failure["failures"] == [{"name": "Week 2 readings", "key": "scanner.subpage_failed",
            "detail": "Offline child-page timeout\n" + failed_page}]
        for target_language in ("en", "zh"):
            language.setLanguage(target_language)
            qt_app.processEvents()
            expression = QQmlExpression(QQmlEngine.contextForObject(window), window, "JSON.stringify(previewRows())")
            serialized, _undefined = expression.evaluate()
            assert not expression.hasError()
            preview = json.loads(serialized)
            warning = next(row for row in preview if row.get("scanFailure"))
            assert warning["failures"] == failure["failures"]
            assert warning["id"] == course.id and warning["name"] == course.name
            assert controller.courses[0]["selected"] and controller.selectedFiles == 1

        # Refresh keeps the warning until a scan actually reads the missing page.
        controller._set_courses([course])
        assert controller.scanFailures[0]["failures"] == failure["failures"]
        client.page_repaired = True
        controller.scanSelected()
        until(qt_app, lambda: not controller.busy)
        assert len(controller.resources) == 2 and controller.selectedFiles == 2
        assert not controller.scanFailures
        assert controller.courses[0]["scanState"] == "ready"
        assert controller.courses[0]["error"] == "" and controller.courses[0]["failures"] == []
        assert controller.noticeKey == "gui.runtime.scan_complete"
        assert all(method != "STREAM" for method, _url in client.request_log)
    finally:
        controller.shutdown()
        until(qt_app, lambda: not controller.busy)
        window.close()
        engine.deleteLater()
        controller.deleteLater()
        language.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        qt_app.processEvents()
