"""Offline checks for ordinary browser startup with driver-owned temporary data."""
from __future__ import annotations

from pathlib import Path
from unittest.mock import Mock

import pytest
from selenium import webdriver
from selenium.webdriver.common import utils

from moodle_scraper import auth
from moodle_scraper.auth import AuthError


@pytest.fixture(autouse=True)
def offline_driver_resolution(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    driver = tmp_path / "synthetic-driver.exe"
    driver.write_bytes(b"not executable")
    monkeypatch.setattr(auth, "_resolve_browser_paths", Mock(return_value={"driver_path": str(driver)}))
    ports = iter(range(45000, 45100))
    monkeypatch.setattr(utils, "free_port", lambda: next(ports))
    for key in ("SE_EDGEDRIVER", "SE_CHROMEDRIVER", "SE_GECKODRIVER", "SE_BROWSER_PATH",
                "SE_EDGE_PATH", "SE_CHROME_PATH", "SE_FIREFOX_PATH"):
        monkeypatch.delenv(key, raising=False)


@pytest.mark.parametrize("browser", ["edge", "chrome", "firefox"])
def test_regular_login_uses_driver_owned_temporary_browser_data(
    monkeypatch: pytest.MonkeyPatch, browser: str,
) -> None:
    factory = Mock(return_value=Mock())
    constructor = {"edge": "Edge", "chrome": "Chrome", "firefox": "Firefox"}[browser]
    monkeypatch.setattr(webdriver, constructor, factory)

    driver = auth._BROWSER_REGISTRY[browser][2]()

    assert driver is factory.return_value
    options = factory.call_args.kwargs["options"]
    assert options.page_load_strategy == "eager"
    assert not any(argument.startswith("--user-data-dir") for argument in options.arguments)
    assert "--profile" not in options.arguments and "-profile" not in options.arguments
    assert "--start-minimized" not in options.arguments
    assert "--headless=new" not in options.arguments and "-headless" not in options.arguments
    if browser == "firefox":
        assert options.profile is None
        assert "profile" not in options.to_capabilities()["moz:firefoxOptions"]
        assert "--marionette-port" not in factory.call_args.kwargs["service"].command_line_args()


@pytest.mark.parametrize("available", ["edge", "chrome", "firefox"])
def test_automatic_browser_fallback_respects_the_supported_engine_order(
    monkeypatch: pytest.MonkeyPatch, available: str,
) -> None:
    assert list(auth._BROWSER_REGISTRY) == ["edge", "chrome", "firefox"]
    calls: list[str] = []
    driver = Mock()

    def factory_for(browser: str) -> Mock:
        def launch() -> object:
            calls.append(browser)
            if browser != available:
                raise RuntimeError("synthetic browser unavailable")
            return driver
        return Mock(side_effect=launch)

    registry = {
        browser: (name, executable, factory_for(browser))
        for browser, (name, executable, _) in auth._BROWSER_REGISTRY.items()
    }
    monkeypatch.setattr(auth, "_BROWSER_REGISTRY", registry)
    name, selected = auth._detect_browser()

    assert selected is driver and name == registry[available][0]
    expected = list(registry)[:list(registry).index(available) + 1]
    assert calls == expected


@pytest.mark.parametrize("browser", ["edge", "chrome", "firefox"])
def test_explicit_browser_never_silently_falls_back(
    monkeypatch: pytest.MonkeyPatch, browser: str,
) -> None:
    failure = RuntimeError("synthetic startup failure")
    registry = {
        key: (name, executable, Mock(side_effect=failure))
        for key, (name, executable, _) in auth._BROWSER_REGISTRY.items()
    }
    monkeypatch.setattr(auth, "_BROWSER_REGISTRY", registry)
    with pytest.raises(AuthError) as caught:
        auth._detect_browser(browser)

    assert caught.value.key == "auth.browser_start_failed"
    assert caught.value.__cause__ is failure
    for key, (_, _, factory) in registry.items():
        if key == browser:
            factory.assert_called_once_with()
        else:
            factory.assert_not_called()


def test_unavailable_browsers_report_existing_localized_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    registry = {
        key: (name, executable, Mock(side_effect=RuntimeError("not installed")))
        for key, (name, executable, _) in auth._BROWSER_REGISTRY.items()
    }
    monkeypatch.setattr(auth, "_BROWSER_REGISTRY", registry)

    with pytest.raises(AuthError) as caught:
        auth._detect_browser()

    assert caught.value.key == "auth.browser_start_failed"
    for _, _, factory in registry.values():
        factory.assert_called_once_with()
