"""Capture the actual Qt Dock transition with offline demo authentication."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile

os.environ.update(QT_QPA_PLATFORM="offscreen", QT_QUICK_BACKEND="software", QT_SCALE_FACTOR="1")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PIL import Image
from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtQuick import QQuickItem
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from moodle_scraper.config import AppConfig
from moodle_scraper.gui.__main__ import create_window
from moodle_scraper.gui.demo import demo_service
from moodle_scraper.gui.storage import GuiStore


def main() -> None:
    app = QApplication.instance() or QApplication([])
    evidence = ROOT / "build/qa/dock-motion"
    evidence.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="moodle-dock-demo-") as directory:
        data = Path(directory)
        store = GuiStore(data, AppConfig(cookie_file=str(data / "missing.json"), save_dir=str(data / "materials"), file_keywords=[]))
        engine, controller, language = create_window(app, store, demo_service(store.config, data), bootstrap=False)
        controller._demo = True
        window = engine.rootObjects()[0]
        window.setWidth(960)
        window.setHeight(660)
        QTest.qWait(100)
        dock = window.findChild(QQuickItem, "bottomDock")
        assert dock is not None
        frames = []
        widths = []

        def capture(index: int) -> None:
            app.processEvents()
            path = evidence / f"frame-{index:02d}.png"
            assert window.grabWindow().save(str(path))
            with Image.open(path) as picture:
                frames.append(picture.crop((0, picture.height - 110, picture.width, picture.height)).convert("RGB"))
            widths.append(round(dock.width(), 2))

        capture(0)
        controller.connectMoodle()
        for index in range(1, 32):
            QTest.qWait(20)
            capture(index)
        assert controller.connected and 343 <= widths[0] <= 345 and widths[-1] >= 911
        assert any(widths[0] < value < widths[-1] for value in widths)
        controller._set_connection("expired")
        for index in range(32, 63):
            QTest.qWait(20)
            capture(index)
        assert widths[-1] <= 345
        output = ROOT / "assets/gui-dock-transition.gif"
        duration = [600] + [25] * 30 + [650] + [25] * 30 + [600]
        frames[0].save(output, save_all=True, append_images=frames[1:], duration=duration, loop=0, optimize=False)
        contact = Image.new("RGB", (frames[0].width, 110 * 3), "white")
        middle = next(index for index, value in enumerate(widths[:32]) if value > 590)
        for row, index in enumerate((0, middle, 31)):
            contact.paste(frames[index], (0, row * 110))
        contact.save(evidence / "contact.png")
        (evidence / "verification.json").write_text(json.dumps({"widths": widths, "offline": True, "connected_entries": 4, "offline_entries": 2}, indent=2), encoding="utf-8")
        controller.shutdown()
        window.close()
        engine.deleteLater()
        controller.deleteLater()
        language.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        app.processEvents()
        print(output)


if __name__ == "__main__":
    main()
