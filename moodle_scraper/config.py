"""
downloader — 配置管理

⚠️ 免责声明: 本工具仅供学生下载本人已注册课程的课件。
Disclaimer: For students to download their own course materials only.
"""
from __future__ import annotations

import os
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

# 默认配置文件路径（项目根目录）
CONFIG_FILE = Path(__file__).resolve().parent.parent / "config.toml"


_SECTIONS: dict[str, tuple[str, ...]] = {
    "course": ("course_id", "course_name"),
    "paths": ("save_dir", "cookie_file"),
    "network": ("user_agent", "request_timeout", "download_chunk_size"),
    "download": ("max_workers",),
    "auth": ("login_timeout", "login_check_interval"),
    "filters": ("file_keywords", "file_extensions"),
    "ui": ("theme", "language"),
    "browser": ("browser",),
}


@dataclass
class AppConfig:
    """应用配置"""
    # 课程
    course_id: str = ""
    course_name: str = ""

    # 路径
    save_dir: str = "downloads"
    cookie_file: str = "moodle_cookies.json"

    # 网络
    user_agent: str = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Edge/120.0.0.0"
    request_timeout: int = 30
    download_chunk_size: int = 8192

    # 并行下载
    max_workers: int = 24

    # Selenium 登录
    login_timeout: int = 300
    login_check_interval: float = 1.0

    # 文件过滤
    file_keywords: list[str] = field(default_factory=lambda: ["lecture"])
    file_extensions: list[str] = field(default_factory=lambda: [".pdf", ".ppt", ".pptx"])

    # 界面
    theme: str = "default"
    language: str = "zh"  # 界面语言 / UI language: "zh" 或 "en"

    # 浏览器（留空 = 自动检测）
    browser: str = ""

    @classmethod
    def load(cls, path: Optional[Path] = None) -> "AppConfig":
        """从 TOML 文件加载配置，缺失字段使用默认值"""
        cfg_path = path or CONFIG_FILE
        cfg = cls()

        if not cfg_path.exists():
            return cfg

        try:
            with open(cfg_path, "rb") as f:
                data = tomllib.load(f)
        except Exception:
            return cfg

        for section, names in _SECTIONS.items():
            values = data.get(section)
            if not isinstance(values, dict):
                continue
            for name in names:
                if name not in values:
                    continue
                value, default = values[name], getattr(cfg, name)
                if isinstance(default, list):
                    valid = isinstance(value, list) and all(isinstance(item, str) for item in value)
                elif isinstance(default, float):
                    valid = type(value) in (int, float) and 0 < value < float("inf")
                else:
                    valid = type(value) is type(default)
                if not valid:
                    continue
                if name == "max_workers" and not 1 <= value <= 64:
                    continue
                if name in ("request_timeout", "download_chunk_size", "login_timeout") and value <= 0:
                    continue
                if name == "browser" and value not in ("", "edge", "chrome", "firefox"):
                    continue
                setattr(cfg, name, value)

        return cfg

    def ensure_dirs(self) -> None:
        """确保保存目录存在"""
        os.makedirs(self.save_dir, exist_ok=True)

    def save(self, path: Path) -> None:
        """原子保存配置；保留已有 TOML 的注释和未知字段。"""
        import tomlkit

        if not 1 <= int(self.max_workers) <= 64:
            raise ValueError("max_workers must be between 1 and 64")
        if self.browser not in ("", "chrome", "edge", "firefox"):
            raise ValueError("Unsupported browser")
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        document = tomlkit.parse(path.read_text(encoding="utf-8")) if path.exists() else tomlkit.document()
        for section, names in _SECTIONS.items():
            if not isinstance(document.get(section), Mapping):
                document[section] = tomlkit.table()
            for name in names:
                document[section][name] = getattr(self, name)
        temporary = path.with_suffix(path.suffix + ".tmp")
        temporary.write_text(tomlkit.dumps(document), encoding="utf-8")
        os.replace(temporary, path)


# 全局单例
config = AppConfig.load()
