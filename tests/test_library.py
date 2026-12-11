"""Offline shared-catalogue contracts; no GUI, network, or real documents."""
from __future__ import annotations

from dataclasses import replace
import json
import os
from pathlib import Path

import pytest

from moodle_scraper import library as module
from moodle_scraper.library import LibraryError, LibraryService, material_metadata, safe_material_path
from moodle_scraper.study.index import CourseIndex


@pytest.fixture()
def library(tmp_path: Path) -> LibraryService:
    root = tmp_path / "downloads"
    (root / "COMP1511").mkdir(parents=True)
    (root / "COMP1511/Week1_Lecture.txt").write_text("pointers and memory 中文", encoding="utf-8")
    return LibraryService(tmp_path / "app/library.json", default_root=root)


def test_published_index_is_versioned_and_visible_to_an_existing_reader(library: LibraryService) -> None:
    reader = LibraryService(library.manifest_path)
    assert not reader.status()["indexed"]
    first = library.refresh()
    assert reader.get_index().revision == first.revision
    target = Path(first.root) / "COMP1511/Week2_Lecture.txt"
    target.write_text("fresh linked lists", encoding="utf-8")
    assert len(reader.material_rows()) == 1
    second = library.refresh()
    assert second.revision != first.revision
    assert reader.status()["materials"] == 2
    assert reader.get_index().revision == second.revision


def test_status_and_rows_never_scan_or_extract(library: LibraryService, monkeypatch: pytest.MonkeyPatch) -> None:
    library.refresh()
    reader = LibraryService(library.manifest_path)
    def forbidden(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("Read-only catalogue access must not extract or scan")
    monkeypatch.setattr(LibraryService, "_walk", forbidden)
    monkeypatch.setattr("moodle_scraper.material_text.read_material_text", forbidden)
    assert reader.get_index().all_materials()[0].text == "pointers and memory 中文"
    assert reader.material_rows()[0]["text_state"] == "available"
    assert reader.status()["materials"] == 1


def test_explicit_association_authorizes_only_that_directory(library: LibraryService, tmp_path: Path) -> None:
    associated = tmp_path / "old-course"
    associated.mkdir()
    (associated / "Lab_Week3.txt").write_text("original linked course", encoding="utf-8")
    sibling = tmp_path / "private.txt"
    sibling.write_text("not a course", encoding="utf-8")
    library.register_course("123", "Original Moodle name", associated)
    index = library.refresh()
    rows = library.material_rows()
    external = next(item for item in rows if item["course"] == "Original Moodle name")
    assert external["path"] == str(associated / "Lab_Week3.txt")
    assert external["relative_path"].startswith("@courses/") and ".." not in external["relative_path"]
    sample = index.all_materials()[0]
    assert safe_material_path(index, replace(sample, path=str(sibling))) is None
    identifier = external["id"]
    (associated / "Lab_Week3.txt").write_text("updated content", encoding="utf-8")
    library.refresh()
    assert next(row for row in library.material_rows() if row["course"] == "Original Moodle name")["id"] == identifier


def test_default_root_and_associated_subfolder_do_not_duplicate_files(library: LibraryService) -> None:
    root = Path(library.get_index().root)
    library.register_course("123", "Actual course name", root / "COMP1511")
    index = library.refresh()
    assert index.course_names() == ["Actual course name"]
    assert len(index.all_materials()) == 1
    assert index.all_materials()[0].rel_path == "Week1_Lecture.txt"


def test_configuration_changes_are_atomic_and_preserve_other_instances_associations(library: LibraryService, tmp_path: Path) -> None:
    second = LibraryService(library.manifest_path)
    one, two = tmp_path / "one", tmp_path / "two"
    one.mkdir()
    two.mkdir()
    library.register_course("one", "Course one", one)
    second.register_course("two", "Course two", two)
    manifest = json.loads(library.manifest_path.read_text(encoding="utf-8"))
    assert set(manifest["courses"]) == {"one", "two"}
    previous = manifest["revision"]
    second.register_course("two", "Course two", two)
    assert json.loads(library.manifest_path.read_text(encoding="utf-8"))["revision"] == previous


def test_changed_root_immediately_reauthorizes_existing_snapshot(library: LibraryService, tmp_path: Path) -> None:
    library.refresh()
    reader = LibraryService(library.manifest_path)
    assert reader.status()["materials"] == 1
    new_root = tmp_path / "new-root"
    new_root.mkdir()
    library.configure(new_root)
    assert reader.status()["materials"] == 0
    assert reader.status()["needs_refresh"]
    assert reader.status()["root"] == str(new_root)


def test_failed_scan_keeps_published_bytes_and_cached_index(library: LibraryService, monkeypatch: pytest.MonkeyPatch) -> None:
    previous = library.refresh()
    original = library.index_path.read_bytes()
    def fail(*_args: object) -> object:
        raise PermissionError("synthetic unavailable directory")
    monkeypatch.setattr(library, "_walk", fail)
    with pytest.raises(PermissionError):
        library.refresh()
    assert library.index_path.read_bytes() == original
    assert library.get_index().revision == previous.revision
    assert len(library.material_rows()) == 1


def test_atomic_replace_failure_does_not_publish_a_partial_index(library: LibraryService, monkeypatch: pytest.MonkeyPatch) -> None:
    previous = library.refresh()
    original = library.index_path.read_bytes()
    def fail(*_args: object) -> None:
        raise PermissionError("synthetic replace failure")
    monkeypatch.setattr(module.os, "replace", fail)
    with pytest.raises(PermissionError):
        library.refresh()
    assert library.index_path.read_bytes() == original
    assert library.get_index().revision == previous.revision
    assert not list(library.index_path.parent.glob("*.part"))


def test_cancellation_retains_last_generation(library: LibraryService) -> None:
    previous = library.refresh()
    original = library.index_path.read_bytes()
    class Cancelled(Exception):
        pass
    checks = 0
    def check() -> None:
        nonlocal checks
        checks += 1
        if checks >= 4:
            raise Cancelled
    with pytest.raises(Cancelled):
        library.refresh(check_cancelled=check)
    assert library.index_path.read_bytes() == original
    assert library.get_index().revision == previous.revision


def test_manifest_change_during_scan_is_not_published(library: LibraryService, tmp_path: Path) -> None:
    library.refresh()
    original = library.index_path.read_bytes()
    associated = tmp_path / "new-course"
    associated.mkdir()
    checks = 0
    def check() -> None:
        nonlocal checks
        checks += 1
        if checks == 3:
            library.register_course("new", "New course", associated)
    with pytest.raises(LibraryError, match="changed during indexing"):
        library.refresh(check_cancelled=check)
    assert library.index_path.read_bytes() == original
    assert library.status()["needs_refresh"]


def test_an_older_scan_cannot_overwrite_a_newer_published_generation(library: LibraryService) -> None:
    library.refresh()
    other = LibraryService(library.manifest_path)
    newer_revision = ""
    checks = 0
    def check() -> None:
        nonlocal checks, newer_revision
        checks += 1
        if checks == 3:
            newer_revision = other.refresh().revision
    with pytest.raises(LibraryError, match="newer library index"):
        library.refresh(check_cancelled=check)
    assert library.get_index().revision == newer_revision


def test_corrupt_index_replacement_retains_last_valid_generation(library: LibraryService) -> None:
    previous = library.refresh()
    library.index_path.write_text("{broken", encoding="utf-8")
    assert library.get_index().revision == previous.revision
    assert library.status()["error"] == "index_unreadable"
    assert len(library.material_rows()) == 1


def test_saved_index_cannot_authorize_a_new_directory(library: LibraryService, tmp_path: Path) -> None:
    library.refresh()
    envelope = json.loads(library.index_path.read_text(encoding="utf-8"))
    sample = envelope["index"]["courses"]["COMP1511"][0]
    outside = tmp_path / "outside.txt"
    outside.write_text("outside secret", encoding="utf-8")
    sample.update(path=str(outside), text="outside secret")
    envelope["revision"] = "replacement"
    library.index_path.write_text(json.dumps(envelope), encoding="utf-8")
    assert LibraryService(library.manifest_path).material_rows() == []


def test_missing_declared_directory_does_not_block_other_sources(library: LibraryService, tmp_path: Path) -> None:
    first = library.refresh()
    library.register_course("missing", "Missing course", tmp_path / "missing")
    refreshed = library.refresh()
    assert refreshed.revision != first.revision
    assert refreshed.all_materials() == first.all_materials()


def test_missing_course_keeps_metadata_and_can_resume_indexing(library: LibraryService, tmp_path: Path) -> None:
    associated = tmp_path / "old-course"
    associated.mkdir()
    material = associated / "Old lecture.txt"
    material.write_text("Old preview", encoding="utf-8")
    library.register_course("old", "Old course", associated)
    previous = library.refresh()
    moved = associated.rename(tmp_path / "moved")
    (Path(previous.root) / "COMP1511/New Lecture.txt").write_text("New content", encoding="utf-8")
    refreshed = library.refresh()
    assert refreshed.revision != previous.revision
    reader = LibraryService(library.manifest_path)
    rows = {item["name"]: item for item in reader.material_rows()}
    assert rows["New Lecture"]["text"] == "New content"
    old = rows["Old lecture"]
    assert old["course"] == "Old course" and not old["available"] and old["index_stale"] and old["text"] == ""

    (moved / material.name).write_text("Updated lecture after restoring the folder", encoding="utf-8")
    moved.rename(associated)
    restored = library.refresh()
    assert restored.revision != refreshed.revision
    row = next(item for item in reader.material_rows() if item["course"] == "Old course")
    assert row["id"] == old["id"] and row["available"] and not row["index_stale"]
    assert row["text"] == "Updated lecture after restoring the folder"


def test_permission_denied_course_retains_previous_generation(
    library: LibraryService, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    course = tmp_path / "restricted"
    course.mkdir()
    (course / "Lecture.txt").write_text("previously accessible", encoding="utf-8")
    library.register_course("old", "Old course", course)
    previous = library.refresh()
    original = library.index_path.read_bytes()
    scandir = module.os.scandir

    def guarded_scandir(path: Path) -> object:
        if path == course:
            raise PermissionError("synthetic denied course")
        return scandir(path)

    monkeypatch.setattr(module.os, "scandir", guarded_scandir)
    with pytest.raises(PermissionError, match="denied course"):
        library.refresh()
    assert library.index_path.read_bytes() == original
    assert library.get_index().revision == previous.revision


def test_unused_default_root_need_not_exist_to_index_an_associated_course(tmp_path: Path) -> None:
    missing_root = tmp_path / "not-created-downloads"
    associated = tmp_path / "existing-course"
    associated.mkdir()
    (associated / "Week1.txt").write_text("existing source", encoding="utf-8")
    service = LibraryService(tmp_path / "app/library.json", default_root=missing_root)
    service.register_course("123", "Existing course", associated)
    assert len(service.refresh().all_materials()) == 1
    assert not missing_root.exists()


def test_disappeared_previously_indexed_root_keeps_the_last_generation(library: LibraryService) -> None:
    previous = library.refresh()
    root = Path(previous.root)
    root.rename(root.with_name("temporarily-moved"))
    with pytest.raises(LibraryError, match="unavailable"):
        library.refresh()
    assert library.get_index().revision == previous.revision
    assert library.status()["materials"] == 1


def test_hidden_browser_and_partial_files_are_excluded(library: LibraryService) -> None:
    root = Path(library.get_index().root)
    for filename in (".hidden.txt", "browser-profiles/secrets.txt", "BROWSER-PROFILES/secrets.txt", ".hidden/notes.txt", "COMP1511/file.txt.part"):
        path = root / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("excluded document", encoding="utf-8")
    library.refresh()
    assert len(library.material_rows()) == 1


def test_outside_symlink_is_never_extracted(library: LibraryService, tmp_path: Path) -> None:
    outside = tmp_path / "outside.txt"
    outside.write_text("outside secret", encoding="utf-8")
    link = Path(library.get_index().root) / "COMP1511/linked.txt"
    try:
        link.symlink_to(outside)
    except OSError:
        pytest.skip("This Windows account cannot create symlinks")
    library.refresh()
    assert len(library.material_rows()) == 1


def test_metadata_uses_current_file_stat_and_explicit_preview_state(library: LibraryService) -> None:
    index = library.refresh()
    material = index.all_materials()[0]
    first = material_metadata(index, material)
    Path(material.path).write_text("changed source content", encoding="utf-8")
    current = material_metadata(index, material)
    assert current["index_stale"] and current["text_state"] == "available"
    assert first["id"] == current["id"]


@pytest.mark.parametrize("legacy", [False, True])
def test_retargeted_preview_is_stale_even_with_same_size_and_time(
    library: LibraryService, monkeypatch: pytest.MonkeyPatch, legacy: bool,
) -> None:
    root = Path(library.get_index().root)
    source = root / "COMP1511/Week1_Lecture.txt"
    destination = source.with_name("Week2_Lecture.txt")
    original_stat = source.stat()
    destination.write_bytes(b"n" * original_stat.st_size)
    os.utime(destination, ns=(original_stat.st_atime_ns, original_stat.st_mtime_ns))
    index = library.refresh()
    item = next(item for item in index.all_materials() if item.path == str(source))
    if legacy:
        index = CourseIndex(index.root, index.generated_at, index.courses)

    resolve = Path.resolve

    def resolve_with_link(path: Path, strict: bool = False) -> Path:
        # Simulate a retargeted file without requiring Windows symlink privileges.
        return destination if path == source else resolve(path, strict=strict)

    monkeypatch.setattr(Path, "resolve", resolve_with_link)
    metadata = material_metadata(index, item)
    assert metadata["available"] and metadata["path"] == str(destination)
    assert metadata["index_stale"] and metadata["indexed_text_chars"] == 0


def test_invalid_manifest_fails_closed_without_replacing_it(library: LibraryService) -> None:
    library.manifest_path.write_text('{"version":1,"root":"relative","revision":"x","courses":{}}', encoding="utf-8")
    with pytest.raises(LibraryError):
        library.get_index()
    with pytest.raises(LibraryError):
        LibraryService(library.manifest_path, default_root="C:/ignored")


def test_missing_published_snapshot_keeps_cache_but_requires_refresh(library: LibraryService) -> None:
    previous = library.refresh()
    library.index_path.unlink()
    assert library.get_index().revision == previous.revision
    status = library.status()
    assert status["needs_refresh"] and status["error"] == "index_missing"
    assert LibraryService(library.manifest_path).status()["materials"] == 0
    library.refresh()
    assert not library.status()["needs_refresh"] and not library.status()["error"]


def test_unreadable_published_snapshot_requires_refresh(library: LibraryService) -> None:
    previous = library.refresh()
    library.index_path.write_text("{broken", encoding="utf-8")
    assert library.get_index().revision == previous.revision
    assert library.status()["needs_refresh"]


@pytest.mark.parametrize("courses", [[], "invalid", 42, {"COMP1511": "invalid"}, {"COMP1511": 42}])
def test_schema_corrupt_snapshot_never_replaces_valid_cache(library: LibraryService, courses: object) -> None:
    previous = library.refresh()
    envelope = json.loads(library.index_path.read_text(encoding="utf-8"))
    envelope["revision"] = "corrupt-replacement"
    envelope["index"]["courses"] = courses
    library.index_path.write_text(json.dumps(envelope), encoding="utf-8")
    current = library.get_index()
    assert current.revision == previous.revision and len(current.all_materials()) == 1
    assert library.status()["error"] == "index_unreadable" and library.status()["needs_refresh"]

    reader = LibraryService(library.manifest_path)
    assert reader.get_index().all_materials() == []
    repaired = reader.refresh()
    assert repaired.revision not in {previous.revision, envelope["revision"]}
    assert repaired.all_materials() == previous.all_materials()
    assert library.status()["revision"] == repaired.revision and not library.status()["needs_refresh"]


def test_refresh_reuses_published_previews_and_only_extracts_changed_files(
    library: LibraryService, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from moodle_scraper import material_text

    root = Path(library.get_index().root)
    for number in range(12):
        (root / "COMP1511" / f"notes_{number}.txt").write_text(f"Original note {number}", encoding="utf-8")
    original = material_text.read_material_text
    calls: list[Path] = []

    def record(path: str | Path, offset: int = 0, length: int = 6000) -> dict:
        calls.append(Path(path))
        return original(path, offset, length)

    monkeypatch.setattr(material_text, "read_material_text", record)
    first = library.refresh()
    assert len(calls) == 13
    calls.clear()
    # Reuse must survive restart and libraries larger than the extractor's LRU.
    reader = LibraryService(library.manifest_path)
    second = reader.refresh()
    assert not calls and second.all_materials() == first.all_materials()
    changed = root / "COMP1511/notes_5.txt"
    changed.write_text("An edited original source document", encoding="utf-8")
    updated = reader.refresh()
    assert calls == [changed]
    assert next(item for item in updated.all_materials() if item.path == str(changed)).text == "An edited original source document"


@pytest.mark.parametrize("state,reason", [("error", "read_failed"), ("unavailable", "file_size_limit")])
def test_refresh_retries_unsuccessful_extraction_even_when_file_is_unchanged(
    library: LibraryService, monkeypatch: pytest.MonkeyPatch, state: str, reason: str,
) -> None:
    from moodle_scraper import material_text

    original = material_text.read_material_text
    attempts = 0

    def intermittent(path: str | Path, offset: int = 0, length: int = 6000) -> dict:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return {"text": "", "text_state": state, "reason": reason}
        return original(path, offset, length)

    monkeypatch.setattr(material_text, "read_material_text", intermittent)
    assert library.refresh().all_materials()[0].text == ""
    assert library.refresh().all_materials()[0].text == "pointers and memory 中文"
    assert attempts == 2
