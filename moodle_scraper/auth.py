"""
downloader — 认证模块

⚠️ 免责声明: 本工具仅供学生下载本人已注册课程的课件。
Disclaimer: For students to download their own course materials only.
"""
from __future__ import annotations

import json
import os
import time
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Optional
from urllib.parse import urlsplit

from .config import AppConfig
from .events import TaskEvent
from .http import HttpClient, RequestsHttpClient
from .i18n import t
from .utils import is_moodle_dashboard

if TYPE_CHECKING:
    from selenium.webdriver.chromium.options import ChromiumOptions
    from selenium.webdriver.common.service import Service as DriverService
    from selenium.webdriver.firefox.options import Options as FirefoxOptions
    from selenium.webdriver.remote.webdriver import WebDriver


class AuthError(Exception):
    """认证相关异常"""

    def __init__(self, message: str = "", *, key: str = "", params: dict[str, object] | None = None) -> None:
        super().__init__(message or key)
        self.key = key
        self.params = dict(params or {})

    def __str__(self) -> str:
        return t(self.key, **self.params) if self.key else super().__str__()


# ─── 浏览器驱动工厂 ─────────────────────────────────────────

def _browser_error_detail(error: BaseException) -> str:
    """保留驱动查找的底层原因，省去无助于排查的原生堆栈。"""
    details: list[str] = []
    current: BaseException | None = error
    for _ in range(4):
        if current is None:
            break
        message = str(current).split("Stacktrace:", 1)[0].strip()
        detail = f"{type(current).__name__}: {message}"
        if detail not in details:
            details.append(detail)
        current = current.__cause__
    return "\n".join(details)[:4000]


def _resolve_browser_paths(
    browser: str, *, binary_path: str = "", timeout: int = 30,
) -> dict[str, str]:
    """使用 Manager 官方参数限制网络等待，不改进程级环境变量。"""
    from selenium.webdriver.common.selenium_manager import SeleniumManager

    arguments = ["--browser", browser, "--timeout", str(max(1, timeout)),
                 "--avoid-browser-download", "--avoid-stats"]
    if binary_path:
        arguments.extend(["--browser-path", binary_path])
    return SeleniumManager().binary_paths(arguments)


def _prepare_browser_driver(
    browser: str, options: ChromiumOptions | FirefoxOptions, service: DriverService,
    *, binary_path: Path | None = None, manager_timeout: int = 30,
) -> None:
    """尊重显式浏览器和驱动路径，否则进行有网络超时的依赖解析。"""
    configured_binary = binary_path or os.environ.get(f"SE_{browser.upper()}_PATH") or os.environ.get("SE_BROWSER_PATH")
    if configured_binary:
        options.binary_location = str(Path(configured_binary).expanduser().resolve())
    # Service 已读取 SE_EDGEDRIVER / SE_CHROMEDRIVER / SE_GECKODRIVER。
    if service.path:
        return
    paths = _resolve_browser_paths(browser, binary_path=options.binary_location, timeout=manager_timeout)
    driver_path = paths.get("driver_path", "")
    if not driver_path or not Path(driver_path).is_file():
        raise FileNotFoundError(f"Selenium Manager did not return an existing {browser} driver: {driver_path}")
    service.path = driver_path
    if not options.binary_location and paths.get("browser_path"):
        options.binary_location = paths["browser_path"]


def _try_chrome(
    *, headless: bool = False,
    binary_path: Path | None = None, manager_timeout: int = 30,
) -> WebDriver:
    """尝试启动 Chrome（需 chromedriver）"""
    from selenium import webdriver
    from selenium.webdriver.chrome.options import Options
    from selenium.webdriver.chrome.service import Service

    opts = Options()
    opts.page_load_strategy = "eager"
    opts.add_argument("--disable-blink-features=AutomationControlled")
    opts.add_experimental_option("excludeSwitches", ["enable-automation", "enable-logging"])
    opts.add_experimental_option("useAutomationExtension", False)
    if headless:
        opts.add_argument("--headless=new")
    service = Service()
    _prepare_browser_driver("chrome", opts, service, binary_path=binary_path, manager_timeout=manager_timeout)
    return webdriver.Chrome(options=opts, service=service)


def _try_edge(
    *, headless: bool = False,
    binary_path: Path | None = None, manager_timeout: int = 30,
) -> WebDriver:
    """尝试启动 Edge（需 msedgedriver）"""
    from selenium import webdriver
    from selenium.webdriver.edge.options import Options
    from selenium.webdriver.edge.service import Service

    opts = Options()
    opts.page_load_strategy = "eager"
    opts.add_argument("--disable-blink-features=AutomationControlled")
    opts.add_experimental_option("excludeSwitches", ["enable-automation", "enable-logging"])
    opts.add_experimental_option("useAutomationExtension", False)
    if headless:
        opts.add_argument("--headless=new")
    service = Service()
    _prepare_browser_driver("edge", opts, service, binary_path=binary_path, manager_timeout=manager_timeout)
    return webdriver.Edge(options=opts, service=service)


def _try_firefox(
    *, headless: bool = False,
    binary_path: Path | None = None, manager_timeout: int = 30,
) -> WebDriver:
    """启动 Firefox，使用驱动管理的临时登录资料。"""
    from selenium import webdriver
    from selenium.webdriver.firefox.options import Options
    from selenium.webdriver.firefox.service import Service

    opts = Options()
    opts.page_load_strategy = "eager"
    opts.set_preference("dom.webdriver.enabled", False)
    opts.set_preference("useAutomationExtension", False)
    service = Service()
    if headless:
        opts.add_argument("-headless")
    _prepare_browser_driver("firefox", opts, service, binary_path=binary_path, manager_timeout=manager_timeout)
    return webdriver.Firefox(options=opts, service=service)


# 浏览器启动器注册表（按检测优先级排序）
_BROWSER_REGISTRY: dict[str, tuple[str, str, Callable[..., WebDriver]]] = {
    "edge":    ("Edge",    "msedgedriver",  _try_edge),
    "chrome":  ("Chrome",  "chromedriver",  _try_chrome),
    "firefox": ("Firefox", "geckodriver",   _try_firefox),
}


def _detect_browser(
    ui_browser: str = "", *, manager_timeout: int | None = None,
) -> tuple[str, WebDriver]:
    """
    检测可用浏览器，返回 (浏览器名, driver 实例)

    策略：
    1. ui_browser 指定了 → 只用那个
    2. 未指定 → 按 Edge → Chrome → Firefox 顺序自动检测
    """
    options = {} if manager_timeout is None else {"manager_timeout": manager_timeout}
    if ui_browser:
        if ui_browser not in _BROWSER_REGISTRY:
            raise AuthError(key="auth.unsupported_browser", params={
                "browser": ui_browser, "options": ", ".join(_BROWSER_REGISTRY),
            })
        name, driver_name, factory = _BROWSER_REGISTRY[ui_browser]
        try:
            return name, factory(**options)
        except Exception as error:
            raise AuthError(key="auth.browser_start_failed", params={
                "browser": name, "error": _browser_error_detail(error),
            }) from error

    errors: list[str] = []
    last_error: Exception | None = None
    for key, (name, driver_name, factory) in _BROWSER_REGISTRY.items():
        try:
            driver = factory(**options)
            return name, driver
        except Exception as error:
            last_error = error
            errors.append(f"{name}: {_browser_error_detail(error)}")

    raise AuthError(key="auth.browser_start_failed", params={
        "browser": " / ".join(entry[0] for entry in _BROWSER_REGISTRY.values()),
        "error": "\n".join(errors),
    }) from last_error


# ─── AuthManager ────────────────────────────────────────────

class AuthManager:
    """管理 Moodle 登录，返回已认证的 HttpClient"""

    def __init__(
        self,
        config: AppConfig,
        on_status: Optional[Callable[[str, str], None]] = None,
        check_cancelled: Callable[[], None] | None = None,
        *,
        on_event: Callable[[TaskEvent], None] | None = None,
    ) -> None:
        self._config = config
        self._on_status = on_status
        self._on_event = on_event
        self._check_cancelled = check_cancelled or (lambda: None)

    def _emit(self, emoji: str, key: str, **params: object) -> None:
        if self._on_event is not None:
            self._on_event(TaskEvent(kind="message", key=key, params=dict(params)))
        if self._on_status is not None:
            self._on_status(emoji, t(key, **params))

    def has_cached_cookies(self) -> bool:
        """检查是否有本地缓存的 Cookie（不验证有效性）"""
        return Path(self._config.cookie_file).exists()

    def get_authenticated_client(
        self, *, use_cached_first: bool = True, interactive: bool = True,
    ) -> Optional[HttpClient]:
        """
        返回一个已注入有效 Cookie 的 HttpClient

        use_cached_first=True → 先试本地缓存，失效再弹浏览器
        """
        self._check_cancelled()
        cookie_file = Path(self._config.cookie_file)

        if use_cached_first:
            cached = self._load_cookies(cookie_file)
            if cached:
                client = self._make_client(cached)
                valid = self._check_client(client)
                self._check_cancelled()
                if valid:
                    self._emit("✅", "auth.cached_valid")
                    return client
                self._emit("⚠️", "auth.cookie_expired")

        if not interactive:
            self._emit("🔑", "auth.login_required")
            return None

        fresh_raw = self._selenium_login(self._config.browser)
        self._check_cancelled()
        if fresh_raw:
            client = self._make_client(fresh_raw)
            if not self._check_client(client):
                raise AuthError(key="auth.session_expired")
            self._check_cancelled()
            self._save_cookies(cookie_file, fresh_raw)
            self._emit("✅", "auth.login_success")
            return client

        raise AuthError(key="auth.no_credentials")

    def clear_cookies(self) -> None:
        """清除本地 Cookie 文件"""
        path = Path(self._config.cookie_file)
        if path.exists():
            path.unlink()
            self._emit("🗑️", "auth.cookies_cleared")

    # ─── 内部方法 ─────────────────────────────────────────────

    def _make_client(self, cookies: dict[str, str] | list[dict[str, object]]) -> RequestsHttpClient:
        client = RequestsHttpClient(user_agent=self._config.user_agent)
        if isinstance(cookies, dict):
            client.set_cookies(cookies)
        else:
            client.set_cookie_records(cookies)
        return client

    def _check_client(self, client: HttpClient) -> bool:
        """快速校验 cookie 是否仍有效"""
        try:
            url = "https://moodle.telt.unsw.edu.au/my/"
            resp = client.get(url, timeout=self._config.request_timeout)
            if resp.status_code in (401, 403):
                return False
            if resp.status_code >= 400:
                raise AuthError(key="auth.validation_failed", params={"error": f"HTTP {resp.status_code}"})
            return is_moodle_dashboard(resp.url, resp.text)
        except AuthError as error:
            self._emit("❌", error.key, **error.params)
            raise
        except Exception as error:
            self._emit("❌", "auth.validation_failed", error=str(error))
            raise AuthError(key="auth.validation_failed", params={"error": str(error)}) from error

    def _load_cookies(self, path: Path) -> Optional[list[dict[str, object]]]:
        if not path.exists():
            return None
        try:
            with open(path) as f:
                raw = json.load(f)
            if not isinstance(raw, list) or not all(
                isinstance(cookie, dict) and isinstance(cookie.get("name"), str) and isinstance(cookie.get("value"), str)
                for cookie in raw
            ):
                return None
            return raw
        except (OSError, UnicodeError, json.JSONDecodeError, KeyError, TypeError):
            return None

    def _save_cookies(self, path: Path, cookies: list[dict]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(path.name + ".tmp")
        try:
            temporary.write_text(json.dumps(cookies), encoding="utf-8")
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)

    def _selenium_login(self, browser: str = "") -> Optional[list[dict]]:
        """启动浏览器让用户完成 Okta 登录"""
        from selenium.common.exceptions import TimeoutException

        self._check_cancelled()
        self._emit("🔄", "auth.preparing_browser")
        # 检测并启动浏览器
        try:
            browser_name, driver = _detect_browser(
                browser, manager_timeout=self._config.request_timeout,
            )
        except AuthError:
            raise
        except Exception as error:
            raise AuthError(key="auth.browser_start_failed", params={
                "browser": browser or "Edge / Chrome / Firefox", "error": _browser_error_detail(error),
            }) from error

        driver_obj = driver
        try:
            self._check_cancelled()
            self._emit("🔑", "auth.launching_browser", browser=browser_name)
            cfg = self._config
            start = time.monotonic()
            driver_obj.set_page_load_timeout(max(1, min(cfg.request_timeout, cfg.login_timeout)))
            try:
                driver_obj.get("https://moodle.telt.unsw.edu.au/my/")
            except TimeoutException:
                # SSO 表单可能已经可交互，只是外部资源没加载完。
                loaded_url = urlsplit(driver_obj.current_url)
                if loaded_url.scheme != "https" or not loaded_url.hostname:
                    raise

            shown = False
            while time.monotonic() - start < cfg.login_timeout:
                self._check_cancelled()
                current = driver_obj.current_url
                parsed = urlsplit(current)
                if parsed.scheme == "https" and parsed.hostname == "moodle.telt.unsw.edu.au" and (
                    parsed.path.startswith("/my/") or parsed.path == "/course/view.php"
                ):
                    cookies = driver_obj.get_cookies()
                    return cookies
                if not shown:
                    driver_obj.maximize_window()
                    shown = True
                    self._emit("👉", "auth.complete_login")
                    self._emit("⏳", "auth.auto_continue")
                time.sleep(cfg.login_check_interval)

            raise AuthError(key="auth.login_timeout")

        except AuthError:
            raise
        except Exception as error:
            raise AuthError(key="auth.browser_error", params={"error": _browser_error_detail(error)}) from error
        finally:
            if driver_obj:
                try:
                    driver_obj.quit()
                except Exception:
                    pass  # 保留登录错误，浏览器自行关闭时 quit 也可能失败。
