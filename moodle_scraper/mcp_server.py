"""Local material access over MCP stdio; study decisions belong to the Agent.

Supports initialize-based MCP revisions through 2025-11-25. Tool outputs use
stable machine fields and original document text, independently of GUI language.
"""
from __future__ import annotations

import argparse
import copy
from collections import Counter
from contextlib import redirect_stdout
from dataclasses import replace
from datetime import datetime, timezone
import io
import json
import os
from pathlib import Path, PureWindowsPath
import sys
from typing import Any, Callable, TextIO

from . import __version__
from .library import (
    LibraryError, LibraryIndex, LibraryService, material_metadata, relative_material_path,
    safe_material_path, scan_library, stable_material_id,
)
from .material_text import MAX_FILE_BYTES as MAX_MATERIAL_BYTES, MAX_TEXT_CHARS as MAX_READ_CHARS, read_material_text
from .study.index import (
    INDEX_FILENAME, CourseIndex, Material, load_index,
)


JSONRPC_VERSION = "2.0"
PROTOCOL_VERSION = "2025-11-25"
SUPPORTED_PROTOCOL_VERSIONS = ("2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25")
SERVER_NAME = "moodle-downloader"
PARSE_ERROR, INVALID_REQUEST, METHOD_NOT_FOUND, INVALID_PARAMS, INTERNAL_ERROR = -32700, -32600, -32601, -32602, -32603
DEFAULT_SEARCH_LIMIT, MAX_SEARCH_LIMIT = 20, 200
MATERIAL_TEXT_CHARS, MAX_TEXT_LENGTH, MAX_TEXT_OFFSET = 6000, 16000, MAX_READ_CHARS
MAX_REQUEST_CHARS = 1_048_576


class McpError(Exception):
    def __init__(self, code: int, message: str) -> None:
        super().__init__(message)
        self.code, self.message = code, message


def _schema(properties: dict[str, Any], required: list[str] | None = None) -> dict[str, Any]:
    return {"type": "object", "properties": properties, "required": required or [], "additionalProperties": False}


_COURSE = {"type": "string", "description": "Course name from list_courses."}
_OFFSET = {"type": "integer", "minimum": 0, "maximum": MAX_TEXT_OFFSET}
_LIMIT = {"type": "integer", "minimum": 1, "maximum": MAX_SEARCH_LIMIT, "default": DEFAULT_SEARCH_LIMIT}
_READ_ONLY = {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False}
TOOLS: list[dict[str, Any]] = [
    {"name": "list_courses", "description": "List local courses, material counts and index metadata. Planning is performed by your Agent.",
     "inputSchema": _schema({}), "annotations": _READ_ONLY.copy()},
    {"name": "search_materials", "description": "Search names, course names and indexed text previews; return paged metadata and stable material IDs.",
     "inputSchema": _schema({"query": {"type": "string", "minLength": 1, "maxLength": 1000}, "course": _COURSE,
                              "limit": _LIMIT, "offset": _OFFSET}, ["query"]), "annotations": _READ_ONLY.copy()},
    {"name": "get_material_text", "description": "Read bounded original text with page/slide source locators by stable material ID or an unambiguous indexed path. Unsupported or image-only files have explicit text states; arbitrary paths cannot be read.",
     "inputSchema": {**_schema({"id": {"type": "string", "maxLength": 100},
                                "path": {"type": "string", "maxLength": 4096}, "offset": _OFFSET,
                                "length": {"type": "integer", "minimum": 1, "maximum": MAX_TEXT_LENGTH, "default": MATERIAL_TEXT_CHARS}}),
                     "anyOf": [{"required": ["id"]}, {"required": ["path"]}]}, "annotations": _READ_ONLY.copy()},
    {"name": "course_overview", "description": "Return a course's counts, inferred weeks and a bounded page of material metadata. Does not generate a revision plan.",
     "inputSchema": _schema({"course": _COURSE, "offset": _OFFSET, "limit": _LIMIT}, ["course"]), "annotations": _READ_ONLY.copy()},
    {"name": "index_status", "description": "Inspect the shared local library version. Set refresh=true to scan only declared material directories and atomically publish a complete index; original files are never modified.",
     "inputSchema": _schema({"refresh": {"type": "boolean", "default": False}}), "annotations": _READ_ONLY.copy()},
]


def _error(req_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": JSONRPC_VERSION, "id": req_id, "error": {"code": code, "message": message}}


def _result(data: dict[str, Any], text: str, *, error: bool = False) -> dict[str, Any]:
    result: dict[str, Any] = {"content": [{"type": "text", "text": text}], "structuredContent": data}
    if error:
        result["isError"] = True
    return result


def _tool_error(code: str, message: str) -> dict[str, Any]:
    return _result({"error": code, "message": message}, message, error=True)


def _str_arg(arguments: dict[str, Any], key: str, *, required: bool = False, maximum: int = 4096) -> str:
    value = arguments.get(key, "")
    if not isinstance(value, str) or len(value) > maximum:
        raise McpError(INVALID_PARAMS, f"'{key}' must be a string of at most {maximum} characters")
    value = value.strip()
    if required and not value:
        raise McpError(INVALID_PARAMS, f"'{key}' must not be empty")
    return value


def _int_arg(arguments: dict[str, Any], key: str, *, default: int, minimum: int, maximum: int) -> int:
    value = arguments.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= maximum:
        raise McpError(INVALID_PARAMS, f"'{key}' must be an integer between {minimum} and {maximum}")
    return value


def _root(index: CourseIndex) -> Path:
    return Path(index.root).expanduser().resolve()


def _safe_path(index: CourseIndex, material: Material) -> Path | None:
    return safe_material_path(index, material)


def _materials(index: CourseIndex) -> list[Material]:
    result: list[Material] = []
    seen: set[Path] = set()
    for material in index.all_materials():
        path = _safe_path(index, material)
        if path is not None and path not in seen:
            seen.add(path)
            result.append(material)
    return sorted(result, key=lambda item: (item.course.casefold(), item.rel_path.casefold(), item.path))


def material_id(index: CourseIndex, material: Material) -> str:
    try:
        return stable_material_id(index, material)
    except LibraryError:
        raise McpError(INVALID_PARAMS, "Material is outside the declared library directories") from None


def _metadata(index: CourseIndex, material: Material) -> dict[str, Any]:
    return material_metadata(index, material)


def _resolve_course(index: CourseIndex, requested: str) -> str | None:
    names = sorted({material.course for material in _materials(index)}, key=str.casefold)
    exact = [name for name in names if name.casefold() == requested.casefold()]
    matches = exact or [name for name in names if requested.casefold() in name.casefold()]
    return matches[0] if len(matches) == 1 else None


def _find_material(index: CourseIndex, identifier: str, requested_path: str) -> tuple[Material | None, bool]:
    items = _materials(index)
    if identifier:
        matches = [material for material in items if material_id(index, material) == identifier]
    else:
        path = requested_path.replace("\\", "/")
        if ".." in path.split("/") or path.startswith("file:") or "://" in path:
            return None, False
        absolute = Path(requested_path).is_absolute() or bool(PureWindowsPath(requested_path).drive)
        if absolute:
            needle = os.path.normcase(os.path.normpath(requested_path))
            matches = [material for material in items if needle in {
                os.path.normcase(str(_safe_path(index, material))),
                os.path.normcase(str(Path(material.path).absolute())),
            }]
        else:
            needle = path.casefold()
            matches = [material for material in items if needle in {
                material.rel_path.replace("\\", "/").casefold(),
                relative_material_path(index, material).casefold(),
                _safe_path(index, material).name.casefold(), material.name.casefold(),
            }]
    return (matches[0] if len(matches) == 1 else None), len(matches) > 1


def _summary(index: CourseIndex) -> dict[str, Any]:
    materials = _materials(index)
    metadata = [_metadata(index, material) for material in materials]
    return {"root": str(_root(index)), "generated_at": index.generated_at,
            "root_available": _root(index).is_dir(), "courses": len({item.course for item in materials}),
            "materials": len(materials), "missing": sum(not item["available"] for item in metadata),
            "changed_or_missing": sum(item["index_stale"] for item in metadata),
            "search_scope": "names_and_indexed_text_previews", "text_length_max": MAX_TEXT_LENGTH,
            "text_offset_max": MAX_TEXT_OFFSET, "text_file_bytes_max": MAX_MATERIAL_BYTES,
            "refresh_available": True, "revision": getattr(index, "revision", ""),
            "library": getattr(index, "manifest", "")}


def _tool_list_courses(arguments: dict[str, Any], index: CourseIndex) -> dict[str, Any]:
    items = _materials(index)
    courses = []
    for course in sorted({item.course for item in items}, key=str.casefold):
        group = [item for item in items if item.course == course]
        courses.append({"name": course, "materials": len(group), "kinds": dict(Counter(item.kind for item in group)),
                        "weeks": sorted({item.week for item in group if item.week is not None}),
                        "size": sum(_metadata(index, item)["size"] for item in group)})
    text = "\n".join([f"{len(courses)} course(s), {len(items)} material(s)"] +
                     [f"- {course['name']} — {course['materials']} material(s); kinds: {course['kinds']}" for course in courses])
    if not courses:
        text = "No courses indexed. Choose a materials root or refresh the index after downloading files."
    return _result({"index": _summary(index), "courses": courses}, text)


def _tool_search_materials(arguments: dict[str, Any], index: CourseIndex) -> dict[str, Any]:
    query = _str_arg(arguments, "query", required=True, maximum=1000)
    course = _str_arg(arguments, "course")
    if course:
        course = _resolve_course(index, course)
        if course is None:
            return _tool_error("unknown_course", "Course name is unknown or ambiguous; use list_courses.")
    offset = _int_arg(arguments, "offset", default=0, minimum=0, maximum=MAX_TEXT_OFFSET)
    limit = _int_arg(arguments, "limit", default=DEFAULT_SEARCH_LIMIT, minimum=1, maximum=MAX_SEARCH_LIMIT)
    scoped = CourseIndex(index.root, index.generated_at, {})
    preview_metadata: dict[str, dict[str, Any]] = {}
    query_lower = query.lower()
    for item in _materials(index):
        if query_lower in item.text.lower():
            metadata = _metadata(index, item)
            preview_metadata[item.path] = metadata
            if metadata["index_stale"]:
                item = replace(item, text="")
        scoped.courses.setdefault(item.course, []).append(item)
    matches = scoped.search(query, course=course or None, limit=0)
    page = []
    for item in matches[offset:offset + limit]:
        metadata = preview_metadata.get(item.path) or _metadata(index, item)
        preview = "" if metadata["index_stale"] else item.text
        position = preview.casefold().find(query.casefold())
        start = max(0, position - 80)
        metadata["snippet"] = preview[start:start + 240] if position >= 0 else ""
        page.append(metadata)
    data = {"query": query, "course": course or None, "materials": page, "total": len(matches),
            "offset": offset, "limit": limit, "next_offset": offset + len(page) if offset + len(page) < len(matches) else None,
            "generated_at": index.generated_at, "search_scope": "names_and_indexed_text_previews"}
    text = f"{len(page)} result(s) of {len(matches)} for {query!r}\n" + "\n".join(
        f"- {item['course']} / {item['course_relative_path']}\n  id: {item['id']}\n  path: {item['path']}" for item in page)
    return _result(data, text)


def _tool_get_material_text(arguments: dict[str, Any], index: CourseIndex) -> dict[str, Any]:
    identifier = _str_arg(arguments, "id", maximum=100)
    requested = _str_arg(arguments, "path")
    if not identifier and not requested:
        raise McpError(INVALID_PARAMS, "Provide 'id' or 'path'")
    offset = _int_arg(arguments, "offset", default=0, minimum=0, maximum=MAX_TEXT_OFFSET)
    length = _int_arg(arguments, "length", default=MATERIAL_TEXT_CHARS, minimum=1, maximum=MAX_TEXT_LENGTH)
    material, ambiguous = _find_material(index, identifier, requested)
    if material is None:
        return _tool_error("ambiguous_material" if ambiguous else "material_not_found",
                           "Material is ambiguous; use its stable ID." if ambiguous else "Material was not found inside the configured index root.")
    metadata = _metadata(index, material)
    path = _safe_path(index, material)
    if path is None or not metadata["available"]:
        return _tool_error("material_unavailable", "The indexed file is unavailable. Refresh the index.")
    if metadata["size"] > MAX_MATERIAL_BYTES:
        return _tool_error("material_too_large", f"Text extraction is limited to files of {MAX_MATERIAL_BYTES} bytes.")
    try:
        bounded_length = max(0, min(length, MAX_READ_CHARS - offset))
        with redirect_stdout(io.StringIO()):
            extracted = read_material_text(path, offset=offset, length=max(1, bounded_length))
    except OSError:
        return _tool_error("material_unreadable", "The indexed file could not be read.")
    segment = extracted["text"][:bounded_length]
    more = bool(extracted["truncated"]) or len(extracted["text"]) > bounded_length
    read_limit_reached = (bool(extracted.get("extraction_limited")) and extracted["next_offset"] is None) or (more and offset + len(segment) >= MAX_READ_CHARS)
    state = extracted["text_state"]
    data = {"material": metadata, "text": segment, "offset": offset, "length": len(segment),
            "requested_length": length, "next_offset": extracted["next_offset"] if more and not read_limit_reached else None,
            "truncated": more, "text_available": state == "available", "source": "file",
            "text_status": "available" if state == "available" else "unavailable", "text_state": state,
            "read_limit_reached": read_limit_reached, "segments": extracted.get("segments", []),
            "total_chars": extracted.get("total_chars", 0), "extraction_limited": extracted.get("extraction_limited", False),
            "reason": extracted.get("reason", "")}
    return _result(data, f"{material.course} / {material.rel_path}\nid: {metadata['id']}\npath: {metadata['path']}\n"
                   f"offset: {offset} | length: {len(segment)}\n\n--- text ---\n" +
                   (segment if state == "available" else "No text available: " + data["reason"]), error=state == "error")


def _tool_course_overview(arguments: dict[str, Any], index: CourseIndex) -> dict[str, Any]:
    course = _resolve_course(index, _str_arg(arguments, "course", required=True))
    if course is None:
        return _tool_error("unknown_course", "Course name is unknown or ambiguous; use list_courses.")
    offset = _int_arg(arguments, "offset", default=0, minimum=0, maximum=MAX_TEXT_OFFSET)
    limit = _int_arg(arguments, "limit", default=DEFAULT_SEARCH_LIMIT, minimum=1, maximum=MAX_SEARCH_LIMIT)
    materials = sorted([item for item in _materials(index) if item.course == course],
                       key=lambda item: (item.week is None, item.week or 0, item.kind, item.rel_path.casefold()))
    page = [_metadata(index, item) for item in materials[offset:offset + limit]]
    data = {"course": course, "total": len(materials), "kinds": dict(Counter(item.kind for item in materials)),
            "weeks": sorted({item.week for item in materials if item.week is not None}), "materials": page,
            "offset": offset, "limit": limit, "next_offset": offset + len(page) if offset + len(page) < len(materials) else None,
            "generated_at": index.generated_at}
    text = f"{course} — {len(materials)} material(s)\n" + "\n".join(
        f"- {item['course_relative_path']} | week: {item['week']} | kind: {item['kind']} | id: {item['id']}" for item in page)
    return _result(data, text)


def _scan(root: Path) -> CourseIndex:
    return scan_library(root)


def _tool_index_status(arguments: dict[str, Any], index: CourseIndex, library: LibraryService | None = None) -> dict[str, Any]:
    refresh = arguments.get("refresh", False)
    if not isinstance(refresh, bool):
        raise McpError(INVALID_PARAMS, "'refresh' must be a boolean")
    if refresh:
        try:
            updated = library.refresh() if library is not None else _scan(_root(index))
        except (OSError, ValueError, RuntimeError):
            return _tool_error("refresh_failed", "The declared material directories could not be scanned; the existing index was retained.")
        index.root, index.generated_at, index.courses = updated.root, updated.generated_at, updated.courses
        if isinstance(index, LibraryIndex) and isinstance(updated, LibraryIndex):
            index.revision, index.config_revision = updated.revision, updated.config_revision
            index.sources, index.text_states, index.manifest = updated.sources, updated.text_states, updated.manifest
    data = {**_summary(index), "refreshed": refresh}
    if library is not None:
        status = library.status()
        data.update(needs_refresh=status["needs_refresh"], index_error=status["error"])
    return _result(data, f"{data['materials']} material(s) across {data['courses']} course(s)\nroot: {data['root']}\n"
                   f"generated_at: {data['generated_at']}\nrefreshed: {refresh}")


_TOOL_HANDLERS: dict[str, Callable[[dict[str, Any], CourseIndex], dict[str, Any]]] = {
    "list_courses": _tool_list_courses, "search_materials": _tool_search_materials,
    "get_material_text": _tool_get_material_text, "course_overview": _tool_course_overview,
    "index_status": _tool_index_status,
}


def handle_request(request: object, index: CourseIndex, library: LibraryService | None = None,
                   *, library_unavailable: bool = False, index_unavailable: bool = False) -> dict[str, Any] | None:
    if not isinstance(request, dict):
        return _error(None, INVALID_REQUEST, "Request must be a JSON object")
    req_id = request.get("id")
    method = request.get("method")
    if request.get("jsonrpc") != JSONRPC_VERSION or not isinstance(method, str) or not method:
        return _error(req_id, INVALID_REQUEST, "Invalid JSON-RPC request")
    if "id" not in request:
        return None
    if req_id is None or isinstance(req_id, bool) or not isinstance(req_id, (str, int)):
        return _error(None, INVALID_REQUEST, "Invalid request ID")
    params = request.get("params", {})
    if not isinstance(params, dict):
        return _error(req_id, INVALID_PARAMS, "'params' must be an object")
    try:
        if method == "initialize":
            requested = params.get("protocolVersion", PROTOCOL_VERSION)
            if not isinstance(requested, str):
                raise McpError(INVALID_PARAMS, "'protocolVersion' must be a string")
            version = requested if requested in SUPPORTED_PROTOCOL_VERSIONS else PROTOCOL_VERSION
            result = {"protocolVersion": version, "capabilities": {"tools": {}},
                      "serverInfo": {"name": SERVER_NAME, "version": __version__},
                      "instructions": "Provides local source materials only. Plan study, summarise and quiz in your Agent. Use stable material IDs and follow next_offset when reading text."}
        elif method == "ping":
            result = {}
        elif method == "tools/list":
            if params.get("cursor") not in (None, ""):
                raise McpError(INVALID_PARAMS, "Unknown tools cursor")
            result = {"tools": copy.deepcopy(TOOLS)}
        elif method == "tools/call":
            name = params.get("name")
            if not isinstance(name, str) or name not in _TOOL_HANDLERS:
                raise McpError(INVALID_PARAMS, "Unknown or missing tool name")
            arguments = params.get("arguments", {})
            if not isinstance(arguments, dict):
                raise McpError(INVALID_PARAMS, "'arguments' must be an object")
            schema = next(tool["inputSchema"] for tool in TOOLS if tool["name"] == name)
            if set(arguments) - set(schema["properties"]):
                raise McpError(INVALID_PARAMS, "Unknown tool argument")
            if library_unavailable:
                result = _tool_error("library_unavailable", "The configured library manifest could not be read.")
            elif index_unavailable:
                result = _tool_error("index_unavailable", "The configured legacy index could not be read.")
            elif library is not None:
                try:
                    current = library.get_index()
                    result = _tool_index_status(arguments, current, library) if name == "index_status" else _TOOL_HANDLERS[name](arguments, current)
                except LibraryError:
                    result = _tool_error("library_unavailable", "The configured library manifest could not be read.")
            else:
                result = _TOOL_HANDLERS[name](arguments, index)
        else:
            return _error(req_id, METHOD_NOT_FOUND, "Unknown method: " + method)
    except McpError as error:
        return _error(req_id, error.code, error.message)
    except Exception:
        return _error(req_id, INTERNAL_ERROR, "Internal server error")
    return {"jsonrpc": JSONRPC_VERSION, "id": req_id, "result": result}


def empty_index(root: str | Path | None = None) -> CourseIndex:
    return CourseIndex(str(Path(root or Path.cwd()).expanduser().resolve()), datetime.now(timezone.utc).isoformat(), {})


def load_server_index(index_path: str | Path | None = None, root: str | Path | None = None,
                      library_path: str | Path | None = None) -> CourseIndex:
    if library_path is not None:
        return LibraryService(library_path).get_index()
    loaded = load_index(index_path) if index_path is not None else load_index(Path.cwd() / INDEX_FILENAME) if root is None else None
    if index_path is not None and loaded is None:
        raise LibraryError("index_unavailable", "The configured legacy index could not be read")
    if loaded is not None:
        loaded.root = str(Path(root or loaded.root or Path(index_path or INDEX_FILENAME).parent).expanduser().resolve())
        safe = CourseIndex(loaded.root, loaded.generated_at, {})
        for item in _materials(loaded):
            safe.courses.setdefault(item.course, []).append(item)
        return safe
    target = Path(root or Path.cwd()).expanduser().resolve()
    return _scan(target) if target.is_dir() else empty_index(target)


def _write_message(stream: TextIO, message: dict[str, Any]) -> None:
    stream.write(json.dumps(message, ensure_ascii=True, allow_nan=False) + "\n")
    stream.flush()


def serve(index_path: str | Path | None = None, root: str | Path | None = None,
          stdin: TextIO | None = None, stdout: TextIO | None = None,
          library_path: str | Path | None = None) -> None:
    in_stream, out_stream = stdin if stdin is not None else sys.stdin, stdout if stdout is not None else sys.stdout
    if stdin is None and hasattr(in_stream, "reconfigure"):
        in_stream.reconfigure(encoding="utf-8")
    if stdout is None and hasattr(out_stream, "reconfigure"):
        out_stream.reconfigure(encoding="utf-8")
    library: LibraryService | None = None
    unavailable = False
    index_unavailable = False
    try:
        if library_path is not None:
            library = LibraryService(library_path)
            index = library.get_index()
        else:
            index = load_server_index(index_path, root)
    except Exception:
        library = None
        index = empty_index(root)
        unavailable = library_path is not None
        index_unavailable = index_path is not None and library_path is None
    try:
        while True:
            line = in_stream.readline(MAX_REQUEST_CHARS + 1)
            if not line:
                return
            if len(line) > MAX_REQUEST_CHARS:
                while line and not line.endswith("\n"):
                    line = in_stream.readline(MAX_REQUEST_CHARS + 1)
                _write_message(out_stream, _error(None, INVALID_REQUEST, "Request is too large"))
                continue
            if not line.strip():
                continue
            try:
                request = json.loads(line)
            except (ValueError, json.JSONDecodeError):
                _write_message(out_stream, _error(None, PARSE_ERROR, "Parse error"))
                continue
            if isinstance(request, dict) and request.get("method") == "tools/call":
                if library_path is not None and library is None:
                    # A GUI may create or repair the manifest after this process starts.
                    # Retry only that explicitly configured source; never authorize cwd.
                    try:
                        candidate = LibraryService(library_path)
                        current = candidate.get_index()
                    except Exception:
                        unavailable = True
                    else:
                        library, index, unavailable = candidate, current, False
                elif index_unavailable and index_path is not None:
                    try:
                        current = load_server_index(index_path, root)
                    except Exception:
                        pass
                    else:
                        index, index_unavailable = current, False
            response = handle_request(request, index, library, library_unavailable=unavailable,
                                      index_unavailable=index_unavailable)
            if response is not None:
                _write_message(out_stream, response)
    except (KeyboardInterrupt, EOFError, OSError):
        return


def _parse_path_arguments(argv: list[str]) -> argparse.Namespace:
    """Reject malformed explicit scopes before a server can inspect any files."""
    parser = argparse.ArgumentParser(description="Local Moodle materials MCP server", allow_abbrev=False)
    parser.add_argument("--index", "--index-path", dest="index_path", metavar="FILE")
    parser.add_argument("--root", metavar="DIR")
    parser.add_argument("--library", metavar="FILE")
    arguments = parser.parse_args(argv)
    for name in ("index_path", "root", "library"):
        value = getattr(arguments, name)
        if value is not None and not value.strip():
            parser.error("--" + name.replace("_", "-") + " requires a non-empty path")
    if arguments.library is not None and (arguments.index_path is not None or arguments.root is not None):
        parser.error("--library cannot be combined with --root or --index")
    return arguments


def _parse_argv(argv: list[str]) -> tuple[str | None, str | None]:
    arguments = _parse_path_arguments(argv)
    return arguments.index_path, arguments.root


def _parse_library_arg(argv: list[str]) -> str | None:
    return _parse_path_arguments(argv).library


if __name__ == "__main__":
    _index, _folder = _parse_argv(sys.argv[1:])
    serve(index_path=_index, root=_folder, library_path=_parse_library_arg(sys.argv[1:]))
