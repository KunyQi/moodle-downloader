"""构建无控制台的便携 Windows GUI 及共享依赖的 MCP stdio 入口。"""
from __future__ import annotations

import argparse
import subprocess
import os
import sys
from pathlib import Path
import zipfile

ROOT = Path(__file__).resolve().parent.parent


def main(dist_dir: Path | None = None) -> None:
    destination = (dist_dir or ROOT / "dist").resolve()
    environment = dict(os.environ, PYINSTALLER_CONFIG_DIR=str(ROOT / "build" / ".pyinstaller"))
    subprocess.run([sys.executable, "-m", "PyInstaller", "--clean", "--noconfirm",
                    "--distpath", str(destination), str(ROOT / "downloader.spec")],
                   cwd=ROOT, env=environment, check=True)
    bundle = destination / "downloader"
    (bundle / "README.txt").write_text(
        "downloader — UNSW Moodle\n\n"
        "双击 downloader.exe 启动；请保留 _internal 文件夹。\n"
        "Start downloader.exe and keep the _internal folder beside it.\n\n"
        "终端入口：moodle-dl.exe，与桌面及 Agent 入口共用 _internal。\n"
        "CLI entry: moodle-dl.exe shares _internal with the desktop and agent entries.\n"
        "moodle-dl.exe --help --lang en\n"
        "moodle-dl.exe --show-config --jobs standard --types pdf,ppt --all-names\n"
        "moodle-dl.exe 95383 --jobs standard --types pdf,ppt --all-names --output ./materials\n"
        "命令行覆盖只作用于本次运行；下载前默认要求确认。\n"
        "Overrides apply only to this run; downloads require confirmation by default.\n\n"
        "登录在系统浏览器中完成；本地配置与会话保存在 Windows 应用数据目录。\n"
        "Sign-in uses an external browser. Preferences and sessions stay in local app data.\n\n"
        "连接时先检查应用保存的会话；需要登录时打开浏览器。\n"
        "The app checks its saved session and opens a browser when sign-in is needed.\n"
        "自动顺序为 Edge → Chrome → Firefox；显式指定后只使用所选浏览器。\n"
        "Automatic order: Edge → Chrome → Firefox. An explicit choice uses only that browser.\n"
        "请在浏览器中完成学校要求的登录及验证。\n"
        "Complete the university's sign-in and verification steps in the browser.\n\n"
        "下载器负责资料获取、校验与检索；理解、复习规划及生成由外部 Agent 完成。\n"
        "The app supplies materials; your agent handles understanding, planning and generated outputs.\n\n"
        "在设置 → Agent 接入复制配置，moodle-agent.exe --library <library.json> 读取同一资料库。\n"
        "Copy Agent setup in Settings; moodle-agent.exe --library <library.json> shares the same library.\n",
        encoding="utf-8",
    )
    archive = destination / "downloader-windows-x64.zip"
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=1) as package:
        for file in bundle.rglob("*"):
            if file.is_file():
                package.write(file, file.relative_to(bundle.parent))
    print(archive)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dist-dir", type=Path)
    main(parser.parse_args().dist_dir)
