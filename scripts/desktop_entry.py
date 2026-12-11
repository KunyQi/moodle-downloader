"""便携包入口：GUI 与独立 stdio Agent 共用依赖，生命周期相互隔离。"""
from __future__ import annotations

import sys
from pathlib import Path


def main() -> int:
    if "--browser-check" in sys.argv:
        from moodle_scraper.browser_diagnostics import main as browser_check

        return browser_check(sys.argv[1:])
    if Path(sys.executable).stem.lower() == "moodle-agent" or "--mcp" in sys.argv:
        from moodle_scraper.mcp_server import _parse_argv, _parse_library_arg, serve

        arguments = [argument for argument in sys.argv[1:] if argument != "--mcp"]
        index_path, root = _parse_argv(arguments)
        serve(index_path=index_path, root=root, library_path=_parse_library_arg(arguments))
        return 0
    if Path(sys.executable).stem.lower() == "moodle-dl":
        from moodle_scraper.cli import main as cli_main

        return cli_main(sys.argv[1:])
    from moodle_scraper.gui.__main__ import main as gui_main

    return gui_main()


if __name__ == "__main__":
    raise SystemExit(main())
