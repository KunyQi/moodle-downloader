"""Render the actual SVG family and verify small-size/DPI raster bounds."""
from __future__ import annotations

import json
import math
import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QGuiApplication, QImage, QPainter
from PySide6.QtSvg import QSvgRenderer

ROOT = Path(__file__).resolve().parent.parent
ICONS = ROOT / "moodle_scraper/gui/assets/icons"
NAV = ("link", "courses", "tasks", "library", "settings")


def renderer(path: Path) -> QSvgRenderer:
    result = QSvgRenderer(str(path))
    if not result.isValid():
        raise RuntimeError(f"Invalid SVG: {path.name}")
    return result


def bounds(image: QImage) -> tuple[int, int, int, int]:
    pixels = [(x, y) for y in range(image.height()) for x in range(image.width()) if image.pixelColor(x, y).alpha() > 8]
    if not pixels:
        raise RuntimeError("The rendered icon is empty")
    return min(x for x, y in pixels), min(y for x, y in pixels), max(x for x, y in pixels), max(y for x, y in pixels)


def main() -> None:
    app = QGuiApplication.instance() or QGuiApplication([])
    fonts = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
    QFontDatabase.addApplicationFont(str(fonts / "segoeui.ttf"))
    icons = sorted(ICONS.glob("*.svg"))
    evidence = ROOT / "build/qa/icons"
    evidence.mkdir(parents=True, exist_ok=True)
    records = []
    for path in icons:
        svg = renderer(path)
        for logical in (16, 20, 24):
            for ratio in (1, 1.25, 1.5):
                size = math.ceil(logical * ratio)
                raster = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
                raster.fill(Qt.GlobalColor.transparent)
                painter = QPainter(raster)
                svg.render(painter, QRectF(0, 0, size, size))
                painter.end()
                left, top, right, bottom = bounds(raster)
                assert 0 < left <= right < size - 1 and 0 < top <= bottom < size - 1, (path.name, logical, ratio)
                records.append({"name": path.stem, "logical": logical, "ratio": ratio, "bounds": [left, top, right, bottom]})

    columns, cell_width, cell_height = 6, 160, 96
    rows = math.ceil(len(icons) / columns)
    board = QImage(1008, 240 + rows * cell_height, QImage.Format.Format_ARGB32_Premultiplied)
    board.fill(QColor("#FAF9F6"))
    painter = QPainter(board)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(QColor("#302D26"))
    painter.setFont(QFont("Segoe UI", 19))
    painter.drawText(QRectF(24, 18, 960, 40), "Minimal interface icons")
    painter.setFont(QFont("Segoe UI", 10))
    painter.setPen(QColor("#756D5D"))
    painter.drawText(QRectF(24, 62, 960, 24), "One stroke · balanced margins · monochrome SVG")
    for index, name in enumerate(NAV):
        x = 24 + index * 192
        renderer(ICONS / f"{name}.svg").render(painter, QRectF(x + 24, 108, 32, 32))
        painter.drawText(QRectF(x + 70, 110, 120, 30), Qt.AlignmentFlag.AlignVCenter, name)
        renderer(ICONS / f"{name}.svg").render(painter, QRectF(x + 26, 160, 20, 20))
    painter.setPen(QColor("#DFDACF"))
    painter.drawLine(24, 208, 984, 208)
    for index, path in enumerate(icons):
        x = 24 + index % columns * cell_width
        y = 232 + index // columns * cell_height
        if path.stem == "check-white":
            painter.fillRect(QRectF(x + 12, y + 2, 44, 44), QColor("#302D26"))
        renderer(path).render(painter, QRectF(x + 20, y + 10, 28, 28))
        painter.setPen(QColor("#756D5D"))
        painter.drawText(QRectF(x + 12, y + 50, 148, 26), path.stem)
    painter.end()
    output = ROOT / "assets/gui-icons.png"
    assert board.save(str(output))
    (evidence / "verification.json").write_text(json.dumps({"icons": len(icons), "renders": records}, indent=2), encoding="utf-8")
    print(f"{len(icons)} icons: {len(records)} nonempty, unclipped small-size/DPI renders; {output}")
    app.quit()


if __name__ == "__main__":
    main()
