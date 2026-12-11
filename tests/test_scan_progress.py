"""Real scan counters and cancellation, using synthetic HTTP and local files only."""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from threading import Event
from unittest.mock import Mock
from urllib.parse import urljoin

import pytest

from moodle_scraper.application import ApplicationCancelled, ApplicationService
from moodle_scraper.auth import AuthError
from moodle_scraper.config import AppConfig
from moodle_scraper.events import TaskEvent
from moodle_scraper.http import FakeHttpClient, HttpDownloadTarget, HttpResponse, HttpSessionExpired
from moodle_scraper.scanner import CourseInfo, Scanner


ROOT = "https://moodle.telt.unsw.edu.au/"


class ScanHttp(FakeHttpClient):
    """Record metadata without issuing requests or downloading document bodies."""

    def __init__(self) -> None:
        super().__init__()
        self.metadata: list[str] = []
        self.metadata_errors: dict[str, Exception] = {}
        self.page_errors: dict[str, Exception] = {}

    def get(self, url: str, *, timeout: int = 30) -> HttpResponse:
        target = urljoin(ROOT, url)
        if target in self.page_errors:
            self.request_log.append(("GET", target))
            raise self.page_errors[target]
        return super().get(target, timeout=timeout)

    def resolve_resource(self, url: str, *, timeout: int = 30) -> HttpDownloadTarget:
        self.metadata.append(url)
        if url in self.metadata_errors:
            raise self.metadata_errors[url]
        return HttpDownloadTarget(url, filename="resolved.pdf", content_type="application/pdf")


def course(identifier: str = "1") -> CourseInfo:
    return CourseInfo(identifier, f"原名 Course {identifier}", f"{ROOT}course/view.php?id={identifier}")


def seed(client: ScanHttp, selected: CourseInfo) -> None:
    """Two direct resources, two child pages, and duplicate absolute links."""
    html = f'''<a href="/mod/resource/view.php?id={selected.id}1">Lecture 1</a>
      <a href="{ROOT}mod/resource/view.php?id={selected.id}1">Duplicate lecture</a>
      <a href="/mod/resource/view.php?id={selected.id}2">Lecture 2</a>
      <a href="/mod/page/view.php?id={selected.id}1">Page 1</a>
      <a href="{ROOT}mod/page/view.php?id={selected.id}1">Duplicate page</a>
      <a href="/mod/page/view.php?id={selected.id}2">Page 2</a>'''
    client.add_response(selected.url, HttpResponse(200, html, selected.url))
    for number in (1, 2):
        url = f"{ROOT}mod/page/view.php?id={selected.id}{number}"
        html = f'<a href="{ROOT}pluginfile.php/{selected.id}/{number}/notes_{number}.pdf">Notes</a>'
        if number == 2:
            html += f'<a href="{ROOT}pluginfile.php/{selected.id}/1/notes_1.pdf">Duplicate notes</a>'
        client.add_response(url, HttpResponse(200, html, url))


def service_for(tmp_path: Path, client: ScanHttp, events: list[TaskEvent]) -> ApplicationService:
    config = AppConfig(save_dir=str(tmp_path / "materials"), file_keywords=[], file_extensions=[])
    return ApplicationService(config, tmp_path / "state", on_event=events.append, client=client)


def progress(events: list[TaskEvent], stage: str) -> list[tuple[int, int]]:
    return [(event.completed, event.total) for event in events if event.kind == "scan_progress" and event.state == stage]


def test_scanner_reports_stable_totals_after_discovery_and_before_each_metadata_request() -> None:
    client = ScanHttp()
    selected = course()
    seed(client, selected)
    events: list[TaskEvent] = []

    def observe(event: TaskEvent) -> None:
        events.append(event)
        if event.state == "loading":
            assert client.request_log == [] and event.params["indeterminate"] is True
        elif event.state == "subpages":
            assert client.metadata == [], "Metadata must wait until all child pages are read"
        elif event.state == "metadata":
            assert len([url for method, url in client.request_log if method == "GET"]) == 3
            assert len(client.metadata) == event.completed

    resources = Scanner(client).scan_course(selected.id, on_progress=observe)

    assert len(resources) == 4
    assert progress(events, "loading") == [(0, 0)]
    assert progress(events, "subpages") == [(0, 2), (1, 2), (2, 2)]
    assert progress(events, "metadata") == [(number, 4) for number in range(5)]
    assert all(event.course_id == selected.id for event in events)
    assert all(event.params["indeterminate"] is False for event in events if event.state != "loading")
    assert len(client.metadata) == len(set(client.metadata)) == 4
    assert not any(method == "STREAM" for method, _ in client.request_log)


def test_empty_course_has_known_zero_counts_without_fake_totals(tmp_path: Path) -> None:
    client = ScanHttp()
    selected = course()
    client.add_response(selected.url, HttpResponse(200, "<html></html>", selected.url))
    events: list[TaskEvent] = []

    scans = service_for(tmp_path, client, events).scan_courses([selected], Event())

    assert not scans[0].error and scans[0].resources == []
    assert [event.state for event in events if event.kind == "scan_progress"] == ["loading", "subpages", "metadata", "local_files"]
    for stage in ("subpages", "metadata", "local_files"):
        assert progress(events, stage) == [(0, 0)]
    assert client.metadata == []


def test_ordinary_child_page_failure_counts_as_processed_and_keeps_other_resources() -> None:
    client = ScanHttp()
    selected = course()
    seed(client, selected)
    client.page_errors[f"{ROOT}mod/page/view.php?id=12"] = RuntimeError("synthetic offline page")
    events: list[TaskEvent] = []

    resources = Scanner(client).scan_course(selected.id, on_progress=events.append)

    assert len(resources) == 3
    assert progress(events, "subpages") == [(0, 2), (1, 2), (2, 2)]
    assert progress(events, "metadata") == [(number, 3) for number in range(4)]


@pytest.mark.parametrize("where", ["course", "subpage", "metadata"])
def test_authentication_failure_is_preserved_and_never_completes_later_stages(tmp_path: Path, where: str) -> None:
    client = ScanHttp()
    selected = course()
    seed(client, selected)
    failure = HttpSessionExpired("auth.session_expired")
    if where == "course":
        client.page_errors[selected.url] = failure
    elif where == "subpage":
        client.page_errors[f"{ROOT}mod/page/view.php?id=11"] = failure
    else:
        client.metadata_errors[f"{ROOT}mod/resource/view.php?id=11"] = failure
    events: list[TaskEvent] = []
    service = service_for(tmp_path, client, events)

    scans = service.scan_courses([selected], Event())

    assert scans[0].error == "auth.session_expired"
    assert service.client is None and next(iter(service.scan_snapshots.values())).state == "failed"
    assert any(event.key == "auth.session_expired" for event in events)
    assert progress(events, "local_files") == []
    if where in {"course", "subpage"}:
        assert progress(events, "metadata") == []
    else:
        assert progress(events, "metadata") == [(0, 4)]


@pytest.mark.parametrize("stage", ["loading", "subpages", "metadata"])
def test_scanner_checks_cancellation_immediately_after_progress(stage: str) -> None:
    client = ScanHttp()
    selected = course()
    seed(client, selected)
    cancel = Event()
    events: list[TaskEvent] = []

    def check_cancelled() -> None:
        if cancel.is_set():
            raise ApplicationCancelled()

    def observe(event: TaskEvent) -> None:
        events.append(event)
        if event.state == stage and event.completed == (0 if stage == "loading" else 1):
            cancel.set()

    with pytest.raises(ApplicationCancelled):
        Scanner(client).scan_course(selected.id, on_progress=observe, check_cancelled=check_cancelled)

    assert events[-1].state == stage
    if stage == "loading":
        assert client.request_log == [] and client.metadata == []
    elif stage == "subpages":
        assert len(client.request_log) == 2 and client.metadata == []
    else:
        assert len(client.metadata) == 1


def test_application_preserves_sequential_courses_and_original_names_in_all_stages(tmp_path: Path) -> None:
    client = ScanHttp()
    selected = [course("1"), course("2")]
    for item in selected:
        seed(client, item)
    events: list[TaskEvent] = []

    scans = service_for(tmp_path, client, events).scan_courses(selected, Event())

    assert all(not scan.error for scan in scans)
    course_progress = [event for event in events if event.kind == "scan_progress"]
    assert [event.course_id for event in course_progress] == sorted(event.course_id for event in course_progress)
    for index, item in enumerate(selected, 1):
        rows = [event for event in course_progress if event.course_id == item.id]
        assert {event.state for event in rows} == {"loading", "subpages", "metadata", "local_files"}
        assert all(event.name == item.name and event.task_id and event.task_id != item.id for event in rows)
        assert len({event.task_id for event in rows}) == 1
        assert all(event.params["course_index"] == index and event.params["course_total"] == 2 for event in rows)
        assert progress(rows, "local_files") == [(number, 4) for number in range(5)]
        metadata_done = [event for event in rows if event.state == "metadata" and event.completed]
        assert metadata_done[0].params["resource_name"] == "Lecture 1"


def test_local_file_stage_counts_only_filtered_files_and_checks_after_each_real_validation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = ScanHttp()
    selected = course()
    seed(client, selected)
    events: list[TaskEvent] = []
    checked: list[str] = []
    service = service_for(tmp_path, client, events)
    service.config.file_keywords = ["Lecture"]

    def validate(path: str) -> bool:
        checked.append(path)
        return len(checked) == 1

    def observe(event: TaskEvent) -> None:
        events.append(event)
        if event.kind == "scan_progress" and event.state == "local_files":
            assert event.completed == len(checked)
            assert event.total == 2

    monkeypatch.setattr("moodle_scraper.application.is_valid_download", validate)
    service.on_event = observe

    scans = service.scan_courses([selected], Event())

    assert progress(events, "metadata")[-1] == (4, 4)
    assert progress(events, "local_files") == [(0, 2), (1, 2), (2, 2)]
    assert [item.exists for item in scans[0].resources] == [True, False]
    assert [item.selected for item in scans[0].resources] == [False, True]
    assert len(checked) == 2


@pytest.mark.parametrize("cancel_at", [0, 1])
def test_cancel_during_local_file_stage_stops_further_checks_and_remaining_courses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cancel_at: int,
) -> None:
    client = ScanHttp()
    selected = [course("1"), course("2")]
    for item in selected:
        seed(client, item)
    events: list[TaskEvent] = []
    cancel = Event()
    service = service_for(tmp_path, client, events)
    validate = Mock(return_value=False)
    monkeypatch.setattr("moodle_scraper.application.is_valid_download", validate)

    def observe(event: TaskEvent) -> None:
        events.append(event)
        if event.kind == "scan_progress" and event.state == "local_files" and event.completed == cancel_at:
            cancel.set()

    service.on_event = observe

    scans = service.scan_courses(selected, cancel)

    assert all(scan.error == "gui.runtime.cancelled" for scan in scans)
    assert validate.call_count == cancel_at
    assert progress(events, "local_files") == [(number, 4) for number in range(cancel_at + 1)]
    assert not any(event.course_id == "2" and event.kind == "scan_progress" for event in events)
    assert not any(url == selected[1].url for _, url in client.request_log)
    assert all(snapshot.state == "cancelled" for snapshot in service.scan_snapshots.values())


def test_scanner_progress_is_optional_and_keeps_existing_resource_selection() -> None:
    client = ScanHttp()
    selected = course()
    seed(client, selected)

    resources = Scanner(client).scan_course(selected.id, extensions=[".txt"])

    assert [resource.name for resource in resources] == ["Lecture 1", "Lecture 2"]
