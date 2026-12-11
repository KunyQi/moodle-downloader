"""Real, minimal documents used by offline download and GUI tests."""
from __future__ import annotations

from io import BytesIO

from pypdf import PdfWriter


def make_pdf_bytes(label: str = "") -> bytes:
    """Return an independently readable, one-page PDF without network assets."""
    output = BytesIO()
    writer = PdfWriter()
    writer.add_blank_page(width=612, height=792)
    if label:
        writer.add_metadata({"/Title": label})
    writer.write(output)
    writer.close()
    return output.getvalue()
