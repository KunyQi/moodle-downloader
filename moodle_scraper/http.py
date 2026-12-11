"""
downloader — HTTP 适配器层

⚠️ 免责声明: 本工具仅供学生下载本人已注册课程的课件。
Disclaimer: For students to download their own course materials only.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, field
from email.message import Message
import re
import math
from typing import Iterator, Protocol
from urllib.parse import unquote, urljoin, urlsplit, urlunsplit

import requests
from bs4 import BeautifulSoup

from .utils import is_login_page


class HttpSessionExpired(RuntimeError):
    """下载请求被重定向到认证页；不可把登录 HTML 写成课件。"""


class HttpDownloadError(RuntimeError):
    """响应不是可下载文件；保留稳定消息键与按需查看的技术详情。"""

    key = "downloader.invalid_response"

    def __init__(self, detail: str) -> None:
        super().__init__(self.key)
        self.detail = detail


@dataclass(frozen=True)
class HttpDownloadTarget:
    url: str
    filename: str = ""
    content_type: str = ""


_MAX_HTML_BYTES = 4 * 1024 * 1024
_MAX_RESOURCE_HOPS = 5
_HTML_PREFIX = re.compile(br"<(?:!doctype\s+html|html\b|head\b|body\b|form\b|div\b|script\b|meta\b|title\b)", re.I)


def _origin(url: str) -> tuple[str, str, int | None]:
    parsed = urlsplit(url)
    scheme = parsed.scheme.lower()
    return scheme, (parsed.hostname or "").lower(), parsed.port or {"http": 80, "https": 443}.get(scheme)


def resource_download_url(html: str, base_url: str) -> str | None:
    """仅提取 Moodle 资源容器中的同源下载目标，不跟随站点导航。"""
    soup = BeautifulSoup(html, "html.parser")
    selectors = (
        (".resourceworkaround a[href]", "href"),
        (".resourcecontent object[data], object#resourceobject[data]", "data"),
        (".resourcecontent embed[src], embed#resourceobject[src]", "src"),
        (".resourcecontent iframe[src], iframe#resourceobject[src], iframe#resourceiframe[src]", "src"),
        ('.resourcecontent param[name="src"], object#resourceobject param[name="src"]', "value"),
        (".resourcecontent a[href]", "href"),
    )
    for selector, attribute in selectors:
        for element in soup.select(selector):
            value = element.get(attribute)
            if not isinstance(value, str) or not value.strip():
                continue
            try:
                target = urljoin(base_url, value.strip())
                parsed = urlsplit(target)
                if parsed.scheme not in ("http", "https") or parsed.username or parsed.password:
                    continue
                if _origin(target) != _origin(base_url):
                    continue
            except ValueError:
                continue
            target = urlunsplit((parsed.scheme, parsed.netloc, parsed.path, parsed.query, ""))
            if target != base_url:
                return target
    return None


def _header(response: requests.Response, name: str) -> str:
    value = response.headers.get(name, "")
    return value if isinstance(value, str) else ""


def _looks_html(prefix: bytes) -> bool:
    stripped = prefix.removeprefix(b"\xef\xbb\xbf").lstrip()
    return bool(_HTML_PREFIX.match(stripped)) or (
        stripped.startswith(b"<?xml") and b"<html" in stripped.lower()
    )


def _filename(response: requests.Response) -> str:
    disposition = _header(response, "Content-Disposition")
    message = Message()
    message["Content-Disposition"] = disposition
    name = message.get_filename()
    if not isinstance(name, str) or not name:
        name = unquote(urlsplit(response.url).path).rstrip("/").rsplit("/", 1)[-1]
        if name.lower().endswith((".php", ".html", ".htm", ".aspx")) or "." not in name:
            return ""
    return name.replace("\\", "/").rsplit("/", 1)[-1].replace("\x00", "").replace("\r", "").replace("\n", "")


@dataclass
class HttpResponse:
    """统一的 HTTP 响应（不暴露 requests 内部）"""
    status_code: int
    text: str
    url: str
    headers: dict[str, str] = field(default_factory=dict)


class HttpClient(Protocol):
    """HTTP 客户端协议 — 扫描和下载都依赖此 seam"""

    def get(self, url: str, *, timeout: int = 30) -> HttpResponse:
        """普通 GET 请求，返回完整响应"""
        ...

    def get_stream(
        self, url: str, *, timeout: int = 30, chunk_size: int = 8192
    ) -> Iterator[bytes]:
        """流式 GET，用于文件下载"""
        ...


class RequestsHttpClient:
    """生产适配器 — 基于 requests.Session"""

    def __init__(self, user_agent: str = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Edge/120.0.0.0") -> None:
        self._session = requests.Session()
        self._session.headers.update({"User-Agent": user_agent})

    def set_cookies(self, cookies: dict[str, str]) -> None:
        """认证会话仅发送给 Moodle，避免域外重定向携带登录状态。"""
        for name, value in cookies.items():
            self._session.cookies.set(name, value, domain="moodle.telt.unsw.edu.au", path="/", secure=True)

    def set_cookie_records(self, cookies: list[dict[str, object]]) -> None:
        """保留浏览器会话的域、路径和有效期，同时限制为 Moodle 站点。"""
        for cookie in cookies:
            name, value = cookie.get("name"), cookie.get("value")
            domain = cookie.get("domain", "moodle.telt.unsw.edu.au")
            path = cookie.get("path", "/")
            if not isinstance(name, str) or not isinstance(value, str) or not isinstance(domain, str):
                continue
            if domain.lower().lstrip(".") != "moodle.telt.unsw.edu.au" or not isinstance(path, str) or not path.startswith("/"):
                continue
            expiration = cookie.get("expiry", cookie.get("expirationDate"))
            expires = int(expiration) if isinstance(expiration, (int, float)) and not isinstance(expiration, bool) and math.isfinite(expiration) else None
            self._session.cookies.set(
                name, value, domain=domain.lower(), path=path, secure=True,
                expires=expires, rest={"HttpOnly": bool(cookie.get("httpOnly", True))},
            )

    def get(self, url: str, *, timeout: int = 30) -> HttpResponse:
        resp = self._session.get(url, timeout=timeout)
        return HttpResponse(
            status_code=resp.status_code,
            text=resp.text,
            url=resp.url,
            headers=dict(resp.headers),
        )

    def get_stream(
        self, url: str, *, timeout: int = 30, chunk_size: int = 8192
    ) -> Iterator[bytes]:
        with self._resource_response(url, timeout, chunk_size, inspect_body=True) as (_response, prefix, chunks):
            yield from prefix
            for chunk in chunks:
                if chunk:
                    yield chunk

    def resolve_resource(self, url: str, *, timeout: int = 30) -> HttpDownloadTarget:
        """扫描时取得真实文件名；最终文件仅查看响应头，不读取下载正文。"""
        with self._resource_response(url, timeout, 8192, inspect_body=False) as (response, _prefix, _chunks):
            return HttpDownloadTarget(response.url, _filename(response), _header(response, "Content-Type").split(";", 1)[0].strip().lower())

    @contextmanager
    def _resource_response(
        self, url: str, timeout: int, chunk_size: int, *, inspect_body: bool,
    ) -> Iterator[tuple[requests.Response, list[bytes], Iterator[bytes]]]:
        current = url
        seen: set[str] = set()
        for _hop in range(_MAX_RESOURCE_HOPS + 1):
            if current in seen:
                raise HttpDownloadError("Resource page redirected in a loop")
            seen.add(current)
            next_url: str | None = None
            with self._session.get(current, stream=True, allow_redirects=True, timeout=timeout) as response:
                if response.status_code == 401 or is_login_page(response.url, ""):
                    raise HttpSessionExpired("auth.session_expired")
                try:
                    response.raise_for_status()
                except requests.HTTPError as error:
                    if response.status_code == 403:
                        body = bytearray()
                        for chunk in response.iter_content(chunk_size=8192):
                            body.extend(chunk[:_MAX_HTML_BYTES - len(body)])
                            if len(body) >= _MAX_HTML_BYTES:
                                break
                        if is_login_page(response.url, body.decode("utf-8-sig", errors="replace")):
                            raise HttpSessionExpired("auth.session_expired") from error
                    raise
                mime = _header(response, "Content-Type").split(";", 1)[0].strip().lower()
                html_header = mime in ("text/html", "application/xhtml+xml")
                resource_page = "/mod/resource/" in urlsplit(response.url).path and not mime
                chunks = iter(response.iter_content(chunk_size=chunk_size)) if inspect_body or html_header or resource_page else iter(())
                prefix: list[bytes] = []
                peek = bytearray()
                if inspect_body or html_header or resource_page:
                    while len(peek.removeprefix(b"\xef\xbb\xbf").lstrip()) < 32:
                        chunk = next(chunks, None)
                        if chunk is None:
                            break
                        if chunk:
                            prefix.append(chunk)
                            peek.extend(chunk[:max(0, 512 - len(peek))])
                        if len(peek) >= 512:
                            break
                if _looks_html(bytes(peek)) or html_header:
                    body = bytearray()
                    for chunk in prefix:
                        body.extend(chunk)
                    if len(body) > _MAX_HTML_BYTES:
                        raise HttpDownloadError("Resource HTML exceeds the allowed size")
                    for chunk in chunks:
                        body.extend(chunk)
                        if len(body) > _MAX_HTML_BYTES:
                            raise HttpDownloadError("Resource HTML exceeds the allowed size")
                    html = bytes(body).decode("utf-8-sig", errors="replace")
                    if is_login_page(response.url, html):
                        raise HttpSessionExpired("auth.session_expired")
                    next_url = resource_download_url(html, response.url)
                    if not next_url or _origin(next_url) != _origin(url):
                        raise HttpDownloadError("The resource page does not contain a same-origin file link")
                else:
                    yield response, prefix, chunks
                    return
            assert next_url is not None
            current = next_url
        raise HttpDownloadError("Resource page resolution exceeded the redirect limit")


class FakeHttpClient:
    """测试适配器 — 返回预制响应"""

    def __init__(self):
        self._responses: dict[str, HttpResponse] = {}
        self._streams: dict[str, list[bytes]] = {}
        self.request_log: list[tuple[str, str]] = []  # (method, url)

    def add_response(self, url: str, response: HttpResponse) -> None:
        """预制一个 GET 响应"""
        self._responses[url] = response

    def add_stream(self, url: str, chunks: list[bytes]) -> None:
        """预制一个流式响应"""
        self._streams[url] = chunks

    def get(self, url: str, *, timeout: int = 30) -> HttpResponse:
        self.request_log.append(("GET", url))
        # 支持 URL 前缀匹配（含 query 参数的情况）
        for key in sorted(self._responses, key=len, reverse=True):
            if url.startswith(key):
                return self._responses[key]
        # 兜底：匹配 path 部分
        for key, resp in self._responses.items():
            if key in url:
                return resp
        return HttpResponse(404, "", url)

    def get_stream(
        self, url: str, *, timeout: int = 30, chunk_size: int = 8192
    ) -> Iterator[bytes]:
        self.request_log.append(("STREAM", url))
        for key in sorted(self._streams, key=len, reverse=True):
            if url.startswith(key):
                yield from self._streams[key]
                return
        raise RuntimeError(f"FakeHttpClient: no stream registered for {url}")
