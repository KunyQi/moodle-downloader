"""Check ordinary browser startup using a localhost page and temporary profiles."""
from __future__ import annotations

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import sys
from threading import Thread
from uuid import uuid4

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from moodle_scraper.auth import _try_chrome, _try_edge, _try_firefox


class _LocalPage(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        body = b"<!doctype html><title>Offline browser startup check</title>"
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:
        pass


def _browser_installed(browser: str) -> bool:
    executable = {"edge": "msedge", "chrome": "chrome", "firefox": "firefox"}[browser]
    if shutil.which(executable):
        return True
    relatives = {"edge": "Microsoft/Edge/Application/msedge.exe",
                 "chrome": "Google/Chrome/Application/chrome.exe",
                 "firefox": "Mozilla Firefox/firefox.exe"}
    for variable in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
        location = os.environ.get(variable)
        if location and (Path(location) / relatives[browser]).is_file():
            return True
    if sys.platform == "win32":
        import winreg
        for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            try:
                with winreg.OpenKey(hive, rf"Software\Microsoft\Windows\CurrentVersion\App Paths\{executable}.exe") as key:
                    location, _ = winreg.QueryValueEx(key, None)
                    if isinstance(location, str) and Path(location).is_file():
                        return True
            except OSError:
                continue
    return False


def _check_browser(browser: str, url: str, binary: Path | None = None) -> None:
    factory = {"edge": _try_edge, "chrome": _try_chrome, "firefox": _try_firefox}[browser]
    driver = factory(headless=True, binary_path=binary)
    try:
        driver.set_page_load_timeout(15)
        driver.get(url)
        assert driver.title == "Offline browser startup check"
    finally:
        driver.quit()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inventory-only", action="store_true")
    parser.add_argument("--browser", choices=("edge", "chrome", "firefox"))
    parser.add_argument("--binary", type=Path, help="Optional project-local test browser executable")
    parser.add_argument("--driver-cache", type=Path)
    args = parser.parse_args()
    if args.binary is not None and (not args.browser or not args.binary.is_file()):
        parser.error("--binary requires --browser and an existing executable")
    browsers = (args.browser,) if args.browser else ("edge", "chrome", "firefox")
    installed = {browser: args.binary is not None or _browser_installed(browser) for browser in browsers}
    if args.inventory_only:
        print(json.dumps(installed))
        return
    os.environ.update(SE_OFFLINE="true", SE_AVOID_STATS="true", SE_AVOID_BROWSER_DOWNLOAD="true")
    if args.driver_cache is not None:
        os.environ["SE_CACHE_PATH"] = str(args.driver_cache.resolve())
    evidence = ROOT / "build" / "browser-startup-validation" / uuid4().hex
    evidence.mkdir(parents=True)
    server = ThreadingHTTPServer(("127.0.0.1", 0), _LocalPage)
    server_thread = Thread(target=server.serve_forever, daemon=True)
    server_thread.start()
    results: dict[str, dict[str, str]] = {}
    try:
        for browser, available in installed.items():
            if not available:
                results[browser] = {"state": "unavailable", "reason": "Browser is not installed"}
                continue
            try:
                _check_browser(browser, f"http://127.0.0.1:{server.server_port}/", args.binary)
            except Exception as error:
                results[browser] = {"state": "failed", "reason": type(error).__name__}
            else:
                results[browser] = {"state": "passed"}
    finally:
        server.shutdown()
        server.server_close()
        server_thread.join(timeout=5)
    report = {"browsers": results, "driver_downloads": False, "real_credentials_used": False}
    (evidence / "verification.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report))
    if any(result["state"] == "failed" for result in results.values()):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
