"""原生桌面入口，与 CLI/TUI/MCP 的导入和生命周期隔离。"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any

os.environ.setdefault("QT_QUICK_CONTROLS_STYLE", "Basic")

from PySide6.QtCore import QCoreApplication, QEvent, QStandardPaths, QTimer, QUrl, qVersion
from PySide6.QtGui import QFont, QFontDatabase, QIcon
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickWindow
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QApplication, QMessageBox

from ..application import ApplicationService
from ..config import AppConfig
from .controller import DesktopController
from .language import LanguageController
from .storage import GuiStore

_qt_library_handles: list[Any] = []


def configure_qt_libraries() -> None:
    """在 Windows 预载 QML 插件依赖，兼容 Python 的安全 DLL 搜索策略。"""
    if sys.platform != "win32" or _qt_library_handles:
        return
    import ctypes
    import PySide6

    directory = Path(PySide6.__file__).parent
    if hasattr(os, "add_dll_directory"):
        _qt_library_handles.append(os.add_dll_directory(str(directory)))
    for name in ("Qt6Quick.dll", "Qt6QuickTemplates2.dll", "Qt6QuickControls2.dll",
                 "Qt6QuickControls2Impl.dll", "Qt6QuickControls2BasicStyleImpl.dll", "Qt6QuickLayouts.dll"):
        library = directory / name
        if library.is_file():
            _qt_library_handles.append(ctypes.WinDLL(str(library)))


def create_window(
    app: QApplication, store: GuiStore, service: ApplicationService | None = None,
    *, bootstrap: bool = True,
) -> tuple[QQmlApplicationEngine, DesktopController, LanguageController]:
    """供正式启动与离线交互测试使用的同一窗口构造函数。"""
    configure_qt_libraries()
    if app.platformName() == "offscreen" and sys.platform == "win32":
        # offscreen 插件没有 Windows 字体数据库；仅测试时从本机系统加载。
        fonts = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
        for font in ("segoeui.ttf", "seguisb.ttf", "msyh.ttc", "georgia.ttf"):
            QFontDatabase.addApplicationFont(str(fonts / font))
    language = LanguageController(store.config.language, app)
    controller = DesktopController(store, language, service, app)
    engine = QQmlApplicationEngine(app)
    QQuickStyle.setStyle("Basic")
    load_errors: list[str] = []
    engine.warnings.connect(lambda errors: load_errors.extend(error.toString() for error in errors))
    engine.rootContext().setContextProperty("controller", controller)
    engine.rootContext().setContextProperty("i18n", language)
    engine.load(QUrl.fromLocalFile(str(Path(__file__).parent / "qml" / "Main.qml")))
    if not engine.rootObjects():
        raise RuntimeError("\n".join(load_errors) or "The desktop interface could not be loaded")
    app.aboutToQuit.connect(controller.flush)
    if bootstrap:
        QTimer.singleShot(0, controller.bootstrap)
    return engine, controller, language


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="UNSW Moodle desktop workspace")
    parser.add_argument("--language", "--lang", choices=("zh", "en"))
    parser.add_argument("--appearance", choices=("flat", "tactile"))
    parser.add_argument("--data-dir", type=Path)
    parser.add_argument("--demo", action="store_true", help="Use offline demonstration data")
    parser.add_argument("--page", default="courses", choices=("welcome", "courses", "scanning", "preview", "tasks", "library", "agent", "settings"))
    parser.add_argument("--screenshot", type=Path)
    parser.add_argument("--smoke-output", type=Path)
    parser.add_argument("--width", type=int, default=1180)
    parser.add_argument("--height", type=int, default=780)
    args = parser.parse_args(argv)
    app = QApplication.instance() or QApplication([sys.argv[0]])
    app.setOrganizationName("MoodleDownloader")
    app.setApplicationName("downloader")
    app.setApplicationDisplayName("downloader")
    app.setFont(QFont("Microsoft YaHei UI" if args.language != "en" else "Segoe UI", 10))
    icon = Path(__file__).parent / "assets" / "app.ico"
    if icon.is_file():
        app.setWindowIcon(QIcon(str(icon)))
    data_dir = args.data_dir or (Path(tempfile.mkdtemp(prefix="moodle-gui-demo-")) if args.demo else Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppLocalDataLocation)))
    initial = AppConfig(cookie_file=str(data_dir / "missing-session.json"), save_dir=str(data_dir / "materials")) if args.demo else None
    try:
        store = GuiStore(data_dir, initial)
        if args.language:
            store.config.language = args.language
        if args.appearance:
            store.state["appearance"] = args.appearance
        service = None
        if args.demo:
            from .demo import demo_service
            service = demo_service(store.config, data_dir)
        engine, controller, language = create_window(app, store, service, bootstrap=not args.demo)
        window: QQuickWindow = engine.rootObjects()[0]
        window.setWidth(max(960, args.width))
        window.setHeight(max(660, args.height))
        if args.demo:
            from .demo import seed_demo
            seed_demo(controller, args.page)
            if args.page == "agent":
                QTimer.singleShot(100, window.openAgentSetup)
        elif args.page != "courses":
            controller.setPage(args.page)

        def capture() -> None:
            result: dict[str, Any] = {"root_loaded": True, "qt": qVersion(), "frozen": bool(getattr(sys, "frozen", False)),
                                      "language": language.language, "page": controller.page,
                                      "appearance": controller.appearance,
                                      "width": window.width(), "height": window.height(),
                                      "courses": controller.totalCourses, "python_prefix": sys.prefix}
            if args.screenshot:
                args.screenshot.parent.mkdir(parents=True, exist_ok=True)
                result["screenshot"] = window.grabWindow().save(str(args.screenshot))
            if args.smoke_output:
                args.smoke_output.parent.mkdir(parents=True, exist_ok=True)
                args.smoke_output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
            window.closeOverlays()
            QTimer.singleShot(200, app.quit)

        if args.screenshot or args.smoke_output:
            QTimer.singleShot(1000, capture)
        exit_code = app.exec()
        engine.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        return exit_code
    except Exception as exc:
        if args.smoke_output:
            args.smoke_output.parent.mkdir(parents=True, exist_ok=True)
            args.smoke_output.write_text(json.dumps({"error": str(exc)}), encoding="utf-8")
        else:
            QMessageBox.critical(None, "downloader", str(exc))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
