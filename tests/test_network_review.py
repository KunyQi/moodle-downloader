"""Offline checks for configured timeouts and homepage Moodle attachments."""
from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from moodle_scraper.downloader import Downloader
from moodle_scraper.events import TaskEvent
from moodle_scraper.http import FakeHttpClient, HttpDownloadTarget, HttpResponse, HttpSessionExpired
from moodle_scraper.scanner import Resource, ScanError, Scanner
from pdf_fixtures import make_pdf_bytes


ROOT = "https://moodle.telt.unsw.edu.au/"
COURSE = ROOT + "course/view.php?id=1"
PAGE = ROOT + "mod/page/view.php?id=2"
ATTACHMENT = ROOT + "pluginfile.php/123/Week%201%20%E8%AF%BE%E4%BB%B6%3F.PDF?forcedownload=1"


class TimeoutClient(FakeHttpClient):
    def __init__(self) -> None:
        super().__init__()
        self.timeouts: list[tuple[str, int]] = []

    def get(self, url: str, *, timeout: int = 30) -> HttpResponse:
        self.timeouts.append(("GET", timeout))
        return super().get(url, timeout=timeout)

    def resolve_resource(self, url: str, *, timeout: int = 30) -> HttpDownloadTarget:
        self.timeouts.append(("METADATA", timeout))
        return HttpDownloadTarget(url, "notes.pdf", "application/pdf")

    def get_stream(self, url: str, *, timeout: int = 30, chunk_size: int = 8192) -> Iterator[bytes]:
        self.timeouts.append(("STREAM", timeout))
        yield from super().get_stream(url, timeout=timeout, chunk_size=chunk_size)


@pytest.mark.parametrize("timeout", [None, 7])
def test_every_scanner_and_downloader_request_uses_the_constructor_timeout(tmp_path: Path, timeout: int | None) -> None:
    client = TimeoutClient()
    client.add_response(COURSE, HttpResponse(200,
        '<h1>Physics</h1><a href="/mod/page/view.php?id=2">Files</a>', COURSE))
    client.add_response(PAGE, HttpResponse(200,
        '<a href="/pluginfile.php/123/notes.pdf">Notes</a>', PAGE))
    client.add_response(ROOT + "my/", HttpResponse(200, '<a href="/course/view.php?id=1">Physics</a>', ROOT + "my/"))
    client.add_stream(ROOT + "pluginfile.php/123/notes.pdf", [make_pdf_bytes("offline")])
    options = {} if timeout is None else {"request_timeout": timeout}
    scanner = Scanner(client, **options)
    assert scanner.fetch_course_name("1") == "Physics"
    assert scanner.list_courses()[0].id == "1"
    assert scanner.discover_courses(1, 1)[0].id == "1"
    resources = scanner.scan_course("1")
    assert Downloader(client, save_dir=str(tmp_path), **options).download_all(resources).new_count == 1
    assert {kind for kind, _value in client.timeouts} == {"GET", "METADATA", "STREAM"}
    assert {value for _kind, value in client.timeouts} == {30 if timeout is None else timeout}


def test_homepage_attachment_is_decoded_and_deduplicated_across_pages() -> None:
    client = FakeHttpClient()
    client.add_response(COURSE, HttpResponse(200,
        f'<a href="{ATTACHMENT}#page=1">Label text</a>'
        f'<a href="{ATTACHMENT}#page=2">Duplicate</a>'
        '<a href="/mod/page/view.php?id=2">More files</a>', COURSE))
    client.add_response(PAGE, HttpResponse(200, f'<a href="{ATTACHMENT}">Again</a>', PAGE))
    resources = Scanner(client).scan_course("1")
    assert resources == [Resource("Week 1 课件?", ATTACHMENT, "Week 1 课件?.PDF")]
    assert all(method != "STREAM" for method, _url in client.request_log)


@pytest.mark.parametrize("filters, expected", [
    ({}, ["lecture", "slides", "readme.txt"]),
    ({"keywords": ["LECTURE"]}, ["lecture"]),
    ({"extensions": [".pdf"]}, ["lecture"]),
    ({"keywords": ["lecture"], "extensions": [".pptx"]}, ["lecture", "slides"]),
])
def test_homepage_attachments_apply_the_same_filters_as_subpages(filters: dict[str, list[str]], expected: list[str]) -> None:
    client = FakeHttpClient()
    html = "".join(f'<a href="/pluginfile.php/123/{name}">{name}</a>'
                   for name in ("lecture.pdf", "slides.pptx", "readme.txt"))
    client.add_response(COURSE, HttpResponse(200, html, COURSE))
    assert [resource.name for resource in Scanner(client).scan_course("1", **filters)] == expected


@pytest.mark.parametrize("status", [400, 403, 404, 429, 503])
@pytest.mark.parametrize("location", ["home", "subpage"])
def test_http_errors_are_not_silently_treated_as_empty_pages(status: int, location: str) -> None:
    client = FakeHttpClient()
    warnings: list[TaskEvent] = []
    failed_url = COURSE if location == "home" else PAGE
    if location == "subpage":
        client.add_response(COURSE, HttpResponse(200,
            '<a href="/pluginfile.php/123/notes.pdf">Notes</a>'
            '<a href="/mod/page/view.php?id=2">Examples</a>', COURSE))
    client.add_response(failed_url, HttpResponse(status, "<h1>Unavailable</h1>", failed_url))
    if location == "home":
        with pytest.raises(ScanError, match=f"HTTP {status}"):
            Scanner(client).scan_course("1", on_warning=warnings.append)
        assert warnings == []
    else:
        resources = Scanner(client).scan_course("1", on_warning=warnings.append)
        assert [resource.filename for resource in resources] == ["notes.pdf"]
        assert len(warnings) == 1
        assert warnings[0].resource_url == PAGE
        assert warnings[0].key == "scanner.subpage_failed"
        assert f"HTTP {status}" in warnings[0].error


@pytest.mark.parametrize(("status", "html"), [
    (401, ""),
    (403, '<form id="login"><input name="logintoken"></form>'),
])
@pytest.mark.parametrize("location", ["home", "subpage"])
def test_http_auth_failures_raise_and_never_become_scan_warnings(status: int, html: str, location: str) -> None:
    client = FakeHttpClient()
    warnings: list[TaskEvent] = []
    failed_url = COURSE if location == "home" else PAGE
    if location == "subpage":
        client.add_response(COURSE, HttpResponse(200, '<a href="/mod/page/view.php?id=2">Examples</a>', COURSE))
    client.add_response(failed_url, HttpResponse(status, html, failed_url))
    with pytest.raises(HttpSessionExpired):
        Scanner(client).scan_course("1", on_warning=warnings.append)
    assert warnings == []
