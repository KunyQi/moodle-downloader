"""
downloader — 下载模块

⚠️ 免责声明: 本工具仅供学生下载本人已注册课程的课件。
Disclaimer: For students to download their own course materials only.
"""
from __future__ import annotations

import hashlib
import os
import re
import shutil
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from pathlib import Path
from threading import Event, Lock
import time
from uuid import uuid4

import requests

from .auth import AuthError
from .download_validation import DocumentValidationLimit, ProtectedDocumentError, is_valid_download, looks_like_html, validate_download
from .events import TaskEvent
from .http import HttpClient, HttpSessionExpired
from .i18n import t
from .scanner import Resource
from .utils import extract_extension, sanitize_filename


_KNOWN_EXTENSIONS = frozenset({".pdf", ".ppt", ".pptx", ".doc", ".docx", ".txt", ".md", ".csv", ".xlsx"})
_RESERVED_NAMES = frozenset({"CON", "PRN", "AUX", "NUL"} | {f"COM{i}" for i in range(1, 10)} | {f"LPT{i}" for i in range(1, 10)})
_MAX_ATTEMPTS = 3
_RETRY_DELAYS = (0.25, 0.75)
_FILE_KEYS = {"queued": "downloader.file_queued", "downloading": "downloader.file_downloading", "validating": "downloader.file_validating", "retrying": "downloader.file_retrying", "completed": "downloader.file_complete", "failed": "downloader.file_failed", "cancelled": "downloader.file_cancelled"}


def resource_extension(resource: Resource) -> str:
    """已知文件名格式优先；未知格式沿用原下载器的默认规则。"""
    real_suffix = Path(resource.filename).suffix.lower()
    if real_suffix not in (".php", ".html", ".htm", ".aspx") and re.fullmatch(r"\.[a-zA-Z0-9]{1,10}", real_suffix):
        return real_suffix
    suffix = Path(resource.name).suffix.lower()
    extension = suffix if suffix in _KNOWN_EXTENSIONS else extract_extension(resource.url)
    return extension if re.fullmatch(r"\.[a-zA-Z0-9]{1,10}", extension) else ".pdf"


def resource_paths(
    resources: Sequence[Resource],
    save_dir: str | Path,
    *,
    name_owners: Mapping[str, str] | None = None,
    preferred_names: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """预览和实际下载共用；同名 URL 使用稳定哈希，避免并行覆盖。"""
    directory = Path(save_dir).expanduser().resolve()
    name_owners = name_owners or {}
    preferred_names = preferred_names or {}
    filenames: dict[str, str] = {}
    groups: dict[str, set[str]] = {}
    for resource in resources:
        extension = resource_extension(resource)
        name = sanitize_filename(resource.name).strip(" .") or "Unnamed_Resource"
        if name.lower().endswith(extension.lower()):
            name = name[:-len(extension)]
        if name.split(".", 1)[0].rstrip().upper() in _RESERVED_NAMES:
            name = f"_{name}"
        filename = f"{name[:140]}{extension}"
        preferred = preferred_names.get(resource.url, "")
        if Path(preferred).suffix.casefold() == extension:
            filename = preferred
        filenames[resource.url] = filename
        groups.setdefault(filename.casefold(), set()).add(resource.url)
    result: dict[str, str] = {}
    # Reserve natural names before allocating hashes: a generated suffix can
    # itself be another resource's real name. Sorting keeps allocation stable.
    assigned = {filename.casefold() for filename in name_owners}
    previous = {(url, Path(filename).suffix.casefold()): filename for filename, url in name_owners.items()}
    claimed = set(groups) | assigned
    for url, filename in sorted(filenames.items()):
        earlier = previous.get((url, Path(filename).suffix.casefold()))
        if earlier is not None:
            filename = earlier
        elif filename.casefold() in assigned or len(groups[filename.casefold()]) > 1:
            suffix = Path(filename).suffix
            stem = filename[:-len(suffix)] if suffix else filename
            digest = hashlib.sha256(url.encode("utf-8")).hexdigest()[:10]
            base = f"{stem}_{digest}"
            filename = f"{base}{suffix}"
            ordinal = 2
            while filename.casefold() in claimed:
                filename = f"{base}_{ordinal}{suffix}"
                ordinal += 1
            claimed.add(filename.casefold())
        result[url] = str(directory / filename)
    return result


@dataclass
class DownloadResult:
    """下载结果汇总"""
    new_count: int = 0
    total: int = 0
    skipped: int = 0
    failed: list[str] = field(default_factory=list)


class Downloader:
    """资源文件下载器（支持跳过已存在 + 并行下载）"""

    def __init__(
        self,
        client: HttpClient,
        *,
        save_dir: str = "downloads",
        max_workers: int = 4,
        chunk_size: int = 8192,
        on_progress: Callable[[int, int, str], None] | None = None,
        on_event: Callable[[TaskEvent], None] | None = None,
        check_cancelled: Callable[[], None] | None = None,
        paths: Mapping[str, str] | None = None,
        retry_wait: Callable[[float], None] | None = None,
        request_timeout: int = 30,
    ) -> None:
        self._client = client
        self._save_dir = save_dir
        self._max_workers = max_workers
        self._chunk_size = chunk_size
        self._on_progress = on_progress
        self._on_event = on_event
        self._check_cancelled = check_cancelled or (lambda: None)
        self._paths = paths
        self._retry_wait = retry_wait
        self._request_timeout = request_timeout
        self._abort_event = Event()
        self._abort_lock = Lock()
        self._abort_error: BaseException | None = None

    def _emit(self, resource: Resource, path: str, state: str, *, skipped: bool = False, error: str = "", attempt: int = 0, detail: str = "", delay: float = 0, error_params: Mapping[str, object] | None = None) -> None:
        if self._on_event is not None:
            self._on_event(TaskEvent(
                kind="file", state=state, resource_url=resource.url,
                name=resource.name, path=path, key=_FILE_KEYS[state],
                params={**dict(error_params or {}), "name": resource.name, "skipped": skipped,
                        "attempt": attempt, "max_attempts": _MAX_ATTEMPTS,
                        "error_key": error, "detail": detail, "delay": delay}, error=error,
            ))

    def _abort(self, error: BaseException) -> None:
        with self._abort_lock:
            if self._abort_error is None:
                self._abort_error = error
            self._abort_event.set()

    def _check_active(self) -> None:
        self._check_cancelled()
        if self._abort_error is not None:
            raise self._abort_error

    def _wait_for_retry(self, delay: float) -> None:
        self._check_active()
        if self._retry_wait is not None:
            self._retry_wait(delay)
        else:
            deadline = time.monotonic() + delay
            while (remaining := deadline - time.monotonic()) > 0:
                self._check_active()
                self._abort_event.wait(min(0.05, remaining))
        self._check_active()

    @staticmethod
    def _retryable(error: Exception) -> bool:
        if isinstance(error, (ProtectedDocumentError, DocumentValidationLimit)):
            return False
        if isinstance(error, (requests.RequestException, TimeoutError, ConnectionError)):
            return True
        return not isinstance(error, OSError)

    @staticmethod
    def _error_info(error: BaseException) -> tuple[str, str, Mapping[str, object]]:
        key = getattr(error, "key", "")
        if isinstance(error, HttpSessionExpired):
            key = "auth.session_expired"
        if not key:
            key = "downloader.local_error" if isinstance(error, OSError) and not isinstance(error, (requests.RequestException, TimeoutError, ConnectionError)) else "downloader.request_failed"
        detail = getattr(error, "detail", "") or str(error)
        return key, detail, dict(getattr(error, "params", {}))

    def download_all(self, resources: list[Resource]) -> DownloadResult:
        """
        并行下载资源列表

        :param resources: 待下载的资源列表
        :returns: DownloadResult 汇总
        """
        self._abort_error = None
        self._abort_event.clear()
        self._check_active()
        os.makedirs(self._save_dir, exist_ok=True)
        unique: dict[str, Resource] = {}
        for resource in resources:
            unique.setdefault(resource.url, resource)
        resources = list(unique.values())
        paths = dict(self._paths) if self._paths is not None else resource_paths(resources, self._save_dir)

        # 过滤已存在的文件
        to_download: list[tuple[Resource, str]] = []
        skip_count = 0

        for res in resources:
            self._check_active()
            path = paths[res.url]
            if is_valid_download(path):
                skip_count += 1
                self._emit(res, path, "completed", skipped=True)
            else:
                to_download.append((res, path))
                self._emit(res, path, "queued")

        total = len(to_download)
        if total == 0:
            return DownloadResult(total=len(resources), skipped=skip_count)

        if self._on_progress is not None:
            self._on_progress(
                0, total,
                "📦 " + t(
                    "downloader.queue_summary",
                    total=len(resources), existing=skip_count, pending=total,
                ),
            )

        new_count = 0
        failed_names: list[str] = []

        executor = ThreadPoolExecutor(max_workers=self._max_workers)
        pending: dict[Future[bool], Resource] = {}
        waiting = iter(to_download)
        done = 0
        try:
            def dispatch() -> None:
                while len(pending) < self._max_workers:
                    self._check_active()
                    item = next(waiting, None)
                    if item is None:
                        return
                    resource, target = item
                    pending[executor.submit(self._download_one, resource, target)] = resource

            dispatch()
            while pending:
                self._check_active()
                finished, _ = wait(pending, timeout=0.05, return_when=FIRST_COMPLETED)
                for future in finished:
                    resource = pending.pop(future)
                    ok = future.result()
                    done += 1
                    if ok:
                        new_count += 1
                    else:
                        failed_names.append(resource.name)
                    if self._on_progress is not None:
                        self._on_progress(done, total, "⏳ " + t("downloader.progress", done=done, total=total, ok=new_count))
                dispatch()
        except BaseException as error:
            self._abort(error)
            raise
        finally:
            executor.shutdown(wait=True, cancel_futures=True)

        return DownloadResult(
            new_count=new_count,
            total=len(resources),
            skipped=skip_count,
            failed=failed_names,
        )

    def _download_one(self, resource: Resource, path: str) -> bool:
        """最多三次完整尝试；结构校验成功后才提交，取消和失效会话立即停止。"""
        part_path = Path(path).with_name(f".{uuid4().hex}.part")
        for attempt in range(1, _MAX_ATTEMPTS + 1):
            try:
                self._check_active()
                self._emit(resource, path, "downloading", attempt=attempt)
                with open(part_path, "wb") as target:
                    stream = iter(self._client.get_stream(resource.url, timeout=self._request_timeout, chunk_size=self._chunk_size))
                    try:
                        for chunk in stream:
                            self._check_active()
                            target.write(chunk)
                    finally:
                        close = getattr(stream, "close", None)
                        if close is not None:
                            close()
                self._check_active()
                self._emit(resource, path, "validating", attempt=attempt)
                validate_download(part_path, Path(path).suffix, check_cancelled=self._check_active)
                self._check_active()
                if os.path.isfile(path):
                    with open(path, "rb") as existing:
                        html = looks_like_html(existing.read(1024))
                    backup_dir = Path(path).parent / ".invalid-downloads"
                    backup_dir.mkdir(exist_ok=True)
                    backup = backup_dir / (Path(path).name + "." + uuid4().hex[:10] + (".html" if html else ".invalid"))
                    shutil.copy2(path, backup)
                self._check_active()
                os.replace(part_path, path)
                self._emit(resource, path, "completed", attempt=attempt)
                return True
            except KeyboardInterrupt as error:
                self._abort(error)
                self._emit(resource, path, "cancelled", attempt=attempt)
                raise
            except (AuthError, HttpSessionExpired) as error:
                self._abort(error)
                key, detail, parameters = self._error_info(error)
                self._emit(resource, path, "failed", attempt=attempt, error=key, detail=detail, error_params=parameters)
                raise
            except Exception as error:
                key, detail, parameters = self._error_info(error)
                # Every failed attempt loses only its temporary file. Existing
                # data remains untouched until a valid replacement is ready.
                if os.path.exists(part_path):
                    os.remove(part_path)
                if attempt == _MAX_ATTEMPTS or not self._retryable(error):
                    self._emit(resource, path, "failed", attempt=attempt, error=key, detail=detail, error_params=parameters)
                    return False
                delay = _RETRY_DELAYS[attempt - 1]
                self._emit(resource, path, "retrying", attempt=attempt, error=key, detail=detail, delay=delay, error_params=parameters)
                try:
                    self._wait_for_retry(delay)
                except KeyboardInterrupt as cancelled:
                    self._abort(cancelled)
                    self._emit(resource, path, "cancelled", attempt=attempt)
                    raise
            finally:
                if os.path.exists(part_path):
                    os.remove(part_path)
        return False
