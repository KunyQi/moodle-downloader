"""
downloader — 工具函数

⚠️ 免责声明: 本工具仅供学生下载本人已注册课程的课件。
Disclaimer: For students to download their own course materials only.
"""
from __future__ import annotations

from html.parser import HTMLParser
import re
from urllib.parse import urljoin, urlsplit


def sanitize_filename(filename: str) -> str:
    """清理文件名中的非法字符，确保可安全写入磁盘"""
    name = filename.replace("File", "").strip()
    if not name:
        name = "Unnamed_Resource"
    return re.sub(r'[\\/*?:"<>|]', "_", name)


def extract_extension(url: str, default: str = ".pdf") -> str:
    """从下载 URL 中提取文件扩展名（如 .pdf、.pptx）"""
    path = url.split("?")[0]          # 去掉 query 参数
    filename = path.rstrip("/").split("/")[-1]
    if "." in filename:
        ext = filename.rsplit(".", 1)[-1].lower()
        # 跳过 PHP/HTML 等非文件类扩展名
        if ext not in {"php", "html", "htm", "asp", "aspx", "jsp"}:
            return f".{ext}"
    return default


class _LoginPageParser(HTMLParser):
    """Inspect actual form elements, ignoring lesson prose and escaped examples."""

    def __init__(self) -> None:
        super().__init__()
        self.found = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self.found:
            return
        values = {key: (value or "").casefold() for key, value in attrs}
        self.found = (
            values.get("id") == "okta-sign-in"
            or (tag == "form" and (values.get("id") == "login" or "loginform" in values.get("class", "").split()))
            or (tag == "input" and (values.get("type") == "password" or values.get("name") == "logintoken"))
        )


def is_login_page(url: str, html_text: str) -> bool:
    """Identify sign-in routes or forms without interpreting course text as auth."""
    try:
        target = urlsplit(url)
    except ValueError:
        return False
    path = target.path.casefold()
    host = (target.hostname or "").casefold()
    if (
        path in {"/login", "/login.php"} or path.startswith("/login/")
        or (path.startswith("/auth/") and path.endswith("/login.php"))
        or host == "okta.com" or host.endswith(".okta.com")
    ):
        return True
    if "<" not in html_text:
        return False
    parser = _LoginPageParser()
    parser.feed(html_text)
    return parser.found


def is_moodle_dashboard(url: str, html_text: str) -> bool:
    """Only a Moodle dashboard response can confirm a saved sign-in."""
    try:
        target = urlsplit(urljoin("https://moodle.telt.unsw.edu.au/", url))
        expected = (
            target.scheme == "https"
            and target.hostname == "moodle.telt.unsw.edu.au"
            and target.port in (None, 443)
            and target.path in ("/my", "/my/", "/my/index.php")
        )
    except ValueError:
        return False
    return expected and not is_login_page(url, html_text)
