"""Normal application-session caching and Moodle response validation."""
from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import Mock

import pytest
import requests

import moodle_scraper.auth as auth
from moodle_scraper.auth import AuthError, AuthManager
from moodle_scraper.config import AppConfig
from moodle_scraper.http import FakeHttpClient, HttpResponse, RequestsHttpClient

ROOT = "https://moodle.telt.unsw.edu.au/"


def _dashboard(valid: bool = True) -> FakeHttpClient:
    client = FakeHttpClient()
    client.add_response(ROOT + "my/", HttpResponse(
        200, "Dashboard" if valid else "Log in", ROOT + ("my/" if valid else "login/index.php"),
    ))
    return client


@pytest.mark.parametrize(("url", "body"), [
    ("https://unsw.okta.com/app/UserHome", "<title>Sign In</title>"),
    ("https://moodle.telt.unsw.edu.au.evil.example/my/", "Dashboard"),
    (ROOT + "?next=/my/", "Dashboard"),
    (ROOT.replace("https://", "http://") + "my/", "Dashboard"),
    (ROOT + "my/", '<form><input type="password" name="password"></form>'),
])
def test_dashboard_validation_rejects_sign_in_pages(url: str, body: str, tmp_path: Path) -> None:
    client = FakeHttpClient()
    client.add_response(ROOT + "my/", HttpResponse(200, body, url))
    assert not AuthManager(AppConfig(cookie_file=str(tmp_path / "session.json")))._check_client(client)


def test_valid_application_cache_needs_no_browser(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cache = tmp_path / "session.json"
    cache.write_text('[{"name":"MoodleSession","value":"synthetic-only"}]', encoding="utf-8")
    client = _dashboard()
    monkeypatch.setattr(AuthManager, "_make_client", lambda self, values: client)
    browser = Mock(side_effect=AssertionError("Valid application cache needs no login"))
    monkeypatch.setattr(AuthManager, "_selenium_login", browser)
    assert AuthManager(AppConfig(cookie_file=str(cache))).get_authenticated_client() is client
    browser.assert_not_called()


def test_normal_login_validates_before_atomic_cache_save(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cookies = [{"name": "MoodleSession", "value": "synthetic-only", "domain": "moodle.telt.unsw.edu.au", "path": "/"}]
    monkeypatch.setattr(AuthManager, "_selenium_login", Mock(return_value=cookies))
    client = _dashboard()
    monkeypatch.setattr(AuthManager, "_make_client", lambda self, values: client)
    cache = tmp_path / "session.json"
    assert AuthManager(AppConfig(cookie_file=str(cache))).get_authenticated_client() is client
    assert json.loads(cache.read_text(encoding="utf-8")) == cookies
    assert not cache.with_name(cache.name + ".tmp").exists()


def test_invalid_new_login_never_overwrites_application_cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cache = tmp_path / "session.json"
    original = b'[{"name":"MoodleSession","value":"synthetic-original"}]'
    cache.write_bytes(original)
    monkeypatch.setattr(AuthManager, "_selenium_login", Mock(return_value=[{"name": "MoodleSession", "value": "synthetic-expired"}]))
    monkeypatch.setattr(AuthManager, "_make_client", lambda self, values: _dashboard(False))
    with pytest.raises(AuthError) as caught:
        AuthManager(AppConfig(cookie_file=str(cache))).get_authenticated_client(use_cached_first=False)
    assert caught.value.key == "auth.session_expired"
    assert cache.read_bytes() == original


def test_moodle_cookie_never_reaches_external_or_insecure_hosts() -> None:
    client = RequestsHttpClient()
    client.set_cookies({"MoodleSession": "synthetic-only"})
    moodle = client._session.prepare_request(requests.Request("GET", ROOT + "my/"))
    external = client._session.prepare_request(requests.Request("GET", "https://files.example/test.pdf"))
    insecure = client._session.prepare_request(requests.Request("GET", ROOT.replace("https://", "http://") + "my/"))
    assert "MoodleSession=" in moodle.headers.get("Cookie", "")
    assert "Cookie" not in external.headers and "Cookie" not in insecure.headers


def test_cookie_paths_and_domain_are_preserved() -> None:
    client = RequestsHttpClient()
    client.set_cookie_records([
        {"name": "MoodleSession", "value": "synthetic-only", "domain": "moodle.telt.unsw.edu.au", "path": "/course"},
        {"name": "other", "value": "synthetic-only", "domain": "unrelated.example", "path": "/"},
    ])
    root = client._session.prepare_request(requests.Request("GET", ROOT + "my/"))
    course = client._session.prepare_request(requests.Request("GET", ROOT + "course/view.php?id=1"))
    assert "Cookie" not in root.headers
    assert course.headers.get("Cookie") == "MoodleSession=synthetic-only"
    assert all(cookie.domain == "moodle.telt.unsw.edu.au" for cookie in client._session.cookies)


def test_external_browser_url_never_confirms_login(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    driver = Mock()
    driver.current_url = "https://unrelated.example/callback?next=" + ROOT + "my/"
    elapsed = [0.0]

    def tick(interval: float) -> None:
        elapsed[0] += interval

    monkeypatch.setattr(auth, "_detect_browser", Mock(return_value=("Edge", driver)))
    monkeypatch.setattr(auth.time, "monotonic", lambda: elapsed[0])
    monkeypatch.setattr(auth.time, "sleep", tick)
    with pytest.raises(AuthError) as caught:
        AuthManager(AppConfig(cookie_file=str(tmp_path / "session.json"), login_timeout=2))._selenium_login("edge")
    assert caught.value.key == "auth.login_timeout"
    driver.get_cookies.assert_not_called()
    driver.quit.assert_called_once()
