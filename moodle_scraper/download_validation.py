"""Bounded document checks before a downloaded file is committed or skipped."""
from __future__ import annotations

from collections.abc import Callable
from functools import lru_cache
import posixpath
import re
import struct
from pathlib import Path
from urllib.parse import unquote, urlsplit
from xml.etree import ElementTree
import zipfile
import zlib

import olefile
import pypdf
from pypdf import PdfReader
from pypdf import filters as pdf_filters


_OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_OLE_EXTENSIONS = frozenset({".ppt", ".doc", ".xls"})
_OFFICE_PARTS = {
    ".pptx": ("ppt/presentation.xml", "presentation", "presentationml", "application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"),
    ".docx": ("word/document.xml", "document", "wordprocessingml", "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"),
    ".xlsx": ("xl/workbook.xml", "workbook", "spreadsheetml", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"),
}
_TEXT_EXTENSIONS = frozenset({".txt", ".md", ".csv", ".html", ".htm", ".xml", ".json"})
_OTHER_BINARY_MAGICS = (_OLE_MAGIC, b"RIFF", b"PK\x03\x04", b"\x89PNG\r\n\x1a\n", b"GIF87a", b"GIF89a", b"\xff\xd8\xff")
_MAX_FILE_BYTES = 512 * 1024 * 1024
_MAX_STREAM_BYTES = 64 * 1024 * 1024
_MAX_DECODED_PDF_BYTES = 256 * 1024 * 1024
_MAX_PDF_PAGES = 10000
_MAX_ZIP_BYTES = 1024 * 1024 * 1024
_MAX_ZIP_ENTRIES = 10000
_MAX_XML_BYTES = 32 * 1024 * 1024
_MAX_XML_ELEMENTS = 2000000

# Recent pypdf releases expose decoder safety limits. Never raise an installed
# limit; cap supported decoders before concurrent validation starts.
_DECODER_LIMITS = {"ZLIB_MAX_OUTPUT_LENGTH": "zlib_maximum_output_length", "LZW_MAX_OUTPUT_LENGTH": "lzw_maximum_output_length", "RUN_LENGTH_MAX_OUTPUT_LENGTH": "run_length_maximum_output_length", "MAX_ARRAY_BASED_STREAM_OUTPUT_LENGTH": "array_based_stream_maximum_output_length"}
if hasattr(pypdf, "Configuration"):
    for _limit in (*_DECODER_LIMITS.values(), "maximum_declared_stream_length"):
        if hasattr(pypdf.Configuration, _limit):
            setattr(pypdf.Configuration, _limit, min(getattr(pypdf.Configuration, _limit), _MAX_STREAM_BYTES))
    if hasattr(pypdf.Configuration, "page_tree_maximum_entries"):
        pypdf.Configuration.page_tree_maximum_entries = min(pypdf.Configuration.page_tree_maximum_entries, _MAX_PDF_PAGES * 2)
else:
    for _decoder_limit in _DECODER_LIMITS:
        if hasattr(pdf_filters, _decoder_limit):
            setattr(pdf_filters, _decoder_limit, min(getattr(pdf_filters, _decoder_limit), _MAX_STREAM_BYTES))


class DownloadValidationError(ValueError):
    key = "downloader.invalid_format"

    def __init__(self, extension: str, detail: str) -> None:
        super().__init__(self.key)
        self.params: dict[str, object] = {"extension": extension}
        self.detail = detail


class ProtectedDocumentError(DownloadValidationError):
    key = "downloader.protected_document"


class DocumentValidationLimit(DownloadValidationError):
    key = "downloader.validation_limit"


def looks_like_html(prefix: bytes) -> bool:
    text = prefix.decode("utf-16" if prefix.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig", errors="ignore").lstrip()
    text = re.sub(r"^<\?xml\b.*?\?>\s*", "", text, flags=re.IGNORECASE | re.DOTALL)
    text = re.sub(r"^(?:<!--.*?-->\s*)+", "", text, flags=re.DOTALL)
    return re.match(r"<(?:!doctype\s+html\b|html\b|head\b|body\b|form\b|script\b)", text, re.IGNORECASE) is not None


def _validate_pdf(source: Path, check_cancelled: Callable[[], None]) -> None:
    try:
        with source.open("rb") as stream:
            reader = PdfReader(stream, strict=True)
            try:
                if reader.is_encrypted and not reader.decrypt(""):
                    raise ProtectedDocumentError(".pdf", "A password is required to validate this PDF")
                count = len(reader.pages)
                if not 1 <= count <= _MAX_PDF_PAGES:
                    if count > _MAX_PDF_PAGES:
                        raise DocumentValidationLimit(".pdf", "PDF page count exceeds the validation limit")
                    raise DownloadValidationError(".pdf", "The PDF contains no readable pages")
                decoded = 0
                for page in reader.pages:
                    check_cancelled()
                    box = page.mediabox
                    if float(box.width) <= 0 or float(box.height) <= 0:
                        raise DownloadValidationError(".pdf", "The PDF has an invalid page box")
                    resources = page.get("/Resources")
                    if resources is not None:
                        resources.get_object()
                    content = page.get("/Contents")
                    if content is None:
                        continue
                    content = content.get_object()
                    objects = content if isinstance(content, list) else [content]
                    for item in objects:
                        check_cancelled()
                        item = item.get_object()
                        raw = getattr(item, "_data", b"")
                        if len(raw) > _MAX_STREAM_BYTES:
                            raise DocumentValidationLimit(".pdf", "A PDF content stream exceeds the validation limit")
                        filters = item.get("/Filter")
                        single_filter = filters[0] if isinstance(filters, list) and len(filters) == 1 else filters
                        if single_filter in ("/FlateDecode", "/Fl"):
                            decoder = zlib.decompressobj()
                            data = decoder.decompress(raw, _MAX_STREAM_BYTES + 1)
                            if len(data) > _MAX_STREAM_BYTES or decoder.unconsumed_tail:
                                raise DocumentValidationLimit(".pdf", "A decoded PDF stream exceeds the validation limit")
                            if not decoder.eof:
                                raise DownloadValidationError(".pdf", "A compressed PDF content stream is truncated")
                            if item.get("/DecodeParms"):
                                data = item.get_data()
                        else:
                            data = item.get_data()
                        decoded += len(data)
                        if len(data) > _MAX_STREAM_BYTES or decoded > _MAX_DECODED_PDF_BYTES:
                            raise DocumentValidationLimit(".pdf", "Decoded PDF content exceeds the validation limit")
            finally:
                reader.close()
    except DownloadValidationError:
        raise
    except OSError:
        raise
    except Exception as error:
        raise DownloadValidationError(".pdf", f"The PDF structure or page content cannot be read: {type(error).__name__}") from error


def _xml_root(archive: zipfile.ZipFile, name: str, suffix: str) -> ElementTree.Element:
    if archive.getinfo(name).file_size > _MAX_XML_BYTES:
        raise DocumentValidationLimit(suffix, "An Office XML part exceeds the validation limit")
    data = archive.read(name)
    if b"<!DOCTYPE" in data.upper():
        raise DownloadValidationError(suffix, "Office XML contains a document type declaration")
    return ElementTree.fromstring(data)


def _relationship_targets(archive: zipfile.ZipFile, names: set[str], name: str, suffix: str) -> dict[str, str]:
    result: dict[str, str] = {}
    root = _xml_root(archive, name, suffix)
    if root.tag.rsplit("}", 1)[-1] != "Relationships":
        raise DownloadValidationError(suffix, "Invalid Office relationship document")
    base = "" if name == "_rels/.rels" else posixpath.dirname(posixpath.dirname(name))
    for relationship in root:
        if relationship.attrib.get("TargetMode") == "External":
            continue
        target = unquote(relationship.attrib.get("Target", ""))
        parsed = urlsplit(target)
        if parsed.scheme or parsed.netloc:
            raise DownloadValidationError(suffix, "An internal Office relationship points outside the package")
        resolved = posixpath.normpath(parsed.path.lstrip("/") if parsed.path.startswith("/") else posixpath.join(base, parsed.path))
        if resolved.startswith("../") or resolved not in names:
            raise DownloadValidationError(suffix, "An Office relationship refers to a missing document part")
        identifier = relationship.attrib.get("Id", "")
        if not identifier or identifier in result:
            raise DownloadValidationError(suffix, "Invalid or repeated Office relationship ID")
        result[identifier] = resolved
    return result


def _validate_office_zip(source: Path, suffix: str, check_cancelled: Callable[[], None]) -> None:
    main_part, expected_tag, family, content_type = _OFFICE_PARTS[suffix]
    try:
        with zipfile.ZipFile(source) as archive:
            entries = archive.infolist()
            names = {entry.filename for entry in entries}
            if len(entries) > _MAX_ZIP_ENTRIES or sum(entry.file_size for entry in entries) > _MAX_ZIP_BYTES:
                raise DocumentValidationLimit(suffix, "Office package exceeds the validation limit")
            if len(names) != len(entries) or not {"[Content_Types].xml", "_rels/.rels", main_part}.issubset(names):
                raise DownloadValidationError(suffix, "The package lacks required Office document parts")
            for entry in entries:
                check_cancelled()
                if entry.flag_bits & 1:
                    raise ProtectedDocumentError(suffix, "The Office ZIP requires a password")
                if entry.is_dir():
                    continue
                received = 0
                with archive.open(entry) as member:
                    while chunk := member.read(65536):
                        check_cancelled()
                        received += len(chunk)
                        if received > entry.file_size or received > _MAX_ZIP_BYTES:
                            raise DocumentValidationLimit(suffix, "An Office package member exceeds its declared size")
                # Reading every member to its end verifies ZIP CRC and detects
                # truncated compressed data before a download is committed.
            content_types = _xml_root(archive, "[Content_Types].xml", suffix)
            if content_types.tag.rsplit("}", 1)[-1] != "Types":
                raise DownloadValidationError(suffix, "Invalid Office content type document")
            if not any(item.attrib.get("PartName", "").lstrip("/") == main_part and item.attrib.get("ContentType") == content_type for item in content_types):
                raise DownloadValidationError(suffix, "The main Office part has no matching document content type")
            relationships = _relationship_targets(archive, names, "_rels/.rels", suffix)
            root_relationships = _xml_root(archive, "_rels/.rels", suffix)
            if not any(item.attrib.get("Type", "").endswith("/officeDocument") and relationships.get(item.attrib.get("Id", "")) == main_part for item in root_relationships):
                raise DownloadValidationError(suffix, "The Office package has no main document relationship")
            main = _xml_root(archive, main_part, suffix)
            if main.tag.rsplit("}", 1)[-1] != expected_tag or family + "/" not in main.tag:
                raise DownloadValidationError(suffix, "The main Office XML part has the wrong document type")
            for name in names:
                check_cancelled()
                if name.endswith(".rels") and name != "_rels/.rels":
                    _relationship_targets(archive, names, name, suffix)
                elif name.endswith(".xml") and name not in {"[Content_Types].xml", main_part}:
                    if archive.getinfo(name).file_size > _MAX_XML_BYTES:
                        raise DocumentValidationLimit(suffix, "An Office XML part exceeds the validation limit")
                    with archive.open(name) as member:
                        count = 0
                        for _, element in ElementTree.iterparse(member, events=("end",)):
                            count += 1
                            if count % 1024 == 0:
                                check_cancelled()
                            if count > _MAX_XML_ELEMENTS:
                                raise DocumentValidationLimit(suffix, "Office XML is too complex to validate")
                            element.clear()
    except DownloadValidationError:
        raise
    except OSError:
        raise
    except Exception as error:
        raise DownloadValidationError(suffix, f"The Office ZIP or XML structure cannot be read: {type(error).__name__}") from error


def _validate_ole(source: Path, suffix: str, check_cancelled: Callable[[], None]) -> None:
    try:
        with olefile.OleFileIO(str(source), raise_defects=olefile.DEFECT_INCORRECT) as document:
            required = {".ppt": ["PowerPoint Document", "Current User"], ".doc": ["WordDocument"], ".xls": ["Workbook"]}[suffix]
            if suffix == ".xls" and not document.exists("Workbook") and document.exists("Book"):
                required = ["Book"]
            if not all(document.exists(name) and document.get_size(name) > 0 for name in required):
                raise DownloadValidationError(suffix, "The OLE file lacks required document streams")
            for name in document.listdir(streams=True, storages=False):
                check_cancelled()
                if document.get_size(name) > _MAX_STREAM_BYTES:
                    raise DocumentValidationLimit(suffix, "An Office OLE stream exceeds the validation limit")
                if any(part in {"EncryptedPackage", "EncryptionInfo"} for part in name):
                    raise ProtectedDocumentError(suffix, "The Office document is encrypted")
                with document.openstream(name) as stream:
                    while stream.read(65536):
                        check_cancelled()
            if suffix == ".ppt":
                with document.openstream("PowerPoint Document") as stream:
                    size = document.get_size("PowerPoint Document")
                    position = 0
                    while position < size:
                        check_cancelled()
                        header = stream.read(8)
                        if len(header) != 8:
                            raise DownloadValidationError(suffix, "The PowerPoint record header is truncated")
                        _, record_type, length = struct.unpack("<HHI", header)
                        if record_type == 0 or position + 8 + length > size:
                            raise DownloadValidationError(suffix, "The PowerPoint record data is invalid or truncated")
                        stream.seek(length, 1)
                        position += 8 + length
    except DownloadValidationError:
        raise
    except OSError as error:
        if error.errno is not None or isinstance(error, (PermissionError, FileNotFoundError, IsADirectoryError)):
            raise
        raise DownloadValidationError(suffix, "The OLE document directory or allocation structure is invalid") from error
    except Exception as error:
        raise DownloadValidationError(suffix, f"The OLE document structure cannot be read: {type(error).__name__}") from error


def validate_download(path: str | Path, extension: str | None = None, *, check_cancelled: Callable[[], None] | None = None) -> None:
    source = Path(path)
    suffix = (source.suffix if extension is None else extension).lower()
    if suffix and not suffix.startswith("."):
        suffix = "." + suffix
    check = check_cancelled or (lambda: None)
    check()
    if source.stat().st_size > _MAX_FILE_BYTES:
        raise DocumentValidationLimit(suffix, "The file exceeds the validation size limit")
    with source.open("rb") as stream:
        prefix = stream.read(4096)
    if not prefix:
        raise DownloadValidationError(suffix, "The downloaded file is empty")
    if suffix not in _TEXT_EXTENSIONS and looks_like_html(prefix):
        raise DownloadValidationError(suffix, "The response is an HTML page, not a document")
    if suffix == ".pdf":
        if prefix.startswith(_OTHER_BINARY_MAGICS) or b"%PDF-" not in prefix[:1024]:
            raise DownloadValidationError(suffix, "The file does not have a PDF header")
        _validate_pdf(source, check)
    elif suffix in _OLE_EXTENSIONS:
        if not prefix.startswith(_OLE_MAGIC):
            raise DownloadValidationError(suffix, "The file does not have an OLE document header")
        _validate_ole(source, suffix, check)
    elif suffix in _OFFICE_PARTS:
        _validate_office_zip(source, suffix, check)
    check()


@lru_cache(maxsize=384)
def _existing_validation(path: str, size: int, modified: int, changed: int) -> bool:
    try:
        validate_download(path)
    except (DownloadValidationError, OSError, ValueError):
        return False
    return True


def is_valid_download(path: str | Path) -> bool:
    source = Path(path)
    try:
        state = source.stat()
        return _existing_validation(str(source.resolve()), state.st_size, state.st_mtime_ns, state.st_ctime_ns)
    except (OSError, ValueError):
        return False
