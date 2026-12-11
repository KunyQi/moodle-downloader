"""Qt 主线程控制器；后台服务只通过结构化信号返回结果。"""
from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import sys
import threading
from collections.abc import Callable
from copy import deepcopy
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, Property, QRunnable, QThreadPool, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import QFileDialog

from ..application import ApplicationCancelled, ApplicationService, CourseScan
from ..events import TaskEvent
from ..scanner import CourseInfo
from ..study import CourseIndex
from ..mcp_server import TOOLS
from .language import LanguageController
from .storage import GuiStore


class WorkerSignals(QObject):
    result = Signal(str, object)
    failed = Signal(str, object)
    finished = Signal(str)


class Worker(QRunnable):
    def __init__(self, name: str, operation: Callable[[], Any]) -> None:
        super().__init__()
        self.name = name
        self.operation = operation
        self.signals = WorkerSignals()

    def run(self) -> None:
        try:
            self.signals.result.emit(self.name, self.operation())
        except KeyboardInterrupt:
            self.signals.failed.emit(self.name, "gui.runtime.cancelled")
        except Exception as exc:
            self.signals.failed.emit(self.name, exc)
        finally:
            self.signals.finished.emit(self.name)


class DesktopController(QObject):
    stateChanged = Signal()
    phaseChanged = Signal()
    coursesChanged = Signal()
    resourcesChanged = Signal()
    tasksChanged = Signal()
    libraryChanged = Signal()
    scanProgressChanged = Signal()
    settingsChanged = Signal()
    activityChanged = Signal()
    noticeChanged = Signal()
    appearanceChanged = Signal()
    eventReceived = Signal(object)
    readyToClose = Signal()

    def __init__(
        self, store: GuiStore, language: LanguageController,
        service: ApplicationService | None = None, parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.store = store
        self.language = language
        self.service = service or ApplicationService(store.config, store.directory, self.eventReceived.emit)
        if service is not None:
            self.service.on_event = self.eventReceived.emit
        self._page = "home"
        self._appearance = store.state.get("appearance", "flat")
        if self._appearance not in ("flat", "tactile"):
            self._appearance = "flat"
        self._welcome = True
        self._connection = "offline"
        self._phase = 0
        self._searches = {"courses": "", "library": ""}
        self._course_rows: list[dict[str, Any]] = []
        self._resource_rows: list[dict[str, Any]] = []
        self._task_rows: list[dict[str, Any]] = list(store.state.get("tasks", []))[:100]
        self._activity: list[dict[str, Any]] = list(store.state.get("activity", []))[-300:]
        self._materials: list[dict[str, Any]] = []
        self._scan_progress: dict[str, Any] = {"active": False, "stage": "loading", "completed": 0, "total": 0, "indeterminate": True, "courseIndex": 0, "courseTotal": 0, "courseName": "", "fileName": ""}
        self._file_statuses: dict[str, dict[str, Any]] = {}
        self._library_error_detail = ""
        self._library_read_error_detail = ""
        self._scans: list[CourseScan] = []
        self._index: CourseIndex | None = None
        self._library_course = ""
        self._library_kind = ""
        self._library_week = ""
        self._notice_key = ""
        self._notice_params: dict[str, Any] = {}
        self._notice_level = "info"
        self._notice_scope = "global"
        self._notice_detail = ""
        self._cancel = threading.Event()
        self._workers: dict[str, Worker] = {}
        self._callbacks: dict[str, Callable[[Any], None]] = {}
        self._closing = False
        self._retry_download = False
        self._demo = False
        self._config_revision = 0
        self._download_revision = 0
        self._cancel_requested: set[str] = set()
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(3)
        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.timeout.connect(self.flush)
        self.eventReceived.connect(self._on_event)
        self.language.languageChanged.connect(self._language_changed)
        self.library = self.service.library
        previous_root = str(store.state.get("library_root", store.config.save_dir))
        if Path(previous_root).resolve() != Path(store.config.save_dir).resolve():
            # Preserve an explicitly selected former library without moving files.
            self.library.register_course("legacy-local", Path(previous_root).name, previous_root)
        self.store.state["library_root"] = store.config.save_dir
        self._reload_library()

    @Property(str, notify=stateChanged)
    def page(self) -> str:
        return self._page

    @Property(str, notify=appearanceChanged)
    def appearance(self) -> str:
        return self._appearance

    @Slot(str)
    def setAppearance(self, appearance: str) -> None:
        if appearance in ("flat", "tactile") and appearance != self._appearance:
            self._appearance = appearance
            self.store.state["appearance"] = appearance
            self.appearanceChanged.emit()
            self._persist_later()

    @Property(bool, notify=stateChanged)
    def welcome(self) -> bool:
        return self._welcome

    @Property(bool, notify=stateChanged)
    def demo(self) -> bool:
        return self._demo

    @Property(bool, notify=stateChanged)
    def connected(self) -> bool:
        return self._connection == "connected"

    def _set_connection(self, state: str) -> None:
        self._connection = state
        if self.connected and self._page == "home":
            self._page = "courses"
        if not self.connected and self._page not in {"home", "settings"}:
            self._page = "home"
        self._welcome = self._page == "home"
        self.stateChanged.emit()

    def _require_connection(self) -> bool:
        if self.connected:
            return True
        self._notice("auth.login_required", scope="global")
        return False

    @Property(str, notify=stateChanged)
    def connectionState(self) -> str:
        return self._connection

    @Property(bool, notify=stateChanged)
    def busy(self) -> bool:
        return bool(self._workers)

    @Property(bool, notify=stateChanged)
    def hasActiveTasks(self) -> bool:
        return bool(self._workers)

    @Property(str, notify=stateChanged)
    def activeOperation(self) -> str:
        for name in ("auth", "check", "download", "scan", "retry", "index", "refresh"):
            if name in self._workers:
                return "scan" if name == "retry" else name
        return ""

    @Property(bool, notify=stateChanged)
    def hasActiveDownloads(self) -> bool:
        return "download" in self._workers

    @Property(int, notify=phaseChanged)
    def phase(self) -> int:
        return self._phase

    def _search_scope(self) -> str:
        return "library" if self._page == "library" else "courses"

    @Property(str, notify=stateChanged)
    def search(self) -> str:
        return self._searches[self._search_scope()]

    @Property("QVariantList", notify=coursesChanged)
    def courses(self) -> list[dict[str, Any]]:
        query = self._searches["courses"].casefold()
        return [row for row in self._course_rows if not query or query in (row["name"] + row["id"]).casefold()]

    @Property(int, notify=coursesChanged)
    def selectedCourses(self) -> int:
        return sum(bool(row["selected"]) for row in self._course_rows)

    @Property(int, notify=coursesChanged)
    def totalCourses(self) -> int:
        return len(self._course_rows)

    @Property("QVariantList", notify=coursesChanged)
    def scanFailures(self) -> list[dict[str, Any]]:
        scanned = {scan.course.id for scan in self._scans}
        return [row for row in self._course_rows if row["id"] in scanned and row.get("error")]

    @Property("QVariantList", notify=resourcesChanged)
    def resources(self) -> list[dict[str, Any]]:
        return self._resource_rows

    @Property(int, notify=resourcesChanged)
    def selectedFiles(self) -> int:
        return sum(bool(row["selected"]) for row in self._resource_rows)

    @staticmethod
    def _task_display_key(row: dict[str, Any]) -> tuple[int, float]:
        value = row.get("createdAt", 0)
        created = float(value) if isinstance(value, (int, float)) else 0.0
        state = row.get("state", "")
        if state in {"downloading", "scanning", "authenticating", "cancelling"}:
            return 0, created
        if state == "queued":
            return 1, created
        return 2, -created

    @Property("QVariantList", notify=tasksChanged)
    def tasks(self) -> list[dict[str, Any]]:
        return sorted(self._task_rows, key=self._task_display_key)

    @Property("QVariantList", notify=libraryChanged)
    def materials(self) -> list[dict[str, Any]]:
        query = self._searches["library"].casefold()
        return [row for row in self._materials if
                (not self._library_course or row["course"] == self._library_course)
                and (not self._library_kind or row["kind"] == self._library_kind)
                and (not self._library_week or (row["week"] is None if self._library_week == "unknown" else str(row["week"]) == self._library_week))
                and (not query or query in (row["name"] + " " + row["course"] + " " + row["text"]).casefold())]

    @Property(int, notify=libraryChanged)
    def materialCount(self) -> int:
        return len(self._materials)

    @Property(str, notify=libraryChanged)
    def libraryCourse(self) -> str:
        return self._library_course

    @Property(str, notify=libraryChanged)
    def libraryKind(self) -> str:
        return self._library_kind

    @Property(str, notify=libraryChanged)
    def libraryWeek(self) -> str:
        return self._library_week

    @Property(bool, notify=libraryChanged)
    def hasActiveLibraryFilters(self) -> bool:
        return bool(self._library_course or self._library_kind or self._library_week or self._searches["library"].strip())

    @Property(int, notify=libraryChanged)
    def shownMaterialCount(self) -> int:
        return len(self.materials)

    @Property("QStringList", notify=libraryChanged)
    def libraryCourses(self) -> list[str]:
        return self._index.course_names() if self._index else []

    @Property("QVariantMap", notify=scanProgressChanged)
    def scanProgress(self) -> dict[str, Any]:
        return dict(self._scan_progress)

    @Property("QVariantList", constant=True)
    def mcpTools(self) -> list[dict[str, str]]:
        return [{"name": tool["name"], "key": "gui.mcp_tool_" + tool["name"]} for tool in TOOLS]

    @Property("QVariantMap", notify=libraryChanged)
    def mcpStatus(self) -> dict[str, Any]:
        try:
            status = self.library.status()
        except (OSError, ValueError, RuntimeError):
            status = {"root": self.store.config.save_dir, "indexed": False, "needs_refresh": True,
                      "courses": len(self._index.courses) if self._index else 0, "materials": len(self._materials),
                      "generated_at": "", "error": "index_unreadable"}
        return {**status, "generatedAt": status.get("generated_at", "")}

    @Property("QVariantMap", notify=libraryChanged)
    def libraryStatus(self) -> dict[str, Any]:
        return self.mcpStatus

    @Property(str, notify=settingsChanged)
    def mcpConfig(self) -> str:
        manifest = str((self.store.directory / "library.json").resolve())
        if getattr(sys, "frozen", False):
            command = str(Path(sys.executable).with_name("moodle-agent.exe"))
            args = ["--library", manifest]
        else:
            command = sys.executable
            args = [str(Path(__file__).resolve().parents[1] / "mcp_entry.py"), "--library", manifest]
        return json.dumps({"mcpServers": {"downloader": {"command": command, "args": args}}}, ensure_ascii=False, indent=2)

    @Property("QVariantList", notify=activityChanged)
    def activity(self) -> list[dict[str, Any]]:
        return self._activity

    @Property("QVariantMap", notify=settingsChanged)
    def settings(self) -> dict[str, Any]:
        cfg = self.store.config
        return {"save_dir": cfg.save_dir, "max_workers": cfg.max_workers, "browser": cfg.browser,
                "file_keywords": ", ".join(cfg.file_keywords), "file_extensions": ", ".join(cfg.file_extensions),
                "library_root": str(self.store.state.get("library_root", cfg.save_dir))}

    @Property(str, notify=settingsChanged)
    def mcpCommand(self) -> str:
        manifest = str((self.store.directory / "library.json").resolve())
        if getattr(sys, "frozen", False):
            arguments = [str(Path(sys.executable).with_name("moodle-agent.exe"))]
        else:
            entry = Path(__file__).resolve().parents[1] / "mcp_entry.py"
            arguments = [sys.executable, str(entry)]
        arguments.extend(["--library", manifest])
        if sys.platform == "win32":
            return "& " + " ".join("'" + argument.replace("'", "''") + "'" for argument in arguments)
        return shlex.join(arguments)

    @Property(str, notify=noticeChanged)
    def noticeKey(self) -> str:
        return self._notice_key

    @Property("QVariantMap", notify=noticeChanged)
    def noticeParams(self) -> dict[str, Any]:
        return self._notice_params

    @Property(str, notify=noticeChanged)
    def noticeLevel(self) -> str:
        return self._notice_level

    @Property(str, notify=noticeChanged)
    def noticeScope(self) -> str:
        return self._notice_scope

    @Property(str, notify=noticeChanged)
    def noticeDetail(self) -> str:
        return self._notice_detail

    def _notice(
        self, key: str, *, level: str = "info", scope: str | None = None,
        detail: str = "", **parameters: Any,
    ) -> None:
        self._notice_key, self._notice_params = key, parameters
        self._notice_level = level
        self._notice_scope = scope or self._page
        self._notice_detail = detail
        self.noticeChanged.emit()

    def _persist_later(self) -> None:
        self._save_timer.start(200)

    @Slot()
    def flush(self) -> None:
        self.store.state["tasks"] = self.tasks[:100]
        self.store.state["activity"] = self._activity[-300:]
        try:
            self.store.save()
        except OSError as exc:
            self._notice("gui.runtime.error", level="error", scope="global", detail=str(exc))

    @Slot(str)
    def _language_changed(self, language: str) -> None:
        self.store.config.language = language
        self._persist_later()

    def _submit(self, name: str, operation: Callable[[], Any], callback: Callable[[Any], None]) -> bool:
        if name not in {"auth", "check"} and not self._require_connection():
            return False
        if name in self._workers or self._closing:
            self._notice("gui.runtime.busy")
            return False
        if not self._workers:
            self._cancel.clear()
        worker = Worker(name, operation)
        self._workers[name] = worker
        self._callbacks[name] = callback
        worker.signals.result.connect(self._on_result)
        worker.signals.failed.connect(self._on_failure)
        worker.signals.finished.connect(self._on_finished)
        self.stateChanged.emit()
        self._pool.start(worker)
        return True

    @Slot(str, object)
    def _on_result(self, name: str, result: Any) -> None:
        callback = self._callbacks.pop(name, None)
        if callback and not self._closing:
            try:
                callback(result)
            except Exception as exc:
                self._on_failure(name, str(exc))

    @Slot(str, object)
    def _on_failure(self, name: str, error: object) -> None:
        self._callbacks.pop(name, None)
        if name in ("auth", "check", "refresh"):
            self._set_connection("offline" if name == "check" else "error")
        message = str(error)
        key = getattr(error, "key", None) or (message if message.startswith(("auth.", "gui.")) and " " not in message else "gui.runtime.error")
        parameters = dict(getattr(error, "params", {}))
        if key == "gui.runtime.error":
            parameters["error"] = message
        if key == "auth.session_expired":
            self.service.client = None
            self._set_connection("expired")
        elif key == "auth.validation_failed":
            self._set_connection("error")
        elif name == "check":
            return
        scope = {"auth": "connection", "check": "connection", "refresh": "connection",
                 "scan": "courses", "retry": "tasks", "download": "tasks",
                 "index": self._page if self._page == "agent" else "library"}.get(name, self._page)
        if key.startswith("auth."):
            scope = "connection"
        level = "info" if key == "gui.runtime.cancelled" else "error"
        if key == "gui.runtime.cancelled" and name in ("auth", "check"):
            self._set_connection("offline")
        self._notice(key, level=level, scope=scope, detail=message, **parameters)
        self._append_activity(key, parameters, level, message)

    @Slot(str)
    def _on_finished(self, name: str) -> None:
        self._workers.pop(name, None)
        if name in {"scan", "retry"}:
            self._scan_progress["active"] = False
            self.scanProgressChanged.emit()
        if name == "retry" and self._retry_download:
            self._retry_download = False
            if not self._closing and not self._cancel.is_set():
                self.startDownloads()
        if name in {"auth", "check"} and self.connected and not self._closing:
            sources_exist = Path(self.store.config.save_dir).is_dir() or any(Path(row["directory"]).is_dir() for row in self._course_rows)
            if sources_exist and self.libraryStatus.get("needs_refresh"):
                self._start_library_index(silent=True)
        self.stateChanged.emit()
        self._persist_later()
        if self._closing and not self._workers:
            self.flush()
            self.readyToClose.emit()

    def _append_activity(self, key: str, parameters: dict[str, Any], level: str = "info", detail: str = "") -> None:
        self._activity.append({"key": key, "params": parameters, "level": level,
                               "time": datetime.now().strftime("%H:%M"), "detail": detail})
        self._activity = self._activity[-300:]
        self.activityChanged.emit()

    @Slot(object)
    def _on_event(self, event: TaskEvent) -> None:
        if event.kind == "scan_progress":
            self._scan_progress.update(active=True, stage=event.state,
                                       completed=event.completed, total=event.total,
                                       indeterminate=bool(event.params.get("indeterminate", False)),
                                       courseIndex=int(event.params.get("course_index", 1)),
                                       courseTotal=int(event.params.get("course_total", 1)),
                                       courseName=event.name,
                                       fileName=str(event.params.get("resource_name", "")))
            self.scanProgressChanged.emit()
            return
        if event.kind == "scan_task":
            for row in self._course_rows:
                if row["id"] == event.course_id:
                    row["scanState"] = event.state
            self.coursesChanged.emit()
            return
        if event.kind == "library":
            if event.state == "updated":
                self._library_error_detail = ""
                self._reload_library()
            return
        if event.key == "library.index_failed":
            self._library_error_detail = event.error
            self._notice(event.key, level="error", scope="library", detail=event.error)
        if event.key in {"auth.preparing_browser", "auth.launching_browser",
                         "auth.complete_login"} and self._connection in {"connecting", "checking"}:
            self._notice(event.key, scope="connection", **event.params)
        if event.key == "auth.session_expired":
            self.service.client = None
            self._set_connection("expired")
            self._notice(event.key, level="error", scope="connection", detail=event.error)
        if event.kind == "task":
            snapshot = event.params.get("snapshot", {})
            if snapshot:
                row = self._task_row(snapshot)
            else:
                row = {"id": event.task_id, "courseId": event.course_id, "courseName": event.name,
                       "directory": event.path, "state": event.state, "completed": event.completed,
                       "total": event.total, "new": 0, "skipped": 0, "failed": [], "error": event.error}
            if row["id"] in self._cancel_requested:
                if row["state"] in ("completed", "partial_failed", "failed", "cancelled"):
                    self._cancel_requested.discard(row["id"])
                else:
                    row["state"] = "cancelling"
            row.update(self._file_statuses.get(row["id"], {}))
            existing = next((index for index, item in enumerate(self._task_rows) if item["id"] == row["id"]), None)
            if existing is None:
                # Preserve dispatch order even when queued timestamps are equal.
                self._task_rows.append(row)
            else:
                self._task_rows[existing] = row
            self.tasksChanged.emit()
        elif event.kind == "file":
            detail = {"currentFile": event.name, "fileState": event.state,
                      "attempt": int(event.params.get("attempt", 0)),
                      "maxAttempts": int(event.params.get("max_attempts", 3)),
                      "fileError": event.error,
                      "errorDetail": str(event.params.get("detail", ""))}
            failures = list(self._file_statuses.get(event.task_id, {}).get("failures", []))
            if event.state == "failed":
                failures = [item for item in failures if item["url"] != event.resource_url]
                failures.append({"url": event.resource_url, "name": event.name,
                                 "key": event.error, "detail": detail["errorDetail"],
                                 "attempt": detail["attempt"], "limit": detail["maxAttempts"]})
            detail["failures"] = failures
            self._file_statuses[event.task_id] = detail
            for task in self._task_rows:
                if task["id"] == event.task_id:
                    task.update(detail)
            self.tasksChanged.emit()
            for row in self._resource_rows:
                if row["url"] == event.resource_url and row["courseId"] == event.course_id:
                    if event.path:
                        row["path"] = event.path
                    row["state"] = "existing" if event.params.get("skipped") else event.state
                    row["error"] = event.error if event.state == "failed" else ""
                    row.update(attempt=detail["attempt"], maxAttempts=detail["maxAttempts"], errorDetail=detail["errorDetail"])
                    if event.state == "completed":
                        row["exists"], row["selected"] = True, False
            for course in self._course_rows:
                if course["id"] == event.course_id:
                    items = [row for row in self._resource_rows if row["courseId"] == event.course_id]
                    course["existing"] = sum(row["exists"] for row in items)
                    course["pending"] = sum(not row["exists"] for row in items)
            self.coursesChanged.emit()
            self.resourcesChanged.emit()
        if event.key:
            failed_auth = event.key in {"auth.browser_error", "auth.no_browser", "auth.no_credentials", "auth.login_timeout"}
            detail = event.error or (str(event.params.get("error", "")) if failed_auth else "")
            if failed_auth:
                self._notice(event.key, level="error", scope="connection", detail=detail, **event.params)
            self._append_activity(event.key, event.params, "error" if (event.error and event.state != "retrying") or failed_auth else "info", detail)
        self._persist_later()

    @staticmethod
    def _task_row(snapshot: dict[str, Any]) -> dict[str, Any]:
        return {"id": snapshot["id"], "courseId": snapshot["course_id"], "courseName": snapshot["course_name"],
                "directory": snapshot["directory"], "state": snapshot["state"],
                "completed": snapshot.get("completed", 0), "total": snapshot.get("total", 0),
                "new": snapshot.get("new_count", 0), "skipped": snapshot.get("skipped", 0),
                "failed": snapshot.get("failed", []), "error": snapshot.get("error", ""),
                "category": snapshot.get("category", "download"),
                "runId": snapshot.get("run_id", ""), "selectedUrls": snapshot.get("selected_urls", []),
                "failedUrls": snapshot.get("failed_urls", []), "createdAt": snapshot.get("created_at", "")}

    @Slot()
    def bootstrap(self) -> None:
        if Path(self.store.config.cookie_file).is_file():
            self._set_connection("checking")
            self.service.reset_cancel()
            self._submit("check", lambda: self.service.authenticate(interactive=False), self._after_auth)

    @Slot(str)
    def setPage(self, page: str) -> None:
        if page == "agent":
            page = "settings"
        if page == "home" and self.connected:
            page = "courses"
        if page not in {"home", "courses", "tasks", "library", "settings"}:
            return
        if page not in {"home", "settings"} and not self._require_connection():
            return
        self._page, self._welcome = page, page == "home"
        if page == "library":
            self._reload_library()
        self.stateChanged.emit()

    @Slot(str)
    def setSearch(self, query: str) -> None:
        scope = self._search_scope()
        if self._searches[scope] == query:
            return
        self._searches[scope] = query
        self.stateChanged.emit()
        if scope == "library":
            self._reload_library()
        else:
            self.coursesChanged.emit()

    @Slot()
    def connectMoodle(self) -> None:
        if self.connected:
            self.setPage("courses")
            return
        if self.busy:
            self._notice("gui.runtime.busy")
            return
        self._set_connection("connecting")
        self._cancel.clear()
        self.service.reset_cancel()
        self._submit("auth", lambda: self.service.authenticate(interactive=True), self._after_auth)

    @Slot()
    def cancelAuthentication(self) -> None:
        if "auth" in self._workers or "check" in self._workers:
            self.cancelAll()

    def _after_auth(self, courses: list[CourseInfo]) -> None:
        # A result may already be queued when the user cancels on the UI thread.
        if self._cancel.is_set():
            self.service.client = None
            self._set_connection("offline")
            self._notice("gui.runtime.cancelled", scope="connection")
            return
        if self.service.client is None:
            self._set_connection("offline")
            return
        if self._page != "settings":
            self._page = "courses"
        self._set_connection("connected")
        self._set_courses(courses)
        self.stateChanged.emit()
        self._notice("gui.runtime.connected", level="success", scope="connection")

    def _set_courses(self, courses: list[CourseInfo]) -> None:
        old = {row["id"]: row for row in self._course_rows}
        self._course_rows = [{"id": course.id, "name": course.name, "url": course.url,
                              "selected": old.get(course.id, {}).get("selected", False),
                              "scanState": old.get(course.id, {}).get("scanState", "unscanned"),
                              "total": old.get(course.id, {}).get("total", 0), "pending": old.get(course.id, {}).get("pending", 0),
                              "existing": old.get(course.id, {}).get("existing", 0),
                              "directory": self.service.directory_for(course),
                              "error": old.get(course.id, {}).get("error", ""),
                              "failures": old.get(course.id, {}).get("failures", [])} for course in courses]
        self.coursesChanged.emit()

    @Slot()
    def refreshCourses(self) -> None:
        if not self._require_connection():
            return
        if not self.busy:
            self._submit("refresh", self.service.list_courses, self._set_courses)

    @Slot(str, bool)
    def toggleCourse(self, course_id: str, selected: bool) -> None:
        for row in self._course_rows:
            if row["id"] == course_id:
                row["selected"] = selected
        self.coursesChanged.emit()

    @Slot(bool)
    def selectAllCourses(self, selected: bool) -> None:
        visible = {row["id"] for row in self.courses}
        for row in self._course_rows:
            if row["id"] in visible:
                row["selected"] = selected
        self.coursesChanged.emit()

    @Slot(str)
    def addCourse(self, course_id: str) -> None:
        if not self._require_connection():
            return
        course_id = course_id.strip()
        if not re.fullmatch(r"[0-9]{1,12}", course_id) or int(course_id) == 0:
            self._notice("gui.runtime.invalid_id", level="error", scope="add_course")
            return
        course_id = str(int(course_id))
        if any(row["id"] == course_id for row in self._course_rows):
            self._notice("gui.runtime.already_added", scope="add_course", course=course_id)
            return
        courses = [CourseInfo(row["id"], row["name"], row["url"]) for row in self._course_rows]
        courses.append(CourseInfo(course_id, f"Course {course_id}", f"https://moodle.telt.unsw.edu.au/course/view.php?id={course_id}"))
        self._set_courses(courses)
        self.toggleCourse(course_id, True)
        self._notice("gui.runtime.added", level="success", scope="courses", course=course_id)

    @Slot()
    def scanSelected(self) -> None:
        if self.busy:
            return
        if not self.connected:
            self._notice("gui.runtime.no_client", level="error", scope="connection")
            return
        selected = [CourseInfo(row["id"], row["name"], row["url"]) for row in self._course_rows if row["selected"]]
        if not selected:
            self._notice("gui.runtime.select_course", level="error", scope="courses")
            return
        self._cancel.clear()
        self.service.reset_cancel()
        self._scan_progress.update(active=True, stage="loading", completed=0, total=0,
                                   indeterminate=True, courseIndex=1,
                                   courseTotal=len(selected), courseName=selected[0].name, fileName="")
        self.scanProgressChanged.emit()
        self._phase = 1
        self.phaseChanged.emit()
        self.stateChanged.emit()
        revision = self._config_revision
        self._submit("scan", lambda: self.service.scan_courses(selected, self._cancel),
                     lambda scans: self._after_scan(scans) if revision == self._config_revision else self._notice("gui.runtime.rescan_required"))

    def _after_scan(self, scans: list[CourseScan]) -> None:
        self._scans = scans
        self._resource_rows = []
        for scan in scans:
            failures = [{"name": warning.name or scan.course.name, "key": warning.key,
                         "detail": "\n".join(part for part in (warning.error, warning.resource_url) if part)}
                        for warning in scan.warnings]
            for row in self._course_rows:
                if row["id"] == scan.course.id:
                    state = ("cancelled" if scan.error == "gui.runtime.cancelled" else
                             "failed" if scan.error else "partial_failed" if scan.warnings else "ready")
                    row.update(scanState=state, total=len(scan.resources),
                               pending=sum(not item.exists for item in scan.resources),
                               existing=sum(item.exists for item in scan.resources), directory=scan.save_dir,
                               error=scan.error or ("scanner.incomplete" if scan.warnings else ""), failures=failures)
            for item in scan.resources:
                self._resource_rows.append({"id": scan.course.id + ":" + item.resource.url,
                                            "url": item.resource.url, "name": item.resource.name,
                                            "path": item.path, "exists": item.exists, "selected": not item.exists,
                                            "state": "existing" if item.exists else "ready", "error": "",
                                            "courseId": scan.course.id, "courseName": scan.course.name})
        self._phase = 2
        self.coursesChanged.emit()
        self.resourcesChanged.emit()
        self.phaseChanged.emit()
        self.stateChanged.emit()
        if self._connection == "expired":
            return
        if self._cancel.is_set():
            self._notice("gui.runtime.cancelled", scope="courses")
        else:
            failed = sum(bool(scan.error or scan.warnings) for scan in scans)
            self._notice("gui.runtime.scan_partial" if failed else "gui.runtime.scan_complete",
                         level="error" if failed else "success", scope="courses",
                         count=len(scans) - failed, failed=failed)

    @Slot(str, bool)
    def toggleResource(self, resource_id: str, selected: bool) -> None:
        for row in self._resource_rows:
            if row["id"] == resource_id and not row["exists"]:
                row["selected"] = selected
        self.resourcesChanged.emit()

    @Slot(bool)
    def selectAllResources(self, selected: bool) -> None:
        for row in self._resource_rows:
            row["selected"] = selected and not row["exists"]
        self.resourcesChanged.emit()

    @Slot()
    def startDownloads(self) -> None:
        if self.busy:
            return
        if not self.connected:
            self._notice("gui.runtime.no_client", level="error", scope="connection")
            return
        selections: dict[str, set[str]] = {}
        for row in self._resource_rows:
            if row["selected"]:
                selections.setdefault(row["courseId"], set()).add(row["url"])
        if not selections:
            self._notice("gui.runtime.select_file", level="error", scope="courses")
            return
        self._cancel.clear()
        self.service.reset_cancel()
        self._cancel_requested.clear()
        scans = list(self._scans)
        self._library_error_detail = ""
        self._download_revision = self._config_revision
        self._phase, self._page, self._welcome = 3, "tasks", False
        self.phaseChanged.emit()
        self.stateChanged.emit()
        self._submit("download", lambda: self.service.download_courses(scans, selections, self._cancel), self._after_download)

    def _after_download(self, snapshots: list[Any]) -> None:
        for snapshot in snapshots:
            row = self._task_row(asdict(snapshot))
            row.update(self._file_statuses.get(row["id"], {}))
            self._task_rows = [item for item in self._task_rows if item["id"] != row["id"]]
            self._task_rows.insert(0, row)
            for course in self._course_rows:
                if course["id"] == snapshot.course_id:
                    course["scanState"] = snapshot.state
        self.coursesChanged.emit()
        self.tasksChanged.emit()
        self._reload_library()
        if self._download_revision != self._config_revision:
            self._invalidate_preview()
        if self._connection == "expired":
            return
        if self._cancel.is_set() or (snapshots and all(item.state == "cancelled" for item in snapshots)):
            self._notice("gui.runtime.cancelled", scope="tasks")
            return
        library_error = self._library_error_detail or self._library_read_error_detail
        if library_error:
            self._notice("library.index_failed", level="error", scope="tasks", detail=library_error)
            return
        failed = sum(len(item.failed) for item in snapshots)
        has_failure = failed or any(item.state in ("failed", "partial_failed") for item in snapshots)
        self._notice("gui.runtime.download_complete", level="error" if has_failure else "success", scope="tasks",
                     new=sum(item.new_count for item in snapshots), failed=failed)

    @Slot(str)
    def viewTaskMaterials(self, task_id: str) -> None:
        if not self._require_connection():
            return
        task = next((row for row in self._task_rows if row["id"] == task_id), None)
        if task is None:
            return
        self._reload_library()
        self._searches["library"] = ""
        self._library_kind, self._library_week = "", ""
        self._library_course = task["courseName"] if task["courseName"] in self.libraryCourses else ""
        self.setPage("library")
        self.libraryChanged.emit()

    @Slot(str)
    def cancelTask(self, task_id: str) -> None:
        self.service.cancel_task(task_id)
        self._cancel_requested.add(task_id)
        for row in self._task_rows:
            if row["id"] == task_id and row["state"] in ("queued", "scanning", "downloading"):
                row["state"] = "cancelling"
        self.tasksChanged.emit()

    @Slot()
    def cancelAll(self) -> None:
        self._cancel.set()
        self.service.cancel_all()
        for row in self._task_rows:
            if row["state"] in ("queued", "scanning", "downloading"):
                self._cancel_requested.add(row["id"])
                row["state"] = "cancelling"
        self.tasksChanged.emit()
        if self.busy:
            self._notice("gui.runtime.cancelling", scope="tasks" if self._phase == 3 else self._page)

    @Slot(str)
    def retryTask(self, task_id: str) -> None:
        if self.busy:
            return
        row = next((task for task in self._task_rows if task["id"] == task_id), None)
        if not row:
            return
        if not self.connected:
            self._notice("gui.runtime.no_client", level="error", scope="connection")
            return
        course = CourseInfo(row["courseId"], row["courseName"], "")
        failed = set(row.get("failedUrls", []))
        previous_selection = set(row.get("selectedUrls", []))
        retry_urls = previous_selection if row["state"] in {"cancelled", "interrupted"} else (failed & previous_selection if failed else previous_selection)
        self._cancel.clear()
        self.service.reset_cancel()
        revision = self._config_revision

        def ready(scans: list[CourseScan]) -> None:
            if self._cancel.is_set():
                self._retry_download = False
                self._notice("gui.runtime.cancelled", scope="courses")
                return
            if not self.connected:
                return
            if revision != self._config_revision:
                self._notice("gui.runtime.rescan_required")
                return
            self._after_scan(scans)
            if retry_urls:
                for item in self._resource_rows:
                    item["selected"] = not item["exists"] and item["url"] in retry_urls
                self.resourcesChanged.emit()
            self._page, self._welcome = "courses", False
            self.stateChanged.emit()
            # 完成worker回收后重试；仍沿用用户之前确认过的失败文件集合。
            if self.selectedFiles and retry_urls:
                self._retry_download = True

        self._page, self._welcome, self._phase = "courses", False, 1
        self.phaseChanged.emit()
        self.stateChanged.emit()
        self._submit("retry", lambda: self.service.scan_courses([course], self._cancel), ready)

    @Slot(str)
    def associateDirectory(self, course_id: str) -> None:
        if not self._require_connection():
            return
        if self.busy:
            self._notice("gui.runtime.busy")
            return
        path = QFileDialog.getExistingDirectory(None, self.language.text("gui.runtime.choose_association"), self.store.config.save_dir)
        if path:
            try:
                self.service.associate_directory(course_id, path, name=next((row["name"] for row in self._course_rows if row["id"] == course_id), ""))
            except (OSError, ValueError) as error:
                self._notice("gui.runtime.error", level="error", scope="courses", detail=str(error))
                return
            for row in self._course_rows:
                if row["id"] == course_id:
                    row["directory"] = path
                    row["scanState"] = "unscanned"
                    row.update(error="", failures=[])
            self._scans = [scan for scan in self._scans if scan.course.id != course_id]
            self._resource_rows = [row for row in self._resource_rows if row["courseId"] != course_id]
            self.coursesChanged.emit()
            self.resourcesChanged.emit()
            self._notice("gui.runtime.associated", level="success", scope="courses", path=path)

    @Slot(result=str)
    def chooseSaveDirectory(self) -> str:
        path = QFileDialog.getExistingDirectory(None, self.language.text("gui.runtime.choose_save"), self.store.config.save_dir)
        return path

    @Slot(result=bool)
    def chooseStartupDirectory(self) -> bool:
        """Choose and commit only the destination, without connecting Moodle."""
        if self.busy:
            return False
        path = self.chooseSaveDirectory()
        if not path:
            return False
        cfg = self.store.config
        saved = self.saveSettings(path, cfg.max_workers, cfg.browser,
                                  ", ".join(cfg.file_keywords), ", ".join(cfg.file_extensions))
        self._notice_scope = "connection"
        self.noticeChanged.emit()
        return saved

    def _reload_library(self) -> None:
        try:
            index = self.library.get_index()
            materials = self.library.material_rows()
        except (OSError, ValueError, RuntimeError) as error:
            self._library_read_error_detail = str(error)
            self.libraryChanged.emit()
            return
        self._index, self._materials = index, materials
        self._library_read_error_detail = ""
        self.libraryChanged.emit()

    @Slot(result=str)
    def chooseLibraryDirectory(self) -> str:
        if not self._require_connection() or self.busy:
            return ""
        path = QFileDialog.getExistingDirectory(None, self.language.text("gui.runtime.choose_library"), self.store.config.save_dir)
        if path:
            cfg = self.store.config
            if not self.saveSettings(path, cfg.max_workers, cfg.browser, ", ".join(cfg.file_keywords), ", ".join(cfg.file_extensions)):
                self._notice_scope = "library"
                self.noticeChanged.emit()
                return ""
            self.reindexLibrary()
        return path

    @Slot()
    def openLocalLibrary(self) -> None:
        if self._require_connection():
            self.setPage("library")

    @Slot()
    def reindexLibrary(self) -> None:
        if self._require_connection() and not self.busy:
            self._start_library_index()

    def _start_library_index(self, *, silent: bool = False) -> None:
        associations = [(row["id"], row["name"], row["directory"]) for row in self._course_rows]

        def index() -> CourseIndex:
            # Migrate existing course links into the shared catalogue without moving files.
            for identifier, name, directory in associations:
                self._check_local_cancel()
                if Path(directory).is_dir():
                    self.library.register_course(identifier, name, directory)
            return self.library.refresh(check_cancelled=self._check_local_cancel)

        def indexed(result: CourseIndex) -> None:
            self._library_error_detail = ""
            self._library_course = ""
            self._reload_library()
            if not silent:
                self._notice("gui.runtime.index_complete", level="success", scope="library", count=len(self._materials))

        self._submit("index", index, indexed)

    @Slot()
    def clearLibraryFilters(self) -> None:
        self._library_course = self._library_kind = self._library_week = ""
        if self._page == "library":
            self.setSearch("")
        else:
            self._searches["library"] = ""
        self.libraryChanged.emit()

    @Slot(str)
    def setLibraryCourse(self, course: str) -> None:
        self._library_course = course
        self.libraryChanged.emit()

    @Slot(str)
    def setLibraryKind(self, kind: str) -> None:
        self._library_kind = kind
        self.libraryChanged.emit()

    @Slot(str)
    def setLibraryWeek(self, week: str) -> None:
        self._library_week = week
        self.libraryChanged.emit()

    def _check_local_cancel(self) -> None:
        if self._cancel.is_set() or self._closing:
            raise ApplicationCancelled()

    def _invalidate_preview(self) -> None:
        self._scans, self._resource_rows = [], []
        self._phase = 0
        for row in self._course_rows:
            row.update(scanState="unscanned", pending=0, existing=0, total=0, error="", failures=[])
        self.phaseChanged.emit()
        self.resourcesChanged.emit()
        self.coursesChanged.emit()

    @Slot(str, int, str, str, str, result=bool)
    def saveSettings(self, directory: str, workers: int, browser: str, keywords: str, extensions: str) -> bool:
        if not 1 <= workers <= 64:
            self._notice("gui.runtime.workers_invalid", level="error", scope="settings")
            return False
        if not directory.strip():
            self._notice("gui.runtime.directory_required", level="error", scope="settings")
            return False
        cfg = deepcopy(self.store.config)
        try:
            destination = Path(directory).expanduser().resolve()
            if destination.is_file():
                self._notice("gui.runtime.directory_is_file", level="error", scope="settings", path=directory)
                return False
        except (OSError, ValueError, RuntimeError) as exc:
            self._notice("gui.runtime.error", level="error", scope="settings", detail=str(exc))
            return False
        cfg.save_dir = str(destination)
        cfg.max_workers = workers
        cfg.browser = browser
        cfg.file_keywords = [item.strip() for item in re.split(r"[,，]", keywords) if item.strip()]
        cfg.file_extensions = ["." + item.strip().lower().lstrip(".") for item in re.split(r"[,，]", extensions) if item.strip()]
        try:
            previous_bytes = self.store.config_path.read_bytes()
            cfg.save(self.store.config_path)
        except (OSError, ValueError) as exc:
            self._notice("gui.runtime.error", level="error", scope="settings", detail=str(exc))
            return False
        try:
            self.service.update_config(cfg)
        except (OSError, ValueError) as exc:
            detail = str(exc)
            try:
                temporary = self.store.config_path.with_suffix(self.store.config_path.suffix + ".tmp")
                temporary.write_bytes(previous_bytes)
                os.replace(temporary, self.store.config_path)
            except OSError as rollback_error:
                detail += "\n" + str(rollback_error)
            self._notice("gui.runtime.error", level="error", scope="settings", detail=detail)
            return False
        previous = self.store.config
        self.store.config = cfg
        self.store.state["library_root"] = cfg.save_dir
        self._reload_library()
        if (previous.save_dir, previous.file_keywords, previous.file_extensions) != (cfg.save_dir, cfg.file_keywords, cfg.file_extensions):
            for row in self._course_rows:
                row["directory"] = self.service.directory_for(CourseInfo(row["id"], row["name"], row["url"]))
                row["scanState"] = "unscanned"
            self._config_revision += 1
            if "download" not in self._workers:
                self._invalidate_preview()
            self.coursesChanged.emit()
        self.settingsChanged.emit()
        self._notice("gui.runtime.saved", level="success", scope="settings")
        return True

    @Slot(str)
    def openDirectory(self, path: str) -> None:
        if not self._require_connection():
            return
        directory = Path(path)
        if directory.is_dir():
            if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(directory.resolve()))):
                self._notice("gui.runtime.open_failed", level="error", path=path)
        else:
            self._notice("gui.runtime.directory_missing", level="error", path=path)

    @Slot(str)
    def openFile(self, path: str) -> None:
        if not self._require_connection():
            return
        file = Path(path)
        if file.is_file():
            if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(file.resolve()))):
                self._notice("gui.runtime.open_failed", level="error", path=path)
        else:
            self._notice("gui.runtime.file_missing", level="error", path=path)

    @Slot(str)
    def revealFile(self, path: str) -> None:
        if not self._require_connection():
            return
        file = Path(path)
        if sys.platform == "win32" and file.exists():
            subprocess.Popen(["explorer.exe", "/select,", str(file.resolve())])
        else:
            self.openDirectory(str(file.parent))

    @Slot()
    def copyMcpConfig(self) -> None:
        QGuiApplication.clipboard().setText(self.mcpConfig)
        self._notice("gui.runtime.copied", level="success", scope="agent_setup")

    @Slot()
    def copyMcpCommand(self) -> None:
        QGuiApplication.clipboard().setText(self.mcpCommand)
        self._notice("gui.runtime.copied", level="success", scope="agent_setup")

    @Slot()
    def dismissNotice(self) -> None:
        self._notice_key, self._notice_params = "", {}
        self._notice_level, self._notice_scope, self._notice_detail = "info", "global", ""
        self.noticeChanged.emit()

    @Slot()
    def shutdown(self) -> None:
        self._closing = True
        self.cancelAll()
        if not self._workers:
            self.flush()
            self.readyToClose.emit()
