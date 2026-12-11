"""Terminal orchestration over the same scan/download services as the GUI."""
from __future__ import annotations

import sys

# Parse help and errors before importing authentication and terminal renderers.
if __name__ == "__main__":
    from .cli import main as cli_main

    raise SystemExit(cli_main())

from copy import deepcopy
from pathlib import Path
import re
import shlex
from threading import Event
import traceback
from typing import Any

from .application import ApplicationService
from .auth import AuthError, AuthManager
from .config import AppConfig, config as global_config
from .events import TaskEvent
from .http import HttpClient
from .i18n import DEFAULT_LANGUAGE, resolve_language, set_language, t
from .scanner import CourseInfo, Scanner
from .ui import RichUI


class _UiCancellation(Event):
    """Include the terminal's cancellation boundary during local indexing too."""

    def __init__(self, ui: RichUI) -> None:
        super().__init__()
        self.ui = ui

    def is_set(self) -> bool:
        self.ui.check_cancelled()
        return super().is_set()


def _pick_courses(ui: RichUI, courses: list[CourseInfo], title: str) -> list[CourseInfo]:
    ui.show_courses(courses, title)
    while True:
        try:
            choice = ui.prompt(t("cli.flow_pick_courses")).strip()
        except EOFError:
            return []
        if not choice:
            return []
        selected: dict[str, CourseInfo] = {}
        valid = True
        for token in re.split(r"[,，]", choice):
            token = token.strip()
            if not re.fullmatch(r"[0-9]{1,12}", token) or int(token) <= 0:
                valid = False
                break
            index = int(token) - 1
            course = courses[index] if 0 <= index < len(courses) else CourseInfo(token, f"Course_{token}", "")
            selected.setdefault(course.id, course)
        if valid:
            return list(selected.values())
        ui.status("❌", t("cli.course_invalid"))


def _show_course_table(ui: RichUI, courses: list[CourseInfo], title: str) -> CourseInfo | None:
    """Keep the original single-course helper for existing Python callers."""
    selected = _pick_courses(ui, courses, title)
    return selected[0] if selected else None


def _local_command(action: str, path: Path) -> str:
    """Give a copyable command for this installation and the current shell family."""
    if getattr(sys, "frozen", False):
        executable = "moodle-agent.exe" if action == "--library" else "moodle-dl.exe"
        arguments = [str(Path(sys.executable).with_name(executable))]
    elif action == "--library":
        arguments = [sys.executable, str(Path(__file__).with_name("mcp_entry.py"))]
    else:
        launcher = Path(__file__).resolve().parents[1] / "main.py"
        arguments = [sys.executable, str(launcher)] if launcher.is_file() else [sys.executable, "-m", "moodle_scraper"]
    arguments.extend([action, str(path)])
    if sys.platform == "win32":
        return "& " + " ".join("'" + value.replace("'", "''") + "'" for value in arguments)
    return shlex.join(arguments)


def _sync_courses(ui: RichUI, client: HttpClient, courses: list[CourseInfo], config: AppConfig,
                  *, assume_yes: bool = False) -> int:
    """Scan, review, confirm, then download using canonical paths and filters."""
    cancel = _UiCancellation(ui)
    progress = ui.create_progress()
    scan_task = progress.add_task(t("flow.scanning"), total=None)
    active_progress, active_task = progress, scan_task
    completed: dict[str, int] = {}
    pending = 0
    downloading = False
    scan_stage: tuple[str, str] | None = None

    def event_received(event: TaskEvent) -> None:
        nonlocal active_task, scan_stage
        ui.check_cancelled()
        if event.kind == "scan_progress":
            label = t("cli.flow_scan_course", course=event.name,
                      stage=t("cli.flow_stage_" + event.state))
            stage = (event.task_id, event.state)
            total = None if event.params.get("indeterminate") else event.total
            if stage != scan_stage:
                # Rich update(total=None) retains the old total/finished state.
                active_progress.remove_task(active_task)
                active_task = active_progress.add_task(label, total=total)
                scan_stage = stage
            active_progress.update(active_task, completed=event.completed, total=total, description=label)
        elif event.kind == "task" and downloading:
            completed[event.task_id] = event.completed
            if event.state != "queued":
                active_progress.update(active_task, completed=sum(completed.values()), total=pending,
                                       description=t("cli.flow_download_course", course=event.name))
        elif event.kind == "file" and event.state in {"retrying", "failed"}:
            ui.status("⚠️" if event.state == "retrying" else "❌", t(event.key, **event.params))
            if event.state == "failed" and event.error:
                ui.status("❌", t(event.error, **event.params))
        elif event.kind == "message" and event.key == "library.index_failed":
            ui.status("❌", t("cli.flow_index_failed", command=_local_command("--index", root)))
        elif event.kind == "message" and event.key:
            ui.status("❌" if event.state == "failed" else "·", t(event.key, **event.params))

    # A state directory per output root prevents old mappings from defeating -o.
    root = Path(config.save_dir).expanduser().resolve()
    service = ApplicationService(config, root / ".downloader", event_received, client=client)
    try:
        with progress:
            scans = service.scan_courses(courses, cancel)
        failed_scans = [scan for scan in scans if scan.error]
        incomplete_scans = [scan for scan in scans if scan.warnings]
        for scan in failed_scans:
            detail = t("flow.cancelled") if scan.error == "gui.runtime.cancelled" else t(scan.error)
            ui.show_error(t("flow.scan_failed_title"), f"{scan.course.name}: {detail}")
        for scan in incomplete_scans:
            for warning in scan.warnings:
                ui.show_error(t("scanner.incomplete"), t(
                    "cli.flow_scan_warning", course=scan.course.name,
                    name=warning.name, reason=t(warning.key, **warning.params),
                    url=warning.resource_url, error=warning.error,
                ))
        valid = [scan for scan in scans if not scan.error]
        total = sum(len(scan.resources) for scan in valid)
        existing = sum(item.exists for scan in valid for item in scan.resources)
        pending = total - existing
        for scan in valid:
            ui.show_course_destination(scan.course.name, scan.save_dir)
            if scan.resources:
                ui.show_scan_results([{"name": Path(item.path).name, "path": item.path, "exists": item.exists}
                                      for item in scan.resources])
        if not total:
            if not failed_scans and not incomplete_scans:
                ui.status("·", t("flow.no_resources"))
                ui.status("·", t("cli.flow_filter_hint"))
            if incomplete_scans:
                return 2
            return 1 if failed_scans else 0
        ui.status("📋", t("cli.flow_preview_counts", pending=pending, existing=existing))
        if not pending:
            ui.download_summary(0, total, [])
            if not failed_scans and not incomplete_scans:
                ui.result_banner(0)
            return 2 if failed_scans or incomplete_scans else 0
        if not assume_yes and not ui.confirm(t("cli.flow_confirm_pending", count=pending), default=True):
            ui.status("·", t("flow.cancelled"))
            return 0
        selections = {scan.course.id: {item.resource.url for item in scan.resources if item.selected}
                      for scan in valid}
        downloading = True
        active_progress = ui.create_progress()
        active_task = active_progress.add_task(t("flow.downloading"), total=pending)
        with active_progress:
            results = service.download_courses(valid, selections, cancel)
        failures = [name for snapshot in results for name in snapshot.failed]
        errors = [snapshot for snapshot in results if snapshot.state in {"failed", "partial_failed"}]
        for snapshot in errors:
            if snapshot.error:
                ui.show_error(t("cli.flow_download_failed"), f"{snapshot.course_name}: {t(snapshot.error)}")
        added = sum(snapshot.new_count for snapshot in results)
        skipped = existing + sum(snapshot.skipped for snapshot in results)
        unfinished = max(0, total - added - skipped - len(failures))
        ui.download_summary(added, total, failures, skipped=skipped, unfinished=unfinished)
        if any(snapshot.state == "cancelled" for snapshot in results):
            ui.status("·", t("flow.cancelled"))
            return 130
        if errors or failed_scans or incomplete_scans:
            ui.status("·", t("cli.flow_retry_hint"))
            return 2
        ui.result_banner(added)
        return 0
    except KeyboardInterrupt:
        cancel.set()
        service.cancel_all()
        raise


def _download_course_by_id(ui: RichUI, client: HttpClient, course_id: str, config: AppConfig,
                           *, assume_yes: bool = False) -> int:
    scanner = Scanner(client, request_timeout=config.request_timeout)
    courses = []
    for identifier in dict.fromkeys(value.strip() for value in re.split(r"[,，]", course_id)):
        ui.check_cancelled()
        ui.status("📋", t("flow.detecting_course", course_id=identifier))
        courses.append(CourseInfo(identifier, scanner.fetch_course_name(identifier), ""))
    return _sync_courses(ui, client, courses, config, assume_yes=assume_yes)


def _list_courses(ui: RichUI, client: HttpClient, config: AppConfig, *, assume_yes: bool = False) -> int:
    courses = ApplicationService(config, Path(config.save_dir).expanduser().resolve() / ".downloader", client=client).list_courses()
    if not courses:
        ui.show_error(t("flow.no_courses_title"), t("flow.no_courses_detail"))
        return 1
    selected = _pick_courses(ui, courses, t("flow.enrolled_title", count=len(courses)))
    return _sync_courses(ui, client, selected, config, assume_yes=assume_yes) if selected else 0


def _discover_courses(ui: RichUI, client: HttpClient, config: AppConfig,
                      start_id: int, end_id: int, *, assume_yes: bool = False) -> int:
    if start_id <= 0 or end_id < start_id:
        ui.show_error(t("flow.invalid_range_title"), t("flow.invalid_range_detail"))
        return 2
    progress = ui.create_progress()
    task_id = progress.add_task(t("flow.discover_scanning"), total=end_id - start_id + 1)
    with progress:
        courses = Scanner(client, request_timeout=config.request_timeout).discover_courses(start_id, end_id, max_workers=config.max_workers,
            on_progress=lambda done, total, cid: progress.update(task_id, completed=done, total=total,
                description=t("flow.discover_trying", course_id=cid)))
    if not courses:
        ui.show_error(t("flow.discover_none_title"), t("flow.discover_none_detail", start=start_id, end=end_id))
        return 1
    selected = _pick_courses(ui, courses, t("flow.discover_found_title", count=len(courses)))
    return _sync_courses(ui, client, selected, config, assume_yes=assume_yes) if selected else 0


def _index_flow(ui: RichUI, *, root: str) -> int:
    from .library import LibraryService
    from .study import INDEX_FILENAME, save_index

    path = Path(root).expanduser().resolve()
    if not path.is_dir():
        ui.show_error(t("study.failed_title"), t("cli.output_invalid"))
        return 2
    ui.status("·", t("study.indexing", root=path))
    try:
        library = LibraryService(path / ".downloader/library.json", default_root=path)
        index = library.refresh(check_cancelled=ui.check_cancelled)
        save_index(index, path / INDEX_FILENAME)
    except Exception as error:
        ui.show_error(t("study.failed_title"), str(error))
        return 1
    ui.status("✓", t("study.index_done", courses=len(index.courses), files=len(index.all_materials())))
    ui.status("·", t("study.index_saved", path=path / INDEX_FILENAME))
    ui.status("·", t("cli.flow_mcp_library", command=_local_command("--library", library.manifest_path)))
    return 0


def _prepare_config(config: AppConfig, *, course_id: str | None = None, workers: int | None = None,
                    browser: str | None = None, lang: str = "", save_dir: str | None = None,
                    file_extensions: list[str] | None = None, file_keywords: list[str] | None = None) -> str:
    if course_id is not None:
        config.course_id = course_id
    if workers is not None:
        config.max_workers = workers
    if browser is not None:
        config.browser = browser
    if lang:
        config.language = lang
    if save_dir is not None:
        config.save_dir = save_dir
    if file_extensions is not None:
        config.file_extensions = list(file_extensions)
    if file_keywords is not None:
        config.file_keywords = list(file_keywords)
    requested = (config.language or "").strip()
    resolved = resolve_language(requested) if requested else DEFAULT_LANGUAGE
    set_language(resolved or DEFAULT_LANGUAGE)
    return requested if resolved is None else ""


def main_impl(config: AppConfig, *, course_id: str | None = None, workers: int | None = None,
              discover_range: str | None = None, browser: str | None = None, lang: str = "",
              study_root: str | None = None, ui: RichUI | None = None, save_dir: str | None = None,
              file_extensions: list[str] | None = None, file_keywords: list[str] | None = None,
              show_config: bool = False, assume_yes: bool = False) -> int:
    config = deepcopy(config)
    unsupported = _prepare_config(config, course_id=course_id, workers=workers, browser=browser, lang=lang,
                                  save_dir=save_dir, file_extensions=file_extensions, file_keywords=file_keywords)
    ui = ui or RichUI(config)
    ui.config = config
    if show_config:
        ui.show_settings()
        return 0
    ui.welcome()
    if unsupported:
        ui.status("⚠️", t("lang.unsupported", lang=unsupported))
    if study_root is not None:
        return _index_flow(ui, root=study_root)
    ui.show_settings()
    if not 1 <= config.max_workers <= 64 or not config.save_dir.strip() or Path(config.save_dir).expanduser().is_file():
        ui.show_error(t("flow.invalid_range_title"), t("cli.output_invalid") if not config.save_dir.strip() or Path(config.save_dir).expanduser().is_file() else t("cli.jobs_invalid"))
        return 2
    discover = None
    if discover_range is not None:
        match = re.fullmatch(r"([0-9]{1,12})-([0-9]{1,12})", discover_range)
        if match is None or not 0 < int(match[1]) <= int(match[2]):
            ui.show_error(t("flow.invalid_range_title"), t("flow.invalid_range_detail"))
            return 2
        discover = int(match[1]), int(match[2])
    if config.course_id and any(not re.fullmatch(r"[0-9]{1,12}", value.strip()) or int(value.strip()) <= 0
                                for value in re.split(r"[,，]", config.course_id)):
        ui.show_error(t("flow.invalid_range_title"), t("cli.course_invalid"))
        return 2
    auth = AuthManager(config, on_status=ui.status, check_cancelled=ui.check_cancelled)
    cookies_exist = auth.has_cached_cookies()
    if not cookies_exist and not assume_yes and not ui.confirm(t("flow.confirm_login"), default=True):
        ui.status("·", t("flow.cancelled"))
        return 0
    client = auth.get_authenticated_client(use_cached_first=cookies_exist)
    if not client:
        ui.show_error(t("flow.auth_failed_title"), t("flow.auth_failed_detail"))
        return 1
    client = ui.prepare_client(client)
    if discover is not None:
        return _discover_courses(ui, client, config, *discover, assume_yes=assume_yes)
    if config.course_id:
        return _download_course_by_id(ui, client, config.course_id, config, assume_yes=assume_yes)
    return _list_courses(ui, client, config, assume_yes=assume_yes)


def main(course_id: str | None = None, workers: int | None = None, discover_range: str | None = None,
         browser: str | None = None, lang: str = "", study_root: str | None = None, tui: bool | None = None,
         save_dir: str | None = None, file_extensions: list[str] | None = None, file_keywords: list[str] | None = None,
         config_path: Path | None = None, show_config: bool = False, assume_yes: bool = False) -> None:
    config = AppConfig.load(config_path) if config_path is not None else deepcopy(global_config)
    options: dict[str, Any] = dict(course_id=course_id, workers=workers, discover_range=discover_range,
        browser=browser, lang=lang, study_root=study_root, save_dir=save_dir, file_extensions=file_extensions,
        file_keywords=file_keywords, show_config=show_config, assume_yes=assume_yes)
    _prepare_config(config, course_id=course_id, workers=workers, browser=browser, lang=lang,
                    save_dir=save_dir, file_extensions=file_extensions, file_keywords=file_keywords)
    use_tui = not show_config and (tui if tui is not None else bool(sys.stdin and sys.stdout and sys.stdin.isatty() and sys.stdout.isatty()))
    if use_tui:
        from .tui import run_tui

        # The startup chooser owns the latest destination, including changes after --output.
        options["save_dir"] = None
        raise SystemExit(run_tui(config, lambda active_ui: main_impl(active_ui.config, ui=active_ui, **options)))
    ui = RichUI(config)
    try:
        code = main_impl(config, ui=ui, **options)
    except KeyboardInterrupt:
        ui.status("⚠️", t("app.user_interrupt"))
        code = 130
    except AuthError as error:
        ui.show_error(t("flow.auth_failed_title"), str(error))
        code = 1
    except Exception:
        ui.show_error(t("app.unexpected_error"), traceback.format_exc())
        code = 1
    raise SystemExit(code)
