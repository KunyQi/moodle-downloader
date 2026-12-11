"""从真实 Qt 窗口生成离线双语预览与小窗口验收图。"""
from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent.parent


def capture(
    page: str, language: str, width: int, height: int,
    output: Path, environment: dict[str, str], appearance: str = "flat",
) -> None:
    subprocess.run([
        sys.executable, "-m", "moodle_scraper.gui", "--demo", "--page", page,
        "--language", language, "--width", str(width), "--height", str(height),
        "--appearance", appearance,
        "--screenshot", str(output), "--smoke-output", str(ROOT / "build" / f"{output.stem}.json"),
    ], cwd=ROOT, env=environment, check=True, timeout=45)
    print(output.name)


def main() -> None:
    environment = dict(os.environ, QT_QPA_PLATFORM="offscreen", QT_QUICK_BACKEND="software", QT_SCALE_FACTOR="1")
    examples = [
        ("courses", "zh", 1180, 780, "gui-home-zh.png"),
        ("courses", "en", 1180, 780, "gui-home-en.png"),
        ("welcome", "zh", 1180, 780, "gui-welcome.png"),
        ("preview", "en", 960, 660, "gui-preview-en.png"),
        ("scanning", "zh", 1180, 780, "gui-scanning.png"),
        ("tasks", "zh", 1180, 780, "gui-tasks.png"),
        ("tasks", "en", 960, 660, "gui-tasks-en.png"),
        ("library", "en", 960, 660, "gui-library-en.png"),
        ("agent", "en", 960, 660, "gui-agent-en.png"),
        ("settings", "zh", 960, 660, "gui-settings.png"),
    ]
    for page, language, width, height, filename in examples:
        capture(page, language, width, height, ROOT / "assets" / filename, environment)
    for page, language, width, height, filename in [
        ("courses", "zh", 1180, 780, "gui-home-tactile-zh.png"),
        ("courses", "en", 1180, 780, "gui-home-tactile-en.png"),
        ("preview", "en", 960, 660, "gui-preview-tactile-en.png"),
        ("welcome", "zh", 1180, 780, "gui-welcome-tactile.png"),
    ]:
        capture(page, language, width, height, ROOT / "assets" / filename, environment, "tactile")
    for appearance in ("flat", "tactile"):
        for language in ("zh", "en"):
            for percent, scale in ((100, "1"), (125, "1.25"), (150, "1.5")):
                output = ROOT / "build" / "qa" / f"{appearance}-{language}-{percent}.png"
                capture("courses", language, 960, 660, output, dict(environment, QT_SCALE_FACTOR=scale), appearance)


if __name__ == "__main__":
    main()
