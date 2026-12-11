"""
测试 Downloader — 用 FakeHttpClient 模拟文件流下载
"""
from __future__ import annotations

import hashlib
import os
from collections.abc import Iterator
from pathlib import Path
from threading import Event

import pytest

from moodle_scraper.http import FakeHttpClient
from moodle_scraper.scanner import Resource
from moodle_scraper.downloader import Downloader, DownloadResult, resource_paths
from moodle_scraper.events import TaskEvent
from moodle_scraper.application import ApplicationCancelled
from moodle_scraper.auth import AuthError
from moodle_scraper.http import HttpSessionExpired
from pdf_fixtures import make_pdf_bytes


class TestDownloader:
    """Downloader 负责并行下载与跳过已存在"""

    def test_download_single_file(self, tmp_path: Path) -> None:
        fake = FakeHttpClient()
        fake.add_stream("https://example.com/file.pdf", [make_pdf_bytes("test content")])
        dl = Downloader(fake, save_dir=str(tmp_path))
        result = dl.download_all([Resource("test_file", "https://example.com/file.pdf")])
        assert result.new_count == 1
        assert result.total == 1
        assert result.skipped == 0
        assert len(result.failed) == 0
        # verify file written
        files = os.listdir(tmp_path)
        assert any("test_file" in f for f in files)

    def test_download_skips_existing(self, tmp_path: Path) -> None:
        fake = FakeHttpClient()
        fake.add_stream("https://example.com/file.pdf", [make_pdf_bytes("new content")])
        # Create the file first
        file_path = os.path.join(tmp_path, "existing.pdf")
        with open(file_path, "wb") as f:
            f.write(make_pdf_bytes("old content"))

        dl = Downloader(fake, save_dir=str(tmp_path))
        result = dl.download_all([Resource("existing", "https://example.com/file.pdf")])
        assert result.new_count == 0
        assert result.skipped == 1
        assert Path(file_path).read_bytes() == make_pdf_bytes("old content")
        assert not fake.request_log

    def test_download_multiple_files(self, tmp_path: Path) -> None:
        fake = FakeHttpClient()
        fake.add_stream("https://a.com/1", [make_pdf_bytes("one")])
        fake.add_stream("https://b.com/2", [make_pdf_bytes("two")])
        dl = Downloader(fake, save_dir=str(tmp_path), max_workers=2)
        resources = [
            Resource("file_a", "https://a.com/1"),
            Resource("file_b", "https://b.com/2"),
        ]
        result = dl.download_all(resources)
        assert result.new_count == 2
        assert result.skipped == 0

    def test_download_partial_failure(self, tmp_path: Path) -> None:
        fake = FakeHttpClient()
        fake.add_stream("https://ok.com/f", [make_pdf_bytes("ok")])
        # Don't register the second URL → stream returns empty → treated as failure
        ok = Resource("ok_file", "https://ok.com/f")
        fail = Resource("fail_file", "https://fail.com/f")
        dl = Downloader(fake, save_dir=str(tmp_path), retry_wait=lambda _delay: None)
        result = dl.download_all([ok, fail])
        assert result.new_count == 1
        assert len(result.failed) == 1

    def test_download_result_dataclass(self) -> None:
        r = DownloadResult(new_count=3, total=10, skipped=5, failed=["a", "b"])
        assert r.new_count + r.skipped + len(r.failed) == 10


def test_html_response_is_failed_without_committing_a_pdf(tmp_path: Path) -> None:
    fake = FakeHttpClient()
    resource = Resource("Lecture", "https://example.com/mod/resource/view.php?id=1")
    fake.add_stream(resource.url, [b"<!DOCTYPE html><html>Moodle resource wrapper</html>"])
    events: list[TaskEvent] = []
    result = Downloader(fake, save_dir=str(tmp_path), on_event=events.append, retry_wait=lambda _delay: None).download_all([resource])
    assert (result.new_count, result.skipped, result.failed) == (0, 0, ["Lecture"])
    assert not (tmp_path / "Lecture.pdf").exists()
    assert not list(tmp_path.glob("*.part"))
    assert events[-1].state == "failed"
    assert events[-1].error == "downloader.invalid_format"
    assert not any(event.state == "completed" for event in events)


def test_existing_html_is_replaced_after_valid_download_and_preserved_as_a_backup(tmp_path: Path) -> None:
    fake = FakeHttpClient()
    resource = Resource("Lecture", "https://example.com/mod/resource/view.php?id=1")
    target = tmp_path / "Lecture.pdf"
    old_html = b"<!DOCTYPE html><html>Original resource wrapper</html>"
    target.write_bytes(old_html)
    new_pdf = make_pdf_bytes("valid course document")
    fake.add_stream(resource.url, [new_pdf[:9], new_pdf[9:]])
    events: list[TaskEvent] = []
    result = Downloader(fake, save_dir=str(tmp_path), on_event=events.append).download_all([resource])
    assert (result.new_count, result.skipped, result.failed) == (1, 0, [])
    assert target.read_bytes() == new_pdf
    backups = list((tmp_path / ".invalid-downloads").glob("*.html"))
    assert len(backups) == 1 and backups[0].read_bytes() == old_html
    assert not list(tmp_path.glob("*.part"))
    assert events[-1].state == "completed" and not events[-1].params.get("skipped")


@pytest.mark.parametrize("payload", [None, b"<!DOCTYPE html><html>New error page</html>"])
def test_failed_repair_leaves_existing_html_untouched(tmp_path: Path, payload: bytes | None) -> None:
    fake = FakeHttpClient()
    resource = Resource("Lecture", "https://example.com/mod/resource/view.php?id=1")
    target = tmp_path / "Lecture.pdf"
    old_html = b"<!DOCTYPE html><html>Original resource wrapper</html>"
    target.write_bytes(old_html)
    if payload is not None:
        fake.add_stream(resource.url, [payload])
    result = Downloader(fake, save_dir=str(tmp_path), retry_wait=lambda _delay: None).download_all([resource])
    assert (result.new_count, result.skipped, result.failed) == (0, 0, ["Lecture"])
    assert target.read_bytes() == old_html
    assert not list(tmp_path.glob("*.part"))
    assert not (tmp_path / ".invalid-downloads").exists()


def test_resource_paths_use_resolved_presentation_and_video_extensions(tmp_path: Path) -> None:
    slides = Resource("Lecture slides", "https://example.com/mod/resource/view.php?id=1", filename="Week 1.pptx")
    video = Resource("LTSpice guidance video", "https://example.com/mod/resource/view.php?id=2", filename="guidance.avi")
    paths = resource_paths([slides, video], tmp_path)
    assert Path(paths[slides.url]).name == "Lecture slides.pptx"
    assert Path(paths[video.url]).name == "LTSpice guidance video.avi"
    assert all(not path.endswith(".pdf") for path in paths.values())


def test_network_failures_retry_three_total_attempts_and_count_completion_once(tmp_path: Path) -> None:
    payload = make_pdf_bytes("third attempt")

    class FlakyClient(FakeHttpClient):
        attempts = 0

        def get_stream(self, url: str, *, timeout: int = 30, chunk_size: int = 8192) -> Iterator[bytes]:
            self.attempts += 1
            if self.attempts < 3:
                yield payload[:30]
                raise TimeoutError("temporary network failure")
            yield payload

    fake = FlakyClient()
    events: list[TaskEvent] = []
    progress: list[int] = []
    delays: list[float] = []

    def wait_retry(delay: float) -> None:
        assert not list(tmp_path.glob("*.part"))
        delays.append(delay)

    result = Downloader(fake, save_dir=str(tmp_path), on_event=events.append,
                        on_progress=lambda done, _total, _text: progress.append(done),
                        retry_wait=wait_retry).download_all([Resource("Lecture", "https://example.com/lecture.pdf")])
    assert fake.attempts == 3 and len(delays) == 2
    assert (result.new_count, result.skipped, result.failed) == (1, 0, [])
    assert progress == [0, 1]
    assert (tmp_path / "Lecture.pdf").read_bytes() == payload
    assert [event.params["attempt"] for event in events if event.state == "downloading"] == [1, 2, 3]
    assert [event.params["attempt"] for event in events if event.state == "retrying"] == [1, 2]
    assert [event.params["attempt"] for event in events if event.state == "validating"] == [3]
    assert [event.state for event in events if event.state in {"completed", "failed"}] == ["completed"]
    assert all(event.params["max_attempts"] == 3 and event.key.startswith("downloader.file_") for event in events)


def test_bad_document_is_retried_and_only_valid_replacement_is_committed(tmp_path: Path) -> None:
    payload = make_pdf_bytes("readable replacement")
    target = tmp_path / "Lecture.pdf"
    original = b"<!doctype html><html>Original wrapper</html>"
    target.write_bytes(original)

    class InvalidThenValidClient(FakeHttpClient):
        attempts = 0

        def get_stream(self, url: str, *, timeout: int = 30, chunk_size: int = 8192) -> Iterator[bytes]:
            self.attempts += 1
            yield b"%PDF-incomplete" if self.attempts < 3 else payload

    fake = InvalidThenValidClient()
    events: list[TaskEvent] = []

    def wait_retry(_delay: float) -> None:
        assert target.read_bytes() == original
        assert not list(tmp_path.glob("*.part"))
        assert not (tmp_path / ".invalid-downloads").exists()

    result = Downloader(fake, save_dir=str(tmp_path), on_event=events.append, retry_wait=wait_retry).download_all([Resource("Lecture", "https://example.com/lecture.pdf")])
    assert fake.attempts == 3 and result.new_count == 1 and not result.failed
    assert target.read_bytes() == payload
    backups = list((tmp_path / ".invalid-downloads").iterdir())
    assert len(backups) == 1 and backups[0].read_bytes() == original
    assert len([event for event in events if event.state == "validating"]) == 3
    assert not any(event.state == "failed" for event in events)


def test_third_failure_is_final_and_counted_once(tmp_path: Path) -> None:
    fake = FakeHttpClient()
    resource = Resource("Lecture", "https://example.com/lecture.pdf")
    fake.add_stream(resource.url, [b"%PDF-not a readable document"])
    events: list[TaskEvent] = []
    progress: list[int] = []
    result = Downloader(fake, save_dir=str(tmp_path), on_event=events.append,
                        on_progress=lambda done, _total, _text: progress.append(done),
                        retry_wait=lambda _delay: None).download_all([resource])
    assert len(fake.request_log) == 3
    assert result.new_count == 0 and result.failed == ["Lecture"]
    failures = [event for event in events if event.state == "failed"]
    assert len(failures) == 1 and failures[0].params["attempt"] == 3
    assert failures[0].error == "downloader.invalid_format"
    assert progress == [0, 1]
    assert not (tmp_path / "Lecture.pdf").exists() and not list(tmp_path.glob("*.part"))


def test_local_permission_failure_is_not_retried(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeHttpClient()
    resource = Resource("Lecture", "https://example.com/lecture.pdf")
    fake.add_stream(resource.url, [make_pdf_bytes()])
    events: list[TaskEvent] = []
    waits: list[float] = []

    def denied_open(*_args: object, **_kwargs: object) -> None:
        raise PermissionError("test folder is read only")

    monkeypatch.setattr("moodle_scraper.downloader.open", denied_open, raising=False)
    result = Downloader(fake, save_dir=str(tmp_path), on_event=events.append, retry_wait=waits.append).download_all([resource])
    assert result.failed == ["Lecture"] and not fake.request_log and not waits
    assert events[-1].state == "failed" and events[-1].params["attempt"] == 1
    assert events[-1].error == "downloader.local_error"


def test_cancel_during_retry_wait_prevents_another_request(tmp_path: Path) -> None:
    cancelled = Event()
    fake = FakeHttpClient()
    resource = Resource("Lecture", "https://example.com/lecture.pdf")
    fake.add_stream(resource.url, [b"%PDF-incomplete"])
    events: list[TaskEvent] = []

    def check() -> None:
        if cancelled.is_set():
            raise ApplicationCancelled()

    with pytest.raises(ApplicationCancelled):
        Downloader(fake, save_dir=str(tmp_path), on_event=events.append, check_cancelled=check,
                   retry_wait=lambda _delay: cancelled.set()).download_all([resource])
    assert len(fake.request_log) == 1
    assert events[-1].state == "cancelled"
    assert not any(event.state in {"completed", "failed"} for event in events)
    assert not list(tmp_path.glob("*.part"))


@pytest.mark.parametrize("error", [HttpSessionExpired("auth.session_expired"), AuthError(key="auth.session_expired")])
def test_authentication_failure_stops_dispatch_without_retrying(tmp_path: Path, error: Exception) -> None:
    class ExpiredClient(FakeHttpClient):
        attempts = 0

        def get_stream(self, url: str, *, timeout: int = 30, chunk_size: int = 8192) -> Iterator[bytes]:
            self.attempts += 1
            raise error
            yield b""

    fake = ExpiredClient()
    events: list[TaskEvent] = []
    resources = [Resource("First", "https://example.com/first.pdf"), Resource("Second", "https://example.com/second.pdf")]
    with pytest.raises(type(error)):
        Downloader(fake, save_dir=str(tmp_path), max_workers=1, on_event=events.append, retry_wait=lambda _delay: None).download_all(resources)
    assert fake.attempts == 1
    assert not any(event.state == "retrying" for event in events)
    failures = [event for event in events if event.state == "failed"]
    assert len(failures) == 1 and failures[0].error == "auth.session_expired"
    assert not list(tmp_path.glob("*.part"))


def test_duplicate_resource_url_is_dispatched_once(tmp_path: Path) -> None:
    fake = FakeHttpClient()
    resource = Resource("Lecture", "https://example.com/lecture.pdf")
    fake.add_stream(resource.url, [make_pdf_bytes()])
    result = Downloader(fake, save_dir=str(tmp_path)).download_all([resource, resource])
    assert result.total == result.new_count == 1
    assert fake.request_log == [("STREAM", resource.url)]


def test_corrupted_powerpoint_is_retried_as_bad_download_not_a_local_io_error(tmp_path: Path) -> None:
    fake = FakeHttpClient()
    resource = Resource("Slides", "https://example.com/slides.ppt")
    fake.add_stream(resource.url, [b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 64])
    events: list[TaskEvent] = []
    result = Downloader(fake, save_dir=str(tmp_path), on_event=events.append, retry_wait=lambda _delay: None).download_all([resource])
    assert len(fake.request_log) == 3 and result.failed == ["Slides"]
    assert events[-1].error == "downloader.invalid_format"
    assert not (tmp_path / "Slides.ppt").exists() and not list(tmp_path.glob("*.part"))



@pytest.mark.parametrize("uppercase_natural", [False, True])
def test_generated_name_collision_keeps_every_download_and_is_order_independent(
    tmp_path: Path, uppercase_natural: bool,
) -> None:
    first_url = "https://example.com/a.pdf"
    digest = hashlib.sha256(first_url.encode()).hexdigest()[:10]
    natural_name = f"Notes_{digest}"
    if uppercase_natural:
        natural_name = natural_name.upper()
    resources = [
        Resource("Notes", first_url),
        Resource("Notes", "https://example.com/b.pdf"),
        Resource(natural_name, "https://example.com/c.pdf"),
        Resource(f"{natural_name}_2", "https://example.com/d.pdf"),
    ]
    paths = resource_paths(resources, tmp_path)
    assert paths == resource_paths(list(reversed(resources)), tmp_path)
    assert len({path.casefold() for path in paths.values()}) == len(resources)
    assert Path(paths[resources[2].url]).name == f"{natural_name}.pdf"

    client = FakeHttpClient()
    documents = {resource.url: make_pdf_bytes(resource.url) for resource in resources}
    for url, document in documents.items():
        client.add_stream(url, [document])
    result = Downloader(client, save_dir=str(tmp_path), max_workers=4).download_all(resources)
    assert result.new_count == result.total == len(resources)
    assert not result.failed
    for url, document in documents.items():
        assert Path(paths[url]).read_bytes() == document
    assert not list(tmp_path.glob("*.part"))


@pytest.mark.parametrize("name", ["CON.notes", "con.notes", "NUL.archive", "COM1.notes", "LPT9.log", "CON .notes"])
def test_windows_device_prefix_is_escaped_before_any_extension(tmp_path: Path, name: str) -> None:
    resource = Resource(name, "https://example.com/notes.txt")
    target = Path(resource_paths([resource], tmp_path)[resource.url])
    assert target.name == f"_{name}.txt"
    client = FakeHttpClient()
    client.add_stream(resource.url, [b"readable lesson"])
    result = Downloader(client, save_dir=str(tmp_path)).download_all([resource])
    assert result.new_count == 1 and not result.failed
    assert target.read_bytes() == b"readable lesson"
