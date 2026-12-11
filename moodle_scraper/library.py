"""One local material catalogue shared by the desktop application and MCP.

The manifest is the authority for the default root and explicitly associated
course directories. Index snapshots are atomically published beside it; readers
never need Qt, Moodle authentication, or their own scanning rules.
"""
from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager, redirect_stdout
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import hashlib
import io
import json
import math
import os
from pathlib import Path
from stat import S_ISDIR, S_ISREG
import tempfile
from threading import RLock
import time
from typing import Any
import uuid

from .study.index import CourseIndex, DOCUMENT_EXTENSIONS, Material, detect_kind, detect_week


LIBRARY_VERSION = 1
PREVIEW_CHARS = 2000
_LOCKS: dict[str, RLock] = {}
_LOCKS_GUARD = RLock()


class LibraryError(OSError):
    """A catalogue failure. Existing published material data is retained."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class LibrarySource:
    identifier: str
    name: str
    path: str
    explicit: bool = False


@dataclass
class LibraryIndex(CourseIndex):
    revision: str = ""
    config_revision: str = ""
    sources: tuple[LibrarySource, ...] = ()
    text_states: dict[str, dict[str, Any]] = field(default_factory=dict)
    manifest: str = ""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _canonical(path: str | Path) -> Path:
    return Path(path).expanduser().resolve()


def _hidden(parts: tuple[str, ...]) -> bool:
    return any(part == ".." or part.startswith(".") or part.casefold() == "browser-profiles" for part in parts)


def _sources(index: CourseIndex) -> tuple[LibrarySource, ...]:
    if isinstance(index, LibraryIndex):
        return index.sources
    return (LibrarySource("root", Path(index.root).name, str(_canonical(index.root))),)


def _source_for(index: CourseIndex, candidate: Path) -> tuple[LibrarySource, Path] | None:
    """Authorize lexical and resolved paths against the same declared source."""
    try:
        absolute = candidate.absolute()
        for source in sorted(_sources(index), key=lambda item: (-len(Path(item.path).parts), not item.explicit, item.identifier)):
            base = Path(source.path)
            try:
                lexical = absolute.relative_to(base)
            except ValueError:
                continue
            if not lexical.parts or _hidden(lexical.parts):
                return None
            resolved = absolute.resolve()
            try:
                relative = resolved.relative_to(base)
            except ValueError:
                return None
            if not relative.parts or _hidden(relative.parts):
                return None
            return source, resolved
    except (OSError, ValueError, RuntimeError):
        return None
    return None


def _indexed_path(index: CourseIndex, material: Material) -> Path:
    path = Path(material.path).expanduser()
    return path if path.is_absolute() else _canonical(index.root) / path


def safe_material_path(index: CourseIndex, material: Material) -> Path | None:
    """Only declared document files can be resolved, even from a saved index."""
    try:
        found = _source_for(index, _indexed_path(index, material))
        if found is None or found[1].suffix.lower() not in DOCUMENT_EXTENSIONS:
            return None
        return found[1]
    except (OSError, ValueError, RuntimeError):
        return None


def relative_material_path(index: CourseIndex, material: Material) -> str:
    path = safe_material_path(index, material)
    if path is None:
        raise LibraryError("outside_library", "Material is outside the declared library directories")
    root = _canonical(index.root)
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        found = _source_for(index, path)
        assert found is not None
        source, _ = found
        # The namespace is an identifier, never an arbitrary path to resolve.
        namespace = hashlib.sha256(source.identifier.encode("utf-8")).hexdigest()[:16]
        return "@courses/" + namespace + "/" + path.relative_to(Path(source.path)).as_posix()


def stable_material_id(index: CourseIndex, material: Material) -> str:
    relative = relative_material_path(index, material)
    path = safe_material_path(index, material)
    assert path is not None
    try:
        path.relative_to(_canonical(index.root))
    except ValueError:
        owner = _source_for(index, path)
        assert owner is not None
        relative = "\0course\0" + owner[0].identifier + "\0" + path.relative_to(Path(owner[0].path)).as_posix()
    return "mat_" + hashlib.sha256(relative.encode("utf-8")).hexdigest()[:24]


def _file_fingerprint(stat: os.stat_result) -> list[int]:
    return [stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns, stat.st_ino]


def material_metadata(index: CourseIndex, material: Material) -> dict[str, Any]:
    path = safe_material_path(index, material)
    if path is None:
        raise LibraryError("outside_library", "Material is outside the declared library directories")
    try:
        stat = path.stat()
    except OSError:
        stat = None
    available = stat is not None and S_ISREG(stat.st_mode)
    modified = stat.st_mtime if stat else material.modified
    if not isinstance(modified, (int, float)) or not math.isfinite(modified):
        modified = None
    try:
        modified_at = datetime.fromtimestamp(modified, timezone.utc).isoformat() if modified is not None else None
    except (ValueError, OverflowError, OSError):
        modified_at = None
    indexed_path = _indexed_path(index, material)
    state = index.text_states.get(str(indexed_path), {}) if isinstance(index, LibraryIndex) else {}
    fingerprint = state.get("fingerprint")
    stale = not available or path != indexed_path
    if not stale and stat is not None:
        if isinstance(fingerprint, list):
            stale = _file_fingerprint(stat) != fingerprint
        else:
            stale = stat.st_size != material.size or stat.st_mtime != material.modified
    return {"id": stable_material_id(index, material), "name": material.name, "course": material.course,
            "path": str(path), "relative_path": relative_material_path(index, material),
            "course_relative_path": material.rel_path, "ext": path.suffix.lower(), "kind": material.kind,
            "size": stat.st_size if stat else max(0, material.size), "modified": modified, "modified_at": modified_at,
            "week": material.week, "week_inferred": True, "available": available,
            "index_stale": stale, "indexed_text_chars": 0 if stale else min(len(material.text), PREVIEW_CHARS),
            "text_state": state.get("text_state", "available" if material.text else "unavailable"),
            "text_reason": state.get("reason", "")}


def _atomic_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix="." + path.name + ".", suffix=".part", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            json.dump(payload, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        try:
            Path(temporary).unlink(missing_ok=True)
        except OSError:
            pass


def _read_json(path: Path) -> dict[str, Any]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("Expected a JSON object")
    return raw


@contextmanager
def _file_lock(path: Path) -> Iterator[None]:
    """Serialize short commits, including GUI/MCP processes on Windows."""
    key = os.path.normcase(str(path))
    with _LOCKS_GUARD:
        lock = _LOCKS.setdefault(key, RLock())
    with lock:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a+b") as stream:
            if stream.tell() == 0:
                stream.write(b"\0")
                stream.flush()
            deadline = time.monotonic() + 10
            while True:
                try:
                    stream.seek(0)
                    if os.name == "nt":
                        import msvcrt
                        msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                    else:
                        import fcntl
                        fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        raise LibraryError("library_busy", "The library is being updated by another process") from None
                    time.sleep(0.05)
            try:
                yield
            finally:
                stream.seek(0)
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


class LibraryService:
    """A manifest and one atomically replaceable, versioned material snapshot."""

    def __init__(self, manifest_path: str | Path, default_root: str | Path | None = None) -> None:
        self.manifest_path = _canonical(manifest_path)
        self.index_path = self.manifest_path.with_name(self.manifest_path.stem + ".index.json")
        self._lock_path = self.manifest_path.with_name("." + self.manifest_path.name + ".lock")
        self._cache: LibraryIndex | None = None
        self._cache_guard = RLock()
        self._index_stamp: tuple[int, int, int, int] | None = None
        self._last_error = ""
        if not self.manifest_path.exists():
            if default_root is None:
                raise LibraryError("manifest_missing", "The library manifest does not exist")
            with _file_lock(self._lock_path):
                if not self.manifest_path.exists():
                    self._write_manifest({"version": LIBRARY_VERSION, "root": str(_canonical(default_root)),
                                          "revision": uuid.uuid4().hex, "courses": {}})
        self._manifest = self._load_manifest()

    def _load_manifest(self) -> dict[str, Any]:
        try:
            raw = _read_json(self.manifest_path)
            if raw.get("version") != LIBRARY_VERSION or not isinstance(raw.get("root"), str) or not raw["root"]:
                raise ValueError("Unsupported library manifest")
            if not Path(raw["root"]).is_absolute() or not isinstance(raw.get("revision"), str):
                raise ValueError("Invalid library manifest")
            courses: dict[str, dict[str, str]] = {}
            entries = raw.get("courses", {})
            if not isinstance(entries, dict):
                raise ValueError("Invalid course directories")
            for identifier, entry in entries.items():
                if not isinstance(identifier, str) or not isinstance(entry, dict):
                    raise ValueError("Invalid course directory")
                name, path = entry.get("name"), entry.get("path")
                if not isinstance(name, str) or not isinstance(path, str) or not Path(path).is_absolute():
                    raise ValueError("Invalid course directory")
                courses[identifier] = {"name": name, "path": str(_canonical(path))}
            return {"version": LIBRARY_VERSION, "root": str(_canonical(raw["root"])),
                    "revision": raw["revision"], "courses": courses}
        except (OSError, ValueError, TypeError, RuntimeError):
            raise LibraryError("manifest_invalid", "The library manifest could not be read") from None

    def _write_manifest(self, manifest: dict[str, Any]) -> None:
        _atomic_json(self.manifest_path, manifest)

    def configure(self, root: str | Path) -> None:
        root_path = str(_canonical(root))
        with _file_lock(self._lock_path):
            current = self._load_manifest()
            if current["root"] == root_path:
                return
            current["root"], current["revision"] = root_path, uuid.uuid4().hex
            self._write_manifest(current)
            self._manifest = current

    def register_course(self, course_id: str, name: str, directory: str | Path) -> None:
        if not course_id.strip():
            raise ValueError("Course ID must not be empty")
        entry = {"name": name or course_id, "path": str(_canonical(directory))}
        with _file_lock(self._lock_path):
            current = self._load_manifest()
            if current["courses"].get(course_id) == entry:
                return
            current["courses"][course_id] = entry
            current["revision"] = uuid.uuid4().hex
            self._write_manifest(current)
            self._manifest = current

    def _snapshot(self, manifest: dict[str, Any], *, generated_at: str = "", revision: str = "") -> LibraryIndex:
        entries = manifest["courses"]
        sources = [LibrarySource("course:" + identifier, entry["name"], entry["path"], True)
                   for identifier, entry in sorted(entries.items())]
        sources.append(LibrarySource("root", Path(manifest["root"]).name, manifest["root"]))
        return LibraryIndex(root=manifest["root"], generated_at=generated_at, revision=revision,
                            config_revision=manifest["revision"], sources=tuple(sources),
                            manifest=str(self.manifest_path))

    def _filter(self, snapshot: LibraryIndex) -> LibraryIndex:
        seen: set[Path] = set()
        safe: dict[str, list[Material]] = {}
        for item in snapshot.all_materials():
            path = safe_material_path(snapshot, item)
            if path is not None and path not in seen:
                seen.add(path)
                safe.setdefault(item.course, []).append(item)
        snapshot.courses = safe
        snapshot.text_states = {path: state for path, state in snapshot.text_states.items() if Path(path) in seen}
        return snapshot

    def get_index(self) -> LibraryIndex:
        """Reload published versions; a broken replacement never erases valid data."""
        with self._cache_guard:
            return self._get_index()

    def _index_file_stamp(self) -> tuple[int, int, int, int]:
        stat = self.index_path.stat()
        return stat.st_ino, stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size

    def _get_index(self) -> LibraryIndex:
        manifest = self._load_manifest()
        self._manifest = manifest
        try:
            stamp = self._index_file_stamp()
            if stamp != self._index_stamp:
                envelope = _read_json(self.index_path)
                if envelope.get("version") != LIBRARY_VERSION or not isinstance(envelope.get("revision"), str):
                    raise ValueError("Unsupported library index")
                raw_index = envelope.get("index")
                if (not isinstance(raw_index, dict) or not isinstance(raw_index.get("courses"), dict)
                        or any(not isinstance(items, list) for items in raw_index["courses"].values())
                        or not isinstance(envelope.get("config_revision"), str)):
                    raise ValueError("Invalid library index")
                loaded = CourseIndex.from_dict(raw_index)
                snapshot = self._snapshot(manifest, generated_at=loaded.generated_at, revision=envelope["revision"])
                snapshot.courses = loaded.courses
                snapshot.config_revision = envelope["config_revision"]
                states = envelope.get("text_states", {})
                snapshot.text_states = {str(path): state for path, state in states.items() if isinstance(state, dict)} if isinstance(states, dict) else {}
                self._cache, self._index_stamp = self._filter(snapshot), stamp
                self._last_error = ""
        except FileNotFoundError:
            self._index_stamp = None
            self._last_error = "index_missing" if self._cache is not None and self._cache.revision else ""
        except (OSError, ValueError, TypeError, OverflowError, RuntimeError):
            self._last_error = "index_unreadable"
        if self._cache is None:
            self._cache = self._snapshot(manifest)
        elif self._cache.sources != self._snapshot(manifest).sources:
            # Reauthorization is immediate when a root/association changes.
            current = self._snapshot(manifest, generated_at=self._cache.generated_at, revision=self._cache.revision)
            current.courses, current.text_states = self._cache.courses, self._cache.text_states
            current.config_revision = self._cache.config_revision
            self._cache = self._filter(current)
        return self._cache

    def _walk(self, base: Path, check: Callable[[], None]) -> Iterator[Path]:
        check()
        with os.scandir(base) as entries:
            ordered = sorted(entries, key=lambda entry: entry.name.casefold())
        for entry in ordered:
            check()
            if _hidden((entry.name,)):
                continue
            candidate = Path(entry.path)
            # Follow neither directory symlinks nor Windows junctions.
            if entry.is_symlink() or (hasattr(candidate, "is_junction") and candidate.is_junction()):
                continue
            if entry.is_dir(follow_symlinks=False):
                yield from self._walk(candidate, check)
            elif entry.is_file(follow_symlinks=False) and candidate.suffix.lower() in DOCUMENT_EXTENSIONS:
                yield candidate

    def refresh(self, check_cancelled: Callable[[], None] | None = None) -> LibraryIndex:
        """Scan all declared directories, then publish one complete generation."""
        from .material_text import read_material_text

        check = check_cancelled or (lambda: None)
        check()
        with _file_lock(self._lock_path):
            manifest = self._load_manifest()
            try:
                previous_stamp = self._index_file_stamp()
            except FileNotFoundError:
                previous_stamp = None
            previous = self.get_index()
        previous_materials = {item.path: item for item in previous.all_materials()}
        result = self._snapshot(manifest, generated_at=_now(), revision=uuid.uuid4().hex)
        seen: set[Path] = set()
        missing_courses: set[LibrarySource] = set()
        for source in result.sources:
            check()
            base = Path(source.path)
            try:
                base_stat = base.stat()
            except (FileNotFoundError, NotADirectoryError):
                base_stat = None
            if base_stat is None or not S_ISDIR(base_stat.st_mode):
                if source.explicit:
                    missing_courses.add(source)
                elif base_stat is not None or any(Path(path).is_relative_to(base) for path in previous_materials):
                    raise LibraryError("directory_unavailable", "A declared material directory is unavailable")
                continue
            for candidate in self._walk(base, check):
                found = _source_for(result, candidate)
                if found is None:
                    continue
                owner, path = found
                if path in seen:
                    continue
                seen.add(path)
                relative = path.relative_to(Path(owner.path))
                if owner.explicit:
                    course, course_relative = owner.name, relative.as_posix()
                elif len(relative.parts) > 1:
                    course, course_relative = relative.parts[0], Path(*relative.parts[1:]).as_posix()
                else:
                    course, course_relative = owner.name, relative.as_posix()
                try:
                    stat = path.stat()
                except FileNotFoundError:
                    continue
                check()
                fingerprint = _file_fingerprint(stat)
                old_item = previous_materials.get(str(path))
                old_state = previous.text_states.get(str(path), {})
                reusable = (old_state.get("text_state") in {"available", "unsupported"}
                            or (old_state.get("text_state"), old_state.get("reason")) == ("unavailable", "image_only_or_empty"))
                if (old_item is not None and old_state.get("fingerprint") == fingerprint
                        and reusable):
                    text, text_state, reason = old_item.text, old_state["text_state"], old_state.get("reason", "")
                else:
                    with redirect_stdout(io.StringIO()):
                        extracted = read_material_text(path, offset=0, length=PREVIEW_CHARS)
                    text, text_state, reason = extracted["text"], extracted["text_state"], extracted.get("reason", "")
                check()
                item = Material(str(path), course_relative, path.stem, path.suffix.lower(), course,
                                stat.st_size, stat.st_mtime, detect_kind(path.name), detect_week(path.name), text)
                result.courses.setdefault(course, []).append(item)
                result.text_states[str(path)] = {"text_state": text_state, "reason": reason, "fingerprint": fingerprint}
        if missing_courses:
            # Keep known entries for detached drives or moved folders while
            # publishing the documents that were accessible during this scan.
            for item in previous_materials.values():
                check()
                found = _source_for(result, Path(item.path))
                if found is None:
                    continue
                owner, path = found
                if owner in missing_courses and path not in seen:
                    result.courses.setdefault(item.course, []).append(item)
                    state = previous.text_states.get(item.path)
                    if state is not None:
                        result.text_states[str(path)] = state
        for items in result.courses.values():
            items.sort(key=lambda item: item.rel_path.casefold())
        check()
        envelope = {"version": LIBRARY_VERSION, "revision": result.revision,
                    "config_revision": manifest["revision"], "index": result.to_dict(), "text_states": result.text_states}
        with _file_lock(self._lock_path):
            check()
            if self._load_manifest()["revision"] != manifest["revision"]:
                raise LibraryError("library_changed", "Library directories changed during indexing; retry the refresh")
            try:
                published_stamp = self._index_file_stamp()
            except FileNotFoundError:
                published_stamp = None
            if published_stamp != previous_stamp:
                raise LibraryError("library_changed", "A newer library index was published during indexing; retry the refresh")
            _atomic_json(self.index_path, envelope)
            with self._cache_guard:
                self._cache, self._manifest, self._index_stamp = result, manifest, None
                self._last_error = ""
        return self.get_index()

    def material_rows(self) -> list[dict[str, Any]]:
        index = self.get_index()
        rows = []
        for item in index.all_materials():
            metadata = material_metadata(index, item)
            rows.append({**asdict(item), **metadata, "text": "" if metadata["index_stale"] else item.text})
        return rows

    def status(self) -> dict[str, Any]:
        index = self.get_index()
        return {"root": index.root, "manifest": str(self.manifest_path), "revision": index.revision,
                "indexed": bool(index.revision), "needs_refresh": bool(self._last_error) or index.config_revision != self._manifest["revision"] or not index.revision,
                "generated_at": index.generated_at, "courses": len(index.courses),
                "materials": len(index.all_materials()), "error": self._last_error}


def scan_library(root: str | Path, check_cancelled: Callable[[], None] | None = None) -> LibraryIndex:
    """Compatibility scan with the same policies, without writing a manifest."""
    with tempfile.TemporaryDirectory(prefix="moodle-library-") as directory:
        service = LibraryService(Path(directory) / "library.json", default_root=root)
        index = service.refresh(check_cancelled)
        index.manifest = ""
        return index
