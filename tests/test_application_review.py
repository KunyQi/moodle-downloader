"""Regression coverage for persistence failures and incomplete scans."""
from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path
from threading import Event

import pytest

from moodle_scraper.application import ApplicationService
from moodle_scraper.config import AppConfig
from moodle_scraper.events import TaskEvent
from moodle_scraper.http import FakeHttpClient, HttpDownloadTarget, HttpResponse
from moodle_scraper.scanner import CourseInfo
from pdf_fixtures import make_pdf_bytes

ROOT = "https://moodle.telt.unsw.edu.au/"


def course() -> CourseInfo:
    return CourseInfo("1", "Physics", ROOT + "course/view.php?id=1")


@pytest.mark.parametrize("first_is_legacy", [False, True])
def test_download_names_keep_url_ownership_across_scans_and_restarts(
    tmp_path: Path, first_is_legacy: bool,
) -> None:
    fake = FakeHttpClient()
    current = course()
    first_url = ROOT + "mod/resource/view.php?id=11"
    second_url = ROOT + "mod/resource/view.php?id=12"
    first_pdf, second_pdf = make_pdf_bytes("first"), make_pdf_bytes("second")
    config = AppConfig(save_dir=str(tmp_path / "materials"), file_keywords=[])
    service = ApplicationService(config, tmp_path / "first-state", client=fake)
    directory = Path(service.directory_for(current))
    if first_is_legacy:
        directory.mkdir(parents=True)
        (directory / "Lecture.pdf").write_bytes(first_pdf)

    fake.add_response(current.url, HttpResponse(200, f'<a href="{first_url}">Lecture.pdf</a>', current.url))
    fake.add_stream(first_url, [first_pdf])
    first_scan = service.scan_courses([current], Event())[0]
    first = first_scan.resources[0]
    assert first.exists is first_is_legacy
    assert ("STREAM", first_url) not in fake.request_log
    if not first_is_legacy:
        assert not directory.exists()
        result = service.download_courses([first_scan], {current.id: {first_url}}, Event())[0]
        assert result.state == "completed" and result.new_count == 1

    fake.add_response(current.url, HttpResponse(200, f'<a href="{second_url}">lecture.pdf</a>', current.url))
    fake.add_stream(second_url, [second_pdf])
    restored = ApplicationService(config, tmp_path / "second-state", client=fake)
    second_scan = restored.scan_courses([current], Event())[0]
    second = second_scan.resources[0]
    assert not second.exists and second.selected
    assert Path(first.path).name.casefold() != Path(second.path).name.casefold()
    result = restored.download_courses([second_scan], {current.id: {second_url}}, Event())[0]
    assert result.state == "completed" and result.new_count == 1
    assert Path(first.path).read_bytes() == first_pdf
    assert Path(second.path).read_bytes() == second_pdf

    fake.add_response(current.url, HttpResponse(
        200, f'<a href="{second_url}">Lecture.pdf</a><a href="{first_url}">Renamed lecture.pdf</a>', current.url,
    ))
    rescanned = restored.scan_courses([current], Event())[0].resources
    assert {item.resource.url: (item.path, item.exists) for item in rescanned} == {
        first_url: (first.path, True), second_url: (second.path, True),
    }


def test_stale_preview_cannot_take_name_claimed_by_another_course(tmp_path: Path) -> None:
    fake = FakeHttpClient()
    courses = [course(), CourseInfo("2", "Math", ROOT + "course/view.php?id=2")]
    urls = [ROOT + f"mod/resource/view.php?id={offset}" for offset in (11, 12)]
    pdfs = [make_pdf_bytes(item.name) for item in courses]
    shared = tmp_path / "shared"
    service = ApplicationService(AppConfig(file_keywords=[], save_dir=str(tmp_path)), tmp_path / "state", client=fake)
    for item, url, pdf in zip(courses, urls, pdfs):
        service.associate_directory(item.id, str(shared), name=item.name)
        fake.add_response(item.url, HttpResponse(200, f'<a href="{url}">Lecture.pdf</a>', item.url))
        fake.add_stream(url, [pdf])

    batch = service.scan_courses(courses, Event())
    assert batch[0].resources[0].path != batch[1].resources[0].path
    assert not shared.exists()

    independent_previews = [service.scan_courses([item], Event())[0] for item in courses]
    assert independent_previews[0].resources[0].path == independent_previews[1].resources[0].path
    downloads = service.download_courses(independent_previews, {
        item.id: {url} for item, url in zip(courses, urls)
    }, Event())
    assert [(item.new_count, item.skipped) for item in downloads] == [(1, 0), (1, 0)]
    rescanned = service.scan_courses(courses, Event())
    assert all(item.resources[0].exists for item in rescanned)
    assert [Path(item.resources[0].path).read_bytes() for item in rescanned] == pdfs


def test_resource_format_change_still_reserves_its_old_filename(tmp_path: Path) -> None:
    class Client(FakeHttpClient):
        filenames: dict[str, str]

        def resolve_resource(self, url: str, *, timeout: int = 30) -> HttpDownloadTarget:
            return HttpDownloadTarget(url, self.filenames[url])

    fake = Client()
    current = course()
    url = ROOT + "mod/resource/view.php?id=11"
    other = ROOT + "mod/resource/view.php?id=12"
    fake.filenames = {url: "Lecture.pdf", other: "Lecture.pdf"}
    pdf = make_pdf_bytes("original")
    fake.add_stream(url, [pdf])
    fake.add_response(current.url, HttpResponse(200, f'<a href="{url}">Lecture</a>', current.url))
    config = AppConfig(save_dir=str(tmp_path / "materials"), file_keywords=[], file_extensions=[".pdf", ".txt"])
    service = ApplicationService(config, tmp_path / "state", client=fake)
    original = service.scan_courses([current], Event())[0]
    result = service.download_courses([original], {current.id: {url}}, Event())[0]
    assert result.new_count == 1
    old_path = Path(original.resources[0].path)

    fake.filenames[url] = "Lecture.txt"
    notes = b"Replacement lecture text"
    fake.add_stream(url, [notes])
    changed = service.scan_courses([current], Event())[0]
    new_path = Path(changed.resources[0].path)
    assert new_path.suffix == ".txt" and not changed.resources[0].exists
    assert service.download_courses([changed], {current.id: {url}}, Event())[0].new_count == 1
    assert new_path.read_bytes() == notes
    assert old_path.read_bytes() == pdf

    fake.add_response(current.url, HttpResponse(200, f'<a href="{other}">Lecture</a>', current.url))
    resource = service.scan_courses([current], Event())[0].resources[0]
    assert Path(resource.path) != old_path and not resource.exists


def test_first_mapping_save_failure_is_not_cached(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    service = ApplicationService(AppConfig(save_dir=str(tmp_path / "materials")), tmp_path / "state")
    original_replace = os.replace

    def fail_mapping(source: str | Path, destination: str | Path) -> None:
        if Path(destination) == service._mapping_path:
            raise PermissionError("mapping locked")
        original_replace(source, destination)

    monkeypatch.setattr(os, "replace", fail_mapping)
    for _ in range(2):
        with pytest.raises(PermissionError, match="mapping locked"):
            service.directory_for(course())
        assert not service._directories
        assert not service._mapping_path.exists()
        assert not service._manual_path.exists()
        assert not list(service.data_dir.glob("*.part"))


@pytest.mark.parametrize("failed_file", ["manual", "mapping"])
def test_association_failure_rolls_back_memory_and_disk_then_retries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failed_file: str,
) -> None:
    config = AppConfig(save_dir=str(tmp_path / "old-root"))
    service = ApplicationService(config, tmp_path / "state")
    automatic = service.directory_for(course())
    before = {path: path.read_bytes() for path in (service._mapping_path, service._manual_path)}
    failing_path = service._manual_path if failed_file == "manual" else service._mapping_path
    original_replace = os.replace

    def replace(source: str | Path, destination: str | Path) -> None:
        if Path(destination) == failing_path:
            raise PermissionError("selected file locked")
        original_replace(source, destination)

    selected = tmp_path / "existing collection"
    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", replace)
        with pytest.raises(PermissionError, match="selected file locked"):
            service.associate_directory("1", str(selected))
    assert service._directories == {"1": automatic}
    assert not service._manual_directories
    assert all(path.read_bytes() == data for path, data in before.items())
    assert not list(service.data_dir.glob("*.part"))
    restored = ApplicationService(config, service.data_dir)
    restored.update_config(AppConfig(save_dir=str(tmp_path / "new-root")))
    assert Path(restored.directory_for(course())).parent == tmp_path / "new-root"
    service.associate_directory("1", str(selected))
    assert service.directory_for(course()) == str(selected)
    assert ApplicationService(config, service.data_dir).directory_for(course()) == str(selected)


def test_failed_commit_and_rollback_preserve_original_manual_mapping_for_recovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    config = AppConfig(save_dir=str(tmp_path / "materials"))
    service = ApplicationService(config, tmp_path / "state")
    automatic = service.directory_for(course())
    old_mapping = service._mapping_path.read_bytes()
    old_manual = service._manual_path.read_bytes()
    original_replace = os.replace

    def fail_commit_and_rollback(source: str | Path, destination: str | Path) -> None:
        if Path(destination) == service._mapping_path:
            raise PermissionError("mapping commit locked")
        if Path(source).name.endswith(".rollback.part"):
            raise PermissionError("manual rollback locked")
        original_replace(source, destination)

    monkeypatch.setattr(os, "replace", fail_commit_and_rollback)
    with pytest.raises(OSError) as error:
        service.associate_directory("1", str(tmp_path / "selected"))
    backups = list(service.data_dir.glob("*.rollback.part"))
    assert len(backups) == 1 and backups[0].read_bytes() == old_manual
    assert "mapping commit locked" in str(error.value)
    assert "manual rollback locked" in str(error.value)
    assert str(backups[0]) in str(error.value)
    assert isinstance(error.value.__cause__, PermissionError)
    assert service._mapping_path.read_bytes() == old_mapping
    assert service._directories == {"1": automatic} and not service._manual_directories
    assert list(service.data_dir.glob("*.part")) == backups


def test_failed_rollback_of_initial_manual_file_explains_how_to_restore_absence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = ApplicationService(AppConfig(save_dir=str(tmp_path / "materials")), tmp_path / "state")
    automatic = service.directory_for(course())
    service._manual_path.unlink()
    original_replace = os.replace
    original_unlink = Path.unlink

    def fail_mapping(source: str | Path, destination: str | Path) -> None:
        if Path(destination) == service._mapping_path:
            raise PermissionError("mapping commit locked")
        original_replace(source, destination)

    def fail_manual_removal(path: Path, missing_ok: bool = False) -> None:
        if path == service._manual_path:
            raise PermissionError("manual removal locked")
        original_unlink(path, missing_ok=missing_ok)

    monkeypatch.setattr(os, "replace", fail_mapping)
    monkeypatch.setattr(Path, "unlink", fail_manual_removal)
    with pytest.raises(OSError) as error:
        service.associate_directory("1", str(tmp_path / "selected"))
    assert "mapping commit locked" in str(error.value)
    assert "manual removal locked" in str(error.value)
    assert f"remove {service._manual_path}" in str(error.value)
    assert service._directories == {"1": automatic} and not service._manual_directories


def test_staged_file_cleanup_failure_does_not_roll_back_a_committed_save(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    config = AppConfig(save_dir=str(tmp_path / "materials"))
    service = ApplicationService(config, tmp_path / "state")
    service.directory_for(course())
    selected = str(tmp_path / "selected")
    original_unlink = Path.unlink

    def fail_cleanup(path: Path, missing_ok: bool = False) -> None:
        if path.name.endswith(".part"):
            raise PermissionError("temporary file cleanup locked")
        original_unlink(path, missing_ok=missing_ok)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "unlink", fail_cleanup)
        service.associate_directory("1", selected)
    assert service.directory_for(course()) == selected
    restored = ApplicationService(config, service.data_dir)
    assert restored.directory_for(course()) == selected
    assert "1" in restored._manual_directories


def test_partial_scan_keeps_downloadable_files_and_structured_warnings(tmp_path: Path) -> None:
    fake = FakeHttpClient()
    current = course()
    file_url = ROOT + "mod/resource/view.php?id=11"
    bad_page = ROOT + "mod/page/view.php?id=12"
    fake.add_response(current.url, HttpResponse(200,
        f'<a href="{file_url}">Lecture</a><a href="{bad_page}">Weekly notes</a>', current.url))
    fake.add_response(bad_page, HttpResponse(503, "unavailable", bad_page))
    fake.add_stream(file_url, [make_pdf_bytes("available")])
    events: list[TaskEvent] = []
    service = ApplicationService(AppConfig(save_dir=str(tmp_path / "materials"), file_keywords=[]),
                                 tmp_path / "state", events.append, fake)
    scan = service.scan_courses([current], Event())[0]
    assert not scan.error and len(scan.resources) == 1
    assert len(scan.warnings) == 1
    warning = scan.warnings[0]
    assert warning.course_id == current.id and warning.resource_url == bad_page
    assert warning.name == "Weekly notes" and warning.key == "scanner.subpage_failed"
    assert any(event.kind == "scan_warning" and event.task_id for event in events)
    assert next(iter(service.scan_snapshots.values())).state == "partial_failed"
    snapshot = service.download_courses([scan], {"1": {file_url}}, Event())[0]
    assert snapshot.state == "completed" and snapshot.new_count == 1


def test_configured_timeout_reaches_scan_metadata_and_download(tmp_path: Path) -> None:
    class ObservedClient(FakeHttpClient):
        observed: list[tuple[str, int]]

        def __init__(self) -> None:
            super().__init__()
            self.observed = []

        def get(self, url: str, *, timeout: int = 30) -> HttpResponse:
            self.observed.append(("get", timeout))
            return super().get(url, timeout=timeout)

        def resolve_resource(self, url: str, *, timeout: int = 30) -> HttpDownloadTarget:
            self.observed.append(("resolve", timeout))
            return HttpDownloadTarget(url)

        def get_stream(self, url: str, *, timeout: int = 30, chunk_size: int = 8192) -> Iterator[bytes]:
            self.observed.append(("stream", timeout))
            yield from super().get_stream(url, timeout=timeout, chunk_size=chunk_size)

    fake = ObservedClient()
    file_url = ROOT + "mod/resource/view.php?id=11"
    fake.add_response(course().url, HttpResponse(200, f'<a href="{file_url}">Lecture</a>', course().url))
    fake.add_stream(file_url, [make_pdf_bytes("timeout")])
    service = ApplicationService(AppConfig(save_dir=str(tmp_path / "materials"), file_keywords=[], request_timeout=7),
                                 tmp_path / "state", client=fake)
    scan = service.scan_courses([course()], Event())[0]
    service.download_courses([scan], {"1": {file_url}}, Event())
    assert {kind for kind, _ in fake.observed} >= {"get", "resolve", "stream"}
    assert all(timeout == 7 for _, timeout in fake.observed)
