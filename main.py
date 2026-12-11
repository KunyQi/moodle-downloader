#!/usr/bin/env python3
"""downloader — python main.py --help / python -m moodle_scraper --help."""
from __future__ import annotations

import sys
import traceback


def _show_crash(info: str) -> None:
    """双击终端启动时保留错误；脚本调用不等待输入。"""
    print(f"\n{'=' * 60}\n程序异常终止 / Program terminated unexpectedly\n\n{info}\n{'=' * 60}")
    if sys.stdin and sys.stdin.isatty():
        try:
            input("按 Enter 键退出... / Press Enter to exit...")
        except (EOFError, KeyboardInterrupt):
            pass


def _run(arguments: list[str]) -> int:
    from moodle_scraper.cli import main as run_cli

    return run_cli(arguments)


def main(argv: list[str] | None = None) -> int:
    if sys.platform == "win32" and hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except (OSError, ValueError):
            pass
    try:
        return _run(list(sys.argv[1:] if argv is None else argv))
    except ModuleNotFoundError as error:
        _show_crash(f"缺少依赖 / Missing dependency: {error.name}\npip install -r requirements.txt")
    except KeyboardInterrupt:
        return 130
    except Exception:
        _show_crash(traceback.format_exc())
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
