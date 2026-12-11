"""UNSW branded, scrollback-friendly Rich terminal interface."""
from __future__ import annotations

import sys
from collections.abc import Mapping, Sequence
from datetime import datetime
from pathlib import Path, PurePath
from typing import TYPE_CHECKING

from rich import box
from rich.console import Console, Group, RenderableType
from rich.padding import Padding
from rich.panel import Panel
from rich.progress import (
    BarColumn,
    Progress,
    SpinnerColumn,
    ProgressColumn,
    Task,
    TextColumn,
)
from rich.rule import Rule
from rich.table import Column, Table
from rich.text import Text

from . import __version__
from .branding import unsw_crest
from .config import AppConfig
from .i18n import t

if TYPE_CHECKING:
    from .http import HttpClient
    from .scanner import CourseInfo, Resource

# Windows GBK terminals still need UTF-8 for the crest and line drawing.
if sys.platform == "win32" and hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (OSError, ValueError):
        pass

console = Console()

C_PRIMARY = "#c9af72"
C_SUCCESS = "#73b996"
C_DANGER = "#e57373"
C_WARN = C_PRIMARY
C_MUTED = "dim"
C_BORDER = "bright_black"


class _CountsColumn(ProgressColumn):
    def render(self, task: Task) -> Text:
        return Text("…" if task.total is None else f"{int(task.completed)} / {int(task.total)}", style=C_MUTED)


class RichUI:
    """A compact brand header, activity stream, and consistent input prompts."""

    def __init__(self, config: AppConfig) -> None:
        self.config = config

    def check_cancelled(self) -> None:
        """Allow an interactive UI to cooperatively stop background work."""

    def prepare_client(self, client: HttpClient) -> HttpClient:
        """Allow an interactive UI to wrap HTTP operations for cancellation."""
        return client

    @property
    def _indent(self) -> int:
        return 2 if console.width >= 40 else 1

    def _print(self, renderable: RenderableType) -> None:
        console.print(Padding(renderable, (0, self._indent)))

    def _brand_header(self) -> RenderableType:
        """Keep the crest and wordmark together, stacking on narrow terminals."""
        identity = Group(
            Text.assemble((t("ui.brand_name"), f"bold {C_PRIMARY}"), ("  /  " + t("ui.brand_tagline"), C_MUTED)),
            Text.assemble((t("ui.app_name"), "bold"), (f"  v{__version__}", C_MUTED)),
            Text(t("ui.brand_motto"), style="italic"),
            Text(t("ui.brand_motto_translation"), style=C_MUTED),
        )
        if console.width < 48:
            return identity
        crest = unsw_crest(compact=True)
        layout = Table.grid(padding=(0, 2), expand=False)
        layout.add_column(width=10, no_wrap=True)
        layout.add_column()
        layout.add_row(crest, identity)
        return layout

    def welcome(self) -> None:
        """Show the same header for interactive downloads and local study tools."""
        console.print()
        self._print(self._brand_header())
        console.print()
        self._print(Rule(style=C_BORDER))

        context = []
        if self.config.course_name:
            context.append(t("ui.context_course", course=self.config.course_name))
        if self.config.course_id:
            context.append(t("ui.context_id", course_id=self.config.course_id))
        context.append(t("ui.shortcut_hint"))
        self._print(Text("  ·  ".join(context), style=C_MUTED))
        console.print()

    _STATUS_MARKS: dict[str, tuple[str, str]] = {
        "✅": ("✓", C_SUCCESS),
        "❌": ("×", C_DANGER),
        "💥": ("×", C_DANGER),
        "⚠️": ("!", C_WARN),
        "🔑": ("◇", C_PRIMARY),
        "📌": ("◇", C_PRIMARY),
        "⏳": ("·", C_MUTED),
        "⏩": ("·", C_MUTED),
        "👋": ("·", C_MUTED),
        "📥": ("↓", C_PRIMARY),
        "😎": ("✓", C_SUCCESS),
        "✨": ("✓", C_SUCCESS),
    }

    def status(self, emoji: str, message: str) -> None:
        """Use small status marks; treat filenames and server messages literally."""
        mark, style = self._STATUS_MARKS.get(emoji, ("›", C_PRIMARY))
        self._print(Text.assemble((f"{mark}  ", f"bold {style}"), (message, "")))

    def prompt(self, message: str) -> str:
        """Render a shared input line without interpreting user text as markup."""
        console.print()
        self._print(Rule(style=C_BORDER))
        prompt = Text.assemble(
            (" " * self._indent + "› ", f"bold {C_PRIMARY}"),
            (message.rstrip() + " ", ""),
        )
        return console.input(prompt)

    def confirm(self, prompt: str, default: bool = True) -> bool:
        """Keep the existing Y/n defaults and accepted confirmation answers."""
        choices = "Y/n" if default else "y/N"
        try:
            answer = self.prompt(f"{prompt} [{choices}]").strip().lower()
        except EOFError:
            return False
        return default if not answer else answer in ("y", "yes")

    def create_progress(self) -> Progress:
        """Share one restrained progress style between scanning and downloading."""
        columns = [
            TextColumn(" " * self._indent),
            SpinnerColumn("dots", style=C_PRIMARY),
            TextColumn(
                "{task.description}",
                markup=False,
                table_column=Column(ratio=2, overflow="ellipsis", no_wrap=True),
            ),
            BarColumn(
                bar_width=None,
                style=C_BORDER,
                complete_style=C_PRIMARY,
                finished_style=C_SUCCESS,
                pulse_style=C_PRIMARY,
                table_column=Column(ratio=1, min_width=6),
            ),
            _CountsColumn(),
        ]
        return Progress(*columns, console=console, expand=True)

    def _settings_lines(self) -> list[str]:
        formats = list(dict.fromkeys("." + value.strip().lower().lstrip(".") for value in self.config.file_extensions if value.strip()))
        keywords = [value.strip() for value in self.config.file_keywords if value.strip()]
        browser = {"edge": "Microsoft Edge", "chrome": "Chrome", "firefox": "Firefox"}.get(self.config.browser, self.config.browser)
        return [
            t("cli.settings_output", path=Path(self.config.save_dir).expanduser().resolve()),
            t("cli.settings_jobs", count=self.config.max_workers),
            t("cli.settings_browser", browser=browser or t("cli.settings_auto_browser")),
            t("cli.settings_types", types=", ".join(formats) if formats else t("cli.settings_all_types")),
            t("cli.settings_keywords", keywords=", ".join(keywords) if keywords else t("cli.settings_any_name")),
        ]

    def show_settings(self) -> None:
        self._print(Text(t("cli.settings_title"), style="bold"))
        for line in self._settings_lines():
            self._print(Text(line, style=C_MUTED))

    def show_courses(self, courses: Sequence[CourseInfo], title: str) -> None:
        """An uncluttered course picker with a stable numeric selection column."""
        console.print()
        self._print(Text(title, style="bold"))
        table = self._table()
        table.add_column("#", justify="right", style=C_PRIMARY, min_width=2, no_wrap=True)
        table.add_column(t("table.course_name"), ratio=1, overflow="fold")
        table.add_column(t("table.course_id"), style=C_MUTED, no_wrap=True)
        for index, course in enumerate(courses, 1):
            table.add_row(str(index), Text(course.name), Text(course.id))
        self._print(table)

    @staticmethod
    def _table() -> Table:
        return Table(
            box=box.SIMPLE_HEAD,
            expand=True,
            show_edge=False,
            padding=(0, 1),
            collapse_padding=True,
            header_style=C_MUTED,
            border_style=C_BORDER,
        )

    @staticmethod
    def preview_details(item: Resource | Mapping[str, object]) -> tuple[str, str, str]:
        if isinstance(item, Mapping):
            name = str(item.get("name", ""))
            filename = str(item.get("path") or item.get("filename") or name)
            exists = bool(item.get("exists", False))
        else:
            name, filename, exists = item.name, item.filename or item.name, False
        file_type = PurePath(filename).suffix.lstrip(".").upper() or t("ui.file_type")
        return name, file_type, t("cli.preview_existing") if exists else t("ui.pending")

    def show_course_destination(self, course: str, directory: str) -> None:
        self.status("📌", t("cli.flow_course_folder", course=course, path=directory))

    def show_scan_results(self, items: Sequence[Resource | Mapping[str, object]]) -> None:
        """File names get the available width; optional columns disappear first."""
        if not items:
            return
        console.print()
        self._print(Text(t("ui.scan_title", count=len(items)), style="bold"))
        table = self._table()
        table.add_column("#", style=C_MUTED, min_width=2, justify="right", no_wrap=True)
        table.add_column(t("ui.col_filename"), ratio=1, overflow="fold")
        show_type = console.width >= 48
        show_status = console.width >= 64
        if show_type:
            table.add_column(t("ui.col_type"), style=C_PRIMARY, no_wrap=True)
        if show_status:
            table.add_column(t("ui.col_status"), style=C_MUTED, no_wrap=True)

        for index, item in enumerate(items[:20], 1):
            name, file_type, state = self.preview_details(item)
            row = [Text(str(index)), Text(name)]
            if show_type:
                row.append(Text(file_type))
            if show_status:
                row.append(Text(state))
            table.add_row(*row)
        self._print(table)
        if len(items) > 20:
            self._print(Text(t("ui.more_files", count=len(items) - 20), style=C_MUTED))

    def download_summary(self, new_count: int, total: int, failed: list[str], *,
                         skipped: int | None = None, unfinished: int = 0) -> None:
        """A single summary row replaces the nested statistics panels."""
        console.print()
        self._print(Rule(t("ui.report_title"), align="left", style=C_BORDER))
        if skipped is None:
            skipped = max(0, total - new_count - len(failed) - unfinished)
        stats = Text()
        values = [
            ("ui.card_total", total, "bold"),
            ("ui.card_new", new_count, f"bold {C_SUCCESS}"),
            ("ui.card_skipped", skipped, C_MUTED),
        ]
        if failed:
            values.append(("ui.card_failed", len(failed), f"bold {C_DANGER}"))
        if unfinished:
            values.append(("cli.summary_unfinished", unfinished, C_MUTED))
        for index, (key, count, style) in enumerate(values):
            if index:
                stats.append("  ·  ", C_MUTED)
            stats.append(f"{count} ", style)
            stats.append(t(key), C_MUTED)
        self._print(stats)
        if failed:
            console.print()
            self._print(Text(t("ui.failed_list_title"), style=f"bold {C_DANGER}"))
            for name in failed:
                self.status("❌", name)

    def result_banner(self, new_count: int) -> None:
        console.print()
        message = t("ui.up_to_date") if new_count == 0 else t("ui.added_files", count=new_count)
        self.status("✅", message)
        console.print()

    def dashboard(
        self,
        *,
        status: str | None = None,
        status_color: str = C_MUTED,
        course_count: int | None = None,
    ) -> None:
        """Reuse the startup identity and retain the terminal's scrollback."""
        self.welcome()
        self._print(Text.assemble(
            (f"●  {status or t('ui.dash_status_init')}", status_color),
            (f"  ·  {datetime.now():%Y-%m-%d %H:%M}", C_MUTED),
        ))
        if course_count is not None:
            self.status("📋", t("ui.dash_courses", count=course_count))

    def show_error(self, title: str, detail: str) -> None:
        console.print()
        self._print(Panel(
            Group(Text(title, style=f"bold {C_DANGER}"), Text(detail)),
            border_style=C_DANGER,
            box=box.ROUNDED,
            padding=(0, 1),
            expand=True,
        ))
