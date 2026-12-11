"""离线生成全屏 TUI 的真实启动页和选课页预览。

运行 ``python scripts/gen_tui_assets.py``，输出 assets/tui-{start,workspace}.svg
及同名 PNG。示例 runner 仅展示本地静态数据，不创建认证或网络客户端。
"""
from __future__ import annotations

import asyncio
import math
import os
from pathlib import Path
import re
import sys
import tempfile
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from rich.cells import cell_len
from selenium.webdriver.remote.webdriver import WebDriver

from moodle_scraper.config import AppConfig
from moodle_scraper.i18n import set_language, t
from moodle_scraper.scanner import CourseInfo
from moodle_scraper.tui import DownloaderApp
from moodle_scraper.ui import RichUI
from scripts.gen_assets import FONT_STACK, _make_driver

ASSETS = ROOT / "assets"
SIZE = (112, 36)
SVG_NS = "http://www.w3.org/2000/svg"


def _demo_runner(ui: RichUI) -> int:
    """停在真实的选课输入状态，供截图后关闭会话。"""
    courses = [
        CourseInfo(id="95383", name="PHYS1231 Higher Physics 1B", url=""),
        CourseInfo(id="98120", name="COMP1511 Programming", url=""),
        CourseInfo(id="95421", name="MATH1231 Mathematics 1B", url=""),
    ]
    ui.show_courses(courses, t("flow.enrolled_title", count=len(courses)))
    ui.prompt(t("table.pick_prompt"))
    return 0


def _screen_svg(svg: str) -> str:
    """保留 Textual 的屏幕网格，去除 Rich 导出的模拟窗口装饰。"""
    ET.register_namespace("", SVG_NS)
    root = ET.fromstring(svg)
    screen = next(
        child for child in root
        if child.tag == f"{{{SVG_NS}}}g"
        and "clip-terminal" in child.get("clip-path", "")
    )
    clip_id = screen.attrib["clip-path"].removeprefix("url(#").removesuffix(")")
    clip = next(element for element in root.iter() if element.get("id") == clip_id)
    rect = next(iter(clip))
    width = math.ceil(float(rect.attrib["width"]) + 1)
    height = math.ceil(float(rect.attrib["height"]) + 1)
    root.set("viewBox", f"0 0 {width} {height}")
    root.set("width", str(width))
    root.set("height", str(height))
    screen.set("transform", "translate(0, 0)")

    for child in list(root):
        if child is not screen and child.tag not in (
            f"{{{SVG_NS}}}style", f"{{{SVG_NS}}}defs",
        ):
            root.remove(child)
    for style in root.iter(f"{{{SVG_NS}}}style"):
        css = re.sub(r"@font-face\s*\{.*?\}", "", style.text or "", flags=re.DOTALL)
        style.text = css.replace("font-family: Fira Code, monospace;", f"font-family: {FONT_STACK};")

    # Rich 默认按字符数量写 textLength；汉字需要按终端单元格宽度写。
    cell_width = (float(rect.attrib["width"]) + 1) / SIZE[0]
    for text in root.iter(f"{{{SVG_NS}}}text"):
        if "textLength" in text.attrib:
            text.set("textLength", f"{cell_len(''.join(text.itertext())) * cell_width:g}")
    return ET.tostring(root, encoding="unicode")


async def _capture_screens() -> dict[str, str]:
    set_language("zh")
    app = DownloaderApp(AppConfig(max_workers=24), _demo_runner)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        assert not app.session_started, "启动页不应运行示例任务"
        screens = {"start": _screen_svg(app.export_screenshot(simplify=True))}

        await pilot.press("enter")
        for _ in range(100):
            await pilot.pause(0.05)
            if app.waiting:
                break
        else:
            raise RuntimeError("示例任务未进入选课输入状态")
        await pilot.pause()
        screens["workspace"] = _screen_svg(app.export_screenshot(simplify=True))
        app.action_quit()
        await pilot.pause()
    return screens


def _render_png(driver: WebDriver, svg: str, destination: Path) -> None:
    html = (
        '<!doctype html><html><head><meta charset="utf-8">'
        '<style>html,body{margin:0;background:#0e1015}'
        '#screen{width:max-content}svg{display:block}</style></head>'
        f'<body><div id="screen">{svg}</div></body></html>'
    )
    with tempfile.NamedTemporaryFile("w", suffix=".html", encoding="utf-8", delete=False) as handle:
        handle.write(html)
        temporary = Path(handle.name)
    try:
        driver.get(temporary.resolve().as_uri())
        driver.execute_async_script("const done = arguments[0]; document.fonts.ready.then(() => done());")
        driver.find_element("id", "screen").screenshot(str(destination))
    finally:
        temporary.unlink(missing_ok=True)


def main() -> None:
    # 预览固定为彩色终端；这些设置仅影响当前生成脚本进程。
    os.environ.pop("NO_COLOR", None)
    os.environ["TERM"] = "xterm-256color"
    os.environ["COLORTERM"] = "truecolor"
    screens = asyncio.run(_capture_screens())
    ASSETS.mkdir(exist_ok=True)
    # 已安装的 WebDriver 离线解析；截图页面也禁止任何远程请求。
    os.environ["SE_OFFLINE"] = "true"
    driver = _make_driver()
    try:
        driver.execute_cdp_cmd("Network.enable", {})
        driver.execute_cdp_cmd("Network.setBlockedURLs", {"urls": ["http://*", "https://*"]})
        for name, svg in screens.items():
            stem = ASSETS / f"tui-{name}"
            stem.with_suffix(".svg").write_text(svg, encoding="utf-8")
            _render_png(driver, svg, stem.with_suffix(".png"))
            print(f"Saved {stem.with_suffix('.png').relative_to(ROOT)}")
    finally:
        driver.quit()


if __name__ == "__main__":
    main()
