"""Qt-free 的课程、扫描、下载应用服务。"""
from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping, Sequence
from copy import deepcopy
from dataclasses import asdict, dataclass, field, replace
import json
import os
import time
from pathlib import Path
from threading import Event, RLock
from urllib.parse import urljoin
from uuid import uuid4

from .auth import AuthError, AuthManager
from .config import AppConfig
from .downloader import Downloader, resource_extension, resource_paths
from .download_validation import is_valid_download
from .events import TaskEvent
from .http import HttpClient, HttpDownloadTarget, HttpResponse, HttpSessionExpired
from .i18n import t
from .library import LibraryService, _atomic_json, _file_lock, _read_json
from .scanner import CourseInfo, Resource, Scanner
from .utils import is_login_page, is_moodle_dashboard, sanitize_filename


MOODLE_ROOT = "https://moodle.telt.unsw.edu.au/"


class ApplicationCancelled(KeyboardInterrupt):
    """界面可请求协作取消；不被旧扫描器的普通异常处理吞掉。"""


@dataclass
class ScannedResource:
    resource: Resource
    path: str
    exists: bool
    selected: bool = True


@dataclass
class CourseScan:
    course: CourseInfo
    save_dir: str
    resources: list[ScannedResource]
    error: str = ""
    warnings: list[TaskEvent] = field(default_factory=list)


def _resource_assignments_path(directory: str) -> Path:
    # Keep the same assignments when the desktop and CLI share a folder.
    return Path(directory).resolve() / ".downloader" / "resource-paths.json"


def _read_resource_assignments(path: Path) -> dict[str, str]:
    try:
        assignments = _read_json(path)
        if (any(not isinstance(url, str) or not name or name != name.strip(" .")
                or any(character in name for character in '\\/:*?"<>|\x00') for name, url in assignments.items())
                or len({name.casefold() for name in assignments}) != len(assignments)):
            raise ValueError
    except FileNotFoundError:
        return {}
    except ValueError as error:
        raise ValueError(t("downloader.path_assignments_invalid", path=path)) from error
    return assignments


def _reserve_resource_paths(
    directory: str,
    resources: Sequence[Resource],
    selected: set[str],
    preferred: Mapping[str, str],
    check_cancelled: Callable[[], None],
) -> dict[str, str]:
    path = _resource_assignments_path(directory)
    with _file_lock(path.with_suffix(".lock")):
        check_cancelled()
        owners = _read_resource_assignments(path)
        paths = resource_paths(resources, directory, name_owners=owners, preferred_names=preferred)
        updated = {**owners, **{Path(paths[url]).name: url for url in selected}}
        if updated != owners:
            _atomic_json(path, updated)
        return paths


@dataclass
class TaskSnapshot:
    id: str
    course_id: str
    course_name: str
    directory: str
    state: str
    completed: int = 0
    total: int = 0
    new_count: int = 0
    skipped: int = 0
    failed: list[str] = field(default_factory=list)
    error: str = ""
    category: str = "download"
    run_id: str = ""
    selected_urls: list[str] = field(default_factory=list)
    failed_urls: list[str] = field(default_factory=list)
    created_at: float = field(default_factory=time.time)


class CancellableHttpClient:
    """对现有 HTTP seam 增加取消边界与页面响应验证。"""

    def __init__(self, client: HttpClient, check_cancelled: Callable[[], None]) -> None:
        self._client = client
        self._check_cancelled = check_cancelled
        self.auth_error: AuthError | None = None

    def get(self, url: str, *, timeout: int = 30) -> HttpResponse:
        self._check_cancelled()
        try:
            response = self._client.get(urljoin(MOODLE_ROOT, url), timeout=timeout)
        except HttpSessionExpired as error:
            self.auth_error = AuthError(key="auth.session_expired")
            raise self.auth_error from error
        except AuthError as error:
            self.auth_error = error
            raise
        self._check_cancelled()
        if response.status_code == 401 or is_login_page(response.url, response.text):
            self.auth_error = AuthError(key="auth.session_expired")
            raise self.auth_error
        if response.status_code >= 400:
            raise RuntimeError(f"HTTP {response.status_code}")
        return response

    def get_stream(self, url: str, *, timeout: int = 30, chunk_size: int = 8192) -> Iterator[bytes]:
        self._check_cancelled()
        stream = iter(self._client.get_stream(urljoin(MOODLE_ROOT, url), timeout=timeout, chunk_size=chunk_size))
        try:
            while True:
                self._check_cancelled()
                try:
                    chunk = next(stream)
                except StopIteration:
                    break
                self._check_cancelled()
                yield chunk
        except HttpSessionExpired as error:
            self.auth_error = AuthError(key="auth.session_expired")
            raise self.auth_error from error
        except AuthError as error:
            self.auth_error = error
            raise
        finally:
            close = getattr(stream, "close", None)
            if close is not None:
                close()

    def resolve_resource(self, url: str, *, timeout: int = 30) -> HttpDownloadTarget:
        self._check_cancelled()
        target_url = urljoin(MOODLE_ROOT, url)
        resolver = getattr(self._client, "resolve_resource", None)
        if not callable(resolver):
            return HttpDownloadTarget(target_url)
        try:
            target = resolver(target_url, timeout=timeout)
            self._check_cancelled()
            return target
        except HttpSessionExpired as error:
            self.auth_error = AuthError(key="auth.session_expired")
            raise self.auth_error from error
        except AuthError as error:
            self.auth_error = error
            raise


class _DashboardClient:
    """将已验证的仪表盘交给既有解析器，避免它吞掉连接错误。"""

    def __init__(self, client: HttpClient, response: HttpResponse) -> None:
        self._client = client
        self._response = response

    def get(self, url: str, *, timeout: int = 30) -> HttpResponse:
        return self._response

    def get_stream(self, url: str, *, timeout: int = 30, chunk_size: int = 8192) -> Iterator[bytes]:
        return self._client.get_stream(url, timeout=timeout, chunk_size=chunk_size)


class ApplicationService:
    """串行课程队列、文件内并行；配置和目标目录不污染 CLI 全局状态。"""

    def __init__(
        self,
        config: AppConfig,
        data_dir: Path,
        on_event: Callable[[TaskEvent], None] | None = None,
        client: HttpClient | None = None,
        *, library: LibraryService | None = None,
    ) -> None:
        self.config = deepcopy(config)
        self.data_dir = Path(data_dir).expanduser().resolve()
        self.on_event = on_event
        self.client = client
        self.library = library if library is not None else LibraryService(self.data_dir / "library.json", default_root=self.config.save_dir)
        self.snapshots: dict[str, TaskSnapshot] = {}
        self.scan_snapshots: dict[str, TaskSnapshot] = {}
        self._cancel = Event()
        self._lock = RLock()
        self._cancelled_tasks: set[str] = set()
        self._mapping_path = self.data_dir / "course-directories.json"
        self._directories = self._load_directories()
        self._manual_path = self.data_dir / "course-manual-directories.json"
        self._manual_directories = self._load_manual_directories()

    def _emit(self, event: TaskEvent) -> None:
        if self.on_event is not None:
            self.on_event(event)

    def _publish(self, snapshot: TaskSnapshot) -> None:
        with self._lock:
            storage = self.scan_snapshots if snapshot.category == "scan" else self.snapshots
            storage[snapshot.id] = snapshot
            self._emit(TaskEvent(
                task_id=snapshot.id, course_id=snapshot.course_id,
                kind="scan_task" if snapshot.category == "scan" else "task", name=snapshot.course_name,
                state=snapshot.state, completed=snapshot.completed, total=snapshot.total,
                error=snapshot.error, params={"snapshot": asdict(snapshot)},
            ))

    def cancel_all(self) -> None:
        self._cancel.set()

    def reset_cancel(self) -> None:
        self._cancel.clear()
        with self._lock:
            self._cancelled_tasks.clear()

    def cancel_task(self, task_id: str) -> None:
        with self._lock:
            self._cancelled_tasks.add(task_id)

    def _check_cancelled(self, cancel: Event | None = None, task_id: str = "") -> None:
        with self._lock:
            cancelled_task = task_id in self._cancelled_tasks
        if self._cancel.is_set() or (cancel is not None and cancel.is_set()) or cancelled_task:
            raise ApplicationCancelled()

    def authenticate(self, interactive: bool = True) -> list[CourseInfo]:
        self._check_cancelled()
        config = deepcopy(self.config)
        if self.client is None:
            manager = AuthManager(
                config, check_cancelled=self._check_cancelled, on_event=self._emit,
            )
            self.client = manager.get_authenticated_client(
                use_cached_first=True, interactive=interactive,
            )
        if self.client is None:
            return []
        return self.list_courses()

    def list_courses(self) -> list[CourseInfo]:
        self._check_cancelled()
        if self.client is None:
            raise AuthError(key="auth.login_required")
        client = CancellableHttpClient(self.client, self._check_cancelled)
        try:
            dashboard = client.get(urljoin(MOODLE_ROOT, "my/"), timeout=self.config.request_timeout)
            if not is_moodle_dashboard(dashboard.url, dashboard.text):
                raise AuthError(key="auth.session_expired")
        except AuthError:
            self.client = None
            self._emit(TaskEvent(kind="message", key="auth.session_expired"))
            raise
        return Scanner(_DashboardClient(client, dashboard), request_timeout=self.config.request_timeout).list_courses()

    def _load_directories(self) -> dict[str, str]:
        try:
            raw = json.loads(self._mapping_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return {key: value for key, value in raw.items() if isinstance(key, str) and isinstance(value, str)} if isinstance(raw, dict) else {}

    def _save_directories(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        previous_manual = self._manual_path.read_bytes() if self._manual_path.exists() else None
        token = uuid4().hex
        temporary_manual = self._manual_path.with_suffix(f".{token}.part")
        temporary = self._mapping_path.with_suffix(f".{token}.part")
        rollback = self._manual_path.with_suffix(f".{token}.rollback.part")
        manual_committed = False
        preserve_rollback = False
        try:
            # Stage both files before committing either; restore the first if the second fails.
            if previous_manual is not None:
                rollback.write_bytes(previous_manual)
            temporary_manual.write_text(json.dumps(sorted(self._manual_directories)), encoding="utf-8")
            temporary.write_text(json.dumps(self._directories, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(temporary_manual, self._manual_path)
            manual_committed = True
            os.replace(temporary, self._mapping_path)
        except OSError as commit_error:
            if manual_committed:
                try:
                    if previous_manual is None:
                        self._manual_path.unlink(missing_ok=True)
                    else:
                        os.replace(rollback, self._manual_path)
                except OSError as rollback_error:
                    preserve_rollback = True
                    recovery = (f"Previous manual mapping preserved at {rollback}"
                                if previous_manual is not None else
                                f"Previous manual mapping did not exist; remove {self._manual_path} to restore it")
                    raise OSError(
                        f"Directory mapping commit failed: {commit_error}; rollback failed: {rollback_error}. {recovery}"
                    ) from rollback_error
            raise
        finally:
            for staged in (temporary_manual, temporary, rollback):
                if staged == rollback and preserve_rollback:
                    continue
                try:
                    staged.unlink(missing_ok=True)
                except OSError:
                    # Cleanup must not turn a committed save into an in-memory rollback.
                    pass

    def _load_manual_directories(self) -> set[str]:
        try:
            raw = json.loads(self._manual_path.read_text(encoding="utf-8"))
            if isinstance(raw, list):
                return {item for item in raw if isinstance(item, str)}
        except (OSError, ValueError):
            pass
        # 兼容旧的平面映射；明显不属于默认布局的路径作为用户关联保留。
        root = Path(self.config.save_dir).expanduser().resolve()
        return {
            identifier for identifier, directory in self._directories.items()
            if Path(directory).parent != root
            or not Path(directory).name.endswith("_" + sanitize_filename(identifier).strip(" ."))
        }

    def update_config(self, config: AppConfig) -> None:
        """更新后续任务偏好；只重算自动目录映射，不迁移任何课件。"""
        config = deepcopy(config)
        with self._lock:
            old_root = Path(self.config.save_dir).expanduser().resolve()
            new_root = Path(config.save_dir).expanduser().resolve()
            if old_root != new_root:
                previous = self._directories
                self._directories = {
                    identifier: directory if identifier in self._manual_directories
                    else str(new_root / Path(directory).name)
                    for identifier, directory in self._directories.items()
                }
                try:
                    self._save_directories()
                except OSError:
                    self._directories = previous
                    raise
            self.config = config
        try:
            self.library.configure(config.save_dir)
        except Exception as error:
            self._library_error(error)

    def directory_for(self, course: CourseInfo) -> str:
        return self._directory_for(course, deepcopy(self.config))

    def _directory_for(self, course: CourseInfo, config: AppConfig) -> str:
        with self._lock:
            if course.id not in self._directories:
                name = sanitize_filename(course.name).strip(" .").replace(" ", "_")[:100]
                identifier = sanitize_filename(course.id).strip(" .") or "course"
                directory = Path(config.save_dir).expanduser().resolve() / f"{name}_{identifier}"
                self._directories[course.id] = str(directory)
                try:
                    self._save_directories()
                except OSError:
                    self._directories.pop(course.id, None)
                    raise
            return self._directories[course.id]

    def associate_directory(self, courseid: str, path: str, *, name: str = "") -> None:
        with self._lock:
            previous = dict(self._directories)
            previous_manual = set(self._manual_directories)
            self._directories[courseid] = str(Path(path).expanduser().resolve())
            self._manual_directories.add(courseid)
            try:
                self._save_directories()
            except OSError:
                self._directories = previous
                self._manual_directories = previous_manual
                raise
        self._register_library_course(CourseInfo(courseid, name or f"Course {courseid}", ""), self._directories[courseid])

    def _library_error(self, error: Exception, course: CourseInfo | None = None) -> None:
        self._emit(TaskEvent(
            kind="message", state="failed", key="library.index_failed",
            course_id=course.id if course is not None else "", name=course.name if course is not None else "",
            params={"error": str(error), "course": course.name if course is not None else ""}, error=str(error),
        ))

    def _register_library_course(self, course: CourseInfo, directory: str) -> bool:
        try:
            self.library.register_course(course.id, course.name, directory)
            return True
        except Exception as error:
            self._library_error(error, course)
            return False

    def _refresh_download_library(self, cancel: Event) -> None:
        try:
            self.library.refresh(check_cancelled=lambda: self._check_cancelled(cancel))
        except ApplicationCancelled:
            self._emit(TaskEvent(kind="library", state="pending", params={"reason": "cancelled"}))
        except Exception as error:
            self._library_error(error)
        else:
            self._emit(TaskEvent(kind="library", state="updated"))

    @staticmethod
    def _matches(resource: Resource, config: AppConfig) -> bool:
        extensions = {item.lower() if item.startswith(".") else f".{item.lower()}" for item in config.file_extensions}
        format_matches = not extensions or resource_extension(resource) in extensions
        keywords = [item.strip().casefold() for item in config.file_keywords if item.strip()]
        names = (resource.name.casefold(), resource.filename.casefold())
        return format_matches and (not keywords or any(keyword in name for keyword in keywords for name in names))

    def _record_error(self, snapshot: TaskSnapshot, error: Exception) -> None:
        if isinstance(error, AuthError) and error.key:
            self.client = None
            snapshot.error = error.key
            self._emit(TaskEvent(
                kind="message", task_id=snapshot.id, course_id=snapshot.course_id,
                state="failed", key=error.key, params=dict(error.params),
            ))
        else:
            snapshot.error = str(error)

    def scan_courses(self, courses: Sequence[CourseInfo], cancel: Event) -> list[CourseScan]:
        courses = list(courses)
        with self._lock:
            config = deepcopy(self.config)
            directories = {course.id: self._directory_for(course, config) for course in courses}
        scans: list[CourseScan] = []
        planned_owners: dict[Path, dict[str, str]] = {}
        run_id = uuid4().hex
        pending = [TaskSnapshot(uuid4().hex, course.id, course.name, directories[course.id], "queued", category="scan", run_id=run_id) for course in courses]
        for snapshot in pending:
            self._publish(snapshot)
        for course_index, (course, snapshot) in enumerate(zip(courses, pending), 1):
            try:
                self._check_cancelled(cancel, snapshot.id)
                if self.client is None:
                    raise AuthError(key="auth.login_required")
                snapshot.state = "scanning"
                self._publish(snapshot)
                def check_cancelled() -> None:
                    self._check_cancelled(cancel, snapshot.id)

                def scan_progress(event: TaskEvent) -> None:
                    check_cancelled()
                    self._emit(replace(
                        event, task_id=snapshot.id, course_id=course.id, name=course.name,
                        params={**event.params, "course_index": course_index, "course_total": len(courses),
                                "resource_name": event.name, "run_id": run_id},
                    ))
                    check_cancelled()

                warnings: list[TaskEvent] = []

                def scan_warning(event: TaskEvent) -> None:
                    check_cancelled()
                    warning = replace(event, task_id=snapshot.id, course_id=course.id)
                    warnings.append(warning)
                    self._emit(warning)
                    check_cancelled()

                client = CancellableHttpClient(self.client, check_cancelled)
                found = Scanner(client, request_timeout=config.request_timeout).scan_course(
                    course.id, keywords=[], extensions=[], on_progress=scan_progress,
                    check_cancelled=check_cancelled, on_warning=scan_warning,
                )
                self._check_cancelled(cancel, snapshot.id)
                if client.auth_error is not None:
                    raise client.auth_error
                resources: list[Resource] = []
                seen: set[str] = set()
                for item in found:
                    resource = replace(item, url=urljoin(MOODLE_ROOT, item.url))
                    if resource.url not in seen and self._matches(resource, config):
                        seen.add(resource.url)
                        resources.append(resource)
                assignment_path = _resource_assignments_path(snapshot.directory)
                saved = _read_resource_assignments(assignment_path) if resources else {}
                planned = planned_owners.setdefault(assignment_path, {})
                saved_names = {name.casefold() for name in saved}
                owners = {name: url for name, url in planned.items() if name.casefold() not in saved_names}
                owners.update(saved)
                paths = resource_paths(resources, snapshot.directory, name_owners=owners)
                scanned = []
                scan_progress(TaskEvent(
                    kind="scan_progress", state="local_files", total=len(resources),
                    params={"indeterminate": False},
                ))
                for completed, item in enumerate(resources, 1):
                    check_cancelled()
                    path = paths[item.url]
                    exists = is_valid_download(path)
                    if exists and saved.get(Path(path).name) != item.url:
                        # Adopt a valid file from before assignments were recorded.
                        preferred = {url: Path(target).name for url, target in paths.items()}
                        try:
                            resolved = _reserve_resource_paths(
                                snapshot.directory, resources, {item.url}, preferred, check_cancelled,
                            )[item.url]
                        except PermissionError:
                            # Read-only folders can still report existing files.
                            pass
                        else:
                            if resolved != path:
                                path = resolved
                                exists = is_valid_download(path)
                    check_cancelled()
                    planned[Path(path).name] = item.url
                    scanned.append(ScannedResource(item, path, exists, selected=not exists))
                    scan_progress(TaskEvent(
                        kind="scan_progress", state="local_files", completed=completed, total=len(resources),
                        resource_url=item.url, name=item.name, path=path,
                        params={"indeterminate": False},
                    ))
                scans.append(CourseScan(course, snapshot.directory, scanned, warnings=warnings))
                snapshot.state = "partial_failed" if warnings else "ready"
                snapshot.error = "scanner.incomplete" if warnings else ""
                snapshot.total = len(scanned)
            except ApplicationCancelled:
                snapshot.state = "cancelled"
                scans.append(CourseScan(course, snapshot.directory, [], error="gui.runtime.cancelled"))
            except Exception as error:
                snapshot.state = "failed"
                self._record_error(snapshot, error)
                scans.append(CourseScan(course, snapshot.directory, [], error=snapshot.error))
            self._publish(snapshot)
        return scans

    def download_courses(
        self,
        scans: Sequence[CourseScan],
        selections: dict[str, set[str]],
        cancel: Event,
    ) -> list[TaskSnapshot]:
        config = deepcopy(self.config)
        selections = {identifier: set(urls) for identifier, urls in selections.items()}
        scans = deepcopy([
            scan for scan in scans
            if any(item.resource.url in selections.get(scan.course.id, set()) for item in scan.resources)
        ])
        snapshots: list[TaskSnapshot] = []
        run_id = uuid4().hex
        library_changed = False
        for scan in scans:
            selected = {item.resource.url for item in scan.resources if item.resource.url in selections.get(scan.course.id, set())}
            total = len(selected)
            snapshot = TaskSnapshot(uuid4().hex, scan.course.id, scan.course.name, scan.save_dir, "queued",
                                    total=total, run_id=run_id, selected_urls=sorted(selected))
            snapshots.append(snapshot)
            self._publish(snapshot)
        for scan, snapshot in zip(scans, snapshots):
            terminal: set[str] = set()

            def check_cancelled() -> None:
                self._check_cancelled(cancel, snapshot.id)

            def on_file(event: TaskEvent) -> None:
                with self._lock:
                    event = replace(event, task_id=snapshot.id, course_id=snapshot.course_id)
                    if event.state in {"completed", "failed", "cancelled"} and event.resource_url not in terminal:
                        terminal.add(event.resource_url)
                        snapshot.completed += 1
                        if event.state == "completed":
                            if event.params.get("skipped"):
                                snapshot.skipped += 1
                            else:
                                snapshot.new_count += 1
                        elif event.state == "failed":
                            snapshot.failed.append(event.name)
                            snapshot.failed_urls.append(event.resource_url)
                    self._emit(event)
                    self._publish(snapshot)

            try:
                check_cancelled()
                if scan.error:
                    raise RuntimeError(scan.error)
                if self.client is None:
                    raise AuthError(key="auth.login_required")
                snapshot.state = "downloading"
                self._publish(snapshot)
                selected = selections.get(scan.course.id, set())
                resources = [item.resource for item in scan.resources if item.resource.url in selected]
                paths = _reserve_resource_paths(
                    scan.save_dir, [item.resource for item in scan.resources],
                    {item.url for item in resources},
                    {item.resource.url: Path(item.path).name for item in scan.resources},
                    check_cancelled,
                )
                client = CancellableHttpClient(self.client, check_cancelled)
                result = Downloader(
                    client, save_dir=scan.save_dir, max_workers=config.max_workers,
                    chunk_size=config.download_chunk_size, paths=paths,
                    on_event=on_file, check_cancelled=check_cancelled,
                    request_timeout=config.request_timeout,
                ).download_all(resources)
                if client.auth_error is not None:
                    self._record_error(snapshot, client.auth_error)
                snapshot.new_count = result.new_count
                snapshot.skipped = result.skipped
                snapshot.failed = result.failed
                snapshot.completed = result.total
                snapshot.state = "partial_failed" if result.failed else "completed"
            except ApplicationCancelled:
                snapshot.state = "cancelled"
            except Exception as error:
                snapshot.state = "failed"
                self._record_error(snapshot, error)
            self._publish(snapshot)
            if snapshot.new_count or snapshot.skipped:
                library_changed = self._register_library_course(scan.course, snapshot.directory) or library_changed
        if library_changed:
            self._refresh_download_library(cancel)
        return snapshots
