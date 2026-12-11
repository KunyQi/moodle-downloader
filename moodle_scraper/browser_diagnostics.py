"""Offline, isolated browser startup checks for the actual portable executable."""
from __future__ import annotations

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib
import json
import os
from pathlib import Path
import sys
from threading import Thread

from .auth import _try_chrome, _try_edge, _try_firefox


class _LocalPage(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        body = b"<!doctype html><title>Isolated portable browser check</title>"
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:
        pass


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--browser-check", required=True, choices=("edge", "chrome", "firefox"))
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--browser-binary", type=Path)
    parser.add_argument("--driver-cache", type=Path)
    args = parser.parse_args(argv)
    os.environ.update(SE_OFFLINE="true", SE_AVOID_STATS="true", SE_AVOID_BROWSER_DOWNLOAD="true")
    if args.driver_cache:
        os.environ["SE_CACHE_PATH"] = str(args.driver_cache.resolve())
    report: dict[str, object] = {"browser": args.browser_check, "frozen": bool(getattr(sys, "frozen", False)),
                                 "passed": False, "real_credentials_used": False, "driver_downloads": False}
    server: ThreadingHTTPServer | None = None
    server_thread: Thread | None = None
    try:
        # All three APIs are lazy imports in Selenium; validate the frozen graph.
        for engine in ("edge", "chrome", "firefox"):
            importlib.import_module(f"selenium.webdriver.{engine}.webdriver")
        report["browser_modules_imported"] = True
        server = ThreadingHTTPServer(("127.0.0.1", 0), _LocalPage)
        server_thread = Thread(target=server.serve_forever, daemon=True)
        server_thread.start()
        factory = {"edge": _try_edge, "chrome": _try_chrome, "firefox": _try_firefox}[args.browser_check]
        driver = factory(headless=True, binary_path=args.browser_binary)
        try:
            driver.set_page_load_timeout(15)
            driver.get(f"http://127.0.0.1:{server.server_port}/")
            if driver.title != "Isolated portable browser check":
                raise RuntimeError("Browser did not load the local test page")
            report["browser_version"] = driver.capabilities.get("browserVersion", "")
        finally:
            driver.quit()
        report["passed"] = True
    except Exception as error:
        report["error_type"] = type(error).__name__
        report["error_key"] = getattr(error, "key", "")
        report["error"] = str(error)[:4000]
    finally:
        if server is not None:
            server.shutdown()
            server.server_close()
        if server_thread is not None:
            server_thread.join(timeout=5)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2), encoding="utf-8")
    return 0 if report["passed"] else 1
