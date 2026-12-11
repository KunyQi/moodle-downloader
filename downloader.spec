# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path
from hashlib import sha256
from PyInstaller.utils.hooks import collect_submodules

root = Path(SPECPATH)
gui = root / "moodle_scraper" / "gui"
data = [(str(gui / "qml"), "moodle_scraper/gui/qml"),
        (str(gui / "assets"), "moodle_scraper/gui/assets"),
        (str(root / "moodle_scraper" / "tui.tcss"), "moodle_scraper"),
        (str(root / "LICENSE"), ".")]
a = Analysis(
    [str(root / "scripts" / "desktop_entry.py")],
    pathex=[str(root)], binaries=[], datas=data,
    # Selenium exposes browser classes through lazy imports; module analysis alone
    # does not include Edge/Chrome/Firefox WebDriver in the frozen application.
    hiddenimports=["PySide6.QtQuick", "PySide6.QtQuickControls2", "PySide6.QtSvg", "pypdf",
                   *collect_submodules("selenium.webdriver")],
    hookspath=[], runtime_hooks=[],
    excludes=["PySide6.QtWebEngineCore", "PySide6.QtWebEngineQuick", "PySide6.QtWebEngineWidgets",
              "PySide6.QtPdf", "PySide6.QtPdfWidgets", "PySide6.QtMultimedia", "PySide6.QtMultimediaWidgets",
              "PySide6.Qt3DCore", "PySide6.QtCharts", "PySide6.QtGraphs", "PySide6.QtQuick3D",
              "tkinter", "matplotlib", "numpy", "pandas", "pytest", "IPython"],
    noarchive=False,
)
# Qt 的自动 hook 会收集所有 QML 扩展；界面仅用 QtQml / QtQuick / Controls / Layouts。
excluded_qml = ("/QtWebEngine/", "/QtWebView/", "/QtQuick3D/", "/Qt3D/", "/QtMultimedia/",
                "/QtCharts/", "/QtGraphs/", "/QtQuick/Pdf/", "/QtQuick/Scene3D/", "/QtQuick/Scene2D/")
a.datas = [entry for entry in a.datas if not any(part.lower() in ("/" + entry[0].replace("\\", "/")).lower() for part in excluded_qml)]
a.binaries = [entry for entry in a.binaries if not any(part.lower() in ("/" + entry[0].replace("\\", "/")).lower() for part in excluded_qml)]
# Qt 6.12 使用 Windows 系统的无版本 ICU API。构建机 PATH 中的 Poppler
# 带有同名但 ABI 不同的 ICU；不可把它遮盖到便携程序的 DLL 搜索路径。
a.binaries = [entry for entry in a.binaries
              if Path(entry[0]).name.lower() not in ("icuuc.dll", "icuin.dll", "icudt78.dll")]
pyz = PYZ(a.pure)
icon_source = gui / "assets" / "app.ico"
icon = None
if icon_source.exists():
    # EXE 的增量缓存比较图标路径；使用内容散列，确保换色后更新 PE 图标。
    icon_data = icon_source.read_bytes()
    icon_target = root / "build" / "icons" / ("downloader-" + sha256(icon_data).hexdigest()[:12] + ".ico")
    icon_target.parent.mkdir(parents=True, exist_ok=True)
    if not icon_target.exists():
        icon_target.write_bytes(icon_data)
    icon = str(icon_target)
desktop = EXE(pyz, a.scripts, [], exclude_binaries=True, name="downloader", console=False, icon=icon, upx=False)
agent = EXE(pyz, a.scripts, [], exclude_binaries=True, name="moodle-agent", console=True, icon=icon, upx=False)
cli = EXE(pyz, a.scripts, [], exclude_binaries=True, name="moodle-dl", console=True, icon=icon, upx=False)
collection = COLLECT(desktop, agent, cli, a.binaries, a.datas, name="downloader", upx=False)
