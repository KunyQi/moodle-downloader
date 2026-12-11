"""Run localhost browser startup checks through the packaged EXE."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess

from verify_browser_startup import _browser_installed

ROOT = Path(__file__).resolve().parent.parent


def main() -> None:
    executable = ROOT / "dist/downloader/downloader.exe"
    evidence = ROOT / "build/frozen-browser-validation"
    evidence.mkdir(parents=True, exist_ok=True)
    environment = dict(os.environ)
    environment["PATH"] = os.pathsep.join([str(Path(os.environ["SystemRoot"]) / "System32"), os.environ["SystemRoot"]])
    environment.pop("PYTHONHOME", None)
    environment.pop("PYTHONPATH", None)
    results: list[dict[str, object]] = []
    for browser in ("edge", "chrome", "firefox"):
        binary: Path | None = None
        if not _browser_installed(browser):
            candidates = list((ROOT / "build/browser-test-tools" / browser / "win64").glob(f"*/{browser}.exe"))
            if candidates:
                binary = candidates[0]
            else:
                results.append({"browser": browser, "state": "unavailable"})
                continue
        report_path = evidence / f"{browser}.json"
        command = [str(executable), "--browser-check", browser, "--output", str(report_path)]
        if binary:
            command += ["--browser-binary", str(binary), "--driver-cache", str(ROOT / "build/browser-test-tools")]
        result = subprocess.run(command, cwd=ROOT, env=environment, capture_output=True, timeout=100,
                                creationflags=subprocess.CREATE_NO_WINDOW)
        report = json.loads(report_path.read_text(encoding="utf-8")) if report_path.exists() else {}
        assert result.returncode == 0 and report.get("passed") and report.get("frozen"), report or result.stderr
        assert report.get("browser_modules_imported") and report.get("real_credentials_used") is False, report
        results.append(report)
        print(f"Frozen {browser}: browser startup and localhost page passed.", flush=True)
    (evidence / "verification.json").write_text(json.dumps({"browsers": results, "python_path_removed": True}, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
