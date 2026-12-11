"""Offline terminal parity: exact preview, safe output roots and shared library."""
from __future__ import annotations

from copy import deepcopy
import os
from pathlib import Path
import subprocess
import sys
from typing import Any

import pytest
from rich.progress import Progress

from moodle_scraper import __main__ as workflow
from moodle_scraper.config import AppConfig
from moodle_scraper.http import FakeHttpClient, HttpResponse
from moodle_scraper.i18n import get_language, set_language, t
from moodle_scraper.library import LibraryService
from moodle_scraper.scanner import CourseInfo
from moodle_scraper.ui import RichUI
from pdf_fixtures import make_pdf_bytes

ROOT = "https://moodle.telt.unsw.edu.au/"


@pytest.fixture(autouse=True)
def english_messages():
    previous = get_language()
    set_language("en")
    yield
    set_language(previous)


class RecordingUI(RichUI):
    def __init__(self, config: AppConfig, answers: list[str] | None = None) -> None:
        super().__init__(config)
        self.answers = list(answers or [])
        self.messages: list[str] = []
        self.errors: list[tuple[str, str]] = []
        self.previews: list[list[dict[str, Any]]] = []
        self.prompts: list[str] = []
        self.summaries: list[tuple[int, int, list[str]]] = []
        self.settings: AppConfig | None = None
        self.summary_counts: list[tuple[int | None, int]] = []
        self.before_prompt = lambda: None

    def welcome(self) -> None:
        pass

    def status(self, emoji: str, message: str) -> None:
        self.messages.append(message)

    def prompt(self, message: str) -> str:
        self.before_prompt()
        self.prompts.append(message)
        if not self.answers:
            raise EOFError()
        return self.answers.pop(0)

    def show_scan_results(self, items) -> None:
        self.previews.append(list(items))

    def show_settings(self) -> None:
        self.settings = deepcopy(self.config)

    def show_error(self, title: str, detail: str) -> None:
        self.errors.append((title, detail))

    def create_progress(self) -> Progress:
        return Progress(disable=True, auto_refresh=False)

    def download_summary(self, new_count: int, total: int, failed: list[str], *,
                         skipped: int | None = None, unfinished: int = 0) -> None:
        self.summaries.append((new_count, total, list(failed)))
        self.summary_counts.append((skipped, unfinished))

    def result_banner(self, new_count: int) -> None:
        self.messages.append(t("ui.up_to_date") if not new_count else t("ui.added_files", count=new_count))


def seed(client: FakeHttpClient, identifier: str = "1", name: str = "Physics") -> tuple[CourseInfo, str]:
    url = ROOT + f"course/view.php?id={identifier}"
    resource = ROOT + f"mod/resource/view.php?id={identifier}1"
    client.add_response(url, HttpResponse(200,
        f'<h1 class="page-header-heading">{name}</h1><a href="{resource}">Lecture {identifier}</a>', url))
    client.add_stream(resource, [make_pdf_bytes(f"course-{identifier}")])
    return CourseInfo(identifier, name, url), resource


@pytest.mark.parametrize("accept", [False, True])
def test_partial_scan_reports_the_missing_page_without_losing_available_files(tmp_path: Path, accept: bool) -> None:
    client = FakeHttpClient()
    course, resource = seed(client)
    failed_page = ROOT + "mod/page/view.php?id=12"
    client.add_response(course.url, HttpResponse(200,
        f'<a href="{resource}">Lecture 1</a><a href="{failed_page}">Weekly notes</a>', course.url))
    client.add_response(failed_page, HttpResponse(503, "unavailable", failed_page))
    config = AppConfig(save_dir=str(tmp_path / "materials"), file_keywords=[])
    ui = RecordingUI(config, ["y" if accept else "n"])
    assert workflow._sync_courses(ui, client, [course], config) == (2 if accept else 0)
    assert len(ui.previews[0]) == 1
    assert any(failed_page in detail and "Weekly notes" in detail for _, detail in ui.errors)
    assert any(method == "STREAM" for method, _ in client.request_log) == accept
    assert not any("Added" in message or message == t("ui.up_to_date") for message in ui.messages)


def test_empty_partial_scan_does_not_claim_no_matching_materials(tmp_path: Path) -> None:
    client = FakeHttpClient()
    course, _resource = seed(client)
    failed_page = ROOT + "mod/page/view.php?id=12"
    client.add_response(course.url, HttpResponse(200, f'<a href="{failed_page}">Weekly notes</a>', course.url))
    client.add_response(failed_page, HttpResponse(503, "unavailable", failed_page))
    config = AppConfig(save_dir=str(tmp_path / "materials"), file_keywords=[])
    ui = RecordingUI(config)
    assert workflow._sync_courses(ui, client, [course], config, assume_yes=True) == 2
    assert t("flow.no_resources") not in ui.messages
    assert not ui.prompts and not ui.summaries


def test_preview_decline_downloads_nothing_and_honors_output_root(tmp_path: Path) -> None:
    client = FakeHttpClient()
    course, _resource = seed(client)
    config = AppConfig(save_dir=str(tmp_path / "chosen root"), file_keywords=[])
    ui = RecordingUI(config, ["n"])
    ui.before_prompt = lambda: pytest.fail("Preview must precede every stream") if any(method == "STREAM" for method, _ in client.request_log) else None
    assert workflow._sync_courses(ui, client, [course], config) == 0
    assert ui.previews[0][0]["path"] == str(tmp_path / "chosen root/Physics_1/Lecture 1.pdf")
    assert not any(method == "STREAM" for method, _ in client.request_log)
    assert not (tmp_path / "chosen root/Physics_1/Lecture 1.pdf").exists()
    assert config.save_dir == str(tmp_path / "chosen root")


def test_closed_input_never_approves_pending_downloads(tmp_path: Path) -> None:
    client = FakeHttpClient()
    course, _resource = seed(client)
    config = AppConfig(save_dir=str(tmp_path / "materials"), file_keywords=[])
    ui = RecordingUI(config)
    assert workflow._sync_courses(ui, client, [course], config) == 0
    assert ui.prompts and not any(method == "STREAM" for method, _ in client.request_log)


def test_output_roots_remain_independent_and_existing_files_skip_without_confirmation(tmp_path: Path) -> None:
    client = FakeHttpClient()
    course, resource = seed(client)
    for root in (tmp_path / "first", tmp_path / "second"):
        config = AppConfig(save_dir=str(root), file_keywords=[])
        ui = RecordingUI(config)
        assert workflow._sync_courses(ui, client, [course], config, assume_yes=True) == 0
        target = root / "Physics_1/Lecture 1.pdf"
        assert target.read_bytes() == make_pdf_bytes("course-1")
        index = LibraryService(root / ".downloader/library.json").get_index()
        assert [Path(item.path) for item in index.all_materials()] == [target]
        existing = RecordingUI(config)
        before = client.request_log.count(("STREAM", resource))
        assert workflow._sync_courses(existing, client, [course], config) == 0
        assert client.request_log.count(("STREAM", resource)) == before
        assert existing.previews[0][0]["exists"] and not existing.prompts
        assert existing.summaries == [(0, 1, [])]
        assert t("ui.up_to_date") in existing.messages


def test_cli_uses_type_and_filename_filter_together(tmp_path: Path) -> None:
    client = FakeHttpClient()
    course, resource = seed(client)
    html = '<a href="/mod/resource/view.php?id=11">Lecture 1</a><a href="/mod/resource/view.php?id=12">Lab manual</a><a href="/mod/resource/view.php?id=13">Lecture slides.pptx</a>'
    client.add_response(course.url, HttpResponse(200, html, course.url))
    config = AppConfig(save_dir=str(tmp_path / "materials"), file_keywords=["lecture"], file_extensions=[".pdf"])
    ui = RecordingUI(config, ["n"])
    assert workflow._sync_courses(ui, client, [course], config) == 0
    assert [item["name"] for item in ui.previews[0]] == ["Lecture 1.pdf"]
    assert not any(method == "STREAM" for method, _ in client.request_log)


def test_partial_failure_retries_three_times_keeps_course_order_and_cleans_parts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FailureClient(FakeHttpClient):
        def get_stream(self, url: str, *, timeout: int = 30, chunk_size: int = 8192):
            if url.endswith("id=21"):
                self.request_log.append(("STREAM", url))
                raise TimeoutError("Synthetic temporary network error")
            yield from super().get_stream(url, timeout=timeout, chunk_size=chunk_size)

    monkeypatch.setattr("moodle_scraper.downloader._RETRY_DELAYS", (0, 0))
    client = FailureClient()
    first, first_url = seed(client, "1", "Physics")
    second, second_url = seed(client, "2", "Mathematics")
    config = AppConfig(save_dir=str(tmp_path / "materials"), file_keywords=[], max_workers=2)
    ui = RecordingUI(config)
    assert workflow._sync_courses(ui, client, [first, second], config, assume_yes=True) == 2
    assert [url for method, url in client.request_log if method == "STREAM"] == [first_url, second_url, second_url, second_url]
    assert ui.summaries == [(1, 2, ["Lecture 2"])]
    assert not list((tmp_path / "materials").rglob("*.part"))
    assert t("cli.flow_retry_hint") in ui.messages


def test_show_config_is_read_only_and_preserves_the_original_configuration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    config = AppConfig(save_dir=str(tmp_path / "old"), max_workers=13, browser="edge",
                       file_extensions=[".zip"], file_keywords=["lecture"])
    before = deepcopy(config)
    ui = RecordingUI(config)
    monkeypatch.setattr(workflow, "AuthManager", lambda *args, **kwargs: pytest.fail("No authentication for config preview"))
    assert workflow.main_impl(config, ui=ui, show_config=True, workers=6, file_extensions=[".pdf", ".pptx"],
                              file_keywords=[], save_dir=str(tmp_path / "new"), browser="") == 0
    assert ui.settings.max_workers == 6 and ui.settings.browser == "" and ui.settings.file_keywords == []
    assert ui.settings.file_extensions == [".pdf", ".pptx"]
    assert config == before and not (tmp_path / "new").exists()


def test_local_index_uses_shared_library_and_does_not_authenticate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / "local materials"
    course = root / "Course"
    course.mkdir(parents=True)
    (course / "notes.md").write_text("Original lecture source", encoding="utf-8")
    config = AppConfig(course_id="invalid-but-unused", save_dir="unused")
    ui = RecordingUI(config)
    monkeypatch.setattr(workflow, "AuthManager", lambda *args, **kwargs: pytest.fail("Local indexing needs no login"))
    assert workflow.main_impl(config, ui=ui, study_root=str(root)) == 0
    assert (root / ".moodle-index.json").is_file()
    index = LibraryService(root / ".downloader/library.json").get_index()
    assert index.all_materials()[0].text == "Original lecture source"
    assert any("--library" in message for message in ui.messages)


@pytest.mark.parametrize("entry", ["source", "module"])
def test_source_and_module_entries_show_effective_config_without_side_effects(tmp_path: Path, entry: str) -> None:
    project = Path(__file__).resolve().parents[1]
    config = tmp_path / "profile.toml"
    config.write_text('[download]\nmax_workers = 13\n[filters]\nfile_extensions = [".zip"]\nfile_keywords = ["lecture"]\n[ui]\nlanguage = "en"\n', encoding="utf-8")
    before = config.read_bytes()
    arguments = [str(project / "main.py")] if entry == "source" else ["-m", "moodle_scraper"]
    output = tmp_path / "new output"
    result = subprocess.run([sys.executable, "-B", *arguments, "--config", str(config), "--show-config",
        "--output", str(output), "--jobs", "low", "--types", "pdf,ppt", "--all-names"], cwd=project,
        env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"), stdin=subprocess.DEVNULL, capture_output=True,
        text=True, encoding="utf-8", timeout=15)
    assert result.returncode == 0, result.stderr + result.stdout
    assert "Files at a time: 6" in result.stdout and "Any file name" in result.stdout
    assert ".pdf, .ppt, .pptx" in result.stdout
    assert config.read_bytes() == before and not output.exists()


@pytest.mark.parametrize(("state", "expected_exit"), [("cancelled", 130), ("failed", 2)])
def test_unfinished_task_never_counts_missing_files_as_existing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, state: str, expected_exit: int,
) -> None:
    from moodle_scraper.application import ApplicationService, TaskSnapshot

    client = FakeHttpClient()
    course, _resource = seed(client)
    config = AppConfig(save_dir=str(tmp_path / "materials"), file_keywords=[])
    ui = RecordingUI(config)

    def incomplete(self, scans, selections, cancel):
        return [TaskSnapshot("unfinished", course.id, course.name, scans[0].save_dir,
                             state, total=1, error="auth.session_expired" if state == "failed" else "")]

    monkeypatch.setattr(ApplicationService, "download_courses", incomplete)
    assert workflow._sync_courses(ui, client, [course], config, assume_yes=True) == expected_exit
    assert ui.summary_counts == [(0, 1)]
    assert not (tmp_path / "materials/Physics_1/Lecture 1.pdf").exists()


def test_terminal_summary_renders_unfinished_separately_from_existing(monkeypatch: pytest.MonkeyPatch) -> None:
    from io import StringIO
    from rich.console import Console
    import moodle_scraper.ui as renderers

    output = StringIO()
    monkeypatch.setattr(renderers, "console", Console(file=output, width=120, color_system=None))
    RichUI(AppConfig()).download_summary(1, 3, [], skipped=1, unfinished=1)
    text = output.getvalue()
    assert "1 unfinished" in text and "1 Existing" in text


def test_each_scan_stage_starts_with_fresh_progress_for_multiple_courses(tmp_path: Path) -> None:
    class ObservedProgress(Progress):
        def update(self, task_id, **kwargs):
            super().update(task_id, **kwargs)
            task = self._tasks[task_id]
            states.append((task.description, task.total, task.completed, task.finished))

    states = []
    client = FakeHttpClient()
    courses = [seed(client, "1", "Physics")[0], seed(client, "2", "Mathematics")[0]]
    config = AppConfig(save_dir=str(tmp_path / "materials"), file_keywords=[])
    ui = RecordingUI(config, ["n"])
    ui.create_progress = lambda: ObservedProgress(disable=True, auto_refresh=False)
    assert workflow._sync_courses(ui, client, courses, config) == 0
    second_loading = [item for item in states if "Mathematics" in item[0] and item[1] is None]
    assert second_loading and all(done == 0 and not finished for _label, _total, done, finished in second_loading)
    assert all("Downloading" not in label for label, *_rest in states)


def test_config_course_ids_deduplicate_after_trimming(tmp_path: Path) -> None:
    client = FakeHttpClient()
    _course, resource = seed(client)
    config = AppConfig(save_dir=str(tmp_path / "materials"), file_keywords=[])
    ui = RecordingUI(config)
    assert workflow._download_course_by_id(ui, client, "1, 1", config, assume_yes=True) == 0
    assert len(ui.previews) == 1
    assert client.request_log.count(("STREAM", resource)) == 1


@pytest.mark.parametrize(("action", "executable"), [("--library", "moodle-agent.exe"), ("--index", "moodle-dl.exe")])
def test_portable_recovery_command_uses_sibling_executable_without_python(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, action: str, executable: str,
) -> None:
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "platform", "win32")
    directory = tmp_path / "App's portable folder"
    monkeypatch.setattr(sys, "executable", str(directory / "moodle-dl.exe"))
    library = tmp_path / "Course's materials/library.json"
    command = workflow._local_command(action, library)
    assert command.startswith("& '") and executable in command and action in command
    assert "App''s portable folder" in command and "Course''s materials" in command
    assert "python" not in command and "moodle_scraper.mcp_server" not in command


def test_source_agent_command_uses_current_python_and_absolute_launcher(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import shlex

    monkeypatch.setattr(sys, "frozen", False, raising=False)
    monkeypatch.setattr(sys, "platform", "linux")
    manifest = tmp_path / "library folder/library.json"
    arguments = shlex.split(workflow._local_command("--library", manifest))
    assert arguments == [sys.executable, str(Path(workflow.__file__).with_name("mcp_entry.py")), "--library", str(manifest)]



def test_tui_folder_edit_overrides_initial_output_before_workflow_snapshot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    import moodle_scraper.tui as terminal

    initial = tmp_path / "from-output-option"
    chosen = tmp_path / "chosen-on-startup"
    seen = []

    def run_tui(config, runner):
        assert config.save_dir == str(initial)
        ui = RichUI(deepcopy(config))
        ui.config.save_dir = str(chosen)
        return runner(ui)

    def main_impl(config, **options):
        seen.append((config.save_dir, options["save_dir"]))
        return 0

    monkeypatch.setattr(terminal, "run_tui", run_tui)
    monkeypatch.setattr(workflow, "main_impl", main_impl)
    previous = deepcopy(workflow.global_config)
    with pytest.raises(SystemExit) as exited:
        workflow.main(save_dir=str(initial), tui=True)
    assert exited.value.code == 0 and seen == [(str(chosen), None)]
    assert workflow.global_config == previous
    assert not chosen.exists() and not initial.exists()
