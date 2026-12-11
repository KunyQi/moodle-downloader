"""将代码原生 SVG 图标转换为 Windows ICO，无在线素材依赖。"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QRectF
from PySide6.QtGui import QImage, QPainter
from PySide6.QtSvg import QSvgRenderer


def main() -> None:
    assets = Path(__file__).resolve().parent.parent / "moodle_scraper" / "gui" / "assets"
    image = QImage(256, 256, QImage.Format.Format_ARGB32)
    image.fill(0)
    painter = QPainter(image)
    QSvgRenderer(str(assets / "app.svg")).render(painter, QRectF(0, 0, 256, 256))
    painter.end()
    if not image.save(str(assets / "app.ico"), "ICO"):
        raise RuntimeError("Could not write the Windows application icon")


if __name__ == "__main__":
    main()
