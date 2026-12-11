"""Partial scans retain usable files and expose every failed source without networking."""
from __future__ import annotations

from collections.abc import Callable

import pytest

from moodle_scraper.events import TaskEvent
from moodle_scraper.http import FakeHttpClient, HttpDownloadTarget, HttpResponse, HttpSessionExpired
from moodle_scraper.scanner import Resource, Scanner

ROOT = "https://moodle.telt.unsw.edu.au/"
COURSE = ROOT + "course/view.php?id=1"
DIRECT = ROOT + "mod/resource/view.php?id=11"
PAGE = ROOT + "mod/page/view.php?id=12"
PAGE_TWO = ROOT + "mod/page/view.php?id=13"


class PartialClient(FakeHttpClient):
    def __init__(self) -> None:
        super().__init__()
        self.page_failures: dict[str, Exception] = {}
        self.metadata_failures: dict[str, Exception] = {}
        self.after_failure: Callable[[], None] = lambda: None
        self.add_response(COURSE, HttpResponse(200,
            '<a href="/mod/resource/view.php?id=11">Lecture notes</a>'
            '<a href="/mod/page/view.php?id=12">Week 1 slides</a>'
            '<a href="/mod/page/view.php?id=13">Week 2 slides</a>', COURSE))
        self.add_response(PAGE, HttpResponse(200, '<a href="/pluginfile.php/1/slides.pdf">slides</a>', PAGE))
        self.add_response(PAGE_TWO, HttpResponse(200, '<a href="/pluginfile.php/2/examples.pdf">examples</a>', PAGE_TWO))

    def get(self, url: str, *, timeout: int = 30) -> HttpResponse:
        if url in self.page_failures:
            self.request_log.append(("GET", url))
            self.after_failure()
            raise self.page_failures[url]
        return super().get(url, timeout=timeout)

    def resolve_resource(self, url: str, *, timeout: int = 30) -> HttpDownloadTarget:
        if url in self.metadata_failures:
            self.after_failure()
            raise self.metadata_failures[url]
        return HttpDownloadTarget(url, "resolved.pdf", "application/pdf")


def test_child_failure_preserves_other_files_and_exposes_source_details() -> None:
    client = PartialClient()
    client.page_failures[PAGE] = TimeoutError("synthetic child timeout")
    warnings: list[TaskEvent] = []
    progress: list[TaskEvent] = []
    resources = Scanner(client).scan_course("1", on_warning=warnings.append, on_progress=progress.append)
    assert [item.name for item in resources] == ["Lecture notes", "examples"]
    assert len(warnings) == 1
    event = warnings[0]
    assert (event.kind, event.state, event.key, event.course_id) == ("scan_warning", "failed", "scanner.subpage_failed", "1")
    assert (event.resource_url, event.name, event.error) == (PAGE, "Week 1 slides", "synthetic child timeout")
    assert event.params == {"name": "Week 1 slides", "url": PAGE}
    assert [(item.completed, item.total) for item in progress if item.state == "subpages"][-1] == (2, 2)
    assert not any(method == "STREAM" for method, _url in client.request_log)


def test_each_failed_page_is_reported_and_legacy_list_return_remains_supported() -> None:
    client = PartialClient()
    client.page_failures = {PAGE: TimeoutError("first"), PAGE_TWO: OSError("second")}
    warnings: list[TaskEvent] = []
    resources = Scanner(client).scan_course("1", on_warning=warnings.append)
    assert [item.name for item in resources] == ["Lecture notes"]
    assert [event.resource_url for event in warnings] == [PAGE, PAGE_TWO]
    assert [event.name for event in warnings] == ["Week 1 slides", "Week 2 slides"]
    assert Scanner(client).scan_course("1") == resources


def test_metadata_failure_keeps_resource_identity_and_reports_a_retryable_source() -> None:
    client = PartialClient()
    client.metadata_failures[DIRECT] = TimeoutError("synthetic metadata timeout")
    warnings: list[TaskEvent] = []
    resources = Scanner(client).scan_course("1", on_warning=warnings.append)
    assert resources[0] == Resource("Lecture notes", DIRECT)
    assert len(resources) == 3 and len(warnings) == 1
    event = warnings[0]
    assert (event.kind, event.key, event.course_id, event.resource_url) == ("scan_warning", "scanner.metadata_failed", "1", DIRECT)
    assert event.params == {"name": "Lecture notes", "url": DIRECT}
    assert event.error == "synthetic metadata timeout"


@pytest.mark.parametrize("where", ["page", "metadata"])
def test_auth_failures_still_raise_without_becoming_partial_scan_warnings(where: str) -> None:
    client = PartialClient()
    if where == "page":
        client.page_failures[PAGE] = HttpSessionExpired("auth.session_expired")
    else:
        client.metadata_failures[DIRECT] = HttpSessionExpired("auth.session_expired")
    warnings: list[TaskEvent] = []
    with pytest.raises(HttpSessionExpired):
        Scanner(client).scan_course("1", on_warning=warnings.append)
    assert warnings == []


@pytest.mark.parametrize("where", ["page", "metadata"])
def test_cancellation_after_request_failure_precedes_warning_delivery(where: str) -> None:
    client = PartialClient()
    cancelled = []
    client.after_failure = lambda: cancelled.append(True)
    if where == "page":
        client.page_failures[PAGE] = TimeoutError("timed out while cancelling")
    else:
        client.metadata_failures[DIRECT] = TimeoutError("timed out while cancelling")
    warnings: list[TaskEvent] = []

    def check() -> None:
        if cancelled:
            raise KeyboardInterrupt()

    with pytest.raises(KeyboardInterrupt):
        Scanner(client).scan_course("1", check_cancelled=check, on_warning=warnings.append)
    assert warnings == []


def test_warning_consumer_errors_are_not_silently_swallowed() -> None:
    client = PartialClient()
    client.page_failures[PAGE] = TimeoutError("source error")

    def broken(_event: TaskEvent) -> None:
        raise RuntimeError("warning consumer failure")

    with pytest.raises(RuntimeError, match="warning consumer failure"):
        Scanner(client).scan_course("1", on_warning=broken)
