"""应用层仅通过 FakeHttpClient 与临时目录验证，不访问真实 Moodle。"""
from __future__ import annotations

from collections.abc import Iterator
from copy import deepcopy
from pathlib import Path
from threading import Event
from unittest.mock import Mock

import pytest

from pdf_fixtures import make_pdf_bytes

from moodle_scraper.application import (
    ApplicationCancelled,
    ApplicationService,
    CourseScan,
    ScannedResource,
    TaskSnapshot,
)
from moodle_scraper.auth import AuthError, AuthManager
from moodle_scraper.config import AppConfig
from moodle_scraper.downloader import Downloader, resource_paths
from moodle_scraper.events import TaskEvent
from moodle_scraper.http import FakeHttpClient, HttpDownloadTarget, HttpResponse
from moodle_scraper.scanner import CourseInfo, Resource


ROOT = "https://moodle.telt.unsw.edu.au/"


def _course(identifier: str = "95383", name: str = "PHYS1231 Physics") -> CourseInfo:
    return CourseInfo(identifier, name, f"{ROOT}course/view.php?id={identifier}")


def _service(tmp_path: Path, client: FakeHttpClient | None = None) -> tuple[ApplicationService, FakeHttpClient, list[TaskEvent]]:
    fake = client or FakeHttpClient()
    events: list[TaskEvent] = []
    config = AppConfig(save_dir=str(tmp_path / "downloads"), file_keywords=[], max_workers=1)
    return ApplicationService(config, tmp_path / "state", events.append, fake), fake, events


def _scan(service: ApplicationService, course: CourseInfo, resources: list[Resource]) -> CourseScan:
    directory = service.directory_for(course)
    paths = resource_paths(resources, directory)
    return CourseScan(course, directory, [ScannedResource(item, paths[item.url], Path(paths[item.url]).is_file()) for item in resources])


def _latest_scan_snapshot(service: ApplicationService, course_id: str) -> TaskSnapshot:
    return next(snapshot for snapshot in reversed(service.scan_snapshots.values()) if snapshot.course_id == course_id)


def test_noninteractive_authentication_without_cache_never_opens_browser(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    browser = Mock(side_effect=AssertionError("browser must stay closed"))
    monkeypatch.setattr(AuthManager, "_selenium_login", browser)
    events: list[TaskEvent] = []
    config = AppConfig(cookie_file=str(tmp_path / "missing-cookies.json"))
    service = ApplicationService(config, tmp_path / "state", events.append)
    assert service.authenticate(interactive=False) == []
    assert service.client is None
    assert events[-1].key == "auth.login_required"
    browser.assert_not_called()


def test_cached_authentication_uses_dashboard_and_structured_events(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeHttpClient()
    fake.add_response(f"{ROOT}my/", HttpResponse(200, '<a href="/course/view.php?id=95383">Physics</a>', f"{ROOT}my/"))
    cookies = tmp_path / "cookies.json"
    cookies.write_text('[{"name":"session","value":"test-only"}]', encoding="utf-8")
    monkeypatch.setattr(AuthManager, "_make_client", lambda self, values: fake)
    browser = Mock(side_effect=AssertionError("cached session needs no browser"))
    monkeypatch.setattr(AuthManager, "_selenium_login", browser)
    events: list[TaskEvent] = []
    service = ApplicationService(AppConfig(cookie_file=str(cookies)), tmp_path / "state", events.append)
    courses = service.authenticate(interactive=False)
    assert [item.id for item in courses] == ["95383"]
    assert service.client is fake
    assert all(url == f"{ROOT}my/" for method, url in fake.request_log)
    assert any(event.key == "auth.cached_valid" for event in events)
    browser.assert_not_called()


def test_network_validation_failure_does_not_trigger_browser(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    class OfflineClient(FakeHttpClient):
        def get(self, url: str, *, timeout: int = 30) -> HttpResponse:
            raise TimeoutError("offline")

    cookies = tmp_path / "cookies.json"
    cookies.write_text('[{"name":"session","value":"test-only"}]', encoding="utf-8")
    monkeypatch.setattr(AuthManager, "_make_client", lambda self, values: OfflineClient())
    browser = Mock(side_effect=AssertionError("network failure is not an expired session"))
    monkeypatch.setattr(AuthManager, "_selenium_login", browser)
    events: list[TaskEvent] = []
    manager = AuthManager(AppConfig(cookie_file=str(cookies)), on_event=events.append)
    with pytest.raises(AuthError) as captured:
        manager.get_authenticated_client()
    assert captured.value.key == "auth.validation_failed"
    assert events[-1].params == {"error": "offline"}
    browser.assert_not_called()


def test_expired_cookie_noninteractive_stays_logged_out(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeHttpClient()
    fake.add_response(f"{ROOT}my/", HttpResponse(200, "Log in", f"{ROOT}login/index.php"))
    cookies = tmp_path / "cookies.json"
    cookies.write_text('[{"name":"session","value":"test-only"}]', encoding="utf-8")
    monkeypatch.setattr(AuthManager, "_make_client", lambda self, values: fake)
    browser = Mock()
    monkeypatch.setattr(AuthManager, "_selenium_login", browser)
    manager = AuthManager(AppConfig(cookie_file=str(cookies)))
    assert manager.get_authenticated_client(interactive=False) is None
    browser.assert_not_called()


def test_list_courses_distinguishes_expired_and_failed_requests(tmp_path: Path) -> None:
    service, fake, _ = _service(tmp_path)
    fake.add_response(f"{ROOT}my/", HttpResponse(503, "Unavailable", f"{ROOT}my/"))
    with pytest.raises(RuntimeError, match="503"):
        service.list_courses()
    fake.add_response(f"{ROOT}my/", HttpResponse(200, "Log in", f"{ROOT}login/index.php"))
    with pytest.raises(AuthError) as captured:
        service.list_courses()
    assert captured.value.key == "auth.session_expired"
    assert service.client is None


@pytest.mark.parametrize(("final_url", "body"), [
    ("https://unsw.okta.com/app/UserHome", "<title>Sign In</title>"),
    (ROOT + "my/", '<form><input type="password" name="password"></form>'),
])
def test_dashboard_redirect_never_becomes_an_empty_connected_course_list(
    tmp_path: Path, final_url: str, body: str,
) -> None:
    service, fake, events = _service(tmp_path)
    fake.add_response(ROOT + "my/", HttpResponse(200, body, final_url))
    with pytest.raises(AuthError) as captured:
        service.list_courses()
    assert captured.value.key == "auth.session_expired"
    assert service.client is None
    assert events[-1].key == "auth.session_expired"


def test_directory_mapping_is_persistent_and_config_is_not_mutated(tmp_path: Path) -> None:
    config = AppConfig(save_dir=str(tmp_path / "root"), course_id="original")
    service = ApplicationService(config, tmp_path / "state", client=FakeHttpClient())
    course = _course()
    directory = Path(service.directory_for(course))
    assert directory.parent == (tmp_path / "root").resolve()
    assert directory.name.endswith("_95383")
    assert not directory.exists()
    manual = tmp_path / "existing user folder"
    service.associate_directory(course.id, str(manual))
    restored = ApplicationService(config, tmp_path / "state", client=FakeHttpClient())
    assert restored.directory_for(course) == str(manual.resolve())
    assert not manual.exists()
    service.config.file_keywords.append("test")
    assert config.file_keywords == ["lecture"]
    assert config.course_id == "original"
    assert config.save_dir == str(tmp_path / "root")


def test_updating_root_rebases_only_automatic_directories_without_moving_files(tmp_path: Path) -> None:
    service, _, _ = _service(tmp_path)
    automatic = _course("1", "Automatic")
    manual = _course("2", "Manual")
    old_directory = Path(service.directory_for(automatic))
    old_directory.mkdir(parents=True)
    original = old_directory / "preserved.pdf"
    original.write_bytes(b"keep in place")
    linked_directory = tmp_path / "linked"
    service.associate_directory(manual.id, str(linked_directory))
    config = AppConfig(save_dir=str(tmp_path / "changed-root"), file_keywords=[])
    service.update_config(config)
    assert Path(service.directory_for(automatic)) == (tmp_path / "changed-root" / old_directory.name).resolve()
    assert service.directory_for(manual) == str(linked_directory.resolve())
    assert original.read_bytes() == b"keep in place"
    assert not Path(service.directory_for(automatic)).exists()
    assert not linked_directory.exists()
    restored = ApplicationService(config, service.data_dir, client=FakeHttpClient())
    next_config = AppConfig(save_dir=str(tmp_path / "third-root"))
    restored.update_config(next_config)
    assert Path(restored.directory_for(automatic)).parent == (tmp_path / "third-root").resolve()
    assert restored.directory_for(manual) == str(linked_directory.resolve())


def test_gui_filters_apply_format_and_keyword_to_direct_resources(tmp_path: Path) -> None:
    class MetadataClient(FakeHttpClient):
        def resolve_resource(self, url: str, *, timeout: int = 30) -> HttpDownloadTarget:
            return HttpDownloadTarget(url, "LECTURE notes.pdf" if url.endswith("id=4") else "")

    service, fake, _ = _service(tmp_path, MetadataClient())
    service.config.file_keywords = ["lecture"]
    service.config.file_extensions = [".pdf"]
    course = _course()
    html = '''<a href="/mod/resource/view.php?id=1">Lecture 1.pdf</a>
    <a href="/mod/resource/view.php?id=2">Lab Manual.pdf</a>
    <a href="/mod/resource/view.php?id=3">Lecture 2.pptx</a>
    <a href="/mod/resource/view.php?id=4">Week 4</a>'''
    fake.add_response(course.url, HttpResponse(200, html, course.url))
    scans = service.scan_courses([course], Event())
    assert not scans[0].error
    assert [item.resource.name for item in scans[0].resources] == ["Lecture 1.pdf", "Week 4"]
    resource = scans[0].resources[0]
    assert resource.resource.url == f"{ROOT}mod/resource/view.php?id=1"
    assert Path(resource.path).name == "Lecture 1.pdf"
    assert _latest_scan_snapshot(service, course.id).state == "ready"


def test_scan_does_not_mark_a_saved_html_page_as_an_existing_document(tmp_path: Path) -> None:
    service, fake, _ = _service(tmp_path)
    course = _course()
    resource = Resource("Lecture.pdf", f"{ROOT}mod/resource/view.php?id=1")
    target = Path(resource_paths([resource], service.directory_for(course))[resource.url])
    target.parent.mkdir(parents=True)
    old_html = b"<!DOCTYPE html><html>Saved Moodle wrapper</html>"
    target.write_bytes(old_html)
    fake.add_response(course.url, HttpResponse(200, '<a href="/mod/resource/view.php?id=1">Lecture.pdf</a>', course.url))
    scan = service.scan_courses([course], Event())[0]
    assert not scan.error and len(scan.resources) == 1
    found = scan.resources[0]
    assert found.path == str(target)
    assert not found.exists and found.selected
    assert target.read_bytes() == old_html
    assert not (target.parent / ".invalid-downloads").exists()


@pytest.mark.parametrize("status", [403, 404])
def test_scan_failure_preserves_result_and_continues_next_course(tmp_path: Path, status: int) -> None:
    service, fake, _ = _service(tmp_path)
    missing = _course("1", "Missing")
    valid = _course("2", "Valid")
    fake.add_response(missing.url, HttpResponse(status, "Course unavailable", missing.url))
    fake.add_response(valid.url, HttpResponse(200, '<a href="/mod/resource/view.php?id=2">Notes.pdf</a>', valid.url))
    scans = service.scan_courses([missing, valid], Event())
    assert f"HTTP {status}" in scans[0].error
    assert len(scans[1].resources) == 1
    assert service.client is fake
    assert _latest_scan_snapshot(service, missing.id).state == "failed"
    assert _latest_scan_snapshot(service, valid.id).state == "ready"


def test_scan_queue_uses_one_settings_snapshot(tmp_path: Path) -> None:
    service, fake, events = _service(tmp_path)
    service.config.file_keywords = ["lecture"]
    original_root = service.config.save_dir
    courses = [_course("1"), _course("2")]
    for course in courses:
        fake.add_response(course.url, HttpResponse(200, '<a href="/mod/resource/view.php?id=1">Lecture.pdf</a>', course.url))

    def change_settings(event: TaskEvent) -> None:
        events.append(event)
        if event.kind == "scan_task" and event.state == "queued":
            service.config.file_keywords = ["exclude-everything"]
            service.config.save_dir = str(tmp_path / "new-root")

    service.on_event = change_settings
    scans = service.scan_courses(courses, Event())
    assert all(len(scan.resources) == 1 for scan in scans)
    assert all(Path(scan.save_dir).parent == Path(original_root) for scan in scans)


def test_scan_cancelled_before_start_makes_no_requests(tmp_path: Path) -> None:
    service, fake, _ = _service(tmp_path)
    cancelled = Event()
    cancelled.set()
    scans = service.scan_courses([_course("1"), _course("2")], cancelled)
    assert all(scan.error == "gui.runtime.cancelled" for scan in scans)
    assert all(snapshot.state == "cancelled" for snapshot in service.scan_snapshots.values())
    assert not fake.request_log


def test_same_named_resources_have_stable_paths_for_selected_subset(tmp_path: Path) -> None:
    service, fake, _ = _service(tmp_path)
    resources = [Resource("Lecture.pdf", f"{ROOT}mod/resource/view.php?id={i}") for i in (1, 2)]
    scan = _scan(service, _course(), resources)
    paths = [item.path for item in scan.resources]
    assert len(set(paths)) == 2
    assert resource_paths(list(reversed(resources)), scan.save_dir) == resource_paths(resources, scan.save_dir)
    fake.add_stream(resources[1].url, [make_pdf_bytes("selected")])
    result = service.download_courses([scan], {scan.course.id: {resources[1].url}}, Event())[0]
    assert result.state == "completed"
    assert Path(paths[1]).read_bytes() == make_pdf_bytes("selected")
    assert not Path(paths[0]).exists()


def test_download_progress_includes_skips_and_partial_failures(tmp_path: Path) -> None:
    service, fake, events = _service(tmp_path)
    resources = [Resource(name, f"{ROOT}{name}.pdf") for name in ("existing", "new", "missing")]
    scan = _scan(service, _course(), resources)
    Path(scan.save_dir).mkdir(parents=True)
    Path(scan.resources[0].path).write_bytes(make_pdf_bytes("original"))
    fake.add_stream(resources[1].url, [make_pdf_bytes("new")])
    result = service.download_courses([scan], {scan.course.id: {item.url for item in resources}}, Event())[0]
    assert result.state == "partial_failed"
    assert (result.completed, result.total, result.new_count, result.skipped) == (3, 3, 1, 1)
    assert result.failed == ["missing"]
    assert Path(scan.resources[0].path).read_bytes() == make_pdf_bytes("original")
    assert Path(scan.resources[1].path).read_bytes() == make_pdf_bytes("new")
    assert not Path(scan.resources[2].path).exists()
    assert not list(Path(scan.save_dir).glob("*.part"))
    assert any(event.kind == "file" and event.params.get("skipped") for event in events)
    first = next(event for event in events if event.kind == "task")
    assert first.params["snapshot"]["completed"] == 0
    assert next(event for event in reversed(events) if event.kind == "task").params["snapshot"]["completed"] == 3


def test_all_existing_resources_finish_at_one_hundred_percent(tmp_path: Path) -> None:
    service, fake, _ = _service(tmp_path)
    resource = Resource("existing", f"{ROOT}existing.pdf")
    scan = _scan(service, _course(), [resource])
    Path(scan.save_dir).mkdir(parents=True)
    Path(scan.resources[0].path).write_bytes(make_pdf_bytes("existing"))
    result = service.download_courses([scan], {scan.course.id: {resource.url}}, Event())[0]
    assert (result.state, result.completed, result.total, result.skipped) == ("completed", 1, 1, 1)
    assert not fake.request_log


def test_unselected_courses_do_not_create_download_tasks(tmp_path: Path) -> None:
    service, fake, events = _service(tmp_path)
    scans = [_scan(service, _course(str(number)), [Resource("Lecture", f"{ROOT}{number}.pdf")]) for number in (1, 2)]
    chosen = scans[1].resources[0].resource
    fake.add_stream(chosen.url, [make_pdf_bytes("selected")])
    results = service.download_courses(scans, {"1": set(), "2": {chosen.url}}, Event())
    assert [result.course_id for result in results] == ["2"]
    assert {event.course_id for event in events if event.kind in {"task", "file"}} == {"2"}
    assert not Path(scans[0].save_dir).exists()


def test_download_queue_keeps_its_original_chunk_settings(tmp_path: Path) -> None:
    chunks: list[int] = []

    class RecordingClient(FakeHttpClient):
        def get_stream(self, url: str, *, timeout: int = 30, chunk_size: int = 8192) -> Iterator[bytes]:
            chunks.append(chunk_size)
            yield from super().get_stream(url, timeout=timeout, chunk_size=chunk_size)

    service, fake, events = _service(tmp_path, RecordingClient())
    service.config.download_chunk_size = 1024
    scans = [_scan(service, _course(str(number)), [Resource("Lecture", f"{ROOT}{number}.pdf")]) for number in (1, 2)]
    for scan in scans:
        fake.add_stream(scan.resources[0].resource.url, [make_pdf_bytes("document")])

    def change_settings(event: TaskEvent) -> None:
        events.append(event)
        service.config.download_chunk_size = 4096

    service.on_event = change_settings
    results = service.download_courses(scans, {scan.course.id: {scan.resources[0].resource.url} for scan in scans}, Event())
    assert all(result.state == "completed" for result in results)
    assert chunks == [1024, 1024]


def test_expired_scan_error_keeps_translation_key(tmp_path: Path) -> None:
    service, fake, events = _service(tmp_path)
    course = _course()
    fake.add_response(course.url, HttpResponse(200, "Log in", f"{ROOT}login/index.php"))
    scans = service.scan_courses([course], Event())
    assert scans[0].error == "auth.session_expired"
    assert service.client is None
    assert _latest_scan_snapshot(service, course.id).error == "auth.session_expired"
    assert any(event.kind == "message" and event.key == "auth.session_expired" for event in events)


def test_authentication_error_in_download_invalidates_session(tmp_path: Path) -> None:
    class ExpiredClient(FakeHttpClient):
        def get_stream(self, url: str, *, timeout: int = 30, chunk_size: int = 8192) -> Iterator[bytes]:
            raise AuthError(key="auth.session_expired")
            yield b""

    service, _, events = _service(tmp_path, ExpiredClient())
    resource = Resource("Lecture", f"{ROOT}lecture.pdf")
    scan = _scan(service, _course(), [resource])
    result = service.download_courses([scan], {scan.course.id: {resource.url}}, Event())[0]
    assert service.client is None
    assert result.error == "auth.session_expired"
    assert any(event.kind == "message" and event.key == "auth.session_expired" for event in events)
    assert not Path(scan.resources[0].path).exists()


def test_cancel_one_course_cleans_partial_and_continues_queue(tmp_path: Path) -> None:
    service, fake, events = _service(tmp_path)
    resources = [Resource("Lecture", f"{ROOT}{number}.pdf") for number in (1, 2)]
    scans = [_scan(service, _course(str(number)), [resource]) for number, resource in enumerate(resources, 1)]
    for resource in resources:
        fake.add_stream(resource.url, [make_pdf_bytes("document")])

    def on_event(event: TaskEvent) -> None:
        events.append(event)
        if event.kind == "file" and event.course_id == "1" and event.state == "downloading":
            service.cancel_task(event.task_id)

    service.on_event = on_event
    results = service.download_courses(scans, {scan.course.id: {scan.resources[0].resource.url} for scan in scans}, Event())
    assert [item.state for item in results] == ["cancelled", "completed"]
    assert not list(Path(scans[0].save_dir).glob("*.part"))
    assert not Path(scans[0].resources[0].path).exists()
    assert Path(scans[1].resources[0].path).read_bytes() == make_pdf_bytes("document")


def test_cancel_all_during_stream_stops_remaining_courses(tmp_path: Path) -> None:
    cancel = Event()

    class CancellingClient(FakeHttpClient):
        def get_stream(self, url: str, *, timeout: int = 30, chunk_size: int = 8192) -> Iterator[bytes]:
            self.request_log.append(("STREAM", url))
            yield b"partial"
            cancel.set()
            yield b"must not commit"

    service, fake, _ = _service(tmp_path, CancellingClient())
    scans = [_scan(service, _course(str(number)), [Resource("Lecture", f"{ROOT}{number}.pdf")]) for number in (1, 2)]
    results = service.download_courses(scans, {scan.course.id: {scan.resources[0].resource.url} for scan in scans}, cancel)
    assert [item.state for item in results] == ["cancelled", "cancelled"]
    assert len(fake.request_log) == 1
    assert not list((tmp_path / "downloads").rglob("*.part"))
    assert not list((tmp_path / "downloads").rglob("*.pdf"))


def test_cancel_all_can_be_reset_before_a_new_operation(tmp_path: Path) -> None:
    service, _, _ = _service(tmp_path)
    service.cancel_all()
    with pytest.raises(ApplicationCancelled):
        service.list_courses()
    service.reset_cancel()
    service.client = None
    with pytest.raises(AuthError) as captured:
        service.list_courses()
    assert captured.value.key == "auth.login_required"


def test_structured_callbacks_do_not_translate_on_worker_threads(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def forbid_translation(*args: object, **kwargs: object) -> str:
        raise AssertionError("GUI events must remain language independent")

    monkeypatch.setattr("moodle_scraper.auth.t", forbid_translation)
    monkeypatch.setattr("moodle_scraper.downloader.t", forbid_translation)
    events: list[TaskEvent] = []
    manager = AuthManager(AppConfig(cookie_file=str(tmp_path / "absent")), on_event=events.append)
    assert manager.get_authenticated_client(interactive=False) is None
    assert events[0].key == "auth.login_required"
    fake = FakeHttpClient()
    fake.add_stream(f"{ROOT}notes.pdf", [make_pdf_bytes("notes")])
    result = Downloader(fake, save_dir=str(tmp_path), on_event=events.append).download_all([Resource("notes", f"{ROOT}notes.pdf")])
    assert result.new_count == 1


def test_cancel_all_interrupts_authentication_polling(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    service = ApplicationService(AppConfig(cookie_file=str(tmp_path / "absent")), tmp_path / "state")
    driver = Mock()
    driver.current_url = f"{ROOT}login/index.php"
    monkeypatch.setattr("moodle_scraper.auth._detect_browser", lambda browser, **kwargs: ("Edge", driver))
    monkeypatch.setattr("moodle_scraper.auth.time.sleep", lambda interval: service.cancel_all())
    with pytest.raises(ApplicationCancelled):
        service.authenticate()
    driver.quit.assert_called_once_with()


def test_legacy_downloader_callback_remains_compatible(tmp_path: Path) -> None:
    fake = FakeHttpClient()
    fake.add_stream(f"{ROOT}document.pdf", [make_pdf_bytes("document")])
    updates: list[tuple[int, int, str]] = []
    result = Downloader(fake, save_dir=str(tmp_path), on_progress=lambda done, total, message: updates.append((done, total, message))).download_all([Resource("Document", f"{ROOT}document.pdf")])
    assert result.new_count == 1
    assert updates[0][:2] == (0, 1)
    assert updates[-1][:2] == (1, 1)
    assert isinstance(updates[-1][2], str)


def test_scan_never_creates_download_tasks_before_confirmation(tmp_path: Path) -> None:
    service, fake, events = _service(tmp_path)
    course = _course()
    fake.add_response(course.url, HttpResponse(200, '<a href="/mod/resource/view.php?id=1">Lecture.pdf</a>', course.url))

    scans = service.scan_courses([course], Event())

    assert len(scans[0].resources) == 1 and not scans[0].error
    assert service.snapshots == {}
    assert len(service.scan_snapshots) == 1
    assert not any(event.kind in {"task", "file"} for event in events)
    rows = [event for event in events if event.kind == "scan_task"]
    assert [event.state for event in rows] == ["queued", "scanning", "ready"]
    assert all(event.course_id == course.id and event.task_id != course.id for event in rows)
    assert all(event.params["snapshot"]["category"] == "scan" for event in rows)
    assert len({event.params["snapshot"]["run_id"] for event in rows}) == 1
    assert not any(method == "STREAM" for method, _ in fake.request_log)


def test_repeated_downloads_of_same_course_keep_independent_history_and_confirmed_files(tmp_path: Path) -> None:
    service, fake, events = _service(tmp_path)
    resources = [Resource("Lecture", f"{ROOT}{number}.pdf") for number in (1, 2)]
    scan = _scan(service, _course(), resources)
    for resource in resources:
        fake.add_stream(resource.url, [make_pdf_bytes(resource.url)])

    first = service.download_courses([scan], {scan.course.id: {resources[0].url}}, Event())[0]
    first_history = deepcopy(vars(first))
    second = service.download_courses([scan], {scan.course.id: {resources[1].url}}, Event())[0]
    retry = service.download_courses([scan], {scan.course.id: set(first.selected_urls)}, Event())[0]

    assert len({first.id, second.id, retry.id}) == 3
    assert len({first.run_id, second.run_id, retry.run_id}) == 3
    assert all(item.id != item.course_id and item.category == "download" for item in (first, second, retry))
    assert first.selected_urls == retry.selected_urls == [resources[0].url]
    assert second.selected_urls == [resources[1].url]
    assert vars(first) == first_history
    assert first.new_count == second.new_count == 1
    assert retry.new_count == 0 and retry.skipped == 1
    assert set(service.snapshots) == {first.id, second.id, retry.id}
    assert [url for method, url in fake.request_log if method == "STREAM"] == [resource.url for resource in resources]
    assert {event.task_id for event in events if event.kind == "file"} == {first.id, second.id, retry.id}


def test_one_download_run_groups_distinct_course_tasks_without_reusing_course_ids(tmp_path: Path) -> None:
    service, fake, _ = _service(tmp_path)
    scans = [_scan(service, _course(str(number)), [Resource("Lecture", f"{ROOT}{number}.pdf")]) for number in (1, 2)]
    for scan in scans:
        fake.add_stream(scan.resources[0].resource.url, [make_pdf_bytes(scan.course.id)])

    snapshots = service.download_courses(scans, {scan.course.id: {scan.resources[0].resource.url} for scan in scans}, Event())

    assert len({snapshot.run_id for snapshot in snapshots}) == 1
    assert len({snapshot.id for snapshot in snapshots}) == 2
    assert [snapshot.course_id for snapshot in snapshots] == ["1", "2"]


def test_failed_urls_allow_precise_retry_without_expanding_same_named_confirmed_selection(tmp_path: Path) -> None:
    service, fake, _ = _service(tmp_path)
    resources = [Resource("Same name", f"{ROOT}{number}.pdf") for number in (1, 2)]
    scan = _scan(service, _course(), resources)
    fake.add_stream(resources[0].url, [b"<!doctype html><html>not a document</html>"])

    failed = service.download_courses([scan], {scan.course.id: {resources[0].url}}, Event())[0]

    assert failed.failed_urls == failed.selected_urls == [resources[0].url]
    assert failed.state == "partial_failed"
    fake.add_stream(resources[0].url, [make_pdf_bytes("valid retry")])
    retry = service.download_courses([scan], {scan.course.id: set(failed.failed_urls) & set(failed.selected_urls)}, Event())[0]
    assert retry.id != failed.id and retry.state == "completed"
    assert retry.selected_urls == [resources[0].url]
    assert not Path(scan.resources[1].path).exists()
    assert not any(url == resources[1].url for method, url in fake.request_log if method == "STREAM")


def test_cancelling_an_old_task_id_does_not_cancel_a_later_run_of_the_same_course(tmp_path: Path) -> None:
    service, fake, _ = _service(tmp_path)
    resources = [Resource("Lecture", f"{ROOT}{number}.pdf") for number in (1, 2)]
    scan = _scan(service, _course(), resources)
    for resource in resources:
        fake.add_stream(resource.url, [make_pdf_bytes(resource.url)])
    old = service.download_courses([scan], {scan.course.id: {resources[0].url}}, Event())[0]
    service.cancel_task(old.id)

    current = service.download_courses([scan], {scan.course.id: {resources[1].url}}, Event())[0]

    assert current.id != old.id and current.state == "completed"
    assert old.state == "completed"


def test_scan_task_cancellation_uses_its_own_identity_and_keeps_next_course(tmp_path: Path) -> None:
    service, fake, events = _service(tmp_path)
    courses = [_course("1"), _course("2")]
    for course in courses:
        fake.add_response(course.url, HttpResponse(200, '<a href="/mod/resource/view.php?id=1">Lecture.pdf</a>', course.url))

    def cancel_first(event: TaskEvent) -> None:
        events.append(event)
        if event.kind == "scan_progress" and event.course_id == "1" and event.state == "loading":
            service.cancel_task(event.task_id)

    service.on_event = cancel_first
    scans = service.scan_courses(courses, Event())

    assert scans[0].error == "gui.runtime.cancelled" and not scans[1].error
    assert not any(url == courses[0].url for method, url in fake.request_log)
    assert any(url == courses[1].url for method, url in fake.request_log)
    assert not service.snapshots


def test_committed_downloads_register_actual_directories_and_refresh_library_once(tmp_path: Path) -> None:
    library = Mock()
    fake = FakeHttpClient()
    service = ApplicationService(AppConfig(save_dir=str(tmp_path / "downloads"), file_keywords=[]), tmp_path / "state", client=fake, library=library)
    scans = [_scan(service, _course(str(number)), [Resource("Lecture", f"{ROOT}{number}.pdf")]) for number in (1, 2)]
    for scan in scans:
        fake.add_stream(scan.resources[0].resource.url, [make_pdf_bytes(scan.course.id)])

    results = service.download_courses(scans, {scan.course.id: {scan.resources[0].resource.url} for scan in scans}, Event())

    assert all(snapshot.state == "completed" for snapshot in results)
    assert library.register_course.call_count == 2
    for scan, call in zip(scans, library.register_course.call_args_list):
        assert call.args == (scan.course.id, scan.course.name, scan.save_dir)
        assert Path(scan.resources[0].path).exists()
    library.refresh.assert_called_once()


@pytest.mark.parametrize("failure_point", ["register", "refresh"])
def test_library_index_failure_never_relabels_a_committed_download(tmp_path: Path, failure_point: str) -> None:
    library = Mock()
    getattr(library, "register_course" if failure_point == "register" else "refresh").side_effect = OSError("synthetic index permission error")
    fake = FakeHttpClient()
    events: list[TaskEvent] = []
    service = ApplicationService(AppConfig(save_dir=str(tmp_path / "downloads"), file_keywords=[]), tmp_path / "state", events.append, fake, library=library)
    resource = Resource("Lecture", f"{ROOT}lecture.pdf")
    scan = _scan(service, _course(), [resource])
    fake.add_stream(resource.url, [make_pdf_bytes("committed document")])

    result = service.download_courses([scan], {scan.course.id: {resource.url}}, Event())[0]

    assert result.state == "completed" and result.new_count == 1 and result.error == ""
    assert Path(scan.resources[0].path).read_bytes() == make_pdf_bytes("committed document")
    assert any(event.key == "library.index_failed" and event.error for event in events)


def test_no_successful_files_means_no_library_registration(tmp_path: Path) -> None:
    library = Mock()
    fake = FakeHttpClient()
    service = ApplicationService(AppConfig(save_dir=str(tmp_path / "downloads"), file_keywords=[]), tmp_path / "state", client=fake, library=library)
    resource = Resource("Lecture", f"{ROOT}lecture.pdf")
    scan = _scan(service, _course(), [resource])
    fake.add_stream(resource.url, [b"not a PDF"])

    result = service.download_courses([scan], {scan.course.id: {resource.url}}, Event())[0]

    assert result.state == "partial_failed"
    library.register_course.assert_not_called()
    library.refresh.assert_not_called()


def test_directory_preferences_and_explicit_association_update_library_manifest(tmp_path: Path) -> None:
    library = Mock()
    service = ApplicationService(AppConfig(save_dir=str(tmp_path / "original")), tmp_path / "state", library=library)
    associated = tmp_path / "existing course"

    service.associate_directory("95383", str(associated), name="原始课程名称")
    updated = AppConfig(save_dir=str(tmp_path / "new destination"))
    service.update_config(updated)

    library.register_course.assert_called_once_with("95383", "原始课程名称", str(associated.resolve()))
    library.configure.assert_called_once_with(updated.save_dir)
    assert service.directory_for(_course()) == str(associated.resolve())


def test_cancelled_index_refresh_does_not_turn_successful_download_into_failure(tmp_path: Path) -> None:
    library = Mock()
    library.refresh.side_effect = ApplicationCancelled()
    events: list[TaskEvent] = []
    fake = FakeHttpClient()
    service = ApplicationService(AppConfig(save_dir=str(tmp_path / "downloads"), file_keywords=[]), tmp_path / "state", events.append, fake, library=library)
    resource = Resource("Lecture", f"{ROOT}lecture.pdf")
    scan = _scan(service, _course(), [resource])
    fake.add_stream(resource.url, [make_pdf_bytes("committed")])

    result = service.download_courses([scan], {scan.course.id: {resource.url}}, Event())[0]

    assert result.state == "completed" and result.error == ""
    assert any(event.kind == "library" and event.state == "pending" for event in events)



def test_real_library_reads_committed_download_from_an_associated_external_directory(tmp_path: Path) -> None:
    service, fake, events = _service(tmp_path)
    course = _course(name="原始课程名称")
    associated = tmp_path / "already organised course"
    service.associate_directory(course.id, str(associated), name=course.name)
    resource = Resource("Lecture", f"{ROOT}lecture.pdf", filename="Lecture.pdf")
    scan = _scan(service, course, [resource])
    fake.add_stream(resource.url, [make_pdf_bytes("shared indexed document")])

    result = service.download_courses([scan], {course.id: {resource.url}}, Event())[0]

    assert result.state == "completed"
    index = service.library.get_index()
    materials = index.all_materials()
    assert len(materials) == 1
    assert Path(materials[0].path) == Path(scan.resources[0].path)
    assert materials[0].course == course.name
    assert any(event.kind == "library" and event.state == "updated" for event in events)



@pytest.mark.parametrize("failed_file", ["manual", "mapping"])
def test_config_update_keeps_old_directory_mapping_if_any_commit_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failed_file: str,
) -> None:
    import os

    service = ApplicationService(AppConfig(save_dir=str(tmp_path / "old-root")), tmp_path / "state")
    selected = _course("1")
    service.directory_for(selected)
    original = service.config
    before_mapping = service._mapping_path.read_bytes()
    before_manual = service._manual_path.read_bytes()
    before_directories = dict(service._directories)
    failing_path = service._manual_path if failed_file == "manual" else service._mapping_path
    original_replace = os.replace

    def replace(source: str | Path, destination: str | Path) -> None:
        if Path(destination) == failing_path:
            raise PermissionError("Simulated directory commit failure")
        original_replace(source, destination)

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", replace)
        with pytest.raises(PermissionError, match="Simulated directory commit failure"):
            service.update_config(AppConfig(save_dir=str(tmp_path / "new-root")))
    assert service.config is original and service._directories == before_directories
    assert service._mapping_path.read_bytes() == before_mapping
    assert service._manual_path.read_bytes() == before_manual
