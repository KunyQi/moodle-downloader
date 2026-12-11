"""Deterministic, bounded local text extraction with page/slide provenance."""
from __future__ import annotations

import base64
import binascii
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
import posixpath
import re
from typing import Any
from urllib.parse import unquote, urlsplit
from xml.etree import ElementTree
import zipfile
import zlib

from pypdf import PdfReader


MAX_FILE_BYTES = 128 * 1024 * 1024
MAX_TEXT_CHARS = 1_000_000
MAX_CHUNK_LENGTH = 20_000
MAX_DOCUMENT_UNITS = 1_000
MAX_STREAM_BYTES = 8 * 1024 * 1024
MAX_PDF_DECODED_BYTES = 32 * 1024 * 1024
MAX_PDF_OBJECTS = 10_000
MAX_ZIP_BYTES = 256 * 1024 * 1024
MAX_ZIP_ENTRIES = 10_000
MAX_XML_BYTES = 8 * 1024 * 1024
_TEXT_TYPES = frozenset({".txt", ".md", ".csv", ".rst"})
_DRAWING_NAMESPACES = frozenset({"http://schemas.openxmlformats.org/drawingml/2006/main", "http://purl.oclc.org/ooxml/drawingml/main"})


@dataclass(frozen=True)
class _Unit:
    kind: str
    number: int
    start: int
    end: int


@dataclass(frozen=True)
class _Document:
    text: str = ""
    units: tuple[_Unit, ...] = ()
    state: str = "unavailable"
    reason: str = "image_only_or_empty"
    limited: bool = False


class _ExtractionFailure(Exception):
    def __init__(self, state: str, reason: str, *, limited: bool = False) -> None:
        super().__init__(reason)
        self.state, self.reason, self.limited = state, reason, limited


class _Builder:
    def __init__(self) -> None:
        self.parts: list[str] = []
        self.units: list[_Unit] = []
        self.length = 0
        self.limited = False

    def add(self, kind: str, number: int, text: str) -> bool:
        if not text or not text.strip():
            return True
        separator = "\n\n" if self.parts else ""
        remaining = MAX_TEXT_CHARS - self.length - len(separator)
        if remaining <= 0:
            self.limited = True
            return False
        if len(text) > remaining:
            text = text[:remaining]
            self.limited = True
        self.parts.append(separator)
        self.length += len(separator)
        start = self.length
        self.parts.append(text)
        self.length += len(text)
        self.units.append(_Unit(kind, number, start, self.length))
        return not self.limited

    def result(self, *, reason: str = "") -> _Document:
        text = "".join(self.parts)
        return _Document(text, tuple(self.units), "available" if text else "unavailable",
                         reason or ("extraction_limit" if self.limited else "" if text else "image_only_or_empty"), self.limited)


def _bounded_pdf_stream(stream: Any) -> int:
    """Check text-relevant filters locally before pypdf decodes them again."""
    raw = getattr(stream, "_data", b"")
    if len(raw) > MAX_STREAM_BYTES:
        raise _ExtractionFailure("unavailable", "pdf_stream_limit", limited=True)
    filters = stream.get("/Filter")
    filters = filters.get_object() if hasattr(filters, "get_object") else filters
    if filters is None:
        return len(raw)
    filters = filters if isinstance(filters, list) else [filters]
    parameters = stream.get("/DecodeParms")
    parameters = parameters.get_object() if hasattr(parameters, "get_object") else parameters
    parameters = parameters if isinstance(parameters, list) else [parameters]
    parameters = [value.get_object() if hasattr(value, "get_object") else value for value in parameters]
    if any(isinstance(value, dict) and int(value.get("/Predictor", 1)) > 1 for value in parameters):
        raise _ExtractionFailure("unavailable", "unsupported_pdf_encoding")
    if len(filters) > 4:
        raise _ExtractionFailure("unavailable", "pdf_stream_limit", limited=True)
    decoded = raw
    for filter_name in filters:
        if filter_name in {"/FlateDecode", "/Fl"}:
            decoder = zlib.decompressobj()
            decoded = decoder.decompress(decoded, MAX_STREAM_BYTES + 1)
            if len(decoded) > MAX_STREAM_BYTES or decoder.unconsumed_tail:
                raise _ExtractionFailure("unavailable", "pdf_stream_limit", limited=True)
            if not decoder.eof:
                raise _ExtractionFailure("error", "invalid_pdf")
        elif filter_name in {"/ASCII85Decode", "/A85"}:
            decoded = decoded.strip()
            if decoded.startswith(b"<~"):
                decoded = decoded[2:]
            if decoded.endswith(b"~>"):
                decoded = decoded[:-2]
            decoded = base64.a85decode(decoded)
        elif filter_name in {"/ASCIIHexDecode", "/AHx"}:
            decoded = re.sub(br"\s+", b"", decoded).rstrip(b">")
            decoded = binascii.unhexlify(decoded + (b"0" if len(decoded) % 2 else b""))
        elif filter_name in {"/RunLengthDecode", "/RL"}:
            output = bytearray()
            index = 0
            while index < len(decoded):
                count = decoded[index]
                index += 1
                if count == 128:
                    break
                if count < 128:
                    output.extend(decoded[index:index + count + 1])
                    index += count + 1
                else:
                    if index >= len(decoded):
                        raise _ExtractionFailure("error", "invalid_pdf")
                    output.extend(decoded[index:index + 1] * (257 - count))
                    index += 1
                if len(output) > MAX_STREAM_BYTES:
                    raise _ExtractionFailure("unavailable", "pdf_stream_limit", limited=True)
            decoded = bytes(output)
        else:
            raise _ExtractionFailure("unavailable", "unsupported_pdf_encoding")
        if len(decoded) > MAX_STREAM_BYTES:
            raise _ExtractionFailure("unavailable", "pdf_stream_limit", limited=True)
    return len(decoded)


def _read_pdf(source: Path) -> _Document:
    builder = _Builder()
    seen: set[int] = set()
    decoded_bytes = 0

    def guard(value: Any, depth: int = 0) -> None:
        nonlocal decoded_bytes
        if value is None:
            return
        if depth > 16 or len(seen) > MAX_PDF_OBJECTS:
            raise _ExtractionFailure("unavailable", "pdf_complexity_limit", limited=True)
        value = value.get_object() if hasattr(value, "get_object") else value
        identity = id(value)
        if identity in seen:
            return
        seen.add(identity)
        if hasattr(value, "get_data"):
            if value.get("/Subtype") == "/Image":
                return
            decoded_bytes += _bounded_pdf_stream(value)
            if decoded_bytes > MAX_PDF_DECODED_BYTES:
                raise _ExtractionFailure("unavailable", "pdf_stream_limit", limited=True)
            guard(value.get("/Resources"), depth + 1)
        elif isinstance(value, dict):
            for key, item in value.items():
                if key not in {"/Parent", "/FontFile", "/FontFile2", "/FontFile3", "/Metadata"}:
                    guard(item, depth + 1)
        elif isinstance(value, list):
            for item in value:
                guard(item, depth + 1)

    with source.open("rb") as stream:
        reader = PdfReader(stream, strict=True)
        try:
            if reader.is_encrypted:
                try:
                    decrypted = reader.decrypt("")
                except Exception:
                    decrypted = False
                if not decrypted:
                    raise _ExtractionFailure("unavailable", "protected_pdf")
            pages_root = reader.trailer["/Root"]["/Pages"]
            declared_count = pages_root.get("/Count", 0)
            declared_count = declared_count.get_object() if hasattr(declared_count, "get_object") else declared_count
            if int(declared_count) > MAX_DOCUMENT_UNITS:
                raise _ExtractionFailure("unavailable", "pdf_page_limit", limited=True)
            for number, page in enumerate(reader.pages, 1):
                if number > MAX_DOCUMENT_UNITS:
                    builder.limited = True
                    break
                guard(page.get("/Contents"))
                guard(page.get("/Resources"))
                text = page.extract_text() or ""
                if not builder.add("page", number, text):
                    break
            return builder.result()
        finally:
            reader.close()


def _xml(archive: zipfile.ZipFile, name: str) -> ElementTree.Element:
    entry = archive.getinfo(name)
    if entry.file_size > MAX_XML_BYTES:
        raise _ExtractionFailure("unavailable", "xml_size_limit", limited=True)
    data = archive.read(name)
    if b"<!DOCTYPE" in data.upper():
        raise _ExtractionFailure("error", "invalid_pptx")
    return ElementTree.fromstring(data)


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _slide_text(root: ElementTree.Element) -> str:
    paragraphs: list[str] = []
    for paragraph in root.iter():
        if _local_name(paragraph.tag) != "p" or not paragraph.tag.startswith("{") or paragraph.tag[1:].split("}", 1)[0] not in _DRAWING_NAMESPACES:
            continue
        parts: list[str] = []
        for node in paragraph.iter():
            local = _local_name(node.tag)
            if local == "t":
                parts.append(node.text or "")
            elif local == "tab":
                parts.append("\t")
            elif local == "br":
                parts.append("\n")
        paragraphs.append("".join(parts))
    return "\n".join(paragraphs)


def _read_pptx(source: Path) -> _Document:
    builder = _Builder()
    with zipfile.ZipFile(source) as archive:
        entries = archive.infolist()
        if len(entries) > MAX_ZIP_ENTRIES or sum(entry.file_size for entry in entries) > MAX_ZIP_BYTES:
            raise _ExtractionFailure("unavailable", "package_size_limit", limited=True)
        names = {entry.filename for entry in entries}
        if len(names) != len(entries):
            raise _ExtractionFailure("error", "invalid_pptx")
        if any(entry.flag_bits & 1 for entry in entries):
            raise _ExtractionFailure("unavailable", "protected_pptx")
        presentation = _xml(archive, "ppt/presentation.xml")
        relationships = _xml(archive, "ppt/_rels/presentation.xml.rels")
        targets: dict[str, str] = {}
        for relation in relationships:
            if relation.attrib.get("TargetMode") == "External" or not relation.attrib.get("Type", "").endswith("/slide"):
                continue
            target = urlsplit(unquote(relation.attrib.get("Target", "")))
            if target.scheme or target.netloc:
                continue
            path = posixpath.normpath(target.path.lstrip("/") if target.path.startswith("/") else posixpath.join("ppt", target.path))
            identifier = relation.attrib.get("Id", "")
            if identifier in targets or path.startswith("../") or path not in names:
                raise _ExtractionFailure("error", "invalid_pptx")
            targets[identifier] = path
        slide_list = next((child for child in presentation if _local_name(child.tag) == "sldIdLst"), None)
        if slide_list is None:
            return builder.result()
        for number, slide in enumerate(slide_list, 1):
            if number > MAX_DOCUMENT_UNITS:
                builder.limited = True
                break
            identifier = next((value for key, value in slide.attrib.items() if key.startswith("{") and _local_name(key) == "id" and "relationships" in key), "")
            if identifier not in targets:
                raise _ExtractionFailure("error", "invalid_pptx")
            root = _xml(archive, targets[identifier])
            if _local_name(root.tag) != "sld":
                raise _ExtractionFailure("error", "invalid_pptx")
            if not builder.add("slide", number, _slide_text(root)):
                break
    return builder.result()


def _read_plaintext(source: Path) -> _Document:
    with source.open("rb") as stream:
        data = stream.read(MAX_TEXT_CHARS * 4 + 4)
    encoding = "utf-16" if data.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
    text = data.decode(encoding, errors="replace")
    builder = _Builder()
    builder.add("text", 1, text)
    if source.stat().st_size > len(data):
        builder.limited = True
    return builder.result(reason="encoding_replacement" if "\ufffd" in text else "")


@lru_cache(maxsize=8)
def _load_cached(path: str, size: int, modified: int, changed: int) -> _Document:
    source = Path(path)
    suffix = source.suffix.lower()
    if suffix == ".ppt" or suffix not in {".pdf", ".pptx", *_TEXT_TYPES}:
        return _Document(state="unsupported", reason="legacy_ppt" if suffix == ".ppt" else "unsupported_format")
    if size > MAX_FILE_BYTES:
        return _Document(reason="file_size_limit", limited=True)
    try:
        if suffix == ".pdf":
            return _read_pdf(source)
        if suffix == ".pptx":
            return _read_pptx(source)
        if suffix in _TEXT_TYPES:
            return _read_plaintext(source)
        return _Document(state="unsupported", reason="legacy_ppt" if suffix == ".ppt" else "unsupported_format")
    except _ExtractionFailure as error:
        return _Document(state=error.state, reason=error.reason, limited=error.limited)
    except OSError:
        # Failed reads must remain retryable without changing the source file.
        raise _ExtractionFailure("error", "read_failed") from None
    except Exception:
        return _Document(state="error", reason="invalid_pdf" if suffix == ".pdf" else "invalid_pptx" if suffix == ".pptx" else "read_failed")


def read_material_text(path: str | Path, offset: int = 0, length: int = 6000) -> dict[str, Any]:
    """Return original extracted text and provenance without modifying its file.

    Offsets count Python Unicode characters. ``next_offset`` is available only
    while cached, bounded text remains. ``extraction_limited`` distinguishes a
    parser budget from ordinary pagination; no OCR or AI inference is performed.
    """
    if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
        raise ValueError("offset must be a nonnegative integer")
    if isinstance(length, bool) or not isinstance(length, int) or length <= 0:
        raise ValueError("length must be a positive integer")
    length = min(length, MAX_CHUNK_LENGTH)
    source = Path(path).expanduser()
    try:
        source = source.resolve()
        state = source.stat()
        if not source.is_file():
            document = _Document(state="error", reason="not_a_file")
        else:
            document = _load_cached(str(source), state.st_size, state.st_mtime_ns, state.st_ctime_ns)
    except _ExtractionFailure as error:
        document = _Document(state=error.state, reason=error.reason, limited=error.limited)
    except FileNotFoundError:
        document = _Document(state="error", reason="missing_file")
    except (OSError, ValueError, RuntimeError):
        document = _Document(state="error", reason="read_failed")
    end = min(len(document.text), offset + length)
    text = document.text[offset:end]
    segments: list[dict[str, Any]] = []
    for unit in document.units:
        start, stop = max(offset, unit.start), min(end, unit.end)
        if start >= stop:
            continue
        locator = {unit.kind: unit.number} if unit.kind in {"page", "slide"} else {"offset": start}
        segments.append({"kind": unit.kind, "number": unit.number, "start": start, "end": stop,
                         "text": document.text[start:stop], "source_path": str(source), "locator": locator})
    next_offset = end if end < len(document.text) else None
    return {"text": text, "offset": offset, "next_offset": next_offset,
            "truncated": next_offset is not None or document.limited,
            "text_state": document.state, "segments": segments, "total_chars": len(document.text),
            "extraction_limited": document.limited, "reason": document.reason, "source_path": str(source)}
