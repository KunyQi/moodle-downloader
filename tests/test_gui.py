"""Offline Qt controller and real QML checks with isolated application data."""
from __future__ import annotations

import json
import os
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from threading import Event

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QUICK_BACKEND", "software")
os.environ.setdefault("QT_QUICK_CONTROLS_STYLE", "Basic")

import pytest

pytest.importorskip("PySide6")
from PySide6.QtCore import QCoreApplication, QEvent, QObject, QPointF, Qt, qInstallMessageHandler
from PySide6.QtQml import QQmlEngine, QQmlExpression
from PySide6.QtQuick import QQuickItem
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from moodle_scraper.application import ApplicationService
from moodle_scraper.config import AppConfig
from moodle_scraper.events import TaskEvent
from moodle_scraper.gui.__main__ import create_window
from moodle_scraper.gui.controller import DesktopController
from moodle_scraper.gui.language import LanguageController
from moodle_scraper.gui.storage import GuiStore
from moodle_scraper.http import FakeHttpClient, HttpResponse
from moodle_scraper.i18n import get_language, set_language
from moodle_scraper.scanner import CourseInfo
from pdf_fixtures import make_pdf_bytes


_MOODLE = "https://moodle.telt.unsw.edu.au"


class FakeMoodle(FakeHttpClient):
    """Known courses and gated work; none of these URLs reaches the network."""

    def __init__(self) -> None:
        super().__init__()
        self.scan_started = Event()
        self.scan_release = Event()
        self.scan_release.set()
        self.stream_started = Event()
        self.stream_release = Event()
        self.stream_release.set()
        self.stream_calls: list[str] = []
        self.add_response(
            f"{_MOODLE}/my/",
            HttpResponse(200, '<a href="/course/view.php?id=95383">Physics</a>'
                         '<a href="/course/view.php?id=98120">Mathematics</a>', f"{_MOODLE}/my/"),
        )
        for number, course_id in enumerate(["95383", "98120"], 1):
            url = f"{_MOODLE}/course/view.php?id={course_id}"
            self.add_response(url, HttpResponse(
                200, f'<a href="/mod/resource/view.php?id={number}">Lecture {number}</a>', url,
            ))
            self.add_stream(f"{_MOODLE}/mod/resource/view.php?id={number}", [make_pdf_bytes()])

    def get(self, url: str, *, timeout: int = 30) -> HttpResponse:
        if "/course/view.php" in url:
            self.scan_started.set()
            if not self.scan_release.wait(timeout=5):
                raise TimeoutError("Test did not release the fake course scan")
        return super().get(url, timeout=timeout)

    def get_stream(
        self, url: str, *, timeout: int = 30, chunk_size: int = 8192,
    ) -> Iterator[bytes]:
        self.stream_calls.append(url)
        self.stream_started.set()
        if not self.stream_release.wait(timeout=5):
            raise TimeoutError("Test did not release the fake download")
        yield from super().get_stream(url, timeout=timeout, chunk_size=chunk_size)


@pytest.fixture(scope="session")
def qt_app() -> Iterator[QApplication]:
    app = QApplication.instance() or QApplication([])
    app.setQuitOnLastWindowClosed(False)
    yield app


def _until(app: QApplication, predicate: Callable[[], bool], timeout: float = 5) -> None:
    deadline = time.monotonic() + timeout
    while not predicate():
        app.processEvents()
        if time.monotonic() >= deadline:
            raise AssertionError("Qt condition did not become true before the deadline")
        QTest.qWait(5)
    app.processEvents()


@pytest.fixture()
def gui(
    qt_app: QApplication, tmp_path: Path,
) -> Iterator[tuple[DesktopController, LanguageController, GuiStore, FakeMoodle]]:
    previous_language = get_language()
    initial = AppConfig(
        cookie_file=str(tmp_path / "absent-cookie.json"),
        save_dir=str(tmp_path / "materials"), language="zh",
        file_keywords=[], max_workers=2,
    )
    store = GuiStore(tmp_path / "application-data", initial)
    language = LanguageController("zh")
    client = FakeMoodle()
    service = ApplicationService(store.config, store.directory, client=client)
    controller = DesktopController(store, language, service=service)
    try:
        yield controller, language, store, client
    finally:
        client.scan_release.set()
        client.stream_release.set()
        controller.shutdown()
        _until(qt_app, lambda: not controller.busy)
        controller.flush()
        controller.deleteLater()
        language.deleteLater()
        qt_app.processEvents()
        set_language(previous_language)


@pytest.mark.parametrize("settings_open", [False, True])
def test_browser_start_failure_is_visible_and_retryable(
    qt_app: QApplication, tmp_path: Path, settings_open: bool,
) -> None:
    from moodle_scraper.auth import AuthError

    release = Event()

    class FailedBrowserService(ApplicationService):
        def authenticate(self, interactive: bool = True) -> list[CourseInfo]:
            self._emit(TaskEvent(kind="message", key="auth.preparing_browser", params={"browser": "Edge"}))
            if not release.wait(timeout=5):
                raise TimeoutError("Offline test did not release startup")
            raise AuthError(key="auth.browser_start_failed", params={"browser": "Edge", "error": "synthetic missing driver module"})

    store = GuiStore(tmp_path / "startup-error", AppConfig(cookie_file=str(tmp_path / "absent.json")))
    service = FailedBrowserService(store.config, store.directory)
    engine, controller, language = create_window(qt_app, store, service, bootstrap=False)
    window = engine.rootObjects()[0]
    try:
        controller.connectMoodle()
        _until(qt_app, lambda: controller.noticeKey == "auth.preparing_browser")
        assert controller.busy and controller.noticeScope == "connection"
        if settings_open:
            controller.setPage("settings")
        release.set()
        _until(qt_app, lambda: not controller.busy)
        assert controller.connectionState == "error"
        assert controller.noticeKey == "auth.browser_start_failed"
        assert controller.noticeLevel == "error" and controller.noticeScope == "connection"
        assert "synthetic missing driver module" in controller.noticeDetail
        assert controller.activity[-1]["level"] == "error"
        assert controller.page == ("settings" if settings_open else "home")
        feedback = QQmlExpression(QQmlEngine.contextForObject(window), window,
                                 'noticeVisible("settings")' if settings_open else 'noticeVisible("connection")')
        visible, undefined = feedback.evaluate()
        assert not feedback.hasError() and not undefined and visible
        controller.setPage("home")
        button = window.findChild(QQuickItem, "connectButton")
        assert button is not None and button.isEnabled()
        for target in ("en", "zh"):
            language.setLanguage(target)
            qt_app.processEvents()
            assert controller.noticeKey == "auth.browser_start_failed"
            assert "Edge" in language.text(controller.noticeKey, controller.noticeParams)
    finally:
        release.set()
        controller.shutdown()
        _until(qt_app, lambda: not controller.busy)
        window.close()
        engine.deleteLater()
        controller.deleteLater()
        language.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        qt_app.processEvents()


def _connect(app: QApplication, controller: DesktopController) -> None:
    controller.connectMoodle()
    _until(app, lambda: not controller.busy)
    assert controller.connected
    assert controller.totalCourses == 2
    assert controller.noticeKey == "gui.runtime.connected"
    assert controller.noticeLevel == "success"
    assert controller.noticeScope == "connection"


@pytest.mark.parametrize("state", ["offline", "checking", "connecting", "error", "expired"])
def test_unconnected_workspace_only_allows_home_and_settings(
    qt_app: QApplication,
    gui: tuple[DesktopController, LanguageController, GuiStore, FakeMoodle],
    monkeypatch: pytest.MonkeyPatch, state: str,
) -> None:
    controller, _language, store, client = gui
    assert controller.page == "home" and controller.welcome
    controller._set_connection(state)
    for current in ("home", "settings"):
        controller.setPage(current)
        for protected in ("courses", "tasks", "library"):
            controller.setPage(protected)
            assert controller.page == current
            assert controller.welcome == (current == "home")

    def no_dialog(*args: object, **kwargs: object) -> str:
        raise AssertionError("A locked feature must not open a file dialog")

    monkeypatch.setattr("moodle_scraper.gui.controller.QFileDialog.getExistingDirectory", no_dialog)
    monkeypatch.setattr("moodle_scraper.gui.controller.QFileDialog.getSaveFileName", no_dialog)
    controller.addCourse("12345")
    controller.refreshCourses()
    controller.openLocalLibrary()
    controller.reindexLibrary()
    assert not hasattr(controller, "buildPlan") and not hasattr(controller, "exportMaterials")
    controller.associateDirectory("12345")
    controller.openFile("test.pdf")
    controller.openDirectory("test-folder")
    controller.revealFile("test.pdf")
    assert controller.chooseLibraryDirectory() == ""
    assert not controller._submit("index", lambda: no_dialog(), lambda result: None)
    assert not controller.busy and not controller.connected
    assert client.request_log == [] and not controller.courses
    controller.saveSettings(str(store.directory / "materials"), 12, "edge", "", "pdf")
    assert controller.noticeKey == "gui.runtime.saved"
    assert controller.page == "settings"


@pytest.mark.parametrize("cached", [False, True])
def test_settings_remain_open_when_connection_finishes(
    qt_app: QApplication, tmp_path: Path, cached: bool,
) -> None:
    release = Event()

    class GatedConnection(ApplicationService):
        def authenticate(self, interactive: bool = True) -> list[CourseInfo]:
            while not release.wait(0.005):
                self._check_cancelled()
            return self.list_courses()

    store = GuiStore(tmp_path / "connection-home", AppConfig(cookie_file=str(tmp_path / "absent.json")))
    service = GatedConnection(store.config, store.directory, client=FakeMoodle())
    language = LanguageController("zh")
    controller = DesktopController(store, language, service)
    try:
        if cached:
            Path(store.config.cookie_file).write_text("[]", encoding="utf-8")
            controller.bootstrap()
        else:
            controller.connectMoodle()
        assert controller.busy and not controller.connected
        controller.setPage("settings")
        controller.saveSettings(str(tmp_path / "new-destination"), 8, "chrome", "notes", "pdf")
        release.set()
        _until(qt_app, lambda: not controller.busy)
        assert controller.connected and controller.page == "settings" and not controller.welcome
        assert controller.settings["browser"] == "chrome"
        controller.setPage("home")
        assert controller.page == "courses" and not controller.welcome
        controller.connectMoodle()
        assert controller.page == "courses" and not controller.busy
    finally:
        release.set()
        controller.shutdown()
        _until(qt_app, lambda: not controller.busy)
        controller.deleteLater()
        language.deleteLater()
        qt_app.processEvents()


def _visual_item(root: QQuickItem, name: str) -> QQuickItem | None:
    """ListView delegates belong to the visual tree, not the QObject tree."""
    if root.objectName() == name:
        return root
    for child in root.childItems():
        result = _visual_item(child, name)
        if result is not None:
            return result
    return None


def _visual_children(root: QQuickItem) -> Iterator[QQuickItem]:
    """Include instantiated delegates and control labels in layout assertions."""
    yield root
    for child in root.childItems():
        yield from _visual_children(child)


def _not_in_dock(root: QQuickItem, name: str) -> bool:
    item = _visual_item(root, name)
    return item is None or (not item.isVisible() and not item.isEnabled())


def _scene_geometry(item: QQuickItem) -> tuple[float, float, float, float]:
    position = item.mapToScene(QPointF(0, 0))
    return position.x(), position.y(), item.width(), item.height()


def _text_alignment(item: QQuickItem) -> int:
    # QQuickText's private enum has no PySide converter; convert it in QML.
    expression = QQmlExpression(QQmlEngine.contextForObject(item), item, "Number(horizontalAlignment)")
    value, undefined = expression.evaluate()
    assert not expression.hasError() and not undefined
    return int(value)


def _click_item(app: QApplication, window: QObject, item: QQuickItem) -> None:
    assert item.isVisible() and item.isEnabled()
    point = item.mapToScene(QPointF(item.width() / 2, item.height() / 2)).toPoint()
    QTest.mouseClick(window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, point)
    app.processEvents()


def _assert_primary_action_fits(app: QApplication, primary: QQuickItem) -> None:
    """Check the rendered label, rather than only the Button's assigned text."""
    text = primary.property("text")
    assert isinstance(text, str) and text and not text.startswith("gui.")
    labels = [item for item in _visual_children(primary)
              if item is not primary and item.property("text") == text and item.isVisible()]
    assert labels, "The main action must have a visible label"
    label = labels[-1]

    def layout_ready() -> bool:
        return label.width() >= label.implicitWidth() - 1 and not label.property("truncated")

    # Text bindings update synchronously; Qt Quick applies layout on its next frame.
    _until(app, layout_ready)
    assert label.width() >= label.implicitWidth() - 1
    assert not label.property("truncated")


def _assert_control_inside_content(window: QObject, control: QQuickItem) -> None:
    """Check hit areas, labels and icons; decorative shadows may extend outside."""
    assert control.isVisible()
    for item in _visual_children(control):
        if not item.isVisible() or item.width() <= 0 or item.height() <= 0:
            continue
        if item is not control and not isinstance(item.property("text"), str) and not item.inherits("QQuickImage"):
            continue
        ancestor = item
        shadow = False
        while ancestor is not None and ancestor is not control:
            shadow = shadow or ancestor.objectName().startswith("shadow")
            ancestor = ancestor.parentItem()
        if shadow:
            continue
        x, y, width, height = _scene_geometry(item)
        assert x >= 0 and x + width <= int(window.property("width")), control.objectName()
        assert y >= 0 and y + height <= int(window.property("height")), control.objectName()
        ancestor = item.parentItem()
        while ancestor is not None:
            if ancestor.clip():
                left, top, ancestor_width, ancestor_height = _scene_geometry(ancestor)
                assert x >= left - 1 and x + width <= left + ancestor_width + 1, control.objectName()
                assert y >= top - 1 and y + height <= top + ancestor_height + 1, control.objectName()
            ancestor = ancestor.parentItem()


def test_language_switch_preserves_search_selection_and_active_worker(
    qt_app: QApplication,
    gui: tuple[DesktopController, LanguageController, GuiStore, FakeMoodle],
) -> None:
    controller, language, _store, client = gui
    set_language("zh")
    controller.bootstrap()
    assert client.request_log == []
    _connect(qt_app, controller)
    controller.toggleCourse("95383", True)
    controller.setSearch("Phys")
    client.scan_release.clear()
    try:
        controller.scanSelected()
        _until(qt_app, client.scan_started.is_set)
        workers = tuple(id(worker) for worker in controller._workers.values())
        language.setLanguage("en")
        qt_app.processEvents()
        assert language.language == "en"
        assert language.revision == 1
        assert get_language() == "zh"
        assert controller.busy
        assert tuple(id(worker) for worker in controller._workers.values()) == workers
        assert controller.search == "Phys"
        assert controller.selectedCourses == 1
        assert controller.courses[0]["id"] == "95383"
        assert controller.courses[0]["selected"]
        assert client.stream_calls == []
        assert controller.scanProgress["active"]
        assert controller.scanProgress["indeterminate"]
        assert controller.scanProgress["courseTotal"] == 1
    finally:
        client.scan_release.set()
    _until(qt_app, lambda: not controller.busy)
    assert not controller.scanProgress["active"]
    assert controller.phase == 2
    assert controller.selectedFiles == 1


def test_scanning_waits_for_confirmation_then_downloads_the_course_queue(
    qt_app: QApplication,
    gui: tuple[DesktopController, LanguageController, GuiStore, FakeMoodle],
) -> None:
    controller, language, _store, client = gui
    _connect(qt_app, controller)
    controller.selectAllCourses(True)
    controller.scanSelected()
    _until(qt_app, lambda: not controller.busy)
    assert controller.phase == 2
    assert controller.selectedFiles == 2
    assert client.stream_calls == []
    assert all(not Path(row["path"]).exists() for row in controller.resources)
    assert controller.tasks == []

    client.stream_release.clear()
    try:
        controller.startDownloads()
        _until(qt_app, client.stream_started.is_set)
        _until(qt_app, lambda: any(row["state"] == "downloading" for row in controller.tasks))
        assert controller.page == "tasks"
        assert len(client.stream_calls) == 1
        assert any(row["state"] == "queued" for row in controller.tasks)
        workers = tuple(id(worker) for worker in controller._workers.values())
        language.setLanguage("en")
        qt_app.processEvents()
        assert tuple(id(worker) for worker in controller._workers.values()) == workers
        assert controller.selectedCourses == 2
        assert controller.selectedFiles == 2
    finally:
        client.stream_release.set()
    _until(qt_app, lambda: not controller.busy)
    assert len(client.stream_calls) == 2
    assert all(task["state"] == "completed" for task in controller.tasks)
    assert sum(task["new"] for task in controller.tasks) == 2
    assert controller.selectedFiles == 0
    assert controller.noticeKey == "gui.runtime.download_complete"
    assert controller.noticeLevel == "success"
    assert controller.noticeScope == "tasks"
    assert all(row["exists"] for row in controller.resources)
    assert all(row["pending"] == 0 and row["existing"] == 1 for row in controller.courses)
    controller.viewTaskMaterials(controller.tasks[0]["id"])
    assert controller.page == "library" and len(controller.materials) == 1
    assert controller.materials[0]["course"] == controller.tasks[0]["courseName"]
    for row in controller.resources:
        assert Path(row["path"]).read_bytes() == make_pdf_bytes()


def test_changed_settings_discard_an_inflight_scan_preview(
    qt_app: QApplication, tmp_path: Path,
    gui: tuple[DesktopController, LanguageController, GuiStore, FakeMoodle],
) -> None:
    controller, _language, _store, client = gui
    _connect(qt_app, controller)
    controller.toggleCourse("95383", True)
    client.scan_release.clear()
    try:
        controller.scanSelected()
        _until(qt_app, client.scan_started.is_set)
        controller.saveSettings(str(tmp_path / "new-root"), 3, "", "", ".pdf")
    finally:
        client.scan_release.set()
    _until(qt_app, lambda: not controller.busy)
    assert controller.resources == []
    assert controller.phase == 0
    assert controller.noticeKey == "gui.runtime.rescan_required"
    assert all(Path(row["directory"]).is_relative_to(tmp_path / "new-root") for row in controller.courses)
    assert client.stream_calls == []


def test_scan_session_expiry_clears_the_gui_connection(
    qt_app: QApplication,
    gui: tuple[DesktopController, LanguageController, GuiStore, FakeMoodle],
) -> None:
    controller, language, _store, client = gui
    _connect(qt_app, controller)
    course = f"{_MOODLE}/course/view.php?id=95383"
    client.add_response(course, HttpResponse(200, "Log in", f"{_MOODLE}/login/index.php"))
    controller.toggleCourse("95383", True)
    controller.scanSelected()
    _until(qt_app, lambda: not controller.busy)
    assert controller.connectionState == "expired"
    assert controller.page == "home" and controller.welcome
    assert not controller.connected
    assert controller.service.client is None
    assert controller.noticeKey == "auth.session_expired"
    assert controller.noticeLevel == "error"
    assert controller.noticeScope == "connection"
    assert controller.courses[0 if controller.courses[0]["id"] == "95383" else 1]["error"] == "auth.session_expired"
    failures = controller.scanFailures
    assert len(failures) == 1 and failures[0]["id"] == "95383"
    controller.setSearch("no matching course")
    assert controller.courses == []
    assert controller.scanFailures == failures
    language.setLanguage("en")
    assert "expired" in language.text("auth.session_expired")


def test_retry_of_cancelled_download_preserves_the_confirmed_file_subset(
    qt_app: QApplication,
    gui: tuple[DesktopController, LanguageController, GuiStore, FakeMoodle],
) -> None:
    controller, _language, _store, client = gui
    course = f"{_MOODLE}/course/view.php?id=95383"
    second_url = f"{_MOODLE}/mod/resource/view.php?id=3"
    client.add_response(course, HttpResponse(200,
        '<a href="/mod/resource/view.php?id=1">Lecture 1</a>'
        '<a href="/mod/resource/view.php?id=3">Lecture 3</a>', course))
    client.add_stream(second_url, [make_pdf_bytes("unselected")])
    _connect(qt_app, controller)
    controller.toggleCourse("95383", True)
    controller.scanSelected()
    _until(qt_app, lambda: not controller.busy)
    omitted = next(row for row in controller.resources if row["url"] == second_url)
    controller.toggleResource(omitted["id"], False)
    client.stream_release.clear()
    try:
        controller.startDownloads()
        _until(qt_app, client.stream_started.is_set)
        controller.cancelAll()
        assert any(row["state"] == "cancelling" for row in controller.tasks)
    finally:
        client.stream_release.set()
    _until(qt_app, lambda: not controller.busy)
    cancelled = next(task for task in controller.tasks if task["courseId"] == "95383")
    assert cancelled["state"] == "cancelled"
    original_id = cancelled["id"]
    assert controller.noticeKey == "gui.runtime.cancelled"
    assert controller.noticeLevel == "info"
    assert controller.noticeScope == "tasks"
    controller.retryTask(original_id)
    _until(qt_app, lambda: not controller.busy)
    assert second_url not in client.stream_calls
    assert not Path(omitted["path"]).exists()
    assert len(controller.tasks) == 2
    assert next(task for task in controller.tasks if task["id"] == original_id)["state"] == "cancelled"
    assert next(task for task in controller.tasks if task["id"] != original_id)["state"] == "completed"


def test_local_index_can_run_after_an_earlier_cancel(
    qt_app: QApplication, tmp_path: Path,
    gui: tuple[DesktopController, LanguageController, GuiStore, FakeMoodle],
) -> None:
    controller, _language, store, _client = gui
    _connect(qt_app, controller)
    root = tmp_path / "offline-library"
    (root / "Physics").mkdir(parents=True)
    (root / "Physics" / "Overview.md").write_text("Local material", encoding="utf-8")
    (root / "Mathematics").mkdir()
    (root / "Mathematics" / "Overview.md").write_text("Another local material", encoding="utf-8")
    controller.saveSettings(str(root), 2, "edge", "", ".pdf, .md")
    controller.cancelAll()
    controller.reindexLibrary()
    _until(qt_app, lambda: not controller.busy)
    controller.setLibraryWeek("unknown")
    assert len(controller.materials) == 2
    assert controller.mcpStatus["indexed"]
    assert controller.mcpStatus["materials"] == 2
    assert controller.mcpStatus["courses"] == 2


def test_settings_and_history_persist_atomically_in_the_application_directory(
    gui: tuple[DesktopController, LanguageController, GuiStore, FakeMoodle],
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    controller, language, store, _client = gui
    with store.config_path.open("a", encoding="utf-8") as file:
        file.write('\n# preserve extension settings\n[custom]\nvalue = "keep"\n')
    replacements: list[tuple[Path, Path]] = []
    original_replace = os.replace

    def record_replace(source: str | Path, destination: str | Path) -> None:
        replacements.append((Path(source), Path(destination)))
        original_replace(source, destination)

    monkeypatch.setattr(os, "replace", record_replace)
    controller.saveSettings(str(tmp_path / "new-materials"), 8, "edge", "lecture，notes", "pdf,pptx")
    language.setLanguage("en")
    assert controller.appearance == "flat"
    controller.setAppearance("tactile")
    controller._task_rows = [{"id": "old", "state": "downloading"}, {"id": "done", "state": "completed"}]
    controller._activity = [
        {"key": "auth.browser_session_waiting", "params": {}, "level": "info"},
        {"key": "auth.browser_session_imported", "params": {}, "level": "success"},
        {"key": "auth.restoring_browser_session", "params": {}, "level": "info"},
        {"key": "gui.runtime.connected", "params": {"count": 2}, "level": "success"},
    ]
    controller.flush()
    loaded = AppConfig.load(store.config_path)
    assert loaded.max_workers == 8
    assert loaded.file_keywords == ["lecture", "notes"]
    assert loaded.file_extensions == [".pdf", ".pptx"]
    assert loaded.language == "en"
    assert "# preserve extension settings" in store.config_path.read_text(encoding="utf-8")
    assert 'value = "keep"' in store.config_path.read_text(encoding="utf-8")
    assert any(target == store.config_path for _source, target in replacements)
    assert any(target == store.state_path for _source, target in replacements)
    assert all(source.parent == target.parent for source, target in replacements)
    assert list(store.directory.glob("*.tmp")) == []
    reopened = GuiStore(store.directory)
    assert reopened.state["appearance"] == "tactile"
    assert [row["state"] for row in reopened.state["tasks"]] == ["interrupted", "completed"]
    assert reopened.state["activity"] == [{"key": "gui.runtime.connected", "params": {"count": 2}, "level": "success"}]
    assert json.loads(store.state_path.read_text(encoding="utf-8"))["tasks"][0]["state"] == "downloading"


def test_failed_settings_replace_preserves_the_saved_and_in_memory_config(
    gui: tuple[DesktopController, LanguageController, GuiStore, FakeMoodle],
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    controller, language, store, _client = gui
    before = store.config_path.read_bytes()
    workers = store.config.max_workers
    existing_file = tmp_path / "existing-file.txt"
    existing_file.write_text("Cannot save course folders here", encoding="utf-8")
    for directory, message_key in ((" ", "gui.runtime.directory_required"),
                                   (str(existing_file), "gui.runtime.directory_is_file")):
        controller.saveSettings(directory, 12, "edge", "changed", "pdf")
        assert controller.noticeKey == message_key
        assert controller.noticeLevel == "error" and controller.noticeScope == "settings"
        assert store.config_path.read_bytes() == before
        assert store.config.max_workers == workers
    original_replace = os.replace

    def fail_settings_replace(source: str | Path, destination: str | Path) -> None:
        if Path(destination) == store.config_path:
            raise OSError("Simulated atomic replace failure")
        original_replace(source, destination)

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", fail_settings_replace)
        controller.saveSettings(str(tmp_path / "changed"), 12, "edge", "", "pdf")
    assert store.config_path.read_bytes() == before
    assert store.config.max_workers == workers
    assert controller.noticeKey == "gui.runtime.error"
    feedback = (controller.noticeKey, controller.noticeParams, controller.noticeLevel,
                controller.noticeScope, controller.noticeDetail)
    assert feedback == ("gui.runtime.error", {}, "error", "settings", "Simulated atomic replace failure")
    for target_language in ("en", "zh"):
        language.setLanguage(target_language)
        assert (controller.noticeKey, controller.noticeParams, controller.noticeLevel,
                controller.noticeScope, controller.noticeDetail) == feedback
        assert controller.noticeDetail not in language.text(controller.noticeKey, controller.noticeParams)


@pytest.mark.parametrize(("width", "height"), [(960, 660), (1180, 780)])
def test_real_qml_loads_and_switches_language_without_losing_focus_or_selection(
    qt_app: QApplication, tmp_path: Path,
    width: int, height: int,
) -> None:
    store = GuiStore(tmp_path / "gui-data", AppConfig(
        cookie_file=str(tmp_path / "absent-cookie.json"),
        save_dir=str(tmp_path / "materials"), language="zh", file_keywords=[],
    ))
    client = FakeMoodle()
    service = ApplicationService(store.config, store.directory, client=client)
    warnings: list[str] = []

    def collect_qml_messages(message_type: object, context: object, message: str) -> None:
        if ".qml:" in message or any(error in message for error in ("ReferenceError", "TypeError", "Binding loop")):
            warnings.append(message)

    previous_handler = qInstallMessageHandler(collect_qml_messages)
    previous_language = get_language()
    try:
        engine, controller, language = create_window(qt_app, store, service=service, bootstrap=False)
    except Exception:
        qInstallMessageHandler(previous_handler)


        raise
    engine.warnings.connect(lambda errors: warnings.extend(error.toString() for error in errors))
    try:
        assert engine.rootObjects(), "\n".join(warnings)
        window = engine.rootObjects()[0]
        assert int(window.property("width")) == 1180
        assert int(window.property("height")) == 780
        logos = [item for item in _visual_children(window.contentItem())
                 if item.inherits("QQuickImage") and item.isVisible()
                 and str(item.property("source").toString()).endswith("unsw-logo.png")]
        assert len(logos) == 1, "The connection home keeps the crest without duplicating it in navigation"
        _connect(qt_app, controller)
        primary = _visual_item(window.contentItem(), "coursePrimaryAction")
        assert primary is not None and not primary.isEnabled()
        controller.toggleCourse("95383", True)
        controller.setSearch("Phys")
        window.setProperty("width", width)
        window.setProperty("height", height)
        window.requestActivate()
        qt_app.processEvents()
        search = window.findChild(QQuickItem, "globalSearch")
        assert search is not None
        search.forceActiveFocus()
        _until(qt_app, lambda: window.activeFocusItem() == search)
        _until(qt_app, lambda: _visual_item(window.contentItem(), "courseSelect_95383") is not None)
        checkbox = _visual_item(window.contentItem(), "courseSelect_95383")
        assert checkbox is not None
        assert checkbox.property("checked")
        original_search = search
        items: dict[str, QQuickItem] = {}
        for name in ("coursePrimaryAction", "feedbackSlot", "inlineFeedback", "courseListViewport"):
            item = _visual_item(window.contentItem(), name)
            assert item is not None, f"Missing utility layout element: {name}"
            items[name] = item
        dock = _visual_item(window.contentItem(), "bottomDock")
        assert dock is not None and dock.isVisible()
        _until(qt_app, lambda: not dock.property("transitioning"))
        dock_x, dock_top, dock_width, dock_height = _scene_geometry(dock)
        assert 0 <= dock_x and dock_x + dock_width <= width
        assert 64 <= dock_height <= 100
        assert dock_top >= height - 120 and dock_top + dock_height <= height
        previous_right = dock_x
        nav_top: float | None = None
        for page in ("courses", "tasks", "library", "settings"):
            entry = _visual_item(window.contentItem(), "nav_" + page)
            assert entry is not None
            _assert_control_inside_content(window, entry)
            left, top, entry_width, entry_height = _scene_geometry(entry)
            assert left >= previous_right - 1
            assert dock_top <= top and top + entry_height <= dock_top + dock_height
            assert nav_top is None or abs(top - nav_top) <= 1
            nav_top = top
            previous_right = left + entry_width
        assert int(window.property("minimumWidth")) == 960
        assert int(window.property("minimumHeight")) == 660
        assert items["feedbackSlot"].height() == 40
        heading = _visual_item(window.contentItem(), "pageHeading")
        assert heading is not None and heading.isVisible()
        assert _text_alignment(heading) != int(Qt.AlignmentFlag.AlignHCenter)
        list_left, list_top, list_width, list_height = _scene_geometry(items["courseListViewport"])
        assert 40 <= list_left <= 56 and list_width >= width - 112
        assert list_top + list_height < dock_top
        # One matching course must not grow into a large, mostly empty card.
        assert 0 < items["courseListViewport"].height() <= 200

        def click_preference(kind: str, value: str) -> None:
            button = _visual_item(window.contentItem(), f"{kind}_{value}")
            assert button is not None
            if kind == "appearance":
                controller.setAppearance(value)
            else:
                _click_item(qt_app, window, button)
            subject = language if kind == "language" else controller
            _until(qt_app, lambda: getattr(subject, kind) == value)
            assert store.state["appearance"] == controller.appearance

        preference_changes = (("language", "en"), ("appearance", "tactile"),
                              ("language", "zh"), ("appearance", "flat"))
        for kind, value in preference_changes:
            click_preference(kind, value)
            _until(qt_app, lambda: search.property("placeholderText") == language.text("gui.search_courses"))
            assert window.activeFocusItem() == original_search
            assert window.findChild(QQuickItem, "globalSearch") == original_search
            assert search.property("text") == "Phys"
            assert controller.search == "Phys"
            assert controller.selectedCourses == 1
            checkbox = _visual_item(window.contentItem(), "courseSelect_95383")
            assert checkbox is not None and checkbox.property("checked")
            assert search.width() > 0
            search_position = search.mapToScene(QPointF(0, 0))
            assert 0 <= search_position.x() < width
            assert search_position.x() + search.width() <= width
            _assert_primary_action_fits(qt_app, items["coursePrimaryAction"])
            missing = [item.property("text") for item in _visual_children(window.contentItem())
                       if isinstance(item.property("text"), str)
                       and item.property("text").startswith("gui.")]
            assert missing == []

        primary = items["coursePrimaryAction"]
        for appearance in ("flat", "tactile"):
            controller.setAppearance(appearance)
            pointer = primary.mapToScene(QPointF(primary.width() / 2, primary.height() / 2)).toPoint()
            QTest.mouseMove(window, pointer)
            QTest.qWait(160)
            background = primary.property("background")
            assert primary.property("hovered") and background.property("shadowVisible")
            QTest.mousePress(window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, pointer)
            qt_app.processEvents()
            assert primary.property("down") and background.property("pressed")
            assert not background.property("shadowVisible")
            outside = dock.mapToScene(QPointF(1, 1)).toPoint()
            QTest.mouseMove(window, outside)
            QTest.mouseRelease(window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, outside)
            qt_app.processEvents()
            assert not primary.property("down") and not controller.busy
        controller.setAppearance("flat")
        search.forceActiveFocus()

        stable_names = ("coursePrimaryAction", "feedbackSlot", "courseListViewport")
        original_geometry = {name: _scene_geometry(items[name]) for name in stable_names}
        controller._notice("gui.runtime.error", level="error", detail="Offline test error")
        qt_app.processEvents()
        assert items["inlineFeedback"].property("text") == language.text("gui.runtime.error")
        assert "Offline test error" not in items["inlineFeedback"].property("text")
        assert {name: _scene_geometry(items[name]) for name in stable_names} == original_geometry
        controller.dismissNotice()
        qt_app.processEvents()
        assert {name: _scene_geometry(items[name]) for name in stable_names} == original_geometry

        local_course = Path(store.config.save_dir) / "Physics"
        local_course.mkdir(parents=True)
        (local_course / "Overview.md").write_text("Offline local material", encoding="utf-8")
        controller.reindexLibrary()
        _until(qt_app, lambda: not controller.busy)
        page_controls = {
            "tasks": (),
            "library": ("globalSearch", "libraryCourseFilter", "libraryKindFilter", "libraryWeekFilter"),
            "settings": ("saveDirectory", "workerCount", "saveSettingsButton"),
        }
        for page in ("tasks", "library", "settings"):
            entry = _visual_item(window.contentItem(), f"nav_{page}")
            assert entry is not None
            _click_item(qt_app, window, entry)
            _until(qt_app, lambda: controller.page == page)
            _assert_control_inside_content(window, heading)
            assert _text_alignment(heading) != int(Qt.AlignmentFlag.AlignHCenter)
            for target_appearance, target_language in (("flat", "en"), ("flat", "zh"),
                                                       ("tactile", "en"), ("tactile", "zh")):
                controller.setAppearance(target_appearance)
                language.setLanguage(target_language)
                qt_app.processEvents()
                QTest.qWait(20)
                for name in page_controls[page]:
                    control = _visual_item(window.contentItem(), name)
                    assert control is not None
                    _assert_control_inside_content(window, control)
            back = _visual_item(window.contentItem(), "nav_courses")
            assert back is not None
            _click_item(qt_app, window, back)
            _until(qt_app, lambda: controller.page == "courses")
        assert controller.search == "Phys"
        assert controller.selectedCourses == 1
        assert checkbox.property("checked")

        search.forceActiveFocus()
        client.scan_release.clear()
        try:
            controller.scanSelected()
            _until(qt_app, client.scan_started.is_set)
            workers = tuple(id(worker) for worker in controller._workers.values())
            controller.scanSelected()
            assert tuple(id(worker) for worker in controller._workers.values()) == workers
            assert not items["coursePrimaryAction"].isEnabled()
            for kind, value in preference_changes:
                click_preference(kind, value)
                assert controller.busy
                assert tuple(id(worker) for worker in controller._workers.values()) == workers
                assert window.activeFocusItem() == original_search
                assert controller.search == "Phys" and controller.selectedCourses == 1
                _assert_primary_action_fits(qt_app, items["coursePrimaryAction"])
            window.close()
            close_dialog = window.findChild(QObject, "closeDialog")
            assert close_dialog is not None
            _until(qt_app, lambda: bool(close_dialog.property("visible")))
            assert window.isVisible() and controller.busy
            stay = _visual_item(window.contentItem(), "stayButton")
            assert stay is not None
            _click_item(qt_app, window, stay)
            _until(qt_app, lambda: not close_dialog.property("visible"))
            assert window.isVisible() and controller.busy and not controller._cancel.is_set()
        finally:
            client.scan_release.set()
        _until(qt_app, lambda: not controller.busy)
        assert controller.phase == 2 and controller.selectedFiles == 1
        _assert_primary_action_fits(qt_app, items["coursePrimaryAction"])
        details = [item for item in _visual_children(window.contentItem())
                   if item.inherits("QQuickAbstractButton") and item.isVisible()
                   and item.objectName().startswith("resourceDetails_")]
        assert details
        _click_item(qt_app, window, details[0])
        dialog = window.findChild(QObject, "detailDialog")
        assert dialog is not None
        _until(qt_app, lambda: bool(dialog.property("visible")))
        header = dialog.property("header")
        assert isinstance(header, QQuickItem)
        for target_language in ("en", "zh"):
            language.setLanguage(target_language)
            qt_app.processEvents()
            assert header.property("text") == language.text("gui.details")
            _assert_control_inside_content(window, header)
        QTest.keyClick(window, Qt.Key.Key_Escape)
        _until(qt_app, lambda: not dialog.property("visible"))
        assert controller.phase == 2
        assert warnings == []
        assert get_language() == previous_language
        assert client.stream_calls == []
        assert int(window.property("width")) == width
    finally:
        if engine.rootObjects():
            engine.rootObjects()[0].close()
        controller.shutdown()
        _until(qt_app, lambda: not controller.busy)
        engine.deleteLater()
        controller.deleteLater()
        language.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        qt_app.processEvents()
        qInstallMessageHandler(previous_handler)


@pytest.mark.parametrize("appearance", ["flat", "tactile"])
def test_normal_browser_sign_in_choices_and_cancel_controls(
    qt_app: QApplication, tmp_path: Path,
    appearance: str,
) -> None:
    """Exercise normal sign-in, browser choice and cancellation entirely offline."""
    class NormalSignInService(ApplicationService):
        def __init__(self, store: GuiStore) -> None:
            super().__init__(store.config, store.directory, client=FakeMoodle())
            self.authentication_calls: list[bool] = []
            self.release = Event()

        def authenticate(self, interactive: bool = True) -> list[CourseInfo]:
            self.authentication_calls.append(interactive)
            self._emit(TaskEvent(kind="message", key="auth.preparing_browser", params={"browser": "Edge"}))
            while not self.release.wait(0.005):
                self._check_cancelled()
            self._check_cancelled()
            return super().authenticate(interactive=interactive)

    store = GuiStore(tmp_path / "normal-sign-in-gui", AppConfig(
        cookie_file=str(tmp_path / "absent-session.json"),
        save_dir=str(tmp_path / "materials"), language="en", file_keywords=[],
    ))
    store.state["appearance"] = appearance
    service = NormalSignInService(store)
    engine, controller, language = create_window(qt_app, store, service=service, bootstrap=False)
    window = engine.rootObjects()[0]
    window.setWidth(960)
    window.setHeight(660)
    window.requestActivate()
    qt_app.processEvents()
    try:
        def item(name: str) -> QQuickItem:
            control = _visual_item(window.contentItem(), name)
            assert control is not None, name
            return control

        for target_language in ("en", "zh"):
            language.setLanguage(target_language)
            qt_app.processEvents()
            QTest.qWait(20)
            for name in ("connectButton", "homeSettingsButton", "loginHelpButton"):
                _assert_control_inside_content(window, item(name))
                _assert_primary_action_fits(qt_app, item(name))
            assert item("connectButton").property("text") == language.text("gui.connect_moodle")
            assert item("nav_home").isEnabled() and item("nav_settings").isEnabled()
            for page in ("courses", "tasks", "library", "agent"):
                assert _not_in_dock(window.contentItem(), "nav_" + page)
            QTest.keyClick(window, Qt.Key.Key_K, Qt.KeyboardModifier.ControlModifier)
            qt_app.processEvents()
            assert controller.page == "home"
        _click_item(qt_app, window, item("homeSettingsButton"))
        assert controller.page == "settings" and not controller.welcome
        _click_item(qt_app, window, item("nav_home"))
        assert controller.page == "home" and controller.welcome
        _click_item(qt_app, window, item("loginHelpButton"))
        explanation = window.findChild(QObject, "loginExplanationDialog")
        assert explanation is not None
        _until(qt_app, lambda: bool(explanation.property("visible")))
        for target_language in ("en", "zh"):
            language.setLanguage(target_language)
            qt_app.processEvents()
            QTest.qWait(20)
            assert explanation.property("title") == language.text("gui.login_explanation_title")
            _assert_control_inside_content(window, item("loginExplanationClose"))
            _assert_primary_action_fits(qt_app, item("loginExplanationClose"))
        QTest.keyClick(window, Qt.Key.Key_Escape)
        _until(qt_app, lambda: not explanation.property("visible"))

        _click_item(qt_app, window, item("connectButton"))
        _until(qt_app, lambda: controller.busy and service.authentication_calls == [True])
        assert controller.connectionState == "connecting"
        assert not item("connectButton").isEnabled()
        assert item("homeSettingsButton").isEnabled()
        _click_item(qt_app, window, item("homeSettingsButton"))
        assert controller.page == "settings" and controller.busy
        assert item("nav_home").isEnabled()
        _click_item(qt_app, window, item("nav_home"))
        _click_item(qt_app, window, item("loginHelpButton"))
        _until(qt_app, lambda: bool(explanation.property("visible")))
        assert controller.busy and service.authentication_calls == [True]
        QTest.keyClick(window, Qt.Key.Key_Escape)
        _until(qt_app, lambda: not explanation.property("visible"))
        for target_language in ("en", "zh"):
            language.setLanguage(target_language)
            qt_app.processEvents()
            QTest.qWait(20)
            _assert_control_inside_content(window, item("connectionCancelButton"))
            assert item("connectionCancelButton").property("text") == language.text("gui.cancel_connection")
            assert service.authentication_calls == [True]
        controller.connectMoodle()
        assert service.authentication_calls == [True]
        _click_item(qt_app, window, item("connectionCancelButton"))
        _until(qt_app, lambda: not controller.busy)
        assert controller.connectionState == "offline"

        service.release.set()
        _click_item(qt_app, window, item("connectButton"))
        _until(qt_app, lambda: not controller.busy and controller.connected)
        assert service.authentication_calls == [True, True]
        dock = item("bottomDock")
        _until(qt_app, lambda: not dock.property("transitioning"))
        for page in ("courses", "tasks", "library", "settings"):
            assert item("nav_" + page).isEnabled()
        assert _not_in_dock(window.contentItem(), "nav_home")
        assert _not_in_dock(window.contentItem(), "nav_agent")

        add_dialog = window.findChild(QObject, "addCourseDialog")
        assert add_dialog is not None
        open_dialog = QQmlExpression(QQmlEngine.contextForObject(window), window, "addCourseDialog.open()")
        open_dialog.evaluate()
        assert not open_dialog.hasError()
        _until(qt_app, lambda: bool(add_dialog.property("visible")))
        controller._set_connection("offline")
        _until(qt_app, lambda: not add_dialog.property("visible"))
        service.release.clear()
        for target_language in ("en", "zh"):
            language.setLanguage(target_language)
            qt_app.processEvents()
            QTest.qWait(20)
            _assert_control_inside_content(window, item("connectButton"))
            _assert_primary_action_fits(qt_app, item("connectButton"))
            assert item("connectButton").property("text") == language.text("gui.connect_moodle")
        _click_item(qt_app, window, item("connectButton"))
        _until(qt_app, lambda: controller.busy and service.authentication_calls == [True, True, True])
        assert controller.connectionState == "connecting"
        _click_item(qt_app, window, item("connectionCancelButton"))
        _until(qt_app, lambda: not controller.busy)
        controller.setPage("settings")
        qt_app.processEvents()
        QTest.qWait(20)
        browser_choice = item("browserChoice")
        browser_model = browser_choice.property("model")
        if hasattr(browser_model, "toVariant"):
            browser_model = browser_model.toVariant()
        assert browser_model == ["", "edge", "chrome", "firefox"]
        for target_language in ("en", "zh"):
            language.setLanguage(target_language)
            qt_app.processEvents()
            QTest.qWait(20)
            _assert_control_inside_content(window, browser_choice)
        for browser in ("edge", "chrome", "firefox", ""):
            browser_choice.setProperty("currentIndex", browser_model.index(browser))
            qt_app.processEvents()
            _click_item(qt_app, window, item("saveSettingsButton"))
            assert controller.settings["browser"] == browser
            assert store.config.browser == browser
            assert service.config.browser == browser
        service.release.clear()
        controller.connectMoodle()
        _until(qt_app, lambda: controller.busy and service.authentication_calls == [True, True, True, True])
        _assert_control_inside_content(window, item("globalCancelAuthButton"))
        _click_item(qt_app, window, item("globalCancelAuthButton"))
        _until(qt_app, lambda: not controller.busy)
        assert controller.connectionState == "offline"
    finally:
        service.release.set()
        controller.shutdown()
        _until(qt_app, lambda: not controller.busy)
        window.close()
        engine.deleteLater()
        controller.deleteLater()
        language.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        qt_app.processEvents()


def test_mcp_handoff_uses_selected_root_and_material_tools(
    qt_app: QApplication, tmp_path: Path,
    gui: tuple[DesktopController, LanguageController, GuiStore, FakeMoodle],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    controller, language, store, _client = gui
    _connect(qt_app, controller)
    root = tmp_path / "Agent materials"
    (root / "Physics").mkdir(parents=True)
    (root / "Physics" / "Week 1.md").write_text("Magnetic field", encoding="utf-8")
    monkeypatch.setattr("moodle_scraper.gui.controller.QFileDialog.getExistingDirectory", lambda *args: str(root))
    controller.setPage("settings")
    assert controller.chooseLibraryDirectory() == str(root)
    _until(qt_app, lambda: not controller.busy)
    config = json.loads(controller.mcpConfig)["mcpServers"]["downloader"]
    assert config["args"][-2:] == ["--library", str((store.directory / "library.json").resolve())]
    assert Path(config["args"][0]).is_absolute()
    assert Path(config["args"][0]).name == "mcp_entry.py"
    controller.copyMcpConfig()
    assert json.loads(qt_app.clipboard().text())["mcpServers"]["downloader"] == config
    assert {tool["name"] for tool in controller.mcpTools} == {
        "list_courses", "search_materials", "get_material_text", "course_overview", "index_status",
    }
    controller.reindexLibrary()
    _until(qt_app, lambda: not controller.busy)
    assert controller.mcpStatus["materials"] == 1
    assert controller.noticeScope == "library"
    language.setLanguage("en")
    assert json.loads(controller.mcpConfig)["mcpServers"]["downloader"] == config
    assert not hasattr(controller, "buildPlan") and not hasattr(controller, "exportMaterials")


def test_scan_and_retry_events_preserve_structured_progress(
    qt_app: QApplication,
    gui: tuple[DesktopController, LanguageController, GuiStore, FakeMoodle],
) -> None:
    controller, language, _store, _client = gui
    _connect(qt_app, controller)
    controller._on_event(TaskEvent(kind="scan_progress", state="metadata", name="Physics",
        completed=2, total=5, params={"course_index": 1, "course_total": 2, "resource_name": "Original.pdf"}))
    assert controller.scanProgress["completed"] == 2 and controller.scanProgress["total"] == 5
    assert not controller.scanProgress["indeterminate"]
    before = dict(controller.scanProgress)
    language.setLanguage("en")
    controller.setPage("settings")
    assert controller.scanProgress == before
    controller._on_event(TaskEvent(kind="task", task_id="95383", course_id="95383", state="downloading", name="Physics", total=1))
    controller._on_event(TaskEvent(kind="file", task_id="95383", course_id="95383", resource_url="https://example.test/a.pdf",
        state="retrying", name="Original.pdf", params={"attempt": 2, "max_attempts": 3, "detail": "offline reset"}))
    controller._on_event(TaskEvent(kind="task", task_id="95383", course_id="95383", state="downloading", name="Physics", total=1))
    task = controller.tasks[0]
    assert task["attempt"] == 2 and task["fileState"] == "retrying" and task["failed"] == []
    assert task["completed"] == 0 and task["failures"] == []
    event = TaskEvent(kind="file", task_id="95383", course_id="95383", resource_url="https://example.test/a.pdf",
        state="failed", name="Original.pdf", error="downloader.invalid_pdf", params={"attempt": 3, "max_attempts": 3, "detail": "invalid trailer"})
    controller._on_event(event)
    controller._on_event(event)
    assert len(controller.tasks[0]["failures"]) == 1
    assert controller.tasks[0]["failures"][0]["detail"] == "invalid trailer"


@pytest.mark.parametrize("appearance", ["flat", "tactile"])
def test_dock_expands_and_reverses_with_persistent_settings_focus(
    qt_app: QApplication, tmp_path: Path, appearance: str,
) -> None:
    store = GuiStore(tmp_path / "dock-transition", AppConfig(cookie_file=str(tmp_path / "missing.json"), save_dir=str(tmp_path / "materials"), file_keywords=[]))
    store.state["appearance"] = appearance
    service = ApplicationService(store.config, store.directory, client=FakeMoodle())
    engine, controller, language = create_window(qt_app, store, service=service, bootstrap=False)
    window = engine.rootObjects()[0]
    window.setWidth(960)
    window.setHeight(660)
    window.requestActivate()
    qt_app.processEvents()
    try:
        dock = _visual_item(window.contentItem(), "bottomDock")
        settings = _visual_item(window.contentItem(), "nav_settings")
        assert dock is not None and settings is not None
        collapsed = dock.width()
        assert collapsed < window.width() / 2
        assert _visual_item(window.contentItem(), "nav_home") is not None
        assert _not_in_dock(window.contentItem(), "nav_tasks")
        controller.setPage("settings")
        settings.forceActiveFocus()
        _until(qt_app, lambda: settings.hasActiveFocus())
        controller.connectMoodle()
        _until(qt_app, lambda: controller.connected and not controller.busy)
        QTest.qWait(110)
        qt_app.processEvents()
        assert collapsed < dock.width() < 912
        assert dock.property("transitioning")
        assert _visual_item(window.contentItem(), "nav_settings") == settings
        assert settings.hasActiveFocus() and controller.page == "settings"
        language.setLanguage("en")
        controller.setAppearance("flat" if appearance == "tactile" else "tactile")
        _until(qt_app, lambda: not dock.property("transitioning"))
        assert abs(dock.width() - 912) < 1
        assert _not_in_dock(window.contentItem(), "nav_home")
        assert _not_in_dock(window.contentItem(), "nav_agent")
        for page in ("courses", "tasks", "library", "settings"):
            control = _visual_item(window.contentItem(), "nav_" + page)
            assert control is not None and control.isEnabled()
            _assert_control_inside_content(window, control)
        controller._set_connection("expired")
        QTest.qWait(100)
        qt_app.processEvents()
        assert collapsed < dock.width() < 912
        assert _visual_item(window.contentItem(), "nav_settings") == settings
        _until(qt_app, lambda: not dock.property("transitioning"))
        assert abs(dock.width() - collapsed) < 1
        assert _not_in_dock(window.contentItem(), "nav_tasks")
        assert _not_in_dock(window.contentItem(), "nav_library")
        assert controller.page == "settings" and settings.hasActiveFocus()
        # Reversing a transition must reach its final state without a timer race.
        controller._set_connection("connected")
        QTest.qWait(90)
        controller._set_connection("offline")
        _until(qt_app, lambda: not dock.property("transitioning"))
        assert abs(dock.width() - collapsed) < 1
    finally:
        controller.shutdown()
        _until(qt_app, lambda: not controller.busy)
        window.close()
        engine.deleteLater()
        controller.deleteLater()
        language.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        qt_app.processEvents()


def test_agent_setup_is_in_settings_and_never_changes_library(
    qt_app: QApplication, tmp_path: Path,
) -> None:
    store = GuiStore(tmp_path / "agent-setup", AppConfig(cookie_file=str(tmp_path / "missing.json"), save_dir=str(tmp_path / "materials")))
    engine, controller, language = create_window(qt_app, store, bootstrap=False)
    window = engine.rootObjects()[0]
    try:
        controller.setPage("settings")
        qt_app.processEvents()
        expression = QQmlExpression(QQmlEngine.contextForObject(window), window, "agentDialog.open()")
        expression.evaluate()
        assert not expression.hasError()
        dialog = window.findChild(QObject, "agentDialog")
        assert dialog is not None
        _until(qt_app, lambda: bool(dialog.property("visible")))
        before = controller.library.status()["root"]
        for target in ("en", "zh"):
            language.setLanguage(target)
            qt_app.processEvents()
            for name in ("copyMcpConfigButton", "copyMcpCommandButton"):
                control = _visual_item(window.contentItem(), name)
                assert control is not None
                _assert_control_inside_content(window, control)
            assert _visual_item(window.contentItem(), "agentChooseFolder") is None
            assert _visual_item(window.contentItem(), "agentRefreshIndex") is None
        controller.copyMcpConfig()
        assert "--library" in qt_app.clipboard().text()
        assert controller.library.status()["root"] == before
        QTest.keyClick(window, Qt.Key.Key_Escape)
        _until(qt_app, lambda: not dialog.property("visible"))
    finally:
        window.close()
        engine.deleteLater()
        controller.deleteLater()
        language.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        qt_app.processEvents()


@pytest.mark.parametrize("state", ["cancelled", "interrupted"])
def test_retry_after_mixed_failure_and_cancel_keeps_all_confirmed_files(
    qt_app: QApplication,
    gui: tuple[DesktopController, LanguageController, GuiStore, FakeMoodle], state: str,
) -> None:
    controller, _language, _store, client = gui
    course_url = f"{_MOODLE}/course/view.php?id=95383"
    first = f"{_MOODLE}/mod/resource/view.php?id=1"
    second = f"{_MOODLE}/mod/resource/view.php?id=3"
    client.add_response(course_url, HttpResponse(200, '<a href="/mod/resource/view.php?id=1">Lecture 1</a><a href="/mod/resource/view.php?id=3">Lecture 3</a>', course_url))
    client.add_stream(second, [make_pdf_bytes("remaining")])
    _connect(qt_app, controller)
    controller._task_rows = [{"id": "old-run", "courseId": "95383", "courseName": "Physics", "state": state,
        "failedUrls": [first], "selectedUrls": [first, second], "failed": ["Lecture 1"]}]
    controller.retryTask("old-run")
    _until(qt_app, lambda: not controller.busy)
    assert set(client.stream_calls) == {first, second}
    assert next(row for row in controller.tasks if row["id"] == "old-run")["state"] == state
    assert next(row for row in controller.tasks if row["id"] != "old-run")["state"] == "completed"


def test_index_read_error_keeps_successful_download_and_previous_materials(
    qt_app: QApplication,
    gui: tuple[DesktopController, LanguageController, GuiStore, FakeMoodle],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from moodle_scraper.library import LibraryError
    controller, _language, _store, _client = gui
    _connect(qt_app, controller)
    controller.toggleCourse("95383", True)
    controller.scanSelected()
    _until(qt_app, lambda: not controller.busy)
    previous = list(controller._materials)

    def unavailable() -> object:
        raise LibraryError("index_unreadable", "offline index failure")

    monkeypatch.setattr(controller.library, "get_index", unavailable)
    controller.startDownloads()
    _until(qt_app, lambda: not controller.busy)
    assert controller.tasks[0]["state"] == "completed"
    assert controller.tasks[0]["new"] == 1
    assert controller.noticeKey == "library.index_failed"
    assert controller._materials == previous


def test_legacy_scan_history_is_not_migrated_as_downloads(tmp_path: Path) -> None:
    data = tmp_path / "legacy-history"
    data.mkdir()
    (data / "workspace.json").write_text(json.dumps({"tasks": [
        {"id": "scan-ready", "state": "ready"}, {"id": "scan-running", "state": "scanning"},
        {"id": "scan-category", "category": "scan", "state": "cancelled"},
        {"id": "download-ok", "state": "completed"}, {"id": "download-running", "state": "downloading"},
    ]}), encoding="utf-8")
    store = GuiStore(data, AppConfig(cookie_file=str(tmp_path / "missing.json")))
    assert [task["id"] for task in store.state["tasks"]] == ["download-ok", "download-running"]
    assert store.state["tasks"][1]["state"] == "interrupted"


def test_existing_materials_are_indexed_after_connection_without_manual_refresh(
    qt_app: QApplication,
    gui: tuple[DesktopController, LanguageController, GuiStore, FakeMoodle],
) -> None:
    from moodle_scraper.library import LibraryService
    controller, _language, store, _client = gui
    course = Path(store.config.save_dir) / "Existing course"
    course.mkdir(parents=True)
    (course / "Week 1.md").write_text("Existing source text", encoding="utf-8")
    _connect(qt_app, controller)
    assert len(controller.materials) == 1
    independently_loaded = LibraryService(store.directory / "library.json")
    assert independently_loaded.material_rows()[0]["text"] == "Existing source text"
    assert not controller.libraryStatus["needs_refresh"]


def test_library_search_refreshes_preview_availability_without_reindexing(
    qt_app: QApplication,
    gui: tuple[DesktopController, LanguageController, GuiStore, FakeMoodle],
) -> None:
    controller, _language, store, _client = gui
    course = Path(store.config.save_dir) / "Existing course"
    course.mkdir(parents=True)
    lecture = course / "Lecture.md"
    lecture.write_text("Original lecture content", encoding="utf-8")
    _connect(qt_app, controller)
    controller.setPage("library")
    revision = controller.library.status()["revision"]
    controller.setSearch("Original")
    assert controller.materials[0]["text"] == "Original lecture content"

    lecture.write_text("Amended notes for the session", encoding="utf-8")
    controller.setSearch("Original lecture")
    assert not controller.materials
    controller.setSearch("Lecture")
    assert controller.materials[0]["index_stale"] and controller.materials[0]["text"] == ""
    assert controller.library.status()["revision"] == revision


@pytest.mark.parametrize(("width", "height"), [(960, 660), (1180, 780)])
def test_course_focus_contains_the_primary_action_and_keeps_secondary_controls_quiet(
    qt_app: QApplication, tmp_path: Path, width: int, height: int,
) -> None:
    store = GuiStore(tmp_path / "focused-courses", AppConfig(cookie_file=str(tmp_path / "missing.json"), save_dir=str(tmp_path / "materials"), file_keywords=[]))
    engine, controller, language = create_window(qt_app, store,
        service=ApplicationService(store.config, store.directory, client=FakeMoodle()), bootstrap=False)
    window = engine.rootObjects()[0]
    window.setWidth(width)
    window.setHeight(height)
    window.requestActivate()
    try:
        _connect(qt_app, controller)
        controller.toggleCourse("95383", True)
        controller.setSearch("Phys")
        qt_app.processEvents()
        dock = _visual_item(window.contentItem(), "bottomDock")
        _until(qt_app, lambda: not dock.property("transitioning"))
        panel = _visual_item(window.contentItem(), "courseFocusPanel")
        primary = _visual_item(window.contentItem(), "coursePrimaryAction")
        table = _visual_item(window.contentItem(), "courseListViewport")
        assert panel is not None and primary is not None and table is not None
        assert panel.isVisible() and primary.isVisible() and primary.isEnabled()
        left, top, panel_width, panel_height = _scene_geometry(panel)
        action_left, action_top, action_width, action_height = _scene_geometry(primary)
        table_left, table_top, table_width, table_height = _scene_geometry(table)
        assert action_top + action_height <= table_top
        assert left < action_left and action_left + action_width < left + panel_width
        assert top < table_top and table_top + table_height < top + panel_height
        assert _visual_item(window.contentItem(), "compactStatus") is None
        for name in ("appearance_flat", "appearance_tactile"):
            assert not _visual_item(window.contentItem(), name).isVisible()
        texts = [item.property("text") for item in _visual_children(window.contentItem()) if item.isVisible()]
        assert store.config.save_dir not in texts
        assert language.text("gui.state_unscanned") not in texts
        assert language.text("gui.choose_scan_hint") not in texts
        detail = _visual_item(window.contentItem(), "courseDetails_95383")
        assert detail is not None and detail.isEnabled()
        _click_item(qt_app, window, detail)
        dialog = window.findChild(QObject, "detailDialog")
        _until(qt_app, lambda: bool(dialog.property("visible")))
        QTest.keyClick(window, Qt.Key.Key_Escape)
        _until(qt_app, lambda: not dialog.property("visible"))

        controller.setPage("settings")
        qt_app.processEvents()
        _click_item(qt_app, window, _visual_item(window.contentItem(), "appearance_tactile"))
        assert controller.appearance == "tactile"
        controller.setPage("courses")
        assert controller.search == "Phys" and controller.selectedCourses == 1

        # A long course list must scroll inside the main surface, above the Dock.
        controller.setSearch("")
        template = dict(controller._course_rows[0])
        controller._course_rows = [{**template, "id": str(10000 + index), "name": f"ELEC{1000 + index} · Original course {index}", "selected": False} for index in range(30)]
        controller.coursesChanged.emit()
        controller._notice("gui.runtime.error", level="error", scope="courses", detail="Offline check")
        qt_app.processEvents()
        QTest.qWait(50)
        _, panel_top, _, panel_height = _scene_geometry(panel)
        _, dock_top, _, _ = _scene_geometry(dock)
        _, table_top, _, table_height = _scene_geometry(table)
        assert panel_top + panel_height <= dock_top - 8
        assert table_top + table_height <= dock_top - 8
        _assert_control_inside_content(window, primary)
    finally:
        controller.shutdown()
        _until(qt_app, lambda: not controller.busy)
        window.close()
        engine.deleteLater()
        controller.deleteLater()
        language.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        qt_app.processEvents()



@pytest.mark.parametrize("rollback_fails", [False, True])
def test_gui_settings_mapping_failure_restores_config(
    gui: tuple[DesktopController, LanguageController, GuiStore, FakeMoodle],
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, rollback_fails: bool,
) -> None:
    controller, _language, store, _client = gui
    with store.config_path.open("a", encoding="utf-8") as handle:
        handle.write('\n# retain exact user formatting\n[custom]\nvalue = "keep"\n')
    before = store.config_path.read_bytes()
    previous = store.config
    previous_mapping = dict(controller.service._directories)
    original_replace = os.replace
    config_replacements = 0

    def fail_mapping() -> None:
        raise OSError("Simulated directory mapping failure")

    def replace(source: str | Path, destination: str | Path) -> None:
        nonlocal config_replacements
        if Path(destination) == store.config_path:
            config_replacements += 1
            if rollback_fails and config_replacements == 2:
                raise OSError("Simulated config rollback failure")
        original_replace(source, destination)

    with monkeypatch.context() as patch:
        patch.setattr(controller.service, "_save_directories", fail_mapping)
        patch.setattr(os, "replace", replace)
        controller.saveSettings(str(tmp_path / "new-root"), 12, "edge", "changed", ".pdf")

    assert store.config is previous
    assert controller.service.config == previous
    assert controller.service._directories == previous_mapping
    assert controller.noticeKey == "gui.runtime.error"
    assert controller.noticeScope == "settings" and controller.noticeLevel == "error"
    assert "Simulated directory mapping failure" in controller.noticeDetail
    if rollback_fails:
        assert "Simulated config rollback failure" in controller.noticeDetail
    else:
        assert store.config_path.read_bytes() == before


def test_recovered_index_read_does_not_report_a_false_download_failure(
    gui: tuple[DesktopController, LanguageController, GuiStore, FakeMoodle],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from moodle_scraper.application import TaskSnapshot
    from moodle_scraper.library import LibraryError

    controller, _language, store, _client = gui

    def unavailable() -> object:
        raise LibraryError("index_unreadable", "Transient index read failure")

    with monkeypatch.context() as patch:
        patch.setattr(controller.library, "get_index", unavailable)
        controller._reload_library()
    assert controller._library_read_error_detail == "Transient index read failure"
    snapshot = TaskSnapshot("done", "95383", "Physics", store.config.save_dir,
                            "completed", completed=1, total=1, new_count=1)
    controller._after_download([snapshot])
    assert controller._library_read_error_detail == ""
    assert controller.noticeKey == "gui.runtime.download_complete"
    assert controller.noticeLevel == "success"


def test_failed_library_refresh_remains_visible_when_old_index_is_readable(
    gui: tuple[DesktopController, LanguageController, GuiStore, FakeMoodle],
) -> None:
    from moodle_scraper.application import TaskSnapshot

    controller, _language, store, _client = gui
    controller._on_event(TaskEvent(kind="message", key="library.index_failed",
                                   state="failed", error="Real refresh failure"))
    snapshot = TaskSnapshot("done", "95383", "Physics", store.config.save_dir,
                            "completed", completed=1, total=1, new_count=1)
    controller._after_download([snapshot])
    assert controller.noticeKey == "library.index_failed"
    assert controller.noticeDetail == "Real refresh failure"
    controller._on_event(TaskEvent(kind="library", state="updated"))
    assert controller._library_error_detail == ""


def test_gui_history_writes_skip_unchanged_configuration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = GuiStore(tmp_path / "lightweight-history", AppConfig(cookie_file=str(tmp_path / "missing.json")))
    saved = store.config_path.read_bytes()
    original_save = AppConfig.save
    writes: list[Path] = []

    def record_save(config: AppConfig, path: Path) -> None:
        writes.append(Path(path))
        original_save(config, path)

    monkeypatch.setattr(AppConfig, "save", record_save)
    for completed in range(5):
        store.state["tasks"] = [{"id": "current", "completed": completed}]
        store.save()
    assert writes == []
    assert store.config_path.read_bytes() == saved
    assert json.loads(store.state_path.read_text(encoding="utf-8"))["tasks"][0]["completed"] == 4
    store.config.language = "en"
    store.save()
    store.save()
    assert writes == [store.config_path]
    # Mutating a list field must also mark the config dirty.
    store.config.file_extensions.append(".md")
    store.save()
    store.save()
    assert writes == [store.config_path, store.config_path]
    assert AppConfig.load(store.config_path).file_extensions[-1] == ".md"


def test_failed_gui_config_save_remains_dirty_until_persisted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = GuiStore(tmp_path / "retry-config", AppConfig(cookie_file=str(tmp_path / "missing.json")))
    original_save = AppConfig.save
    attempts = 0

    def flaky_save(config: AppConfig, path: Path) -> None:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise OSError("Temporary configuration write failure")
        original_save(config, path)

    monkeypatch.setattr(AppConfig, "save", flaky_save)
    store.config.language = "en"
    with pytest.raises(OSError, match="Temporary configuration write failure"):
        store.save()
    store.save()
    store.save()
    assert attempts == 2
    assert AppConfig.load(store.config_path).language == "en"



def test_task_material_navigation_and_reindex_keep_course_filter_visible(
    qt_app: QApplication, tmp_path: Path,
) -> None:
    from dataclasses import asdict

    from moodle_scraper.application import TaskSnapshot
    from moodle_scraper.gui.demo import demo_service, seed_demo

    store = GuiStore(tmp_path / "course-filter-sync", AppConfig(
        cookie_file=str(tmp_path / "missing.json"), save_dir=str(tmp_path / "materials"),
        file_keywords=[],
    ))
    engine, controller, language = create_window(qt_app, store,
        service=demo_service(store.config, store.directory), bootstrap=False)
    window = engine.rootObjects()[0]
    try:
        seed_demo(controller, "library")
        qt_app.processEvents()
        course_filter = _visual_item(window.contentItem(), "libraryCourseFilter")
        assert course_filter is not None and len(controller.libraryCourses) > 1
        assert controller.libraryCourse == "" and course_filter.property("currentText") == ""
        target = controller.libraryCourses[-1]
        snapshot = TaskSnapshot("completed-task", "95383", target, store.config.save_dir,
                                "completed", completed=1, total=1, new_count=1)
        controller._on_event(TaskEvent(kind="task", params={"snapshot": asdict(snapshot)}))
        controller.setPage("tasks")
        controller.viewTaskMaterials(snapshot.id)
        qt_app.processEvents()
        assert controller.page == "library"
        assert controller.libraryCourse == target
        assert course_filter.property("currentText") == target
        assert controller.materials and all(row["course"] == target for row in controller.materials)
        for code in ("en", "zh"):
            language.setLanguage(code)
            qt_app.processEvents()
            assert controller.libraryCourse == target
            assert course_filter.property("currentText") == target
        controller.reindexLibrary()
        _until(qt_app, lambda: not controller.busy)
        assert controller.libraryCourse == ""
        assert course_filter.property("currentText") == ""
        assert len({row["course"] for row in controller.materials}) > 1
    finally:
        controller.shutdown()
        _until(qt_app, lambda: not controller.busy)
        window.close()
        engine.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)



def test_search_clear_escape_and_modal_shortcut_do_not_change_background_page(
    qt_app: QApplication, tmp_path: Path,
) -> None:
    from moodle_scraper.gui.demo import demo_service, seed_demo

    store = GuiStore(tmp_path / "search-interaction", AppConfig(cookie_file=str(tmp_path / "absent.json"), save_dir=str(tmp_path / "materials")))
    engine, controller, language = create_window(qt_app, store, service=demo_service(store.config, store.directory), bootstrap=False)
    window = engine.rootObjects()[0]
    try:
        seed_demo(controller, "courses")
        controller.setSearch("Japanese")
        qt_app.processEvents()
        search = _visual_item(window.contentItem(), "globalSearch")
        clear = _visual_item(window.contentItem(), "clearSearchButton")
        assert search is not None and clear is not None and clear.isVisible()
        assert len(controller.courses) == 1
        _click_item(qt_app, window, clear)
        assert controller.search == "" and len(controller.courses) == 4
        _until(qt_app, lambda: window.activeFocusItem() == search)
        controller.setSearch("COMP")
        QTest.keyClick(window, Qt.Key.Key_Escape)
        _until(qt_app, lambda: controller.search == "")
        assert not clear.isVisible()
        controller.setPage("settings")
        window.openAgentSetup()
        dialog = window.findChild(QObject, "agentDialog")
        _until(qt_app, lambda: bool(dialog.property("visible")))
        for code in ("en", "zh"):
            language.setLanguage(code)
            QTest.keyClick(window, Qt.Key.Key_K, Qt.KeyboardModifier.ControlModifier)
            qt_app.processEvents()
            assert controller.page == "settings" and bool(dialog.property("visible"))
            assert window.activeFocusItem() != search
        QTest.keyClick(window, Qt.Key.Key_Escape)
        _until(qt_app, lambda: not dialog.property("visible"))
        QTest.keyClick(window, Qt.Key.Key_K, Qt.KeyboardModifier.ControlModifier)
        _until(qt_app, lambda: controller.page == "courses" and window.activeFocusItem() == search)
    finally:
        controller.shutdown()
        _until(qt_app, lambda: not controller.busy)
        window.close()
        engine.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


def test_feedback_can_be_dismissed_without_shifting_the_course_surface(
    qt_app: QApplication, tmp_path: Path,
) -> None:
    from moodle_scraper.gui.demo import demo_service, seed_demo

    store = GuiStore(tmp_path / "dismiss-feedback", AppConfig(cookie_file=str(tmp_path / "absent.json"), save_dir=str(tmp_path / "materials")))
    engine, controller, _language = create_window(qt_app, store, service=demo_service(store.config, store.directory), bootstrap=False)
    window = engine.rootObjects()[0]
    try:
        seed_demo(controller, "courses")
        controller._notice("gui.runtime.error", level="error", scope="courses", detail="Offline failure")
        qt_app.processEvents()
        table = _visual_item(window.contentItem(), "courseListViewport")
        before = _scene_geometry(table)
        close = _visual_item(window.contentItem(), "dismissNoticeButton_courses")
        assert close is not None and close.isVisible()
        _click_item(qt_app, window, close)
        assert controller.noticeKey == "" and not close.isVisible()
        assert _scene_geometry(table) == before
    finally:
        controller.shutdown()
        _until(qt_app, lambda: not controller.busy)
        window.close()
        engine.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)



def test_course_and_material_searches_are_independent_and_remembered(
    qt_app: QApplication,
    gui: tuple[DesktopController, LanguageController, GuiStore, FakeMoodle],
) -> None:
    controller, language, _store, _client = gui
    _connect(qt_app, controller)
    controller.setSearch("Phys")
    assert [row["name"] for row in controller.courses] == ["Physics"]
    controller.setPage("library")
    assert controller.search == ""
    controller.setSearch("Lecture")
    language.setLanguage("en")
    assert controller.search == "Lecture"
    controller.setPage("courses")
    assert controller.search == "Phys"
    assert [row["name"] for row in controller.courses] == ["Physics"]
    controller.setPage("library")
    assert controller.search == "Lecture"
    controller.setSearch("")
    controller.setPage("courses")
    assert controller.search == "Phys"


def test_task_material_link_discards_filters_that_would_hide_downloads(
    qt_app: QApplication, tmp_path: Path,
) -> None:
    from dataclasses import asdict

    from moodle_scraper.application import TaskSnapshot
    from moodle_scraper.gui.demo import demo_service, seed_demo

    store = GuiStore(tmp_path / "task-material-reset", AppConfig(
        cookie_file=str(tmp_path / "missing.json"), save_dir=str(tmp_path / "materials")))
    language = LanguageController("zh")
    controller = DesktopController(store, language, service=demo_service(store.config, store.directory))
    try:
        seed_demo(controller, "library")
        target = controller.libraryCourses[-1]
        controller.setPage("courses")
        controller.setSearch("COMP")
        controller.setPage("library")
        controller.setSearch("does-not-exist")
        controller.setLibraryKind("exam")
        controller.setLibraryWeek("60")
        assert controller.materials == []
        snapshot = TaskSnapshot("target-download", "95383", target, store.config.save_dir,
                                "completed", total=1, completed=1, new_count=1)
        controller._on_event(TaskEvent(kind="task", params={"snapshot": asdict(snapshot)}))
        controller.setPage("tasks")
        controller.viewTaskMaterials(snapshot.id)
        assert controller.page == "library" and controller.search == ""
        assert controller.libraryCourse == target
        assert controller.materials and all(item["course"] == target for item in controller.materials)
        controller.setPage("courses")
        assert controller.search == "COMP"
    finally:
        controller.shutdown()
        _until(qt_app, lambda: not controller.busy)
        controller.deleteLater()
        language.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


def test_task_display_keeps_active_work_first_and_equal_timestamp_queue_in_dispatch_order(
    gui: tuple[DesktopController, LanguageController, GuiStore, FakeMoodle],
) -> None:
    from dataclasses import asdict

    from moodle_scraper.application import TaskSnapshot

    controller, language, store, _client = gui
    old = TaskSnapshot("old", "old-course", "Old course", store.config.save_dir,
                       "completed", created_at=1)
    queue = [TaskSnapshot(identifier, identifier, identifier, store.config.save_dir,
                          "queued", created_at=10) for identifier in ("A", "B", "C")]

    def publish(snapshot: TaskSnapshot) -> None:
        controller._on_event(TaskEvent(kind="task", params={"snapshot": asdict(snapshot)}))

    for snapshot in [old, *queue]:
        publish(snapshot)
    assert [row["id"] for row in controller.tasks] == ["A", "B", "C", "old"]
    queue[0].state = "downloading"
    publish(queue[0])
    assert [row["id"] for row in controller.tasks] == ["A", "B", "C", "old"]
    queue[0].state = "completed"
    publish(queue[0])
    assert [row["id"] for row in controller.tasks] == ["B", "C", "A", "old"]
    queue[2].state = "downloading"
    publish(queue[2])
    language.setLanguage("en")
    assert [row["id"] for row in controller.tasks] == ["C", "B", "A", "old"]


def test_indexing_status_routes_to_materials_and_never_offers_download_cancellation(
    qt_app: QApplication, tmp_path: Path,
) -> None:
    from moodle_scraper.gui.demo import demo_service, seed_demo

    store = GuiStore(tmp_path / "operation-routing", AppConfig(
        cookie_file=str(tmp_path / "missing.json"), save_dir=str(tmp_path / "materials")))
    engine, controller, language = create_window(qt_app, store,
        service=demo_service(store.config, store.directory), bootstrap=False)
    window = engine.rootObjects()[0]
    release = Event()
    try:
        seed_demo(controller, "courses")
        assert controller._submit("index", lambda: release.wait(5), lambda result: None)
        qt_app.processEvents()
        assert controller.activeOperation == "index" and not controller.hasActiveDownloads
        label = _visual_item(window.contentItem(), "activeOperationLabel")
        link = _visual_item(window.contentItem(), "activeOperationLink")
        cancel_downloads = _visual_item(window.contentItem(), "cancelAllDownloadsButton")
        assert label is not None and link is not None and cancel_downloads is not None
        assert label.property("text") == language.text("gui.operation_index")
        assert link.property("visible") and link.property("text") == language.text("gui.view_materials_short")
        controller.setPage("tasks")
        qt_app.processEvents()
        assert not cancel_downloads.property("visible")
        assert link.property("visible")
        _click_item(qt_app, window, link)
        assert controller.page == "library"
        language.setLanguage("en")
        qt_app.processEvents()
        assert label.property("text") == language.text("gui.operation_index")
        assert not link.property("visible")
    finally:
        release.set()
        _until(qt_app, lambda: not controller.busy)
        controller.shutdown()
        window.close()
        engine.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)



def test_failed_legacy_library_folder_save_does_not_index_old_directory(
    qt_app: QApplication,
    gui: tuple[DesktopController, LanguageController, GuiStore, FakeMoodle],
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    controller, _language, store, _client = gui
    _connect(qt_app, controller)
    controller.setPage("library")
    previous = store.config.save_dir
    before = store.config_path.read_bytes()
    chosen = tmp_path / "new-library"
    chosen.mkdir()

    def failed_save(_config: AppConfig, _path: Path) -> None:
        raise PermissionError("Simulated folder preference write failure")

    with monkeypatch.context() as patch:
        patch.setattr("moodle_scraper.gui.controller.QFileDialog.getExistingDirectory", lambda *args: str(chosen))
        patch.setattr(AppConfig, "save", failed_save)
        assert controller.chooseLibraryDirectory() == ""
    assert not controller.busy and store.config.save_dir == previous
    assert store.config_path.read_bytes() == before
    assert controller.noticeKey == "gui.runtime.error" and controller.noticeScope == "library"
    assert "Simulated folder preference write failure" in controller.noticeDetail


def test_material_filter_empty_state_count_and_recovery_match_the_displayed_results(
    qt_app: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from moodle_scraper.gui.demo import demo_service, seed_demo

    store = GuiStore(tmp_path / "materials-ux", AppConfig(
        cookie_file=str(tmp_path / "missing.json"), save_dir=str(tmp_path / "materials"), file_keywords=[],
    ))
    engine, controller, language = create_window(qt_app, store,
        service=demo_service(store.config, store.directory), bootstrap=False)
    window = engine.rootObjects()[0]
    try:
        seed_demo(controller, "library")
        qt_app.processEvents()
        total = controller.materialCount
        assert total > 0 and controller.shownMaterialCount == total
        controller.setLibraryKind("exam")
        controller.setLibraryWeek("60")
        controller.setSearch("No matching phrase")
        qt_app.processEvents()
        empty = _visual_item(window.contentItem(), "libraryEmptyState")
        clear = _visual_item(window.contentItem(), "clearLibraryFiltersButton")
        results = _visual_item(window.contentItem(), "libraryResultsCount")
        assert empty is not None and clear is not None and results is not None
        assert empty.isVisible() and controller.shownMaterialCount == 0 and controller.hasActiveLibraryFilters
        for code in ("en", "zh"):
            language.setLanguage(code)
            qt_app.processEvents()
            assert empty.property("heading") == language.text("gui.no_matches")
            assert results.property("text") == language.text("gui.material_results", {"shown": 0, "total": total})
            assert _visual_item(window.contentItem(), "libraryKindFilter").property("currentText") == "exam"
            assert _visual_item(window.contentItem(), "libraryWeekFilter").property("currentText") == "60"
        _click_item(qt_app, window, clear)
        assert not controller.hasActiveLibraryFilters and controller.search == ""
        assert controller.shownMaterialCount == total
        for name in ("libraryCourseFilter", "libraryKindFilter", "libraryWeekFilter"):
            assert _visual_item(window.contentItem(), name).property("currentIndex") == 0
        assert not empty.isVisible()

        # Persist the demo path and language before checking navigation writes.
        controller.flush()
        # Folder management must not silently change future download destinations.
        previous = store.config.save_dir
        before = store.config_path.read_bytes()
        def unexpected_chooser(*args: object) -> str:
            raise AssertionError("Library navigation must not open a folder chooser")
        monkeypatch.setattr("moodle_scraper.gui.controller.QFileDialog.getExistingDirectory", unexpected_chooser)
        _click_item(qt_app, window, _visual_item(window.contentItem(), "libraryFolderSettingsButton"))
        assert controller.page == "settings" and store.config.save_dir == previous
        assert store.config_path.read_bytes() == before
    finally:
        controller.shutdown()
        _until(qt_app, lambda: not controller.busy)
        window.close()
        engine.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


@pytest.mark.parametrize("fail_save", [False, True])
def test_settings_draft_is_visible_reversible_and_preserved_until_save_succeeds(
    qt_app: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fail_save: bool,
) -> None:
    from moodle_scraper.gui.demo import demo_service, seed_demo

    store = GuiStore(tmp_path / "settings-draft-ux", AppConfig(
        cookie_file=str(tmp_path / "missing.json"), save_dir=str(tmp_path / "materials"), file_keywords=[],
    ))
    engine, controller, language = create_window(qt_app, store,
        service=demo_service(store.config, store.directory), bootstrap=False)
    window = engine.rootObjects()[0]
    try:
        seed_demo(controller, "courses")
        controller.setPage("settings")
        qt_app.processEvents()
        field = _visual_item(window.contentItem(), "saveDirectory")
        extensions = _visual_item(window.contentItem(), "extensionsField")
        save = _visual_item(window.contentItem(), "saveSettingsButton")
        revert = _visual_item(window.contentItem(), "revertSettingsButton")
        hint = _visual_item(window.contentItem(), "settingsDirtyHint")
        assert not save.isEnabled() and not hint.isVisible()
        initial = store.config_path.read_bytes()
        draft = str(tmp_path / "new-save-folder")
        field.setProperty("text", draft)
        extensions.setProperty("text", "")
        qt_app.processEvents()
        assert hint.isVisible() and revert.isVisible() and not save.isEnabled()
        extensions.setProperty("text", ".md")
        qt_app.processEvents()
        assert save.isEnabled()
        for code in ("en", "zh"):
            language.setLanguage(code)
            controller.setPage("courses")
            controller.setPage("settings")
            qt_app.processEvents()
            assert field.property("text") == draft and extensions.property("text") == ".md"
            assert save.isEnabled() and hint.isVisible()
        # Language changes persist independently of the settings draft.
        controller.flush()
        _click_item(qt_app, window, revert)
        assert not save.isEnabled() and not hint.isVisible()
        assert field.property("text") == store.config.save_dir
        assert store.config_path.read_bytes() == initial

        field.setProperty("text", draft)
        extensions.setProperty("text", ".md")
        qt_app.processEvents()
        if fail_save:
            def failed_save(_config: AppConfig, _path: Path) -> None:
                raise PermissionError("Simulated draft write failure")
            with monkeypatch.context() as patch:
                patch.setattr(AppConfig, "save", failed_save)
                _click_item(qt_app, window, save)
            assert field.property("text") == draft and extensions.property("text") == ".md"
            assert hint.isVisible() and save.isEnabled()
            assert store.config_path.read_bytes() == initial
            assert controller.noticeLevel == "error" and controller.noticeScope == "settings"
        else:
            _click_item(qt_app, window, save)
            assert Path(store.config.save_dir) == Path(draft)
            assert store.config.file_extensions == [".md"]
            assert not hint.isVisible() and not save.isEnabled()
    finally:
        controller.shutdown()
        _until(qt_app, lambda: not controller.busy)
        window.close()
        engine.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)



def test_material_keyboard_focus_is_visible_and_accessible(
    qt_app: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from moodle_scraper.gui.demo import demo_service, seed_demo

    store = GuiStore(tmp_path / "keyboard-materials", AppConfig(
        cookie_file=str(tmp_path / "missing.json"), save_dir=str(tmp_path / "materials"), file_keywords=[]))
    engine, controller, language = create_window(qt_app, store,
        service=demo_service(store.config, store.directory), bootstrap=False)
    window = engine.rootObjects()[0]
    window.requestActivate()
    opened: list[str] = []
    monkeypatch.setattr("moodle_scraper.gui.controller.QDesktopServices.openUrl",
                        lambda url: opened.append(url.toLocalFile()) or True)

    def accessible(item: QQuickItem, field: str) -> object:
        expression = QQmlExpression(QQmlEngine.contextForObject(item), item, "Accessible." + field)
        value, undefined = expression.evaluate()
        assert not expression.hasError() and not undefined
        return value

    try:
        seed_demo(controller, "library")
        qt_app.processEvents()
        material = controller.materials[0]
        row = _visual_item(window.contentItem(), "materialRow_" + material["id"])
        outline = _visual_item(window.contentItem(), "materialFocus_" + material["id"])
        assert row is not None and outline is not None
        _visual_item(window.contentItem(), "globalSearch").forceActiveFocus()
        for _ in range(40):
            QTest.keyClick(window, Qt.Key.Key_Tab)
            qt_app.processEvents()
            if row.hasActiveFocus():
                break
        assert row.hasActiveFocus() and outline.isVisible()
        assert window.property("selectedMaterialPath") == ""
        assert material["name"] in accessible(row, "name")
        QTest.keyClick(window, Qt.Key.Key_Space)
        assert window.property("selectedMaterialPath") == material["path"]
        assert accessible(row, "selected") is True and outline.isVisible()
        QTest.keyClick(window, Qt.Key.Key_Return)
        assert [Path(path) for path in opened] == [Path(material["path"])]
        details = _visual_item(window.contentItem(), "materialDetails_" + material["id"])
        assert material["name"] in accessible(details, "name")
        for code in ("en", "zh"):
            language.setLanguage(code)
            qt_app.processEvents()
            assert accessible(details, "name").startswith(language.text("gui.row_details"))
        controller.setPage("courses")
        qt_app.processEvents()
        course = controller.courses[0]
        checkbox = _visual_item(window.contentItem(), "courseSelect_" + course["id"])
        assert accessible(checkbox, "name") == course["name"]
        select_all = _visual_item(window.contentItem(), "selectAllCourses")
        assert accessible(select_all, "name") == language.text("gui.select_all_short")
        controller.scanSelected()
        _until(qt_app, lambda: not controller.busy)
        resource = controller.resources[0]
        checkbox = _visual_item(window.contentItem(), "resourceSelect_" + resource["id"])
        assert checkbox is not None and accessible(checkbox, "name") == resource["name"]
    finally:
        controller.shutdown()
        _until(qt_app, lambda: not controller.busy)
        window.close()
        engine.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


@pytest.mark.parametrize("language_code", ["zh", "en"])
def test_long_material_details_scroll_without_hiding_actions(
    qt_app: QApplication, tmp_path: Path, language_code: str,
) -> None:
    from moodle_scraper.gui.demo import demo_service, seed_demo

    store = GuiStore(tmp_path / ("long-details-" + language_code), AppConfig(
        cookie_file=str(tmp_path / "missing.json"), save_dir=str(tmp_path / "materials"), file_keywords=[]))
    engine, controller, language = create_window(qt_app, store,
        service=demo_service(store.config, store.directory), bootstrap=False)
    window = engine.rootObjects()[0]
    window.setWidth(960)
    window.setHeight(660)
    window.requestActivate()
    try:
        seed_demo(controller, "library")
        language.setLanguage(language_code)
        material = {**controller.materials[0], "name": "Long original course material name " * 12,
                    "path": "C:/" + "long original folder name/" * 16 + "lecture.pdf",
                    "text": "Original source excerpt.\n" * 120}
        window.setProperty("detailType", "material")
        window.setProperty("detailItem", material)
        expression = QQmlExpression(QQmlEngine.contextForObject(window), window, "detailDialog.open()")
        expression.evaluate()
        assert not expression.hasError()
        dialog = window.findChild(QObject, "detailDialog")
        _until(qt_app, lambda: bool(dialog.property("opened")))
        close = _visual_item(window.contentItem(), "detailCloseButton")
        scroll = _visual_item(window.contentItem(), "detailScroll")
        actions = _visual_item(window.contentItem(), "detailActions")
        assert close is not None and scroll is not None and actions is not None
        assert dialog.property("height") <= window.height() - 48
        assert dialog.property("y") >= 0
        assert dialog.property("y") + dialog.property("height") <= window.height()
        _assert_control_inside_content(window, close)
        before = _scene_geometry(actions)
        assert scroll.property("contentHeight") > scroll.property("availableHeight")
        expression = QQmlExpression(QQmlEngine.contextForObject(window), window,
            "detailScroll.contentItem.contentY = detailScroll.contentItem.contentHeight - detailScroll.contentItem.height")
        expression.evaluate()
        assert not expression.hasError()
        qt_app.processEvents()
        assert _scene_geometry(actions) == before
        _click_item(qt_app, window, close)
        _until(qt_app, lambda: not dialog.property("visible"))
    finally:
        controller.shutdown()
        _until(qt_app, lambda: not controller.busy)
        window.close()
        engine.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)



def test_history_keeps_active_queue_and_latest_completed_tasks_after_sorting(
    gui: tuple[DesktopController, LanguageController, GuiStore, FakeMoodle],
) -> None:
    controller, _language, store, _client = gui
    controller._task_rows = [{"id": str(number), "state": "completed", "createdAt": number}
                             for number in range(120)]
    controller._task_rows.extend([
        {"id": "current", "state": "downloading", "createdAt": 120},
        {"id": "queued", "state": "queued", "createdAt": 121},
    ])
    controller.flush()
    saved = json.loads(store.state_path.read_text(encoding="utf-8"))["tasks"]
    assert len(saved) == 100
    assert [row["id"] for row in saved[:4]] == ["current", "queued", "119", "118"]
    assert not any(row["id"] == "0" for row in saved)
    reloaded = GuiStore(store.directory)
    assert reloaded.state["tasks"][0]["id"] == "current"
    assert reloaded.state["tasks"][0]["state"] == "interrupted"



def test_settings_format_choices_preserve_custom_formats_and_optional_words(
    qt_app: QApplication, tmp_path: Path,
) -> None:
    store = GuiStore(tmp_path / "friendly-settings", AppConfig(cookie_file=str(tmp_path / "missing.json"),
        save_dir=str(tmp_path / "materials"), max_workers=13, file_extensions=[".pdf", ".zip"], file_keywords=["lecture"]))
    engine, controller, language = create_window(qt_app, store, bootstrap=False)
    window = engine.rootObjects()[0]
    controller.setPage("settings")
    try:
        qt_app.processEvents()
        def item(name: str) -> QQuickItem:
            result = _visual_item(window.contentItem(), name)
            assert result is not None, name
            return result
        assert item("workerCount").property("value") == 13
        assert not item("workerPreset_24").property("checked")
        assert ".zip" in item("otherFormatsSummary").property("text")
        _click_item(qt_app, window, item("format_powerpoint"))
        extensions = item("extensionsField")
        assert set(extensions.property("text").split(", ")) == {".pdf", ".zip", ".ppt", ".pptx"}
        _click_item(qt_app, window, item("workerPreset_24"))
        assert item("workerCount").property("value") == 24
        assert item("workerPreset_24").property("checked")
        checkbox = item("keywordFilter")
        _click_item(qt_app, window, checkbox)
        assert not checkbox.property("checked") and not item("keywordField").isVisible()
        assert item("keywordField").property("text") == "lecture"
        _click_item(qt_app, window, checkbox)
        assert item("keywordField").property("text") == "lecture"
        for code in ("en", "zh"):
            language.setLanguage(code)
            controller.setPage("home")
            controller.setPage("settings")
            qt_app.processEvents()
            assert item("workerCount").property("value") == 24
            assert set(extensions.property("text").split(", ")) == {".pdf", ".zip", ".ppt", ".pptx"}
            assert checkbox.property("checked") and item("keywordField").property("text") == "lecture"
        _click_item(qt_app, window, checkbox)
        _click_item(qt_app, window, item("saveSettingsButton"))
        assert store.config.file_keywords == []
        assert set(store.config.file_extensions) == {".pdf", ".zip", ".ppt", ".pptx"}
        assert store.config.max_workers == 24
        assert item("settingsSavedHint").isVisible() and not item("saveSettingsButton").isEnabled()
    finally:
        controller.shutdown()
        _until(qt_app, lambda: not controller.busy)
        window.close()
        engine.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


def test_settings_cannot_turn_zero_selected_formats_into_unrestricted_downloads(
    qt_app: QApplication, tmp_path: Path,
) -> None:
    store = GuiStore(tmp_path / "safe-format-choice", AppConfig(cookie_file=str(tmp_path / "missing.json"),
        save_dir=str(tmp_path / "materials"), file_extensions=[".pdf"], file_keywords=[]))
    engine, controller, _language = create_window(qt_app, store, bootstrap=False)
    window = engine.rootObjects()[0]
    try:
        controller.setPage("settings")
        qt_app.processEvents()
        pdf = _visual_item(window.contentItem(), "format_pdf")
        _click_item(qt_app, window, pdf)
        save = _visual_item(window.contentItem(), "saveSettingsButton")
        warning = _visual_item(window.contentItem(), "fileTypesValidation")
        assert not save.isEnabled() and warning.isVisible()
        assert store.config.file_extensions == [".pdf"]
        _click_item(qt_app, window, pdf)
        assert not warning.isVisible()
        checkbox = _visual_item(window.contentItem(), "keywordFilter")
        _click_item(qt_app, window, checkbox)
        assert not save.isEnabled()
        keywords = _visual_item(window.contentItem(), "keywordField")
        assert keywords.isVisible() and keywords.property("invalid")
        keywords.setProperty("text", "lecture")
        qt_app.processEvents()
        assert save.isEnabled()
    finally:
        controller.shutdown()
        _until(qt_app, lambda: not controller.busy)
        window.close()
        engine.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


@pytest.mark.parametrize("code", ["zh", "en"])
def test_friendly_settings_keep_common_and_footer_controls_reachable_at_minimum_size(
    qt_app: QApplication, tmp_path: Path, code: str,
) -> None:
    store = GuiStore(tmp_path / ("settings-min-" + code), AppConfig(cookie_file=str(tmp_path / "missing.json"),
        save_dir=str(tmp_path / "materials"), file_keywords=["lecture"]))
    engine, controller, language = create_window(qt_app, store, bootstrap=False)
    window = engine.rootObjects()[0]
    window.setWidth(960)
    window.setHeight(660)
    try:
        controller.setPage("settings")
        language.setLanguage(code)
        qt_app.processEvents()
        QTest.qWait(50)
        for appearance in ("flat", "tactile"):
            controller.setAppearance(appearance)
            qt_app.processEvents()
            for name in ("saveDirectory", "browserChoice", "workerCount", "workerPreset_6", "workerPreset_24",
                         "workerPreset_48", "format_pdf", "format_powerpoint", "keywordFilter", "keywordField", "keywordHelp",
                         "agentIntegrationButton", "appearance_flat", "appearance_tactile", "saveSettingsButton"):
                control = _visual_item(window.contentItem(), name)
                assert control is not None
                _assert_control_inside_content(window, control)
            assert not window.property("settingsDirty")
            assert _visual_item(window.contentItem(), "settingsSavedHint").isVisible()
    finally:
        controller.shutdown()
        _until(qt_app, lambda: not controller.busy)
        window.close()
        engine.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


def test_custom_concurrency_can_be_entered_with_the_keyboard(
    qt_app: QApplication, tmp_path: Path,
) -> None:
    store = GuiStore(tmp_path / "keyboard-concurrency", AppConfig(cookie_file=str(tmp_path / "missing.json"),
        save_dir=str(tmp_path / "materials"), file_keywords=[]))
    engine, controller, _language = create_window(qt_app, store, bootstrap=False)
    window = engine.rootObjects()[0]
    window.requestActivate()
    try:
        controller.setPage("settings")
        qt_app.processEvents()
        spinner = _visual_item(window.contentItem(), "workerCount")
        field = spinner.property("contentItem")
        field.forceActiveFocus()
        QTest.keyClick(window, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
        QTest.keyClick(window, Qt.Key.Key_1)
        QTest.keyClick(window, Qt.Key.Key_3)
        QTest.keyClick(window, Qt.Key.Key_Return)
        qt_app.processEvents()
        assert spinner.property("value") == 13
        _click_item(qt_app, window, _visual_item(window.contentItem(), "saveSettingsButton"))
        assert store.config.max_workers == 13
    finally:
        controller.shutdown()
        _until(qt_app, lambda: not controller.busy)
        window.close()
        engine.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


def test_home_folder_choice_persists_without_login_or_moving_existing_files(
    gui, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    controller, language, store, client = gui
    from copy import deepcopy

    before = deepcopy(store.config)
    original = Path(before.save_dir) / "existing.pdf"
    original.parent.mkdir(parents=True)
    original.write_bytes(make_pdf_bytes())
    chosen = tmp_path / "新的资料目录 with spaces"
    chosen.mkdir()
    monkeypatch.setattr(controller, "chooseSaveDirectory", lambda: str(chosen))
    assert not controller.connected and not controller.busy
    assert controller.chooseStartupDirectory()
    assert not controller.connected and not controller.busy and not client.request_log
    assert Path(store.config.save_dir) == chosen and controller.service.config.save_dir == str(chosen)
    assert (store.config.max_workers, store.config.browser, store.config.file_keywords, store.config.file_extensions) == (
        before.max_workers, before.browser, before.file_keywords, before.file_extensions)
    assert original.is_file() and not list(chosen.iterdir())
    assert GuiStore(store.directory).config.save_dir == str(chosen)
    assert controller.noticeScope == "connection"


def test_home_folder_cancel_and_save_failure_keep_previous_destination(
    gui, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    controller, language, store, client = gui
    before = store.config.save_dir
    saved = store.config_path.read_bytes()
    monkeypatch.setattr(controller, "chooseSaveDirectory", lambda: "")
    assert not controller.chooseStartupDirectory()
    assert store.config.save_dir == before and store.config_path.read_bytes() == saved
    chosen = tmp_path / "chosen"
    chosen.mkdir()
    monkeypatch.setattr(controller, "chooseSaveDirectory", lambda: str(chosen))

    def fail_save(self, path):
        raise PermissionError("Cannot save this preference")

    monkeypatch.setattr(AppConfig, "save", fail_save)
    assert not controller.chooseStartupDirectory()
    assert store.config.save_dir == before and controller.service.config.save_dir == before
    assert store.config_path.read_bytes() == saved and not client.request_log
    assert controller.noticeScope == "connection" and controller.noticeLevel == "error"


@pytest.mark.parametrize("code", ["zh", "en"])
def test_home_destination_is_reachable_before_connecting_and_updates_settings_draft(
    qt_app: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, code: str,
) -> None:
    store = GuiStore(tmp_path / ("home-folder-" + code), AppConfig(cookie_file=str(tmp_path / "missing.json"),
        save_dir=str(tmp_path / "original materials"), file_keywords=[]))
    engine, controller, language = create_window(qt_app, store, bootstrap=False)
    window = engine.rootObjects()[0]
    window.setWidth(960)
    window.setHeight(660)
    try:
        language.setLanguage(code)
        controller.setPage("settings")
        _visual_item(window.contentItem(), "workerCount").setProperty("value", 13)
        controller.setPage("home")
        chosen = tmp_path / "中文 new materials"
        chosen.mkdir()
        monkeypatch.setattr(controller, "chooseSaveDirectory", lambda: str(chosen))
        for appearance in ("flat", "tactile"):
            controller.setAppearance(appearance)
            qt_app.processEvents()
            for name in ("homeSaveDirectory", "homeChooseDirectoryButton", "connectButton"):
                item = _visual_item(window.contentItem(), name)
                assert item is not None and item.isVisible() and item.isEnabled()
                _assert_control_inside_content(window, item)
        field = _visual_item(window.contentItem(), "homeSaveDirectory")
        assert field.property("readOnly")
        _click_item(qt_app, window, _visual_item(window.contentItem(), "homeChooseDirectoryButton"))
        assert field.property("text") == str(chosen) and not controller.connected and not controller.busy
        controller.setPage("settings")
        qt_app.processEvents()
        assert _visual_item(window.contentItem(), "saveDirectory").property("text") == str(chosen)
        assert _visual_item(window.contentItem(), "workerCount").property("value") == 13
        assert store.config.max_workers != 13
    finally:
        controller.shutdown()
        _until(qt_app, lambda: not controller.busy)
        window.close()
        engine.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
