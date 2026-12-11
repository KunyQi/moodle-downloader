"""Offline regressions for browser preparation, navigation, and useful errors."""
from __future__ import annotations

import os
from pathlib import Path
from unittest.mock import Mock

import pytest
from selenium import webdriver
from selenium.common.exceptions import NoSuchWindowException, TimeoutException
from selenium.webdriver.common import utils
from selenium.webdriver.common.selenium_manager import SeleniumManager

from moodle_scraper import auth
from moodle_scraper.auth import AuthError, AuthManager
from moodle_scraper.config import AppConfig
from moodle_scraper.events import TaskEvent


ROOT = "https://moodle.telt.unsw.edu.au/"


@pytest.fixture(autouse=True)
def offline_browser_dependencies(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Mock:
    """Even a failed assertion cannot invoke Manager, a browser, or a socket."""
    driver_path = tmp_path / "synthetic-driver.exe"
    driver_path.write_bytes(b"not executable")
    resolver = Mock(return_value={"driver_path": str(driver_path), "browser_path": ""})
    monkeypatch.setattr(SeleniumManager, "binary_paths", resolver)
    for browser in ("Edge", "Chrome", "Firefox"):
        monkeypatch.setattr(webdriver, browser, Mock(return_value=Mock()))
    ports = iter(range(46000, 46100))
    monkeypatch.setattr(utils, "free_port", lambda: next(ports))
    for key in ("SE_EDGEDRIVER", "SE_CHROMEDRIVER", "SE_GECKODRIVER", "SE_BROWSER_PATH",
                "SE_EDGE_PATH", "SE_CHROME_PATH", "SE_FIREFOX_PATH"):
        monkeypatch.delenv(key, raising=False)
    return resolver


def test_preparation_is_reported_before_startup_and_missing_import_is_preserved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    events: list[TaskEvent] = []
    failure = ModuleNotFoundError("No module named 'selenium.webdriver.edge.webdriver'")

    def fail(browser: str, **kwargs: object) -> object:
        assert [event.key for event in events] == ["auth.preparing_browser"]
        assert kwargs["manager_timeout"] == 9
        raise failure

    monkeypatch.setattr(auth, "_detect_browser", fail)
    manager = AuthManager(AppConfig(cookie_file=str(tmp_path / "session.json"), browser="edge", request_timeout=9), on_event=events.append)

    with pytest.raises(AuthError) as caught:
        manager.get_authenticated_client(use_cached_first=False)

    assert caught.value.key == "auth.browser_start_failed"
    assert "selenium.webdriver.edge.webdriver" in caught.value.params["error"]
    assert caught.value.__cause__ is failure
    assert not (tmp_path / "session.json").exists()


def test_all_startup_failures_keep_each_browser_reason(monkeypatch: pytest.MonkeyPatch) -> None:
    registry = {
        "edge": ("Edge", "msedgedriver", Mock(side_effect=ModuleNotFoundError("edge lazy import"))),
        "chrome": ("Chrome", "chromedriver", Mock(side_effect=RuntimeError("synthetic driver mismatch"))),
        "firefox": ("Firefox", "geckodriver", Mock(side_effect=RuntimeError("synthetic Firefox unavailable"))),
    }
    monkeypatch.setattr(auth, "_BROWSER_REGISTRY", registry)

    with pytest.raises(AuthError) as caught:
        auth._detect_browser(manager_timeout=7)

    assert caught.value.key == "auth.browser_start_failed"
    assert caught.value.params["browser"] == "Edge / Chrome / Firefox"
    detail = caught.value.params["error"]
    assert all(text in detail for text in ("edge lazy import", "synthetic driver mismatch", "synthetic Firefox unavailable"))
    for _, _, factory in registry.values():
        factory.assert_called_once_with(manager_timeout=7)


def test_navigation_failure_reaches_ui_as_auth_error_even_if_quit_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    driver = Mock()
    failure = NoSuchWindowException("synthetic window closed during sign-in")
    driver.get.side_effect = failure
    driver.quit.side_effect = NoSuchWindowException("already closed")
    monkeypatch.setattr(auth, "_detect_browser", Mock(return_value=("Edge", driver)))

    with pytest.raises(AuthError) as caught:
        AuthManager(AppConfig(cookie_file=str(tmp_path / "session.json"))).get_authenticated_client(use_cached_first=False)

    assert caught.value.key == "auth.browser_error"
    assert "synthetic window closed" in caught.value.params["error"]
    assert caught.value.__cause__ is failure
    driver.quit.assert_called_once()
    driver.get_cookies.assert_not_called()


def test_page_timeout_keeps_interactive_sso_open_and_completes_without_retrying_navigation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    driver = Mock()
    driver.current_url = "https://university.example/sign-in"
    driver.get.side_effect = TimeoutException("synthetic optional resource timeout")
    driver.get_cookies.return_value = [{"name": "MoodleSession", "value": "fake-only"}]
    elapsed = [0.0]

    def tick(interval: float) -> None:
        elapsed[0] += interval
        driver.current_url = ROOT + "my/"

    monkeypatch.setattr(auth, "_detect_browser", Mock(return_value=("Edge", driver)))
    monkeypatch.setattr(auth.time, "monotonic", lambda: elapsed[0])
    monkeypatch.setattr(auth.time, "sleep", tick)
    events: list[TaskEvent] = []
    manager = AuthManager(AppConfig(cookie_file=str(tmp_path / "session.json")), on_event=events.append)

    assert manager._selenium_login("edge") == driver.get_cookies.return_value

    driver.get.assert_called_once_with(ROOT + "my/")
    driver.maximize_window.assert_called_once()
    driver.get_cookies.assert_called_once()
    driver.quit.assert_called_once()
    assert [event.key for event in events].count("auth.complete_login") == 1


def test_page_timeout_without_a_loaded_https_page_is_an_explicit_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    driver = Mock()
    driver.current_url = "about:blank"
    failure = TimeoutException("synthetic page never opened")
    driver.get.side_effect = failure
    monkeypatch.setattr(auth, "_detect_browser", Mock(return_value=("Edge", driver)))

    with pytest.raises(AuthError) as caught:
        AuthManager(AppConfig(cookie_file=str(tmp_path / "session.json")))._selenium_login("edge")

    assert caught.value.key == "auth.browser_error"
    assert caught.value.__cause__ is failure
    driver.maximize_window.assert_not_called()
    driver.quit.assert_called_once()


def test_login_wait_expiry_is_structured_and_not_an_offline_success(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    driver = Mock()
    driver.current_url = "https://university.example/sign-in"
    elapsed = [0.0]
    monkeypatch.setattr(auth, "_detect_browser", Mock(return_value=("Edge", driver)))
    monkeypatch.setattr(auth.time, "monotonic", lambda: elapsed[0])
    monkeypatch.setattr(auth.time, "sleep", lambda interval: elapsed.__setitem__(0, elapsed[0] + interval))
    config = AppConfig(cookie_file=str(tmp_path / "session.json"), login_timeout=2)

    with pytest.raises(AuthError) as caught:
        AuthManager(config).get_authenticated_client(use_cached_first=False)

    assert caught.value.key == "auth.login_timeout"
    driver.set_page_load_timeout.assert_called_once_with(2)
    driver.quit.assert_called_once()


def test_empty_browser_credentials_raise_instead_of_returning_none(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(AuthManager, "_selenium_login", Mock(return_value=[]))

    with pytest.raises(AuthError) as caught:
        AuthManager(AppConfig(cookie_file=str(tmp_path / "session.json"))).get_authenticated_client(use_cached_first=False)

    assert caught.value.key == "auth.no_credentials"
    assert not (tmp_path / "session.json").exists()


def test_manager_uses_network_timeout_and_keeps_offline_environment_unchanged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, offline_browser_dependencies: Mock,
) -> None:
    monkeypatch.setenv("SE_OFFLINE", "true")
    binary = str(tmp_path / "browser with spaces.exe")
    before = dict(os.environ)

    auth._resolve_browser_paths("edge", binary_path=binary, timeout=8)

    arguments = offline_browser_dependencies.call_args.args[0]
    assert arguments[arguments.index("--timeout") + 1] == "8"
    assert arguments[arguments.index("--browser-path") + 1] == binary
    assert "--avoid-browser-download" in arguments and "--avoid-stats" in arguments
    assert os.environ == before


@pytest.mark.parametrize("browser", ["edge", "chrome", "firefox"])
def test_headless_diagnostics_accept_explicit_browser_and_eager_loading(
    tmp_path: Path, browser: str, offline_browser_dependencies: Mock,
) -> None:
    binary = tmp_path / "synthetic browser with spaces.exe"

    auth._BROWSER_REGISTRY[browser][2](headless=True, binary_path=binary)

    constructor = getattr(webdriver, {"edge": "Edge", "chrome": "Chrome", "firefox": "Firefox"}[browser])
    options = constructor.call_args.kwargs["options"]
    assert options.binary_location == str(binary.resolve())
    assert options.page_load_strategy == "eager"
    assert ("-headless" if browser == "firefox" else "--headless=new") in options.arguments
    assert "--start-minimized" not in options.arguments
    arguments = offline_browser_dependencies.call_args.args[0]
    assert arguments[arguments.index("--browser-path") + 1] == str(binary.resolve())


@pytest.mark.parametrize("browser", ["edge", "chrome", "firefox"])
def test_manual_driver_paths_skip_manager_and_are_not_overridden(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, browser: str, offline_browser_dependencies: Mock,
) -> None:
    manual_driver = tmp_path / "manual driver.exe"
    manual_driver.write_bytes(b"not executable")
    variable = {"edge": "SE_EDGEDRIVER", "chrome": "SE_CHROMEDRIVER", "firefox": "SE_GECKODRIVER"}[browser]
    monkeypatch.setenv(variable, str(manual_driver))
    binary = tmp_path / "synthetic browser.exe"
    monkeypatch.setenv("SE_BROWSER_PATH", str(binary))

    auth._BROWSER_REGISTRY[browser][2](headless=True)

    constructor = getattr(webdriver, {"edge": "Edge", "chrome": "Chrome", "firefox": "Firefox"}[browser])
    assert constructor.call_args.kwargs["service"].path == str(manual_driver)
    assert constructor.call_args.kwargs["options"].binary_location == str(binary.resolve())
    offline_browser_dependencies.assert_not_called()


def test_missing_manager_driver_path_cannot_trigger_an_unbounded_second_lookup(
    tmp_path: Path, offline_browser_dependencies: Mock,
) -> None:
    offline_browser_dependencies.return_value = {"driver_path": "", "browser_path": ""}

    with pytest.raises(AuthError) as caught:
        auth._detect_browser("edge")

    assert caught.value.key == "auth.browser_start_failed"
    assert "did not return an existing edge driver" in caught.value.params["error"]
    webdriver.Edge.assert_not_called()
