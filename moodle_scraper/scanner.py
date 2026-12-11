"""
downloader — 扫描模块

⚠️ 免责声明: 本工具仅供学生下载本人已注册课程的课件。
Disclaimer: For students to download their own course materials only.
"""
from __future__ import annotations

import re
import urllib.parse
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Optional

from bs4 import BeautifulSoup

from .events import TaskEvent
from .http import HttpClient, HttpResponse, HttpSessionExpired
from .i18n import t
from .utils import is_login_page


class ScanError(Exception):
    """扫描过程相关异常"""


COURSE_NAME_PATTERNS = [
    "h1.page-header-heading",           # Moodle 4.x
    "h1",                               # 通用 fallback
    "title",                            # 极简 fallback
]


@dataclass
class Resource:
    """一个可下载的课件资源"""
    name: str
    url: str
    filename: str = ""


@dataclass
class CourseInfo:
    """仪表盘上的一门课程"""
    id: str
    name: str
    url: str


class Scanner:
    """Moodle 课程页面扫描器"""

    def __init__(self, client: HttpClient, *, request_timeout: int = 30) -> None:
        self._client = client
        self._request_timeout = request_timeout

    def fetch_course_name(self, course_id: str) -> str:
        """
        从课程主页抓取课程名称

        :returns: 课程名称字符串，解析失败时返回默认值
        """
        url = f"https://moodle.telt.unsw.edu.au/course/view.php?id={course_id}"
        try:
            resp = self._client.get(url, timeout=self._request_timeout)

            if is_login_page(resp.url, resp.text):
                raise ScanError(t("scanner.session_expired"))

            soup = BeautifulSoup(resp.text, "html.parser")

            # 1. Moodle 4.x 专用：h1.page-header-heading
            h1 = soup.select_one("h1.page-header-heading")
            if h1:
                return h1.get_text(strip=True)

            # 2. 通用 h1（通常第一个 h1 是课程名）
            h1s = soup.find_all("h1")
            if h1s:
                text = h1s[0].get_text(strip=True)
                if text and "course" not in text.lower():
                    return text

            # 3. 页面标题（去掉站点名后缀）
            title_tag = soup.find("title")
            if title_tag:
                title = title_tag.get_text(strip=True)
                # 去掉常见的 Moodle 后缀
                for sep in ["—", "–", "-", "|"]:
                    if sep in title:
                        title = title.split(sep)[0].strip()
                return title

        except Exception:
            pass

        return f"Course_{course_id}"

    def list_courses(self) -> list[CourseInfo]:
        """
        从仪表盘（/my/）抓取当前用户已注册的所有课程

        :returns: 课程列表，按名称排序；登录失效时返回空列表
        """
        try:
            resp = self._client.get(
                "https://moodle.telt.unsw.edu.au/my/", timeout=self._request_timeout
            )

            if is_login_page(resp.url, resp.text):
                return []

            soup = BeautifulSoup(resp.text, "html.parser")
            seen: set[str] = set()
            courses: list[CourseInfo] = []

            for a in soup.find_all("a", href=True):
                href = a["href"]
                if "course/view.php?id=" not in href:
                    continue

                # 提取 course_id
                raw_id = href.split("course/view.php?id=")[-1].split("&")[0].split("?")[0]
                if not raw_id.isdigit():
                    continue

                name = a.get_text(strip=True)
                if not name:
                    continue

                if raw_id not in seen:
                    seen.add(raw_id)
                    courses.append(CourseInfo(id=raw_id, name=name, url=urllib.parse.urljoin(resp.url, href)))

            courses.sort(key=lambda c: c.name.lower())
            return courses

        except Exception:
            return []

    def discover_courses(
        self,
        start_id: int,
        end_id: int,
        *,
        max_workers: int = 24,
        on_progress: Optional[callable] = None,
    ) -> list[CourseInfo]:
        """
        尝试一段 course_id 范围，返回可访问的课程列表

        :param start_id: 起始 ID（含）
        :param end_id: 结束 ID（含）
        :param max_workers: 并行线程数（默认 24）
        :param on_progress: 进度回调 (current, total, current_course_id)
        """
        from concurrent.futures import ThreadPoolExecutor, as_completed

        total = end_id - start_id + 1
        ids = list(range(start_id, end_id + 1))
        results: list[CourseInfo] = []
        done = 0

        on_progress = on_progress or (lambda c, t, i: None)
        on_progress(0, total, start_id)

        def _check_one(cid: int) -> Optional[CourseInfo]:
            """检查单个 ID 是否可访问"""
            try:
                url = f"https://moodle.telt.unsw.edu.au/course/view.php?id={cid}"
                resp = self._client.get(url, timeout=self._request_timeout)

                # 登录页或被拒绝 → 跳过
                if is_login_page(resp.url, resp.text):
                    return None
                if "Access denied" in resp.text or "not enrolled" in resp.text.lower():
                    return None
                if "error" in resp.url.lower() and "course" in resp.url.lower():
                    return None

                # 尝试提取课程名
                soup = BeautifulSoup(resp.text, "html.parser")
                name = ""

                h1 = soup.select_one("h1.page-header-heading")
                if h1:
                    name = h1.get_text(strip=True)

                if not name:
                    h1s = soup.find_all("h1")
                    if h1s:
                        name = h1s[0].get_text(strip=True)

                if not name:
                    title_tag = soup.find("title")
                    if title_tag:
                        name = title_tag.get_text(strip=True)
                        for sep in ["—", "–", "-", "|"]:
                            if sep in name:
                                name = name.split(sep)[0].strip()

                if name and "course" not in name.lower() and "error" not in name.lower():
                    return CourseInfo(id=str(cid), name=name, url=url)

                return None
            except Exception:
                return None

        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            fut_map = {pool.submit(_check_one, cid): cid for cid in ids}
            for future in as_completed(fut_map):
                cid = fut_map[future]
                done += 1
                try:
                    info = future.result()
                    if info:
                        results.append(info)
                except Exception:
                    pass
                on_progress(done, total, cid)

        results.sort(key=lambda c: c.name.lower())
        return results

    def scan_course(
        self,
        course_id: str,
        *,
        keywords: Optional[list[str]] = None,
        extensions: Optional[list[str]] = None,
        on_progress: Callable[[TaskEvent], None] | None = None,
        check_cancelled: Callable[[], None] | None = None,
        on_warning: Callable[[TaskEvent], None] | None = None,
    ) -> list[Resource]:
        """
        扫描课程主页，返回符合条件的课件列表

        :param course_id: Moodle 课程 ID
        :param keywords: 文件名关键词过滤（默认不过滤）
        :param extensions: 后缀过滤（默认不过滤）
        :param on_progress: 可选的结构化阶段进度；仅已知总量的阶段给出计数
        :param check_cancelled: 每次请求、解析和进度通知之间的取消检查
        :param on_warning: 可选的结构化子页或元数据失败通知，保留其他可用资料
        """
        keywords = keywords or []
        extensions = extensions or []
        check = check_cancelled or (lambda: None)

        def progress(stage: str, completed: int, total: int, *, url: str = "", name: str = "") -> None:
            check()
            if on_progress is not None:
                on_progress(TaskEvent(
                    kind="scan_progress", course_id=course_id, state=stage,
                    completed=completed, total=total, resource_url=url, name=name,
                    params={"indeterminate": stage == "loading"},
                ))
            check()

        def warning(event: TaskEvent) -> None:
            check()
            if on_warning is not None:
                event.course_id = course_id
                on_warning(event)
            check()

        def absolute_url(href: str, base: str) -> str:
            joined = urllib.parse.urljoin(urllib.parse.urljoin("https://moodle.telt.unsw.edu.au/", base), href)
            return urllib.parse.urldefrag(joined)[0]

        url = f"https://moodle.telt.unsw.edu.au/course/view.php?id={course_id}"
        progress("loading", 0, 0, url=url)
        resp = self._fetch(url)
        check()

        if is_login_page(resp.url, resp.text):
            raise ScanError(t("scanner.session_expired"))

        soup = BeautifulSoup(resp.text, "html.parser")

        candidates: list[tuple[Resource, str]] = []
        seen: set[str] = set()
        page_links: list[str] = []
        page_names: dict[str, str] = {}
        seen_pages: set[str] = set()

        def add_attachment(href: str, base_url: str) -> None:
            canonical = absolute_url(href, base_url)
            if "pluginfile.php" not in urllib.parse.urlsplit(canonical).path or canonical in seen:
                return
            real_name = urllib.parse.unquote(urllib.parse.urlsplit(canonical).path.rsplit("/", 1)[-1])
            if real_name and self._matches(real_name, keywords, extensions):
                clean_name = re.sub(r"\.(pdf|pptx?|docx?)$", "", real_name, flags=re.IGNORECASE)
                candidates.append((Resource(clean_name, canonical, real_name), base_url))
                seen.add(canonical)

        # Stage 1: 直接资源链接
        for a in soup.find_all("a"):
            check()
            href = a.get("href", "")
            text = a.get_text(strip=True)
            canonical = absolute_url(href, resp.url)

            if "mod/resource" in href and canonical not in seen:
                if text and text != "File":
                    candidates.append((Resource(text, canonical), resp.url))
                    seen.add(canonical)
            elif "mod/page" in href and canonical not in seen_pages:
                page_links.append(canonical)
                page_names[canonical] = text or canonical
                seen_pages.add(canonical)
            else:
                add_attachment(href, resp.url)

        # Stage 2: 钻入子页面提取嵌套 pluginfile 链接
        progress("subpages", 0, len(page_links))
        for completed, page_url in enumerate(page_links, 1):
            check()
            page_soup: BeautifulSoup | None = None
            try:
                page_resp = self._fetch(page_url)
                if is_login_page(page_resp.url, page_resp.text):
                    raise HttpSessionExpired("auth.session_expired")
                page_soup = BeautifulSoup(page_resp.text, "html.parser")
            except Exception as error:
                if self._is_auth_failure(error):
                    raise
                warning(TaskEvent(
                    kind="scan_warning", state="failed", key="scanner.subpage_failed",
                    resource_url=page_url, name=page_names[page_url], error=str(error),
                    params={"name": page_names[page_url], "url": page_url},
                ))
            check()
            if page_soup is not None:
                for tag in page_soup.find_all("a"):
                    check()
                    href = tag.get("href", "")
                    add_attachment(href, page_resp.url)
            progress("subpages", completed, len(page_links), url=absolute_url(page_url, resp.url))

        # 先取得完整资源列表，再解析文件名，元数据进度的分母保持稳定。
        resources: list[Resource] = []
        progress("metadata", 0, len(candidates))
        for completed, (candidate, base_url) in enumerate(candidates, 1):
            check()
            resources.append(self._resource(candidate.name, candidate.url, base_url, filename=candidate.filename, on_warning=warning))
            progress("metadata", completed, len(candidates), url=absolute_url(candidate.url, base_url), name=candidate.name)

        return resources

    # ─── 内部方法 ───────────────────────────────────────────

    def _fetch(self, url: str) -> HttpResponse:
        """带超时的 HTTP GET"""
        response = self._client.get(url, timeout=self._request_timeout)
        if response.status_code >= 400:
            if response.status_code == 401 or is_login_page(response.url, response.text):
                raise HttpSessionExpired("auth.session_expired")
            raise ScanError(f"HTTP {response.status_code}: {url}")
        return response

    def _resource(self, name: str, url: str, base_url: str, *, filename: str = "",
                  on_warning: Callable[[TaskEvent], None] | None = None) -> Resource:
        """可选解析真实文件名，保留资源入口 URL 作为任务选择的稳定标识。"""
        resource = Resource(name, url, filename)
        resolver = getattr(self._client, "resolve_resource", None)
        if not callable(resolver):
            return resource
        try:
            absolute_base = urllib.parse.urljoin("https://moodle.telt.unsw.edu.au/", base_url)
            target = resolver(urllib.parse.urljoin(absolute_base, url), timeout=self._request_timeout)
            resolved = self._metadata_filename(target, name)
            if resolved:
                resource.filename = resolved
        except Exception as error:
            if self._is_auth_failure(error):
                raise
            # Keep the stable resource identity; consumers can retry incomplete scans.
            if on_warning is not None:
                on_warning(TaskEvent(
                    kind="scan_warning", state="failed", key="scanner.metadata_failed",
                    resource_url=url, name=name, error=str(error), params={"name": name, "url": url},
                ))
        return resource

    @staticmethod
    def _is_auth_failure(error: Exception) -> bool:
        return isinstance(error, HttpSessionExpired) or str(getattr(error, "key", "")).startswith("auth.")

    @staticmethod
    def _metadata_filename(target: object, name: str) -> str:
        filename = str(getattr(target, "filename", "") or "")
        url = str(getattr(target, "url", "") or "")
        candidate = urllib.parse.unquote(urllib.parse.urlsplit(url).path.rsplit("/", 1)[-1])
        for value in (filename, candidate):
            suffix = PurePosixPath(value).suffix.lower()
            if re.fullmatch(r"\.[a-z0-9]{1,10}", suffix) and suffix not in {".php", ".html", ".htm", ".asp", ".aspx", ".jsp"}:
                return value
        content_type = str(getattr(target, "content_type", "") or "").split(";", 1)[0].strip().lower()
        extensions = {
            "application/pdf": ".pdf",
            "application/vnd.ms-powerpoint": ".ppt",
            "application/vnd.openxmlformats-officedocument.presentationml.presentation": ".pptx",
            "application/msword": ".doc",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
            "application/vnd.ms-excel": ".xls",
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": ".xlsx",
            "video/x-msvideo": ".avi",
            "video/avi": ".avi",
            "video/msvideo": ".avi",
            "video/mp4": ".mp4",
            "audio/mpeg": ".mp3",
            "application/zip": ".zip",
            "text/plain": ".txt",
            "text/markdown": ".md",
            "text/csv": ".csv",
            "image/png": ".png",
            "image/jpeg": ".jpg",
        }
        extension = extensions.get(content_type, "")
        return (filename or name) + extension if extension else filename

    @staticmethod
    def _matches(name: str, keywords: list[str], extensions: list[str]) -> bool:
        """检查文件名是否符合关键词或后缀条件"""
        name_lower = name.lower()
        if keywords:
            if any(k.lower() in name_lower for k in keywords):
                return True
        if extensions:
            if any(name_lower.endswith(e) for e in extensions):
                return True
        # 如果两者都为空，默认全部通过
        return not keywords and not extensions
