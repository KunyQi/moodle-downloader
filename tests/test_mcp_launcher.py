"""Exercise the copied source launcher from an unrelated Agent working directory."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys


def test_source_launcher_works_outside_the_project(tmp_path: Path) -> None:
    materials = tmp_path / "原文资料"
    (materials / "Physics").mkdir(parents=True)
    (materials / "Physics" / "Week 1.md").write_text("# Circuits\n\n电路 material source", encoding="utf-8")
    messages = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "offline-test", "version": "1"}}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "search_materials", "arguments": {"query": "电路"}}},
    ]
    entry = Path(__file__).resolve().parents[1] / "moodle_scraper" / "mcp_entry.py"
    process = subprocess.run([sys.executable, str(entry), "--root", str(materials)], cwd=tmp_path,
        input="".join(json.dumps(item, ensure_ascii=False) + "\n" for item in messages),
        text=True, encoding="utf-8", capture_output=True, timeout=30, check=True)
    replies = [json.loads(line) for line in process.stdout.splitlines()]
    assert [item["id"] for item in replies] == [1, 2, 3]
    assert {tool["name"] for tool in replies[1]["result"]["tools"]} == {
        "list_courses", "search_materials", "get_material_text", "course_overview", "index_status",
    }
    result = replies[2]["result"]["structuredContent"]
    assert result["total"] == 1
    assert result["materials"][0]["path"] == str(materials / "Physics" / "Week 1.md")
    assert "电路" in result["materials"][0]["snippet"]
