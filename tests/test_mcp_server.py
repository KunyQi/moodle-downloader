"""Offline MCP contracts: local materials, bounded reads and root isolation."""
from __future__ import annotations

from dataclasses import replace
import io
import json
import os
from pathlib import Path

import pytest

from moodle_scraper import __version__, mcp_server as mcp
from moodle_scraper.library import LibraryService
from moodle_scraper.study.index import CourseIndex, Material, save_index


@pytest.fixture()
def index(tmp_path: Path) -> CourseIndex:
    for name, text in {
        "COMP1511/Week1_Lecture.txt": "pointers and memory\n" + "alpha beta gamma\n" * 40,
        "COMP1511/Week2_Lecture.txt": "linked lists",
        "COMP1511/Lab_03.txt": "this lab covers quantum tunnelling",
        "COMP1511/notes/cheatsheet.md": "original 中文 notes",
        "PHYS1231/Assignment_1.txt": "wave equation",
        "PHYS1231/quantum.txt": "quantum mechanics",
    }.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    result = mcp.load_server_index(root=tmp_path)
    next(item for item in result.all_materials() if item.rel_path == "Lab_03.txt").week = 3
    return result


def call(index: CourseIndex, tool: str, arguments: object = None) -> dict:
    params = {"name": tool}
    if arguments is not None:
        params["arguments"] = arguments
    result = mcp.handle_request({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": params}, index)
    assert result is not None
    return result


def data(response: dict) -> dict:
    assert response["result"]["content"][0]["type"] == "text"
    return response["result"]["structuredContent"]


def serve_messages(messages: list[object], **options: object) -> list[dict]:
    output = io.StringIO()
    mcp.serve(stdin=io.StringIO("\n".join(json.dumps(item, ensure_ascii=False) for item in messages) + "\n"), stdout=output, **options)
    assert output.getvalue().isascii()
    return [json.loads(line) for line in output.getvalue().splitlines()]


@pytest.mark.parametrize("version", mcp.SUPPORTED_PROTOCOL_VERSIONS)
def test_initialize_negotiates_supported_legacy_versions(index: CourseIndex, version: str) -> None:
    result = mcp.handle_request({"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": {"protocolVersion": version}}, index)
    assert result["id"] == 0
    assert result["result"]["protocolVersion"] == version
    assert result["result"]["serverInfo"] == {"name": mcp.SERVER_NAME, "version": __version__}
    assert result["result"]["capabilities"] == {"tools": {}}


def test_initialize_reports_supported_version_instead_of_claiming_future_compatibility(index: CourseIndex) -> None:
    result = mcp.handle_request({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2099-01-01"}}, index)
    assert result["result"]["protocolVersion"] == mcp.PROTOCOL_VERSION
    assert mcp.handle_request({"jsonrpc": "2.0", "id": 1, "method": "initialize"}, index)["result"]["protocolVersion"] == mcp.PROTOCOL_VERSION


def test_five_material_tools_have_strict_schemas_and_no_planner_dependency(index: CourseIndex) -> None:
    result = mcp.handle_request({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, index)
    tools = result["result"]["tools"]
    assert [tool["name"] for tool in tools] == ["list_courses", "search_materials", "get_material_text", "course_overview", "index_status"]
    assert {tool["name"] for tool in tools} == set(mcp._TOOL_HANDLERS)
    assert not hasattr(mcp, "build_plan") and not hasattr(mcp, "revision_sort_key")
    assert call(index, "revision_plan")["error"]["code"] == mcp.INVALID_PARAMS
    for tool in tools:
        assert tool["inputSchema"]["additionalProperties"] is False
        assert tool["annotations"]["readOnlyHint"] is True
    tools[0]["name"] = "changed"
    assert mcp.TOOLS[0]["name"] == "list_courses"


def test_course_listing_has_counts_and_index_status(index: CourseIndex) -> None:
    result = data(call(index, "list_courses"))
    assert [item["name"] for item in result["courses"]] == ["COMP1511", "PHYS1231"]
    assert result["courses"][0]["materials"] == 4
    assert result["index"]["materials"] == 6 and result["index"]["root_available"]


def test_empty_root_returns_an_explicit_empty_result(tmp_path: Path) -> None:
    result = data(call(mcp.empty_index(tmp_path), "list_courses"))
    assert result["courses"] == [] and result["index"]["materials"] == 0


def test_search_matches_indexed_text_and_returns_complete_metadata(index: CourseIndex) -> None:
    response = call(index, "search_materials", {"query": "tunnelling"})
    result = data(response)
    assert result["total"] == 1 and result["next_offset"] is None
    item = result["materials"][0]
    assert item["course"] == "COMP1511" and item["kind"] == "lab" and item["week"] == 3
    assert item["ext"] == ".txt" and item["size"] > 0 and item["modified"] > 0 and item["modified_at"]
    assert item["id"].startswith("mat_") and item["path"] == str(Path(index.root) / "COMP1511/Lab_03.txt")
    assert item["relative_path"] == "COMP1511/Lab_03.txt" and "tunnelling" in item["snippet"]


@pytest.mark.parametrize("change", ["deleted", "edited", "replaced"])
def test_search_ignores_stale_preview_but_keeps_name_matches(index: CourseIndex, change: str) -> None:
    target = Path(index.root) / "COMP1511/Lab_03.txt"
    if change == "deleted":
        target.unlink()
    elif change == "edited":
        target.write_text("changed text", encoding="utf-8")
    else:
        original = target.stat()
        replacement = target.with_suffix(".part")
        replacement.write_bytes(b"x" * original.st_size)
        os.utime(replacement, ns=(original.st_atime_ns, original.st_mtime_ns))
        replacement.replace(target)

    by_text = data(call(index, "search_materials", {"query": "tunnelling"}))
    assert by_text["total"] == 0 and by_text["materials"] == []
    by_name = data(call(index, "search_materials", {"query": "Lab_03"}))["materials"][0]
    assert by_name["index_stale"] and by_name["snippet"] == "" and by_name["indexed_text_chars"] == 0
    assert by_name["available"] is (change != "deleted")


def test_search_pages_and_course_filter_are_stable(index: CourseIndex) -> None:
    first = data(call(index, "search_materials", {"query": "COMP", "limit": 2}))
    second = data(call(index, "search_materials", {"query": "COMP", "limit": 2, "offset": first["next_offset"]}))
    assert first["total"] == 4 and len(second["materials"]) == 2 and second["next_offset"] is None
    assert not ({item["id"] for item in first["materials"]} & {item["id"] for item in second["materials"]})
    scoped = data(call(index, "search_materials", {"query": "quantum", "course": "PHYS"}))
    assert scoped["total"] == 1 and scoped["materials"][0]["course"] == "PHYS1231"


def test_text_read_supports_ids_paths_and_bounded_continuations(index: CourseIndex) -> None:
    material = data(call(index, "search_materials", {"query": "Week1"}))["materials"][0]
    first = data(call(index, "get_material_text", {"id": material["id"], "length": 8}))
    second = data(call(index, "get_material_text", {"id": material["id"], "offset": first["next_offset"], "length": 8}))
    assert first["text"] + second["text"] == "pointers and mem"
    assert first["truncated"] and first["length"] == 8
    for path in (material["path"], material["relative_path"], material["course_relative_path"], "Week1_Lecture.txt"):
        assert data(call(index, "get_material_text", {"path": path, "length": 8}))["text"] == "pointers"
    end = data(call(index, "get_material_text", {"id": material["id"], "offset": 9000}))
    assert end["text"] == "" and end["next_offset"] is None and not end["truncated"]


def test_text_read_uses_current_file_not_a_stale_cached_preview(index: CourseIndex) -> None:
    material = data(call(index, "search_materials", {"query": "Lab_03"}))["materials"][0]
    Path(material["path"]).write_text("new original content 中文", encoding="utf-8")
    result = data(call(index, "get_material_text", {"id": material["id"]}))
    assert result["text"] == "new original content 中文" and result["material"]["index_stale"]
    assert result["material"]["id"] == material["id"]


def test_ambiguous_file_name_requires_an_id(index: CourseIndex) -> None:
    root = Path(index.root)
    for course in ("COMP1511", "PHYS1231"):
        (root / course / "same.txt").write_text(course, encoding="utf-8")
    assert data(call(index, "index_status", {"refresh": True}))["refreshed"]
    response = call(index, "get_material_text", {"path": "same.txt"})
    assert response["result"]["isError"] and data(response)["error"] == "ambiguous_material"
    material = data(call(index, "search_materials", {"query": "same", "course": "PHYS1231"}))["materials"][0]
    assert data(call(index, "get_material_text", {"id": material["id"]}))["text"] == "PHYS1231"


@pytest.mark.parametrize("path", ["../secret.txt", "COMP1511/../../secret.txt", "file:///etc/passwd", "https://example.com/file.txt", "C:\\outside\\secret.txt"])
def test_nonindexed_or_traversal_paths_are_never_read(index: CourseIndex, path: str) -> None:
    response = call(index, "get_material_text", {"path": path})
    assert response["result"]["isError"] and data(response)["error"] == "material_not_found"


def test_index_cannot_authorize_an_outside_file_or_cached_secret(index: CourseIndex, tmp_path: Path) -> None:
    outside = tmp_path.parent / (tmp_path.name + "-outside.txt")
    outside.write_text("outside sensitive text", encoding="utf-8")
    sample = index.all_materials()[0]
    evil = replace(sample, path=str(outside), rel_path="../outside.txt", text="outside sensitive text", name="outside")
    index.courses["escape"] = [evil]
    assert data(call(index, "search_materials", {"query": "sensitive"}))["total"] == 0
    response = call(index, "get_material_text", {"path": str(outside)})
    assert response["result"]["isError"] and "outside sensitive text" not in json.dumps(response)


def test_symlinks_outside_root_are_not_indexed_or_extracted(index: CourseIndex, tmp_path: Path) -> None:
    outside = tmp_path.parent / (tmp_path.name + "-linked.txt")
    outside.write_text("not authorized", encoding="utf-8")
    link = tmp_path / "COMP1511/linked.txt"
    try:
        link.symlink_to(outside)
    except OSError:
        pytest.skip("This Windows account cannot create symlinks")
    assert data(call(index, "index_status", {"refresh": True}))["refreshed"]
    assert data(call(index, "search_materials", {"query": "linked"}))["total"] == 0


def test_refresh_detects_new_downloads_and_preserves_ids(index: CourseIndex) -> None:
    original = data(call(index, "search_materials", {"query": "Week1"}))["materials"][0]["id"]
    (Path(index.root) / "COMP1511/New_Week4.txt").write_text("fresh download", encoding="utf-8")
    assert data(call(index, "search_materials", {"query": "fresh"}))["total"] == 0
    status = data(call(index, "index_status", {"refresh": True}))
    assert status["refreshed"] and status["materials"] == 7
    assert data(call(index, "search_materials", {"query": "fresh"}))["total"] == 1
    assert data(call(index, "search_materials", {"query": "Week1"}))["materials"][0]["id"] == original


def test_failed_refresh_retains_the_previous_index(index: CourseIndex, monkeypatch: pytest.MonkeyPatch) -> None:
    snapshot = index.to_dict()
    monkeypatch.setattr(mcp, "_scan", lambda _root: (_ for _ in ()).throw(OSError("cannot scan")))
    result = call(index, "index_status", {"refresh": True})
    assert result["result"]["isError"] and data(result)["error"] == "refresh_failed"
    assert index.to_dict() == snapshot


def test_course_overview_is_paged_material_data_without_a_schedule(index: CourseIndex) -> None:
    result = data(call(index, "course_overview", {"course": "comp", "limit": 2}))
    assert result["total"] == 4 and len(result["materials"]) == 2 and result["next_offset"] == 2
    assert result["weeks"] == [1, 2, 3] and "days" not in result
    assert call(index, "course_overview", {"course": "unknown"})["result"]["isError"]


@pytest.mark.parametrize("tool,arguments", [
    ("search_materials", {}), ("search_materials", {"query": 2}),
    ("search_materials", {"query": "week", "limit": True}), ("search_materials", {"query": "week", "limit": 201}),
    ("search_materials", {"query": "week", "offset": -1}), ("get_material_text", {}),
    ("get_material_text", {"path": "Lab_03.txt", "length": 16001}),
    ("get_material_text", {"path": "Lab_03.txt", "offset": 1000001}),
    ("index_status", {"refresh": "true"}), ("list_courses", {"arbitrary": 1}),
])
def test_argument_contracts_are_enforced(index: CourseIndex, tool: str, arguments: dict) -> None:
    assert call(index, tool, arguments)["error"]["code"] == mcp.INVALID_PARAMS


def test_text_file_size_is_bounded(index: CourseIndex, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mcp, "MAX_MATERIAL_BYTES", 1)
    result = call(index, "get_material_text", {"path": "Lab_03.txt"})
    assert result["result"]["isError"] and data(result)["error"] == "material_too_large"


def test_text_read_ceiling_does_not_return_an_unusable_continuation(index: CourseIndex, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mcp, "MAX_READ_CHARS", 12)
    first = data(call(index, "get_material_text", {"path": "Week1_Lecture.txt", "length": 8}))
    final = data(call(index, "get_material_text", {"path": "Week1_Lecture.txt", "offset": first["next_offset"], "length": 8}))
    assert first["next_offset"] == 8 and final["length"] == 4
    assert final["truncated"] and final["read_limit_reached"] and final["next_offset"] is None


def test_unknown_absolute_input_is_not_resolved_or_read(index: CourseIndex, monkeypatch: pytest.MonkeyPatch) -> None:
    target = "\\\\untrusted.invalid\\share\\secret.txt"
    original = Path.resolve
    def guarded(path: Path, *args: object, **kwargs: object) -> Path:
        assert str(path) != str(Path(target)), "Do not resolve arbitrary user-supplied UNC paths"
        return original(path, *args, **kwargs)
    monkeypatch.setattr(Path, "resolve", guarded)
    result = call(index, "get_material_text", {"path": target})
    assert result["result"]["isError"] and data(result)["error"] == "material_not_found"


def test_missing_indexed_file_returns_a_tool_error(index: CourseIndex) -> None:
    Path(index.root, "COMP1511/Lab_03.txt").unlink()
    result = call(index, "get_material_text", {"path": "Lab_03.txt"})
    assert result["result"]["isError"] and data(result)["error"] == "material_unavailable"


def test_explicit_root_cannot_be_overridden_by_an_index_file(index: CourseIndex, tmp_path: Path) -> None:
    file = tmp_path / "saved.json"
    save_index(index, file)
    allowed = tmp_path / "different"
    allowed.mkdir()
    loaded = mcp.load_server_index(file, allowed)
    assert loaded.root == str(allowed) and loaded.all_materials() == []


def test_stdio_keeps_notifications_silent_and_recovers_after_parse_errors(index: CourseIndex, tmp_path: Path) -> None:
    file = tmp_path / "index.json"
    save_index(index, file)
    output = io.StringIO()
    incoming = io.StringIO('{not json}\n' + json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + '\n[]\n' +
                           json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/list"}) + '\n')
    mcp.serve(index_path=file, stdin=incoming, stdout=output)
    result = [json.loads(line) for line in output.getvalue().splitlines()]
    assert result[0]["error"]["code"] == mcp.PARSE_ERROR
    assert result[1]["error"]["code"] == mcp.INVALID_REQUEST
    assert result[2]["id"] == 3 and len(result[2]["result"]["tools"]) == 5
    assert output.getvalue().isascii()


def test_internal_exception_is_a_protocol_error_without_debug_output(index: CourseIndex, monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(_arguments: dict, _index: CourseIndex) -> dict:
        raise RuntimeError("private implementation detail")
    monkeypatch.setitem(mcp._TOOL_HANDLERS, "list_courses", fail)
    result = call(index, "list_courses")
    assert result["error"]["code"] == mcp.INTERNAL_ERROR
    assert "private implementation detail" not in json.dumps(result)


@pytest.mark.parametrize("message", [{}, [], {"jsonrpc": "1.0", "id": 1, "method": "ping"},
                                      {"jsonrpc": "2.0", "id": True, "method": "ping"}])
def test_invalid_jsonrpc_requests_receive_standard_errors(index: CourseIndex, message: object) -> None:
    assert mcp.handle_request(message, index)["error"]["code"] == mcp.INVALID_REQUEST


def test_unknown_method_and_nonobject_tool_arguments(index: CourseIndex) -> None:
    assert mcp.handle_request({"jsonrpc": "2.0", "id": 1, "method": "server/discover"}, index)["error"]["code"] == mcp.METHOD_NOT_FOUND
    assert call(index, "list_courses", "invalid")["error"]["code"] == mcp.INVALID_PARAMS
    assert mcp.handle_request({"jsonrpc": "2.0", "method": "notifications/initialized"}, index) is None


def test_cli_arguments_remain_compatible() -> None:
    assert mcp._parse_argv([]) == (None, None)
    assert mcp._parse_argv(["--root", "downloads"]) == (None, "downloads")
    assert mcp._parse_argv(["--index", "a.json", "--root", "b"]) == ("a.json", "b")
    assert mcp._parse_library_arg(["--library", "C:/app/library.json"]) == "C:/app/library.json"
    assert mcp._parse_library_arg(["--root", "downloads"]) is None


def test_existing_mcp_reader_sees_new_shared_version_on_its_next_query(tmp_path: Path) -> None:
    root = tmp_path / "materials"
    root.mkdir()
    writer = LibraryService(tmp_path / "app/library.json", default_root=root)
    writer.refresh()
    reader = LibraryService(writer.manifest_path)
    original = reader.get_index()
    request = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "list_courses"}}
    assert data(mcp.handle_request(request, original, reader))["courses"] == []
    (root / "Course").mkdir()
    (root / "Course/New_Week2.txt").write_text("new original content", encoding="utf-8")
    published = writer.refresh()
    result = data(mcp.handle_request(request, original, reader))
    assert result["courses"][0]["name"] == "Course"
    assert result["index"]["revision"] == published.revision


def test_shared_manifest_includes_explicit_associations_but_not_siblings(tmp_path: Path) -> None:
    root, course = tmp_path / "downloads", tmp_path / "associated"
    root.mkdir()
    course.mkdir()
    (course / "Week1.txt").write_text("shared associated material", encoding="utf-8")
    sibling = tmp_path / "unrelated.txt"
    sibling.write_text("unrelated secret", encoding="utf-8")
    writer = LibraryService(tmp_path / "app/library.json", default_root=root)
    writer.register_course("123", "Original course", course)
    writer.refresh()
    responses = serve_messages([
        {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "search_materials", "arguments": {"query": "shared"}}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "get_material_text", "arguments": {"path": str(sibling)}}},
    ], library_path=writer.manifest_path)
    material = data(responses[0])["materials"][0]
    assert material["course"] == "Original course" and material["relative_path"].startswith("@courses/")
    assert data(responses[1])["error"] == "material_not_found"
    result = data(call(mcp.load_server_index(library_path=writer.manifest_path), "get_material_text", {"id": material["id"]}))
    assert result["text"] == "shared associated material"
    assert result["text_state"] == "available" and result["segments"][0]["source_path"] == material["path"]


def test_mcp_refresh_publishes_a_version_visible_to_the_desktop_reader(tmp_path: Path) -> None:
    root = tmp_path / "materials"
    root.mkdir()
    desktop = LibraryService(tmp_path / "app/library.json", default_root=root)
    old = desktop.refresh()
    (root / "New.txt").write_text("new download", encoding="utf-8")
    response = serve_messages([
        {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "index_status", "arguments": {"refresh": True}}},
    ], library_path=desktop.manifest_path)[0]
    assert data(response)["refreshed"] and data(response)["materials"] == 1
    assert desktop.get_index().revision != old.revision
    assert desktop.material_rows()[0]["text"] == "new download"


def test_index_status_explains_an_unpublished_manifest_change(tmp_path: Path) -> None:
    root, associated = tmp_path / "materials", tmp_path / "associated"
    root.mkdir()
    associated.mkdir()
    writer = LibraryService(tmp_path / "app/library.json", default_root=root)
    writer.refresh()
    writer.register_course("123", "Associated course", associated)
    response = serve_messages([
        {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "index_status"}},
    ], library_path=writer.manifest_path)[0]
    assert data(response)["needs_refresh"] and not data(response)["refreshed"]


def test_invalid_library_does_not_fall_back_to_scanning_the_working_directory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def forbidden(*_args: object) -> object:
        raise AssertionError("Invalid library must not authorize cwd")
    monkeypatch.setattr(mcp, "_scan", forbidden)
    response = serve_messages([
        {"jsonrpc": "2.0", "id": 1, "method": "initialize"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "index_status", "arguments": {"refresh": True}}},
    ], library_path=tmp_path / "missing-library.json")
    assert "result" in response[0]
    assert response[1]["result"]["isError"] and data(response[1])["error"] == "library_unavailable"


def test_extraction_budget_still_allows_reading_available_continuations(index: CourseIndex, monkeypatch: pytest.MonkeyPatch) -> None:
    def limited(_path: Path, offset: int = 0, length: int = 6000) -> dict:
        return {"text": "abcdefgh"[offset:offset + length], "truncated": True, "next_offset": offset + length,
                "text_state": "available", "segments": [], "total_chars": 8, "extraction_limited": True, "reason": "text_limit"}
    monkeypatch.setattr(mcp, "read_material_text", limited)
    first = data(call(index, "get_material_text", {"path": "Week1_Lecture.txt", "length": 4}))
    assert first["next_offset"] == 4 and not first["read_limit_reached"]
