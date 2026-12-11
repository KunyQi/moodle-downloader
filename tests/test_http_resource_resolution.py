"""Resource wrappers must resolve to file bytes rather than masquerade as PDFs."""
from __future__ import annotations

from collections.abc import Iterable
from unittest.mock import MagicMock

import pytest

from moodle_scraper.http import (
    HttpDownloadError,
    HttpSessionExpired,
    RequestsHttpClient,
    resource_download_url,
)


ROOT = "https://moodle.telt.unsw.edu.au"
RESOURCE = ROOT + "/mod/resource/view.php?id=1"
FILE = ROOT + "/pluginfile.php/123/mod_resource/content/4/lecture.pdf"


def response(
    url: str, chunks: Iterable[bytes], *, mime: str = "", disposition: str = "",
) -> MagicMock:
    result = MagicMock()
    result.url = url
    result.status_code = 200
    result.headers = {"Content-Type": mime, "Content-Disposition": disposition}
    result.__enter__.return_value = result
    result.iter_content.return_value = iter(chunks)
    return result


def client_for(*responses: MagicMock) -> RequestsHttpClient:
    client = RequestsHttpClient()
    client._session.get = MagicMock(side_effect=responses)
    return client


@pytest.mark.parametrize("markup", [
    '<div class="resourceworkaround"><a href="/pluginfile.php/123/mod_resource/content/4/lecture.pdf">Download</a></div>',
    '<div class="resourcecontent"><object data="/pluginfile.php/123/mod_resource/content/4/lecture.pdf"></object></div>',
    '<object id="resourceobject" data="/pluginfile.php/123/mod_resource/content/4/lecture.pdf"></object>',
    '<div class="resourcecontent"><iframe src="/pluginfile.php/123/mod_resource/content/4/lecture.pdf"></iframe></div>',
    '<div class="resourcecontent"><embed src="/pluginfile.php/123/mod_resource/content/4/lecture.pdf"></div>',
    '<object id="resourceobject"><param name="src" value="/pluginfile.php/123/mod_resource/content/4/lecture.pdf"></object>',
])
def test_moodle_wrapper_streams_the_resolved_file_and_closes_both_responses(markup: str) -> None:
    page = response(RESOURCE, [b"<!DOCTYPE html>", markup.encode()], mime="text/html; charset=utf-8")
    file = response(FILE, [b"%PDF-material", b"\n%%EOF"], mime="application/pdf")
    client = client_for(page, file)
    assert list(client.get_stream(RESOURCE)) == [b"%PDF-material", b"\n%%EOF"]
    assert [call.args[0] for call in client._session.get.call_args_list] == [RESOURCE, FILE]
    page.__exit__.assert_called_once()
    file.__exit__.assert_called_once()


def test_missing_html_header_and_fragmented_markup_still_cannot_be_saved_as_a_file() -> None:
    page = response(RESOURCE, [b"\xef\xbb\xbf ", b"<", b"!DOCTYPE html><html><body>Unavailable</body></html>"])
    client = client_for(page)
    with pytest.raises(HttpDownloadError) as caught:
        list(client.get_stream(RESOURCE))
    assert caught.value.key == "downloader.invalid_response"
    page.__exit__.assert_called_once()


def test_same_url_login_html_is_a_session_failure() -> None:
    page = response(RESOURCE, [b'<html><form id="login"><input type="password"></form></html>'], mime="text/html")
    client = client_for(page)
    with pytest.raises(HttpSessionExpired):
        list(client.get_stream(RESOURCE))
    page.__exit__.assert_called_once()


@pytest.mark.parametrize("target", [
    "https://other.example/file.pdf",
    "http://moodle.telt.unsw.edu.au/file.pdf",
    "https://attacker@moodle.telt.unsw.edu.au/file.pdf",
    "javascript:alert(1)",
    "//other.example/file.pdf",
    "https://[broken",
])
def test_wrapper_does_not_follow_untrusted_targets(target: str) -> None:
    markup = f'<div class="resourceworkaround"><a href="{target}">Download</a></div>'
    page = response(RESOURCE, [markup.encode()], mime="text/html")
    client = client_for(page)
    with pytest.raises(HttpDownloadError):
        list(client.get_stream(RESOURCE))
    client._session.get.assert_called_once()


def test_unrelated_site_navigation_is_not_a_download_target() -> None:
    html = '<html><a href="/pluginfile.php/navigation.jpg">Home</a></html>'
    assert resource_download_url(html, RESOURCE) is None


def test_wrapper_cycles_fail_without_emitting_html() -> None:
    second = ROOT + "/mod/resource/view.php?id=2"
    first_page = response(RESOURCE, [f'<div class="resourcecontent"><iframe src="{second}"></iframe></div>'.encode()], mime="text/html")
    second_page = response(second, [f'<div class="resourcecontent"><iframe src="{RESOURCE}"></iframe></div>'.encode()], mime="text/html")
    client = client_for(first_page, second_page)
    with pytest.raises(HttpDownloadError, match="downloader.invalid_response"):
        list(client.get_stream(RESOURCE))
    assert client._session.get.call_count == 2
    first_page.__exit__.assert_called_once()
    second_page.__exit__.assert_called_once()


def test_html_size_is_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("moodle_scraper.http._MAX_HTML_BYTES", 64)
    page = response(RESOURCE, [b"<html>" + b"x" * 100], mime="text/html")
    client = client_for(page)
    with pytest.raises(HttpDownloadError):
        list(client.get_stream(RESOURCE))
    page.__exit__.assert_called_once()


def test_final_binary_metadata_does_not_read_the_body() -> None:
    file = response(FILE, [b"must not read"], mime="application/pdf")
    client = client_for(file)
    target = client.resolve_resource(FILE)
    assert (target.url, target.filename, target.content_type) == (FILE, "lecture.pdf", "application/pdf")
    file.iter_content.assert_not_called()
    file.__exit__.assert_called_once()


def test_wrapper_metadata_keeps_the_real_pptx_filename_from_content_disposition() -> None:
    page = response(RESOURCE, [f'<div class="resourceworkaround"><a href="{FILE}">Download</a></div>'.encode()], mime="text/html")
    file = response(FILE, [b"must not read"], mime="application/vnd.openxmlformats-officedocument.presentationml.presentation",
                    disposition="attachment; filename*=UTF-8''Slides%20week%201.pptx")
    client = client_for(page, file)
    target = client.resolve_resource(RESOURCE)
    assert target.filename == "Slides week 1.pptx"
    assert target.url == FILE
    file.iter_content.assert_not_called()
    page.__exit__.assert_called_once()
    file.__exit__.assert_called_once()


def test_stopping_a_binary_stream_closes_the_connection() -> None:
    file = response(FILE, [b"%PDF-" + b"a" * 128, b"remaining"])
    client = client_for(file)
    stream = client.get_stream(FILE)
    assert next(stream).startswith(b"%PDF-")
    stream.close()
    file.__exit__.assert_called_once()


def test_relative_urls_decode_html_entities_and_preserve_query() -> None:
    html = '<div class="resourceworkaround"><a href="../../pluginfile.php/file.pdf?forcedownload=1&amp;x=2">Download</a></div>'
    assert resource_download_url(html, RESOURCE) == ROOT + "/pluginfile.php/file.pdf?forcedownload=1&x=2"


def test_filename_containing_login_is_not_an_authentication_redirect() -> None:
    url = ROOT + "/pluginfile.php/login-instructions.pdf"
    client = client_for(response(url, [b"%PDF-material"]))
    assert list(client.get_stream(url)) == [b"%PDF-material"]



def test_resource_wrapper_with_login_in_its_lesson_title_still_resolves() -> None:
    markup = f'<html><title>Login instructions</title><p>Log in to MATLAB</p><div class="resourceworkaround"><a href="{FILE}">Notes</a></div></html>'
    page = response(RESOURCE, [markup.encode()], mime="text/html")
    file = response(FILE, [b"%PDF-material"], mime="application/pdf")
    client = client_for(page, file)
    assert list(client.get_stream(RESOURCE)) == [b"%PDF-material"]
    assert client._session.get.call_count == 2
