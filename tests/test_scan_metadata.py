"""Optional file metadata preserves stable resource IDs and true file types."""
from __future__ import annotations

from dataclasses import dataclass

import pytest

from moodle_scraper.http import FakeHttpClient, HttpResponse, HttpSessionExpired
from moodle_scraper.scanner import Resource, Scanner


ROOT = "https://moodle.telt.unsw.edu.au"
COURSE = ROOT + "/course/view.php?id=101582"
RESOURCE = "/mod/resource/view.php?id=1"


@dataclass
class Target:
    url: str
    filename: str = ""
    content_type: str = ""


class MetadataClient(FakeHttpClient):
    def __init__(self, target: Target | Exception) -> None:
        super().__init__()
        self.target = target
        self.metadata_calls: list[str] = []
        self.add_response(COURSE, HttpResponse(200, f'<a href="{RESOURCE}">Circuit lecture</a>', COURSE))

    def resolve_resource(self, url: str, *, timeout: int = 30) -> Target:
        self.metadata_calls.append(url)
        if isinstance(self.target, Exception):
            raise self.target
        return self.target


@pytest.mark.parametrize("target,filename", [
    (Target(ROOT + "/pluginfile.php/1/Lecture.pdf", "real-slides.pptx"), "real-slides.pptx"),
    (Target(ROOT + "/pluginfile.php/1/LTSpice%20guidance.avi"), "LTSpice guidance.avi"),
    (Target(ROOT + RESOURCE, content_type="application/vnd.openxmlformats-officedocument.presentationml.presentation"), "Circuit lecture.pptx"),
    (Target(ROOT + RESOURCE, filename="Circuit lecture", content_type="application/pdf; charset=binary"), "Circuit lecture.pdf"),
])
def test_metadata_preserves_resource_identity_and_real_file_extension(target: Target, filename: str) -> None:
    client = MetadataClient(target)
    resources = Scanner(client).scan_course("101582")
    assert resources == [Resource("Circuit lecture", ROOT + RESOURCE, filename)]
    assert client.metadata_calls == [ROOT + RESOURCE]
    assert client.request_log == [("GET", COURSE)]


def test_legacy_client_needs_no_metadata_method_or_extra_get() -> None:
    client = FakeHttpClient()
    client.add_response(COURSE, HttpResponse(200, f'<a href="{RESOURCE}">Circuit lecture</a>', COURSE))
    assert Scanner(client).scan_course("101582") == [Resource("Circuit lecture", ROOT + RESOURCE)]
    assert client.request_log == [("GET", COURSE)]


def test_metadata_network_failure_preserves_resource_for_download_retry() -> None:
    client = MetadataClient(TimeoutError("Temporary metadata failure"))
    assert Scanner(client).scan_course("101582") == [Resource("Circuit lecture", ROOT + RESOURCE)]


def test_metadata_authentication_failure_is_not_silently_ignored() -> None:
    client = MetadataClient(HttpSessionExpired("auth.session_expired"))
    with pytest.raises(HttpSessionExpired):
        Scanner(client).scan_course("101582")


def test_nested_resource_keeps_the_filename_extension_after_display_name_cleanup() -> None:
    client = FakeHttpClient()
    page = ROOT + "/mod/page/view.php?id=99"
    file_url = ROOT + "/pluginfile.php/1/Week%201.pptx"
    client.add_response(COURSE, HttpResponse(200, f'<a href="{page}">Slides</a>', COURSE))
    client.add_response(page, HttpResponse(200, f'<a href="{file_url}">Download</a>', page))
    assert Scanner(client).scan_course("101582") == [Resource("Week 1", file_url, "Week 1.pptx")]


def test_subpage_authentication_failure_is_not_swallowed() -> None:
    class ExpiredClient(FakeHttpClient):
        def get(self, url: str, *, timeout: int = 30) -> HttpResponse:
            if "/mod/page/" in url:
                raise HttpSessionExpired("auth.session_expired")
            return super().get(url, timeout=timeout)

    client = ExpiredClient()
    client.add_response(COURSE, HttpResponse(200, '<a href="/mod/page/view.php?id=99">Slides</a>', COURSE))
    with pytest.raises(HttpSessionExpired):
        Scanner(client).scan_course("101582")
