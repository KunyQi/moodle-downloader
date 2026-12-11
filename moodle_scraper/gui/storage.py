"""独立于工作线程的桌面配置与历史存储。"""
from __future__ import annotations

import json
import os
import sys
from copy import deepcopy
from pathlib import Path
from typing import Any

from ..config import CONFIG_FILE, AppConfig


class GuiStore:
    """仅在应用数据目录写入；不会修改原项目配置或课件。"""

    def __init__(self, directory: Path, initial: AppConfig | None = None) -> None:
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.config_path = self.directory / "config.toml"
        self.state_path = self.directory / "workspace.json"
        self.config = AppConfig.load(self.config_path) if self.config_path.exists() else deepcopy(initial or AppConfig.load())
        if not Path(self.config.save_dir).is_absolute():
            root = Path.home() / "Documents" if getattr(sys, "frozen", False) else CONFIG_FILE.parent
            self.config.save_dir = str((root / self.config.save_dir).resolve())
        original_cookies = Path(self.config.cookie_file)
        if not original_cookies.is_absolute():
            original_cookies = CONFIG_FILE.parent / original_cookies
        local_cookies = self.directory / "session.json"
        if not local_cookies.exists() and original_cookies.is_file():
            # 会话仅在本机复用，不写入日志或打包资源。
            local_cookies.write_bytes(original_cookies.read_bytes())
        self.config.cookie_file = str(local_cookies)
        self.state: dict[str, Any] = {"version": 1, "appearance": "flat", "tasks": [], "activity": [], "library_root": self.config.save_dir}
        try:
            saved = json.loads(self.state_path.read_text(encoding="utf-8"))
            if isinstance(saved, dict):
                self.state.update(saved)
        except (OSError, ValueError):
            pass
        if self.state.get("appearance") not in ("flat", "tactile"):
            self.state["appearance"] = "flat"
        tasks = self.state.get("tasks")
        self.state["tasks"] = [task for task in tasks if isinstance(task, dict) and "id" in task
                               and task.get("category") != "scan"
                               and task.get("state") not in {"ready", "scanning"}] if isinstance(tasks, list) else []
        activity = self.state.get("activity")
        self.state["activity"] = [
            item for item in activity
            if isinstance(item, dict)
            and isinstance(item.get("key"), str)
            and not item["key"].startswith("auth.browser_session_")
            and item["key"] != "auth.restoring_browser_session"
            and not item["key"].startswith(("study.export", "study.notebook", "gui.runtime.export"))
        ] if isinstance(activity, list) else []
        if not isinstance(self.state.get("task_selections", {}), dict):
            self.state["task_selections"] = {}
        for task in self.state.get("tasks", []):
            if task.get("state") in ("queued", "scanning", "downloading", "cancelling"):
                task["state"] = "interrupted"
        self.config.save(self.config_path)
        self._saved_config = deepcopy(self.config)

    def save(self) -> None:
        if self.config != self._saved_config:
            self.config.save(self.config_path)
            self._saved_config = deepcopy(self.config)
        temporary = self.state_path.with_suffix(".json.tmp")
        temporary.write_text(json.dumps(self.state, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temporary, self.state_path)
