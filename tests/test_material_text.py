"""Offline deterministic text, ordering, provenance and extraction budgets."""
from __future__ import annotations

from io import BytesIO
from pathlib import Path
import zipfile
import zlib

import pytest
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, EncodedStreamObject, NameObject

from moodle_scraper import material_text
from moodle_scraper.material_text import read_material_text


def _pdf_bytes(pages: list[str | None], *, password: str = "") -> bytes:
    writer = PdfWriter()
    font = DictionaryObject({NameObject("/Type"): NameObject("/Font"), NameObject("/Subtype"): NameObject("/Type1"), NameObject("/BaseFont"): NameObject("/Helvetica")})
    font_reference = writer._add_object(font)
    for text in pages:
        page = writer.add_blank_page(width=612, height=792)
        if text is not None:
            page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): DictionaryObject({NameObject("/F1"): font_reference})})
            escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
            stream = DecodedStreamObject()
            stream.set_data(f"BT /F1 12 Tf 50 700 Td ({escaped}) Tj ET".encode("ascii"))
            page[NameObject("/Contents")] = writer._add_object(stream)
    if password:
        writer.encrypt(password)
    output = BytesIO()
    writer.write(output)
    writer.close()
    return output.getvalue()


def _pptx_bytes(*, missing_target: bool = False, image_only: bool = False) -> bytes:
    output = BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("ppt/presentation.xml", '<p:presentation xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><p:sldIdLst><p:sldId id="256" r:id="second"/><p:sldId id="257" r:id="first"/></p:sldIdLst></p:presentation>')
        second_target = "slides/missing.xml" if missing_target else "slides/slide2.xml"
        archive.writestr("ppt/_rels/presentation.xml.rels", f'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="first" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide" Target="slides/slide1.xml"/><Relationship Id="second" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide" Target="{second_target}"/></Relationships>')
        for name, content in (("slide1.xml", "最后一页 Last slide"), ("slide2.xml", "先看这里 First slide")):
            body = "" if image_only else f'<a:p><a:r><a:t>{content}</a:t></a:r><a:br/><a:r><a:t>Source text</a:t></a:r></a:p>'
            archive.writestr(f"ppt/slides/{name}", f'<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"><p:cSld><p:spTree><p:sp><p:txBody>{body}</p:txBody></p:sp></p:spTree></p:cSld></p:sld>')
    return output.getvalue()


def test_pdf_text_is_paginated_with_the_original_page_numbers(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    source = tmp_path / "Course notes.pdf"
    source.write_bytes(_pdf_bytes(["Alpha source", None, "Gamma source"]))
    original, state = source.read_bytes(), source.stat()
    result = read_material_text(source)
    assert result["text_state"] == "available" and not result["extraction_limited"]
    assert result["text"] == "Alpha source\n\nGamma source"
    assert [segment["number"] for segment in result["segments"]] == [1, 3]
    assert [segment["locator"] for segment in result["segments"]] == [{"page": 1}, {"page": 3}]
    assert all(segment["source_path"] == str(source.resolve()) for segment in result["segments"])
    partial = read_material_text(source, offset=6, length=15)
    assert partial["text"] == result["text"][6:21]
    assert partial["next_offset"] == 21 and partial["truncated"]
    for segment in partial["segments"]:
        assert segment["text"] == result["text"][segment["start"]:segment["end"]]
    tail = read_material_text(source, offset=partial["next_offset"])
    assert tail["next_offset"] is None and not tail["truncated"]
    assert source.read_bytes() == original and source.stat().st_mtime_ns == state.st_mtime_ns
    assert capsys.readouterr().out == ""


def test_pptx_uses_presentation_order_and_preserves_unicode(tmp_path: Path) -> None:
    source = tmp_path / "Slides.pptx"
    source.write_bytes(_pptx_bytes())
    before = source.read_bytes()
    result = read_material_text(source)
    assert result["text_state"] == "available"
    assert result["text"] == "先看这里 First slide\nSource text\n\n最后一页 Last slide\nSource text"
    assert [segment["locator"] for segment in result["segments"]] == [{"slide": 1}, {"slide": 2}]
    assert result["segments"][0]["text"].startswith("先看这里")
    assert source.read_bytes() == before


@pytest.mark.parametrize("extension", [".pdf", ".pptx"])
def test_image_only_documents_explicitly_have_no_extractable_text(tmp_path: Path, extension: str) -> None:
    source = tmp_path / ("scan" + extension)
    source.write_bytes(_pdf_bytes([None]) if extension == ".pdf" else _pptx_bytes(image_only=True))
    result = read_material_text(source)
    assert result["text_state"] == "unavailable" and result["reason"] == "image_only_or_empty"
    assert result["text"] == "" and result["segments"] == [] and result["next_offset"] is None


def test_legacy_ppt_is_unsupported_instead_of_claiming_empty_extracted_text(tmp_path: Path) -> None:
    source = tmp_path / "Legacy.ppt"
    source.write_bytes(b"\xd0\xcf\x11\xe0old PowerPoint")
    result = read_material_text(source)
    assert result["text_state"] == "unsupported" and result["reason"] == "legacy_ppt"
    assert result["text"] == "" and not result["truncated"]


def test_protected_pdf_is_unavailable_with_an_explicit_reason(tmp_path: Path) -> None:
    source = tmp_path / "Private.pdf"
    source.write_bytes(_pdf_bytes(["protected"], password="secret"))
    result = read_material_text(source)
    assert result["text_state"] == "unavailable" and result["reason"] == "protected_pdf"


def test_malformed_documents_and_missing_files_have_structured_states(tmp_path: Path) -> None:
    missing = read_material_text(tmp_path / "missing.pdf")
    assert missing["text_state"] == "error" and missing["reason"] == "missing_file"
    source = tmp_path / "Wrong.pdf"
    source.write_bytes(b"<!doctype html><html>Not a PDF</html>")
    assert read_material_text(source)["text_state"] == "error"
    slides = tmp_path / "Missing slide.pptx"
    slides.write_bytes(_pptx_bytes(missing_target=True))
    result = read_material_text(slides)
    assert result["text_state"] == "error" and result["reason"] == "invalid_pptx"


def test_text_and_unit_budgets_report_partial_extraction(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    material_text._load_cached.cache_clear()
    monkeypatch.setattr(material_text, "MAX_TEXT_CHARS", 12)
    source = tmp_path / "Notes.txt"
    source.write_text("Original source text remains unchanged", encoding="utf-8")
    result = read_material_text(source)
    assert result["text"] == "Original sou" and result["extraction_limited"]
    assert result["truncated"] and result["next_offset"] is None
    material_text._load_cached.cache_clear()
    monkeypatch.setattr(material_text, "MAX_TEXT_CHARS", 1000)
    monkeypatch.setattr(material_text, "MAX_DOCUMENT_UNITS", 1)
    slides = tmp_path / "Limited.pptx"
    slides.write_bytes(_pptx_bytes())
    result = read_material_text(slides)
    assert len(result["segments"]) == 1 and result["extraction_limited"]


def test_file_and_xml_limits_do_not_load_large_payloads(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    material_text._load_cached.cache_clear()
    source = tmp_path / "Slides.pptx"
    source.write_bytes(_pptx_bytes())
    monkeypatch.setattr(material_text, "MAX_XML_BYTES", 20)
    result = read_material_text(source)
    assert result["text_state"] == "unavailable" and result["reason"] == "xml_size_limit"
    assert result["extraction_limited"]
    material_text._load_cached.cache_clear()
    monkeypatch.setattr(material_text, "MAX_FILE_BYTES", 1)
    result = read_material_text(source)
    assert result["reason"] == "file_size_limit" and result["text"] == ""


def test_cache_invalidation_and_returned_segments_are_independent(tmp_path: Path) -> None:
    source = tmp_path / "Notes.md"
    source.write_text("First original version", encoding="utf-8")
    first = read_material_text(source)
    first["segments"][0]["text"] = "tampered client value"
    assert read_material_text(source)["text"] == "First original version"
    source.write_text("Second version with a different length", encoding="utf-8")
    assert read_material_text(source)["text"] == "Second version with a different length"


def test_length_is_bounded_and_invalid_offsets_are_rejected(tmp_path: Path) -> None:
    source = tmp_path / "Notes.txt"
    source.write_text("A" * 30000, encoding="utf-8")
    result = read_material_text(source, length=1000000)
    assert len(result["text"]) == material_text.MAX_CHUNK_LENGTH
    assert result["next_offset"] == material_text.MAX_CHUNK_LENGTH
    assert read_material_text(source, offset=999999)["text"] == ""
    with pytest.raises(ValueError):
        read_material_text(source, offset=-1)
    with pytest.raises(ValueError):
        read_material_text(source, length=0)


def test_compressed_pdf_text_is_limited_before_the_text_parser(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    material_text._load_cached.cache_clear()
    writer = PdfWriter()
    page = writer.add_blank_page(width=612, height=792)
    content = EncodedStreamObject()
    content._data = zlib.compress(b"BT (huge extracted text) Tj ET " * 1000)
    content[NameObject("/Filter")] = NameObject("/FlateDecode")
    page[NameObject("/Contents")] = writer._add_object(content)
    output = BytesIO()
    writer.write(output)
    source = tmp_path / "Compressed.pdf"
    source.write_bytes(output.getvalue())
    monkeypatch.setattr(material_text, "MAX_STREAM_BYTES", 1024)
    result = read_material_text(source)
    assert result["text_state"] == "unavailable" and result["extraction_limited"]
    assert result["reason"] == "pdf_stream_limit"


def test_unicode_text_offsets_and_original_line_endings_are_preserved(tmp_path: Path) -> None:
    source = tmp_path / "原文.txt"
    original = "第一行\r\nSecond line\r\n第三行"
    source.write_bytes(original.encode("utf-16"))
    result = read_material_text(source, offset=2, length=13)
    assert result["text"] == original[2:15]
    assert result["segments"][0]["start"] == 2 and result["segments"][0]["end"] == 15
    assert result["segments"][0]["locator"] == {"offset": 2}


def test_pdf_page_budget_is_checked_before_flattening_the_page_tree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    source = tmp_path / "Many pages.pdf"
    source.write_bytes(_pdf_bytes(["First", "Second"]))
    monkeypatch.setattr(material_text, "MAX_DOCUMENT_UNITS", 1)
    result = read_material_text(source)
    assert result["text_state"] == "unavailable" and result["reason"] == "pdf_page_limit"
    assert result["extraction_limited"] and result["text"] == ""



def test_temporary_read_failure_recovers_without_modifying_the_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "temporarily-locked.txt"
    source.write_text("Recovered source material", encoding="utf-8")
    before = source.stat()
    original = material_text._read_plaintext
    attempts = 0

    def flaky_read(path: Path):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise PermissionError("Temporary sharing violation")
        return original(path)

    monkeypatch.setattr(material_text, "_read_plaintext", flaky_read)
    failed = read_material_text(source)
    assert failed["text_state"] == "error" and failed["reason"] == "read_failed"
    recovered = read_material_text(source)
    assert recovered["text"] == "Recovered source material" and recovered["text_state"] == "available"
    assert read_material_text(source)["text"] == recovered["text"]
    assert attempts == 2
    assert source.stat().st_mtime_ns == before.st_mtime_ns
