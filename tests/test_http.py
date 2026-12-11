"""
测试 HttpClient seam — FakeHttpClient 的预制响应与调试能力
"""
from __future__ import annotations

from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread

import pytest
import requests

from moodle_scraper.http import FakeHttpClient, HttpResponse, HttpSessionExpired, RequestsHttpClient


class TestHttpResponse:
    """HttpResponse 是简单的数据容器，确保构造正确"""

    def test_basic(self):
        resp = HttpResponse(200, "hello", "https://example.com")
        assert resp.status_code == 200
        assert resp.text == "hello"
        assert resp.url == "https://example.com"

    def test_with_headers(self):
        resp = HttpResponse(301, "", "https://old.com", headers={"Location": "/new"})
        assert resp.headers["Location"] == "/new"


class TestFakeHttpClient:
    """FakeHttpClient 是测试 seam 的核心适配器"""

    def test_get_matches_exact_url(self):
        fake = FakeHttpClient()
        fake.add_response("https://example.com/a", HttpResponse(200, "A", ""))
        fake.add_response("https://example.com/b", HttpResponse(404, "B", ""))

        assert fake.get("https://example.com/a").text == "A"
        assert fake.get("https://example.com/b").status_code == 404

    def test_get_matches_by_prefix(self):
        fake = FakeHttpClient()
        fake.add_response("https://moodle.au/course/", HttpResponse(200, "course page", ""))
        resp = fake.get("https://moodle.au/course/view.php?id=123")
        assert resp.text == "course page"

    def test_get_returns_404_for_unregistered(self):
        fake = FakeHttpClient()
        resp = fake.get("https://unknown.com")
        assert resp.status_code == 404

    def test_get_stream(self):
        fake = FakeHttpClient()
        fake.add_stream("https://example.com/file.pdf", [b"chunk1", b"chunk2"])
        data = b"".join(fake.get_stream("https://example.com/file.pdf"))
        assert data == b"chunk1chunk2"

    def test_get_stream_empty_when_unregistered(self):
        fake = FakeHttpClient()
        with pytest.raises(RuntimeError, match="no stream registered"):
            list(fake.get_stream("https://unknown.com"))

    def test_request_log(self):
        fake = FakeHttpClient()
        fake.add_stream("https://c.com/file", [b"data"])
        fake.get("https://a.com")
        fake.get("https://b.com")
        list(fake.get_stream("https://c.com/file"))
        assert len(fake.request_log) == 3
        assert fake.request_log[0] == ("GET", "https://a.com")
        assert fake.request_log[2] == ("STREAM", "https://c.com/file")


@pytest.fixture(scope="module")
def download_server() -> Iterator[str]:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            status, content_type, body = {
                "/login.pdf": (200, "text/html", b'<html><form id="login"></form></html>'),
                "/unauthorized.pdf": (401, "text/plain", b"Authentication required"),
                "/forbidden.pdf": (403, "text/plain", b"Forbidden"),
                "/missing.pdf": (404, "text/plain", b"Not found"),
                "/ok.pdf": (200, "application/pdf", b"%PDF-1.4 ok"),
            }[self.path]
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: object) -> None:
            pass

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}"
        finally:
            server.shutdown()
            worker.join()


class TestRequestsHttpClientStream:
    def test_streams_pdf(self, download_server: str) -> None:
        data = b"".join(RequestsHttpClient().get_stream(f"{download_server}/ok.pdf"))
        assert data == b"%PDF-1.4 ok"

    @pytest.mark.parametrize(("filename", "status"), [("forbidden.pdf", 403), ("missing.pdf", 404)])
    def test_raises_on_http_error(self, download_server: str, filename: str, status: int) -> None:
        with pytest.raises(requests.HTTPError) as failure:
            list(RequestsHttpClient().get_stream(f"{download_server}/{filename}"))
        assert failure.value.response.status_code == status

    @pytest.mark.parametrize("filename", ["unauthorized.pdf", "login.pdf"])
    def test_raises_on_auth_error(self, download_server: str, filename: str) -> None:
        with pytest.raises(HttpSessionExpired, match="auth.session_expired"):
            list(RequestsHttpClient().get_stream(f"{download_server}/{filename}"))
