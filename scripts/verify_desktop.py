"""在不含 Python 路径的子进程环境中验证便携 GUI 和 MCP 入口。"""
from __future__ import annotations

import argparse
from collections import deque
from collections.abc import Iterator
from contextlib import contextmanager
import json
import os
from pathlib import Path
from queue import Empty, Queue
import subprocess
import sys
import tempfile
from threading import Thread
import time
from types import CodeType
from typing import Any, TextIO
import zipfile

from PyInstaller.archive.readers import CArchiveReader

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from moodle_scraper.library import LibraryService


_TOOL_NAMES = {"list_courses", "search_materials", "get_material_text", "course_overview", "index_status"}


class _McpClient:
    """One owned process, bounded request waits, and continuously drained pipes."""

    def __init__(self, process: subprocess.Popen[str]) -> None:
        self.process = process
        self._messages: Queue[object] = Queue()
        self._stderr: deque[str] = deque(maxlen=40)
        self._next_id = 0
        self.sent: list[dict[str, Any]] = []
        assert process.stdout is not None and process.stderr is not None
        self.readers = [
            Thread(target=self._read_stdout, args=(process.stdout,), daemon=True),
            Thread(target=self._read_stderr, args=(process.stderr,), daemon=True),
        ]
        for reader in self.readers:
            reader.start()

    def _read_stdout(self, stream: TextIO) -> None:
        try:
            while True:
                line = stream.readline(2_000_001)
                if not line:
                    return
                if len(line) > 2_000_000:
                    raise RuntimeError("MCP response exceeded the verification limit")
                if line.strip():
                    self._messages.put(json.loads(line))
        except Exception as error:
            self._messages.put(error)
        finally:
            self._messages.put(None)

    def _read_stderr(self, stream: TextIO) -> None:
        try:
            for line in stream:
                self._stderr.append(line[-2000:].rstrip())
        except (OSError, ValueError):
            pass

    def _send(self, message: dict[str, Any]) -> None:
        if self.process.poll() is not None:
            raise RuntimeError(f"MCP exited before request: {list(self._stderr)}")
        assert self.process.stdin is not None
        self.sent.append(message)
        self.process.stdin.write(json.dumps(message, ensure_ascii=True) + "\n")
        self.process.stdin.flush()

    def notify(self, method: str) -> None:
        self._send({"jsonrpc": "2.0", "method": method})

    def request(self, method: str, params: dict[str, Any] | None = None, *, timeout: float = 40) -> dict[str, Any]:
        self._next_id += 1
        request_id = self._next_id
        self._send({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params or {}})
        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise RuntimeError(f"Timed out waiting for MCP {method}: {list(self._stderr)}")
            try:
                message = self._messages.get(timeout=remaining)
            except Empty as error:
                raise RuntimeError(f"Timed out waiting for MCP {method}: {list(self._stderr)}") from error
            if message is None:
                raise RuntimeError(f"MCP stdout closed during {method}: {list(self._stderr)}")
            if isinstance(message, Exception):
                raise RuntimeError(f"Invalid MCP stdout during {method}: {message}") from message
            if not isinstance(message, dict):
                raise RuntimeError(f"Invalid MCP response type during {method}")
            if "id" not in message:
                continue
            assert message["id"] == request_id and message.get("jsonrpc") == "2.0", message
            assert "error" not in message, message
            result = message.get("result")
            assert isinstance(result, dict), message
            return result

    def tool(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        result = self.request("tools/call", {"name": name, "arguments": arguments or {}})
        assert not result.get("isError", False), result
        data = result.get("structuredContent")
        assert isinstance(data, dict), result
        return data


@contextmanager
def _mcp_session(executable: Path, arguments: list[str], cwd: Path, environment: dict[str, str]) -> Iterator[_McpClient]:
    process = subprocess.Popen(
        [str(executable), *arguments], cwd=cwd, env=environment,
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, encoding="utf-8", errors="strict", bufsize=1,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    client: _McpClient | None = None
    try:
        client = _McpClient(process)
        yield client
    finally:
        try:
            if process.stdin is not None:
                try:
                    process.stdin.close()
                except (OSError, ValueError):
                    pass
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()  # Only this Popen instance belongs to the verifier.
                process.wait(timeout=5)
        finally:
            if client is not None:
                for reader in client.readers:
                    reader.join(timeout=1)
            for stream in (process.stdout, process.stderr):
                if stream is not None:
                    stream.close()


def _initialize_mcp(client: _McpClient) -> None:
    result = client.request("initialize", {"protocolVersion": "2025-11-25", "capabilities": {},
                                          "clientInfo": {"name": "portable-check", "version": "1"}})
    assert result["serverInfo"]["name"] == "moodle-downloader", result
    client.notify("notifications/initialized")
    tools = client.request("tools/list")
    assert {tool["name"] for tool in tools["tools"]} == _TOOL_NAMES, tools


def _write_pptx(path: Path) -> None:
    """Create a real OOXML package; presentation order differs from part names."""
    presentation_ns = "http://schemas.openxmlformats.org/presentationml/2006/main"
    drawing_ns = "http://schemas.openxmlformats.org/drawingml/2006/main"
    office_rel = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    package_rel = "http://schemas.openxmlformats.org/package/2006/relationships"
    content_types = '''<?xml version="1.0" encoding="UTF-8"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
<Default Extension="xml" ContentType="application/xml"/>
<Override PartName="/ppt/presentation.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"/>
<Override PartName="/ppt/slides/slide1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slide+xml"/>
<Override PartName="/ppt/slides/slide2.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slide+xml"/>
</Types>'''
    presentation = f'''<p:presentation xmlns:p="{presentation_ns}" xmlns:r="{office_rel}">
<p:sldIdLst><p:sldId id="256" r:id="rId2"/><p:sldId id="257" r:id="rId1"/></p:sldIdLst>
<p:sldSz cx="9144000" cy="6858000"/><p:notesSz cx="6858000" cy="9144000"/></p:presentation>'''
    relationships = f'''<Relationships xmlns="{package_rel}">
<Relationship Id="rId1" Type="{office_rel}/slide" Target="slides/slide1.xml"/>
<Relationship Id="rId2" Type="{office_rel}/slide" Target="slides/slide2.xml"/></Relationships>'''
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", content_types)
        archive.writestr("_rels/.rels", f'<Relationships xmlns="{package_rel}"><Relationship Id="rId1" Type="{office_rel}/officeDocument" Target="ppt/presentation.xml"/></Relationships>')
        archive.writestr("ppt/presentation.xml", presentation)
        archive.writestr("ppt/_rels/presentation.xml.rels", relationships)
        for part, text in ((1, "PortablePptxLocatorToken 原始讲义文字"), (2, "Introduction to offline circuits")):
            slide = f'''<p:sld xmlns:p="{presentation_ns}" xmlns:a="{drawing_ns}"><p:cSld><p:spTree>
<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr/>
<p:sp><p:nvSpPr><p:cNvPr id="2" name="Lecture text"/><p:cNvSpPr txBox="1"/><p:nvPr/></p:nvSpPr><p:spPr/>
<p:txBody><a:bodyPr/><a:lstStyle/><a:p><a:r><a:t>{text}</a:t></a:r></a:p></p:txBody></p:sp>
</p:spTree></p:cSld></p:sld>'''
            archive.writestr(f"ppt/slides/slide{part}.xml", slide)


def _verify_shared_library(bundle: Path, evidence: Path, environment: dict[str, str]) -> dict[str, object]:
    with tempfile.TemporaryDirectory(prefix="shared-mcp-", dir=evidence) as temporary:
        directory = Path(temporary)
        materials = directory / "materials"
        course = materials / "TEST1001"
        course.mkdir(parents=True)
        manifest = directory / "library.json"
        writer = LibraryService(manifest, default_root=materials)
        writer.register_course("TEST1001", "Offline engineering", course)
        initial = writer.refresh()
        with _mcp_session(bundle / "moodle-agent.exe", ["--library", str(manifest)], directory, environment) as client:
            _initialize_mcp(client)
            pid = client.process.pid
            before = client.tool("index_status")
            assert before["materials"] == 0 and before["revision"] == initial.revision, before
            (course / "Fresh notes.md").write_text("# Original notes\nPortableLiveUpdateToken\n", encoding="utf-8")
            pptx = course / "Week 01 slides.pptx"
            _write_pptx(pptx)
            unpublished = client.tool("search_materials", {"query": "PortableLiveUpdateToken"})
            assert unpublished["total"] == 0, "Unpublished files must not bypass the shared index"
            assert client.process.poll() is None
            published = writer.refresh()  # Same LibraryService API used by the GUI.
            assert published.revision != initial.revision
            fresh = client.tool("search_materials", {"query": "PortableLiveUpdateToken"})
            assert fresh["total"] == 1, fresh
            assert Path(fresh["materials"][0]["path"]) == course / "Fresh notes.md", fresh
            slides = client.tool("search_materials", {"query": "PortablePptxLocatorToken"})
            assert slides["total"] == 1, slides
            text = client.tool("get_material_text", {"id": slides["materials"][0]["id"], "length": 2000})
            assert text["text_state"] == "available" and "PortablePptxLocatorToken" in text["text"], text
            assert "原始讲义文字" in text["text"], text
            assert any(segment["locator"] == {"slide": 2} and "PortablePptxLocatorToken" in segment["text"] for segment in text["segments"]), text
            assert Path(text["material"]["path"]) == pptx, text
            after = client.tool("index_status")
            assert after["revision"] == published.revision and after["materials"] == 2, after
            assert client.process.pid == pid and client.process.poll() is None
            assert not any(message.get("params", {}).get("arguments", {}).get("refresh") for message in client.sent)
            return {"same_process": True, "automatic_shared_reload": True,
                    "initial_materials": 0, "unpublished_materials": 0, "published_materials": 2,
                    "pptx_text": True, "pptx_locator": {"slide": 2}, "mcp_refresh_requested": False}


def _verify_mcp_scope(bundle: Path, evidence: Path, environment: dict[str, str]) -> dict[str, object]:
    """Exercise invalid scopes and late manifest creation in the frozen process."""
    executable = bundle / "moodle-agent.exe"
    with tempfile.TemporaryDirectory(prefix="scope-mcp-", dir=evidence) as temporary:
        working = Path(temporary)
        (working / "unselected.txt").write_text("UnselectedWorkingDirectoryToken", encoding="utf-8")
        for arguments in (["--library"], ["--index", ""], ["--libary", "missing.json"]):
            result = subprocess.run([str(executable), *arguments], cwd=working, env=environment,
                input="", text=True, capture_output=True, timeout=40,
                creationflags=subprocess.CREATE_NO_WINDOW)
            assert result.returncode == 2 and not result.stdout, result
        missing = working / "missing-index.json"
        with _mcp_session(executable, ["--index", str(missing)], working, environment) as client:
            _initialize_mcp(client)
            result = client.request("tools/call", {"name": "search_materials", "arguments": {"query": "UnselectedWorkingDirectoryToken"}})
            assert result.get("isError") and result["structuredContent"]["error"] == "index_unavailable", result
        manifest = working / "library.json"
        with _mcp_session(executable, ["--library", str(manifest)], working, environment) as client:
            _initialize_mcp(client)
            result = client.request("tools/call", {"name": "index_status"})
            assert result.get("isError") and result["structuredContent"]["error"] == "library_unavailable", result
            materials = working / "selected materials"
            materials.mkdir()
            (materials / "notes.md").write_text("SelectedRecoveryToken", encoding="utf-8")
            LibraryService(manifest, default_root=materials).refresh()
            assert client.tool("search_materials", {"query": "SelectedRecoveryToken"})["total"] == 1
            assert client.tool("search_materials", {"query": "UnselectedWorkingDirectoryToken"})["total"] == 0
    return {"invalid_arguments_exit": 2, "missing_index_closed": True,
            "late_manifest_recovers": True, "unselected_cwd_excluded": True}


def _code_signature(code: CodeType) -> tuple[object, ...]:
    """Compare executable code while ignoring PyInstaller's rewritten filenames."""
    constants = tuple(_code_signature(value) if isinstance(value, CodeType) else value for value in code.co_consts)
    return (code.co_code, constants, code.co_names, code.co_varnames, code.co_freevars,
            code.co_cellvars, code.co_argcount, code.co_posonlyargcount,
            code.co_kwonlyargcount, code.co_flags, code.co_exceptiontable)


def _verify_sources_and_archive(bundle: Path) -> None:
    archive = CArchiveReader(str(bundle / "downloader.exe")).open_embedded_archive("PYZ.pyz")
    assert "moodle_scraper.browser_session" not in archive.toc, "Removed session bridge is still packaged"
    for module in ("planner", "notebook", "obsidian", "translations"):
        assert "moodle_scraper.study." + module not in archive.toc, "Retired planning/export module is still packaged"
    for name in ("edge", "chrome", "firefox"):
        module = f"selenium.webdriver.{name}.webdriver"
        assert module in archive.toc, f"Missing browser driver module: {module}"
    for name in ("cli", "__main__", "ui", "tui", "branding", "i18n", "config", "auth", "http", "events", "utils", "application", "scanner", "downloader", "download_validation", "library", "material_text", "study.index", "mcp_server", "browser_diagnostics", "gui.__main__", "gui.controller", "gui.language", "gui.catalog", "gui.runtime_catalog", "gui.storage", "gui.demo"):
        source = ROOT / "moodle_scraper" / Path(name.replace(".", "/")).with_suffix(".py")
        expected = compile(source.read_bytes(), str(source), "exec", dont_inherit=True)
        actual = archive.extract(f"moodle_scraper.{name}")
        assert _code_signature(actual) == _code_signature(expected), f"Stale packaged Python: {name}"
    with zipfile.ZipFile(bundle.parent / "downloader-windows-x64.zip") as package:
        assert package.testzip() is None, "Corrupted portable archive"
        names = package.namelist()
        private_names = {"cookies.json", "session.json", "moodle_cookies.json", "config.toml", "workspace.json", "library.json", "library.index.json", ".library.json.lock"}
        assert not any(Path(name).name in private_names or "browser-profiles/" in name or "browser-extension/" in name for name in names)
        assert "downloader/_internal/selenium/webdriver/common/windows/selenium-manager.exe" in names
        for executable in ("downloader.exe", "moodle-agent.exe", "moodle-dl.exe"):
            assert package.read("downloader/" + executable) == (bundle / executable).read_bytes(), executable
        assert package.read("downloader/_internal/moodle_scraper/tui.tcss") == (ROOT / "moodle_scraper/tui.tcss").read_bytes()


def _verify_cli(bundle: Path, evidence: Path, environment: dict[str, str]) -> dict[str, object]:
    """Exercise the frozen CLI without system Python, authentication or writes."""
    cli_environment = dict(environment, COLUMNS="240", NO_COLOR="1", TERM="dumb")
    executable = bundle / "moodle-dl.exe"
    with tempfile.TemporaryDirectory(prefix="cli-frozen-", dir=evidence) as directory:
        working = Path(directory)
        output = working / "must-not-be-created"

        def run(arguments: list[str]) -> subprocess.CompletedProcess[str]:
            return subprocess.run([str(executable), *arguments], cwd=working, env=cli_environment,
                stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=40, creationflags=subprocess.CREATE_NO_WINDOW)

        help_result = run(["--help", "--lang", "en"])
        assert help_result.returncode == 0, (help_result.returncode, help_result.stderr)
        assert "--jobs" in help_result.stdout and "--show-config" in help_result.stdout and "--all-names" in help_result.stdout
        shown = run(["--show-config", "--output", str(output), "--jobs", "low", "--types", "pdf,ppt", "--all-names", "--lang", "en"])
        assert shown.returncode == 0, (shown.returncode, shown.stderr, shown.stdout)
        assert "Settings for this run" in shown.stdout and "Files at a time: 6" in shown.stdout, shown.stdout
        assert ".pdf" in shown.stdout and ".ppt" in shown.stdout and ".pptx" in shown.stdout, shown.stdout
        assert "Any file name" in shown.stdout, shown.stdout
        assert str(output).replace("\\", "/") in shown.stdout.replace("\\", "/"), shown.stdout
        assert not output.exists(), "Configuration preview created a download folder"
        invalid = run(["--types", "", "--lang", "en"])
        assert invalid.returncode == 2, (invalid.returncode, invalid.stderr)
        assert "Choose at least one format" in invalid.stderr and "Traceback" not in invalid.stderr, invalid.stderr
        assert not list(working.iterdir()), "Read-only CLI commands wrote files or state"
        materials = working / "local materials"
        course = materials / "CliCourse"
        course.mkdir(parents=True)
        (course / "notes.md").write_text("CliPortableLocalIndexToken", encoding="utf-8")
        indexed = run(["--plain", "--index", str(materials), "--lang", "en"])
        assert indexed.returncode == 0, (indexed.returncode, indexed.stderr, indexed.stdout)
        assert "--library" in indexed.stdout and "moodle-agent.exe" in indexed.stdout, indexed.stdout
        assert "python -m" not in indexed.stdout, indexed.stdout
        library = LibraryService(materials / ".downloader/library.json").get_index()
        assert len(library.all_materials()) == 1 and library.all_materials()[0].text == "CliPortableLocalIndexToken"
        (evidence / "cli-index-en.txt").write_text(indexed.stdout, encoding="utf-8")
        (evidence / "cli-help-en.txt").write_text(help_result.stdout, encoding="utf-8")
        (evidence / "cli-show-config-en.txt").write_text(shown.stdout, encoding="utf-8")
        (evidence / "cli-invalid-types-en.txt").write_text(invalid.stderr, encoding="utf-8")
        return {"executable": executable.name, "help_en": True, "show_config_en": True,
                "jobs_low": 6, "types": [".pdf", ".ppt", ".pptx"], "all_names": True,
                "invalid_types_exit": 2, "output_directory_created": False,
                "side_effect_files": [], "authentication_used": False, "local_index": True, "indexed_materials": 1}


def main(dist_dir: Path | None = None) -> None:
    bundle = (dist_dir or ROOT / "dist").resolve() / "downloader"
    _verify_sources_and_archive(bundle)
    assert not (bundle / "browser-extension").exists()
    assert (bundle / "_internal/moodle_scraper/tui.tcss").read_bytes() == (ROOT / "moodle_scraper/tui.tcss").read_bytes()
    qml = Path("moodle_scraper/gui/qml")
    for source in (ROOT / qml).iterdir():
        if source.is_file():
            packaged = bundle / "_internal" / qml / source.name
            assert packaged.read_bytes() == source.read_bytes(), f"Stale packaged QML: {source.name}"
    asset_root = ROOT / "moodle_scraper/gui/assets"
    for source in asset_root.rglob("*"):
        if source.is_file():
            packaged = bundle / "_internal/moodle_scraper/gui/assets" / source.relative_to(asset_root)
            assert packaged.read_bytes() == source.read_bytes(), f"Stale packaged icon/brand asset: {source.name}"
    evidence = ROOT / "build" / "portable-validation"
    evidence.mkdir(parents=True, exist_ok=True)
    empty = evidence / "empty-library"
    empty.mkdir(exist_ok=True)
    environment = dict(os.environ)
    environment["PATH"] = os.pathsep.join([str(Path(os.environ["SystemRoot"]) / "System32"), os.environ["SystemRoot"]])
    environment.pop("PYTHONHOME", None)
    environment.pop("PYTHONPATH", None)
    environment.update(QT_QPA_PLATFORM="offscreen", QT_QUICK_BACKEND="software")
    cli_result = _verify_cli(bundle, evidence, environment)
    reports: list[dict[str, object]] = []
    for language, page, appearance in [("zh", "welcome", "flat"), ("en", "preview", "tactile"),
                                       ("zh", "courses", "tactile"), ("en", "courses", "flat"),
                                       ("zh", "scanning", "flat"), ("en", "agent", "flat")]:
        name = f"gui-{page}-{language}-{appearance}"
        report = evidence / f"{name}.json"
        result = subprocess.run([
            str(bundle / "downloader.exe"), "--demo", "--language", language, "--page", page,
            "--appearance", appearance,
            "--data-dir", tempfile.mkdtemp(prefix=f"{name}-data-", dir=evidence), "--smoke-output", str(report),
            "--screenshot", str(evidence / f"{name}.png"),
        ], cwd=empty, env=environment, stdin=subprocess.DEVNULL, capture_output=True,
            timeout=40, creationflags=subprocess.CREATE_NO_WINDOW)
        if result.returncode != 0:
            detail = report.read_text(encoding="utf-8") if report.is_file() else "No smoke report"
            stderr = result.stderr.decode("utf-8", errors="replace")
            raise RuntimeError(f"{name} exited {result.returncode}: {detail}\n{stderr}")
        payload = json.loads(report.read_text(encoding="utf-8"))
        assert payload.get("root_loaded") and payload.get("frozen") and payload.get("screenshot"), payload
        assert Path(payload["python_prefix"]).resolve().is_relative_to(bundle.resolve()), payload
        assert payload["language"] == language
        assert payload["appearance"] == appearance
        assert (payload["width"], payload["height"]) == (1180, 780), payload
        reports.append(payload)
    with _mcp_session(bundle / "moodle-agent.exe", ["--root", str(empty)], empty, environment) as client:
        _initialize_mcp(client)
        client.tool("index_status")
    shared = _verify_shared_library(bundle, evidence, environment)
    scope = _verify_mcp_scope(bundle, evidence, environment)
    final = {"bundle": str(bundle), "gui": reports, "cli": cli_result, "mcp_tools": 5, "python_path_removed": True, "network_used": False,
             "source_parity": True, "archive_crc": True, "sessions_excluded": True,
             "library_snapshots_excluded": True, "mcp_root_compatibility": True,
             "shared_library": shared, "mcp_scope": scope}
    (evidence / "verification.json").write_text(json.dumps(final, ensure_ascii=False, indent=2), encoding="utf-8")
    print("Portable GUI zh/en, CLI help/config/validation, legacy MCP root, live shared index and PPTX locators: passed; isolated PATH, offline data.")


if __name__ == "__main__":
    if sys.platform != "win32":
        raise SystemExit("Run this check on Windows")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dist-dir", type=Path)
    main(parser.parse_args().dist_dir)
