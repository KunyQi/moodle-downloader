"""Full-screen terminal workspace; existing download flows run behind a UI seam."""
from __future__ import annotations

import queue
import sys
import threading
from copy import deepcopy
from pathlib import Path
from collections.abc import Callable, Iterator, Mapping, Sequence
from typing import TYPE_CHECKING, Any

from rich.console import Group
from rich.progress import Progress, TaskID
from rich.text import Text
from textual import events, work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.screen import ModalScreen
from textual.containers import Horizontal, Vertical
from textual.widgets import Button, DataTable, Input, ProgressBar, RichLog, Static

from . import __version__
from .branding import unsw_crest
from .config import AppConfig
from .http import HttpClient, HttpDownloadTarget, HttpResponse
from .i18n import t
from .ui import RichUI

if TYPE_CHECKING:
    from .scanner import CourseInfo, Resource

_CANCEL = object()
_GOLD = "#c9af72"
_MUTED = "#798394"


class TuiCancelled(KeyboardInterrupt):
    """Release a blocking UI request when its terminal session is closed."""


class SessionHttpClient:
    """Stop queued requests and stream reads when the workspace is closed."""

    def __init__(self, client: HttpClient, check_cancelled: Callable[[], None]) -> None:
        self._client = client
        self._check_cancelled = check_cancelled

    def get(self, url: str, *, timeout: int = 30) -> HttpResponse:
        self._check_cancelled()
        response = self._client.get(url, timeout=timeout)
        self._check_cancelled()
        return response

    def resolve_resource(self, url: str, *, timeout: int = 30) -> HttpDownloadTarget:
        self._check_cancelled()
        resolver = getattr(self._client, "resolve_resource", None)
        result = resolver(url, timeout=timeout) if callable(resolver) else HttpDownloadTarget(url)
        self._check_cancelled()
        return result

    def get_stream(self, url: str, *, timeout: int = 30, chunk_size: int = 8192) -> Iterator[bytes]:
        self._check_cancelled()
        stream = iter(self._client.get_stream(url, timeout=timeout, chunk_size=chunk_size))
        try:
            while True:
                self._check_cancelled()
                try:
                    chunk = next(stream)
                except StopIteration:
                    break
                self._check_cancelled()
                yield chunk
        finally:
            close = getattr(stream, "close", None)
            if close is not None:
                close()


class WorkspaceProgress(Progress):
    """Keep Rich's task API without starting a second terminal Live renderer."""

    def __init__(self, ui: WorkspaceUI) -> None:
        super().__init__(auto_refresh=False, disable=True)
        self._ui = ui

    def start(self) -> None:
        self._publish()

    def stop(self) -> None:
        self._ui.check_cancelled()

    def update(self, task_id: TaskID, **kwargs: Any) -> None:
        kwargs["refresh"] = False
        super().update(task_id, **kwargs)
        self._publish()

    def _publish(self) -> None:
        self._ui.check_cancelled()
        if self.tasks:
            task = self.tasks[-1]
            self._ui.send(self._ui.app.set_progress, task.completed, task.total, task.description)


class WorkspaceUI(RichUI):
    """Translate the synchronous RichUI boundary into main-thread widget updates."""

    def __init__(self, config: AppConfig, app: DownloaderApp) -> None:
        super().__init__(config)
        self.app = app

    def check_cancelled(self) -> None:
        if self.app.exit_requested.is_set():
            raise TuiCancelled()

    def prepare_client(self, client: HttpClient) -> HttpClient:
        return SessionHttpClient(client, self.check_cancelled)

    def send(self, callback: Callable[..., Any], *args: Any) -> Any:
        self.check_cancelled()
        try:
            return self.app.call_from_thread(callback, *args)
        except RuntimeError:
            if self.app.exit_requested.is_set():
                raise TuiCancelled() from None
            raise

    def welcome(self) -> None:
        self.check_cancelled()

    def status(self, emoji: str, message: str) -> None:
        self.send(self.app.append_status, emoji, message)

    def prompt(self, message: str) -> str:
        self.send(self.app.open_prompt, message)
        while True:
            self.check_cancelled()
            try:
                answer = self.app._answers.get(timeout=0.1)
            except queue.Empty:
                continue
            if answer is _CANCEL:
                raise TuiCancelled()
            self.send(self.app.close_prompt, str(answer))
            return str(answer)

    def show_settings(self) -> None:
        self.send(self.app.display_settings, self.config)

    def show_course_destination(self, course: str, directory: str) -> None:
        self.send(self.app.display_course_destination, course, directory)

    def show_courses(self, courses: Sequence[CourseInfo], title: str) -> None:
        self.send(self.app.display_courses, courses, title)

    def show_scan_results(self, items: Sequence[Resource | Mapping[str, object]]) -> None:
        self.send(self.app.display_resources, items)

    def create_progress(self) -> Progress:
        return WorkspaceProgress(self)

    def download_summary(self, new_count: int, total: int, failed: list[str], *,
                         skipped: int | None = None, unfinished: int = 0) -> None:
        self.send(self.app.display_summary, new_count, total, failed, skipped, unfinished)

    def result_banner(self, new_count: int) -> None:
        self.status("✅", t("ui.added_files", count=new_count) if new_count else t("ui.up_to_date"))

    def show_error(self, title: str, detail: str) -> None:
        self.send(self.app.append_error, title, detail)


class DownloadFolderScreen(ModalScreen[str | None]):
    """Choose a per-run destination without creating directories or authenticating."""

    BINDINGS = [Binding("escape", "cancel", show=False, priority=True)]

    def __init__(self, directory: str) -> None:
        super().__init__()
        self.directory = directory

    def compose(self) -> ComposeResult:
        with Vertical(id="folder-dialog"):
            yield Static(t("tui.folder_title"), id="folder-title")
            yield Input(value=self.directory, id="folder-path", select_on_focus=True)
            yield Static("", id="folder-error", markup=False)
            with Horizontal(id="folder-actions"):
                yield Button(t("tui.folder_cancel"), id="folder-cancel")
                yield Button(t("tui.folder_use"), id="folder-use")

    def on_mount(self) -> None:
        self.query_one("#folder-path", Input).focus()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        event.stop()
        self.use_directory()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        if event.button.id == "folder-cancel":
            self.action_cancel()
        elif event.button.id == "folder-use":
            self.use_directory()

    def use_directory(self) -> None:
        value = self.query_one("#folder-path", Input).value.strip()
        error = ""
        destination: Path | None = None
        if not value:
            error = "tui.folder_required"
        elif any(ord(char) < 32 for char in value):
            error = "tui.folder_invalid"
        else:
            try:
                destination = Path(value).expanduser().resolve()
                if destination.is_file():
                    error = "tui.folder_is_file"
                else:
                    ancestor = destination
                    while not ancestor.exists() and ancestor != ancestor.parent:
                        ancestor = ancestor.parent
                    if not ancestor.is_dir():
                        error = "tui.folder_invalid"
                if sys.platform == "win32" and any(any(char in part for char in '<>:"|?*') for part in destination.parts[1:]):
                    error = "tui.folder_invalid"
            except (OSError, ValueError, RuntimeError):
                error = "tui.folder_invalid"
        if error:
            self.query_one("#folder-error", Static).update(t(error))
            self.query_one("#folder-path", Input).focus()
            return
        assert destination is not None
        self.dismiss(str(destination))

    def action_cancel(self) -> None:
        self.dismiss(None)


class DownloaderApp(App[int]):
    """A fixed application bar, scrollable workspace, and keyboard input composer."""

    CSS_PATH = "tui.tcss"
    BINDINGS = [
        Binding("ctrl+c", "quit", show=False, priority=True),
        Binding("ctrl+q", "quit", show=False, priority=True),
        Binding("ctrl+l", "focus_command", show=False, priority=True),
        Binding("escape", "focus_command", show=False, priority=True),
    ]

    def __init__(self, config: AppConfig, runner: Callable[[RichUI], int]) -> None:
        super().__init__()
        self.title = t("ui.app_name")
        self.config = deepcopy(config)
        self.runner = runner
        self.session_started = False
        self.busy = False
        self.waiting = False
        self.exit_requested = threading.Event()
        self._answers: queue.Queue[object] = queue.Queue()
        self._history: list[str] = []
        self._history_index = 0
        self._choosing_course = False
        self._exit_code = 0

    def compose(self) -> ComposeResult:
        with Horizontal(id="topbar"):
            yield Static(Text.assemble(("◆  ", _GOLD), (t("ui.app_name"), "bold")), id="wordmark")
            yield Static(t("tui.header_context", version=__version__), id="top-context")
            yield Static(t("tui.ready"), id="session-state")
        with Vertical(id="workspace"):
            with Vertical(id="welcome-panel"):
                with Horizontal(id="splash"):
                    yield Static(unsw_crest(compact=True), id="crest")
                    yield Static(Group(
                        Text.assemble((t("ui.brand_name"), "bold"), ("  /  " + t("ui.brand_tagline"), _GOLD)),
                        Text(t("ui.brand_motto"), style="italic"),
                        Text(t("ui.brand_motto_translation"), style=_MUTED),
                        Text(""),
                        Text(t("tui.welcome_title"), style="bold"),
                        Text(t("tui.welcome_detail"), style=_MUTED),
                    ), id="hero")
                with Vertical(id="startup-actions"):
                    yield Static(t("tui.folder_label"), id="startup-folder-title")
                    with Horizontal(id="startup-buttons"):
                        path = self._destination_label()
                        destination = Static(Text(self._short_path(path), no_wrap=True, overflow="ellipsis"), id="startup-folder-path")
                        destination.tooltip = path
                        yield destination
                        choose = Button(t("tui.choose_folder"), id="choose-output")
                        choose.tooltip = t("tui.folder_title")
                        yield choose
                        yield Button(t("tui.start_action"), id="start-session")
            yield Static("", id="settings-summary")
            with Horizontal(id="file-heading"):
                yield Static("", id="course-context")
                yield Static("", id="list-title")
            yield DataTable(id="courses", cursor_type="row", zebra_stripes=False)
            yield RichLog(id="activity", wrap=True, markup=False, highlight=False, max_lines=1500)
            with Vertical(id="taskbar"):
                yield Static("", id="progress-label")
                yield ProgressBar(total=100, show_eta=False, show_percentage=False, id="progress")
        with Vertical(id="bottom"):
            with Vertical(id="composer"):
                yield Static(t("tui.start_prompt"), id="input-context")
                with Horizontal(id="input-row"):
                    yield Static("›", id="input-mark")
                    yield Input(placeholder=t("tui.start_placeholder"), id="command", select_on_focus=False)
            yield Static(t("tui.key_hint"), id="key-hint")

    def on_mount(self) -> None:
        self.theme = "textual-dark"
        self.query_one("#activity").display = False
        self.query_one("#courses").display = False
        self.query_one("#list-title").display = False
        self.query_one("#taskbar").display = False
        self.query_one("#command", Input).focus()
        self._fit_layout()

    def on_resize(self, event: events.Resize) -> None:
        if self.is_mounted:
            self._fit_layout()

    @staticmethod
    def _short_path(path: str) -> str:
        try:
            relative = Path(path).relative_to(Path.home())
        except ValueError:
            return path
        return str(Path("~") / relative)

    def _destination_label(self) -> str:
        try:
            return str(Path(self.config.save_dir).expanduser().resolve())
        except (OSError, ValueError, RuntimeError):
            return self.config.save_dir

    def _fit_layout(self) -> None:
        self.query_one("#choose-output", Button).label = t("tui.choose_folder_short" if self.size.width < 40 else "tui.choose_folder")
        self.set_class(self.size.width < 72, "compact")
        self.set_class(self.size.height < 28, "short")
        self.query_one("#key-hint", Static).update(
            t("tui.compact_key_hint") if self.size.width < 72 else t("tui.key_hint")
        )
        if getattr(self, "_preview_groups", None):
            self.call_after_refresh(self._render_resource_table)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "choose-output":
            event.stop()
            self.action_choose_output()
        elif event.button.id == "start-session":
            event.stop()
            self.start_session()

    def action_choose_output(self) -> None:
        if self.busy or self.session_started:
            return
        self.push_screen(DownloadFolderScreen(self.config.save_dir), self._output_chosen)

    def _output_chosen(self, directory: str | None) -> None:
        if directory is not None and not self.busy and not self.session_started:
            self.config.save_dir = directory
            path = self._destination_label()
            label = self.query_one("#startup-folder-path", Static)
            label.update(Text(self._short_path(path), no_wrap=True, overflow="ellipsis"))
            label.tooltip = path
        self.set_focus(self.query_one("#command", Input))

    def start_session(self) -> None:
        if self.busy:
            return
        self.session_started = True
        self.add_class("started")
        self.busy = True
        self.waiting = False
        self._choosing_course = False
        self._answers = queue.Queue()
        self._preview_groups: dict[tuple[str, str], list[tuple[str, str, str, bool]]] = {}
        self._preview_context = ("", "")
        self.remove_class("has-preview")
        self.query_one("#courses", DataTable).clear(columns=True)
        self.query_one("#course-context", Static).update("")
        self.query_one("#course-context").display = False
        self.query_one("#splash").display = False
        self.query_one("#startup-actions").display = False
        self.query_one("#activity").display = True
        self.query_one("#courses").display = False
        self.query_one("#list-title").display = False
        self.query_one("#taskbar").display = False
        self.query_one("#session-state", Static).update(t("tui.running"))
        self.query_one("#input-context", Static).update(t("tui.running_prompt"))
        self.query_one("#command", Input).placeholder = t("tui.command_placeholder")
        self.display_settings(self.config)
        self._run_session()

    @work(thread=True, exit_on_error=False)
    def _run_session(self) -> None:
        ui = WorkspaceUI(self.config, self)
        try:
            result = self.runner(ui)
        except KeyboardInterrupt:
            result = 130
        except Exception as exc:
            result = 1
            try:
                ui.show_error(t("app.unexpected_error"), str(exc))
            except KeyboardInterrupt:
                pass
        if not self.exit_requested.is_set():
            self.call_from_thread(self._session_finished, result)

    def _session_finished(self, result: int) -> None:
        self._exit_code = result
        self.busy = False
        self.waiting = False
        self._choosing_course = False
        self.query_one("#courses", DataTable).show_cursor = False
        self.query_one("#session-state", Static).update(t("tui.finished") if result == 0 else t("flow.cancelled") if result == 130 else t("tui.failed"))
        self.query_one("#input-context", Static).update(t("tui.finished_prompt"))
        self.query_one("#command", Input).focus()

    def append_status(self, emoji: str, message: str) -> None:
        marks = {"✅": ("✓", "#91ae98"), "❌": ("×", "#d28e8e"), "⚠️": ("!", _GOLD)}
        mark, color = marks.get(emoji, ("·", _MUTED))
        self.query_one("#activity", RichLog).write(Text.assemble((f"{mark}  ", color), (message, "")))

    def append_error(self, title: str, detail: str) -> None:
        self.append_status("❌", title)
        self.query_one("#activity", RichLog).write(Text(detail, style="#b69c9c"))

    def open_prompt(self, message: str) -> None:
        progress = self.query_one("#progress", ProgressBar)
        if progress.total is not None and progress.progress >= progress.total:
            self.query_one("#taskbar").display = False
        self.waiting = True
        self.query_one("#session-state", Static).update(t("tui.waiting"))
        self.query_one("#input-context", Static).update(Text(message))
        self.query_one("#command", Input).placeholder = t("tui.answer_placeholder")
        self.query_one("#command", Input).focus()

    def close_prompt(self, answer: str) -> None:
        self.waiting = False
        self._choosing_course = False
        self.query_one("#courses", DataTable).show_cursor = False
        self.query_one("#activity", RichLog).write(Text.assemble(("›  ", _GOLD), (answer or "↵", _MUTED)))
        self.query_one("#session-state", Static).update(t("tui.running"))
        self.query_one("#input-context", Static).update(t("tui.running_prompt"))
        self.query_one("#command", Input).placeholder = t("tui.command_placeholder")

    def display_courses(self, courses: Sequence[CourseInfo], title: str) -> None:
        self.remove_class("has-preview")
        self._preview_groups = {}
        self._preview_context = ("", "")
        self.query_one("#course-context").display = False
        table = self.query_one("#courses", DataTable)
        table.clear(columns=True)
        table.add_columns("#", t("table.course_name"), t("table.course_id"))
        for index, course in enumerate(courses, 1):
            table.add_row(str(index), Text(course.name), Text(course.id), key=str(index))
        table.show_cursor = True
        table.styles.height = min(len(courses) + 1, 12)
        table.display = True
        title_widget = self.query_one("#list-title", Static)
        title_widget.update(Text(title))
        title_widget.display = True
        self._choosing_course = True

    def display_settings(self, config: AppConfig) -> None:
        formats = list(dict.fromkeys("." + value.strip().lower().lstrip(".")
                                     for value in config.file_extensions if value.strip()))
        keywords = ", ".join(word.strip() for word in config.file_keywords if word.strip())
        rules = ", ".join(formats) or t("cli.settings_all_types")
        names = t("tui.workspace_names", words=keywords) if keywords else t("cli.settings_any_name")
        full_path = str(Path(config.save_dir).expanduser().resolve())
        path = self._short_path(full_path)
        summary = Text(t("tui.workspace_parallel", count=config.max_workers) + "  ·  " + rules + "  ·  " + names,
                       no_wrap=True, overflow="ellipsis")
        summary.append("\n" + t("tui.workspace_destination", path=path), _MUTED)
        widget = self.query_one("#settings-summary", Static)
        widget.update(summary)
        widget.tooltip = Text("\n".join(RichUI(config)._settings_lines()))
        widget.display = True

    def display_course_destination(self, course: str, directory: str) -> None:
        if not hasattr(self, "_preview_groups"):
            self._preview_groups = {}
        self._preview_context = (course, directory)
        self._preview_groups.setdefault(self._preview_context, [])
        context = self.query_one("#course-context", Static)
        context.update(Text(course if len(self._preview_groups) == 1 else
                            t("tui.workspace_courses", count=len(self._preview_groups)), style="bold"))
        context.tooltip = Text("\n\n".join(name + "\n" + path for name, path in self._preview_groups))
        context.display = True
        if any(self._preview_groups.values()):
            self._render_resource_table()

    def display_resources(self, items: Sequence[Resource | Mapping[str, object]]) -> None:
        if not hasattr(self, "_preview_groups"):
            self._preview_groups = {}
        context = getattr(self, "_preview_context", ("", ""))
        self._preview_groups[context] = [(*RichUI.preview_details(item),
                                         bool(item.get("exists", False)) if isinstance(item, Mapping) else False)
                                        for item in items]
        self._render_resource_table()

    def _render_resource_table(self) -> None:
        groups = getattr(self, "_preview_groups", {})
        count = sum(len(rows) for rows in groups.values())
        table = self.query_one("#courses", DataTable)
        table.clear(columns=True)
        available = max(12, self.query_one("#workspace").content_size.width - 1)
        numbered, typed, detailed = available >= 40, available >= 80, available >= 64
        statuses = (t("cli.preview_existing"), t("ui.pending")) if detailed else (
            t("tui.workspace_exists"), t("tui.workspace_pending"))
        status_width = max(Text(value).cell_len for value in (*statuses, t("ui.col_status")))
        column_count = 2 + int(numbered) + int(typed)
        name_width = max(4, available - status_width - column_count * 2 - (3 if numbered else 0) - (5 if typed else 0))
        if numbered:
            table.add_column("#", width=3)
        table.add_column(t("ui.col_filename"), width=name_width)
        if typed:
            table.add_column(t("ui.col_type"), width=5)
        table.add_column(t("ui.col_status"), width=status_width)
        index = 0
        for group_index, ((course, _directory), rows) in enumerate(groups.items()):
            if len(groups) > 1:
                cells: list[Any] = [Text("")] if numbered else []
                cells.append(Text.assemble((course, "bold"), ("  ·  " + t("tui.workspace_group_count", count=len(rows)), _MUTED)))
                if typed:
                    cells.append("")
                cells.append("")
                table.add_row(*cells, key=f"group:{group_index}")
            for name, file_type, state, exists in rows:
                index += 1
                cells = [Text(str(index), style=_MUTED)] if numbered else []
                cells.append(Text(name, no_wrap=True, overflow="ellipsis"))
                if typed:
                    cells.append(file_type)
                label = state if detailed else statuses[0 if exists else 1]
                cells.append(Text(label, style=_MUTED if exists else _GOLD))
                table.add_row(*cells, key=f"file:{index}")
        table.show_cursor = False
        table.styles.height = min(table.row_count + 1, 12)
        table.display = bool(count)
        title_widget = self.query_one("#list-title", Static)
        title_widget.update(t("ui.scan_title", count=count))
        title_widget.display = bool(count)
        self.set_class(bool(count), "has-preview")
        self._choosing_course = False

    def set_progress(self, completed: float, total: float | None, description: str) -> None:
        self.query_one("#taskbar").display = True
        # Downloader callbacks retain emoji prefixes for the plain renderer.
        description = description.removeprefix("📦 ").removeprefix("⏳ ")
        count = "" if total is None else f"{int(completed)} / {int(total)}"
        self.query_one("#progress-label", Static).update(Text(description + ("  ·  " + count if count else "")))
        self.query_one("#progress", ProgressBar).update(total=total, progress=completed)

    def display_summary(self, new_count: int, total: int, failed: list[str],
                        skipped: int | None = None, unfinished: int = 0) -> None:
        self.query_one("#taskbar").display = False
        if skipped is None:
            skipped = max(0, total - new_count - len(failed) - unfinished)
        summary = t("tui.summary", total=total, new=new_count, skipped=skipped, failed=len(failed))
        if unfinished:
            summary += f"  ·  {unfinished} {t('cli.summary_unfinished')}"
        self.append_status("📋", summary)
        for name in failed:
            self.append_status("❌", name)

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id != "command":
            return
        event.stop()
        value = event.value.strip()
        event.input.value = ""
        if value:
            self._history.append(value)
        self._history_index = len(self._history)
        if value.startswith("/"):
            self._command(value)
        elif not self.session_started:
            self.start_session()
        elif self.waiting:
            self._submit_answer(value)
        elif not self.busy and value:
            self.append_status("⚠️", t("tui.unknown_command", command=value))

    def _submit_answer(self, answer: str) -> None:
        if self.waiting:
            self.waiting = False
            self._answers.put(answer)

    def _command(self, value: str) -> None:
        if value in ("/quit", "/q"):
            self.action_quit()
        elif value == "/retry":
            if not self.busy:
                self.start_session()
            else:
                self.append_status("⚠️", t("tui.already_running"))
        elif value == "/clear":
            self.query_one("#activity", RichLog).clear()
        elif value == "/help":
            self.query_one("#activity").display = True
            self.query_one("#splash").display = False
            self.query_one("#activity", RichLog).write(Text(t("tui.help"), style=_MUTED))
        else:
            self.append_status("⚠️", t("tui.unknown_command", command=value))

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        if self.waiting and self._choosing_course:
            self._submit_answer(str(event.row_key.value))
            self.query_one("#command", Input).focus()

    def on_key(self, event: events.Key) -> None:
        if isinstance(self.screen, DownloadFolderScreen):
            return
        command = self.query_one("#command", Input)
        if self.focused is not command or event.key not in ("up", "down"):
            return
        event.stop()
        event.prevent_default()
        if self.waiting and self._choosing_course:
            table = self.query_one("#courses", DataTable)
            table.focus()
            if event.key == "down":
                table.action_cursor_down()
            else:
                table.action_cursor_up()
        elif self._history:
            delta = -1 if event.key == "up" else 1
            self._history_index = max(0, min(len(self._history), self._history_index + delta))
            command.value = self._history[self._history_index] if self._history_index < len(self._history) else ""
            command.cursor_position = len(command.value)

    def action_focus_command(self) -> None:
        if isinstance(self.screen, DownloadFolderScreen):
            self.screen.action_cancel()
            return
        self.query_one("#command", Input).focus()

    def action_quit(self) -> None:
        self.exit_requested.set()
        self._answers.put(_CANCEL)
        self.exit(130 if self.busy else self._exit_code)

    def on_unmount(self) -> None:
        self.exit_requested.set()
        self._answers.put(_CANCEL)


def run_tui(config: AppConfig, runner: Callable[[RichUI], int]) -> int:
    """Own the alternate screen and restore the terminal on exit."""
    result = DownloaderApp(config, runner).run()
    return 0 if result is None else result
