"""Source MCP launcher that works independently of the client's working directory."""
from __future__ import annotations

from pathlib import Path
import runpy
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    runpy.run_module("moodle_scraper.mcp_server", run_name="__main__")
