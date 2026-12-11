"""Local course-material indexing and retrieval for the GUI, CLI and MCP."""
from __future__ import annotations

from .index import (
    INDEX_FILENAME, CourseIndex, Material, build_index, detect_kind, detect_week,
    extract_pdf_text, load_index, save_index,
)

__all__ = [
    "INDEX_FILENAME", "CourseIndex", "Material", "build_index", "detect_kind",
    "detect_week", "extract_pdf_text", "load_index", "save_index",
]
