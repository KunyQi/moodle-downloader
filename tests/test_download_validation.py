"""A completed course download must contain readable document structures."""
from __future__ import annotations

from io import BytesIO
from pathlib import Path
import zipfile

import pytest
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, EncodedStreamObject, NameObject

from moodle_scraper import download_validation
from moodle_scraper.download_validation import DownloadValidationError, DocumentValidationLimit, ProtectedDocumentError, is_valid_download, looks_like_html, validate_download
from pdf_fixtures import make_pdf_bytes


def _office_bytes(extension: str = ".pptx", *, missing_target: bool = False, bad_xml: bool = False) -> bytes:
    main, tag, namespace = {".pptx": ("ppt/presentation.xml", "presentation", "presentationml"), ".docx": ("word/document.xml", "document", "wordprocessingml"), ".xlsx": ("xl/workbook.xml", "workbook", "spreadsheetml")}[extension]
    output = BytesIO()
    content_type = {".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml", ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml", ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"}[extension]
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_STORED) as archive:
        archive.writestr("[Content_Types].xml", f'<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/{main}" ContentType="{content_type}"/></Types>')
        target = "missing.xml" if missing_target else main
        archive.writestr("_rels/.rels", f'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="{target}"/></Relationships>')
        archive.writestr(main, "<broken>" if bad_xml else f'<p:{tag} xmlns:p="http://schemas.openxmlformats.org/{namespace}/2006/main"/>')
    return output.getvalue()


@pytest.mark.parametrize("prefix", [b"<!DOCTYPE html><html>Moodle</html>", b"\xef\xbb\xbf \r\n<HTML>Sign in</HTML>", b"<!-- Moodle -->\n<html/>", b'<?xml version="1.0"?><html/>', "<html>Sign in</html>".encode("utf-16")])
def test_html_prologues_are_recognized(prefix: bytes) -> None:
    assert looks_like_html(prefix)


@pytest.mark.parametrize("prefix", [b"", b"%PDF-1.7\n", b"RIFF\x00\x00AVI ", b"ordinary text"])
def test_non_html_prefixes_are_not_classified_as_pages(prefix: bytes) -> None:
    assert not looks_like_html(prefix)


def test_a_real_pdf_is_readable_and_existing_validation_invalidates_on_change(tmp_path: Path) -> None:
    document = tmp_path / "lecture.pdf"
    document.write_bytes(make_pdf_bytes("course material"))
    validate_download(document)
    assert is_valid_download(document)
    document.write_bytes(b"%PDF-this is only a magic prefix")
    assert not is_valid_download(document)


@pytest.mark.parametrize("payload", [b"<!DOCTYPE html><html>Resource wrapper</html>", b"RIFF\x10\x00\x00\x00AVI LIST%PDF-embedded", b"plain text", b"%PDF-1.7\n", b""])
def test_invalid_pdf_has_a_stable_message_and_separate_details(tmp_path: Path, payload: bytes) -> None:
    document = tmp_path / "lecture.pdf"
    document.write_bytes(payload)
    with pytest.raises(DownloadValidationError) as caught:
        validate_download(document)
    assert caught.value.key == "downloader.invalid_format"
    assert str(caught.value) == caught.value.key
    assert caught.value.params == {"extension": ".pdf"}
    assert caught.value.detail and caught.value.detail not in str(caught.value)
    assert not is_valid_download(document)


def test_truncated_real_pdf_is_not_accepted_from_its_header(tmp_path: Path) -> None:
    document = tmp_path / "lecture.pdf"
    document.write_bytes(make_pdf_bytes("truncated")[:-35])
    assert not is_valid_download(document)


def test_broken_page_content_stream_is_rejected(tmp_path: Path) -> None:
    output = BytesIO()
    writer = PdfWriter()
    page = writer.add_blank_page(width=612, height=792)
    content = EncodedStreamObject()
    content._data = b"not a complete zlib stream"
    content[NameObject("/Filter")] = NameObject("/FlateDecode")
    page[NameObject("/Contents")] = writer._add_object(content)
    writer.write(output)
    document = tmp_path / "broken.pdf"
    document.write_bytes(output.getvalue())
    assert not is_valid_download(document)


def test_encrypted_pdf_has_an_explicit_reason(tmp_path: Path) -> None:
    writer = PdfWriter()
    writer.add_blank_page(width=612, height=792)
    writer.encrypt("secret")
    document = tmp_path / "protected.pdf"
    writer.write(document)
    with pytest.raises(ProtectedDocumentError) as caught:
        validate_download(document)
    assert caught.value.key == "downloader.protected_document"


def test_part_file_is_checked_as_its_final_document_type(tmp_path: Path) -> None:
    document = tmp_path / "lecture.pdf.part"
    document.write_bytes(make_pdf_bytes())
    validate_download(document, ".PDF")
    document.write_bytes(b"%PDF-fake")
    with pytest.raises(DownloadValidationError):
        validate_download(document, "pdf")


@pytest.mark.parametrize("extension", [".pptx", ".docx", ".xlsx"])
def test_office_zip_requires_its_actual_document_parts(tmp_path: Path, extension: str) -> None:
    document = tmp_path / ("material" + extension)
    document.write_bytes(_office_bytes(extension))
    validate_download(document)
    with pytest.raises(DownloadValidationError):
        validate_download(document, ".docx" if extension != ".docx" else ".pptx")
    document.write_bytes(document.read_bytes()[:-30])
    assert not is_valid_download(document)


@pytest.mark.parametrize(("missing_target", "bad_xml"), [(True, False), (False, True)])
def test_missing_relationships_and_broken_xml_are_not_completed_presentations(tmp_path: Path, missing_target: bool, bad_xml: bool) -> None:
    document = tmp_path / "slides.pptx"
    document.write_bytes(_office_bytes(missing_target=missing_target, bad_xml=bad_xml))
    assert not is_valid_download(document)


def test_corrupted_zip_payload_fails_crc_validation(tmp_path: Path) -> None:
    payload = bytearray(_office_bytes())
    marker = b'<p:presentation xmlns:p="'
    position = payload.index(marker)
    payload[position + 3] ^= 1
    document = tmp_path / "slides.pptx"
    document.write_bytes(payload)
    assert not is_valid_download(document)


@pytest.mark.parametrize("extension", [".ppt", ".doc", ".xls"])
def test_ole_magic_without_a_document_is_rejected(tmp_path: Path, extension: str) -> None:
    document = tmp_path / ("material" + extension)
    document.write_bytes(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 64)
    assert not is_valid_download(document)


def test_size_limit_is_an_explicit_validation_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    document = tmp_path / "lecture.pdf"
    document.write_bytes(make_pdf_bytes())
    monkeypatch.setattr(download_validation, "_MAX_FILE_BYTES", 20)
    with pytest.raises(DocumentValidationLimit):
        validate_download(document)


@pytest.mark.parametrize("extension", [".txt", ".md", ".csv"])
def test_text_documents_can_contain_html_examples(tmp_path: Path, extension: str) -> None:
    document = tmp_path / ("example" + extension)
    document.write_text("<html>A code example</html>", encoding="utf-8")
    validate_download(document)
    document.write_bytes(b"")
    assert not is_valid_download(document)


def test_missing_files_and_directories_are_not_valid_downloads(tmp_path: Path) -> None:
    assert not is_valid_download(tmp_path / "missing.pdf")
    assert not is_valid_download(tmp_path)
