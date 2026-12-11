"""明确标记的离线演示，仅由 --demo / 截图工具启用。"""
from __future__ import annotations

from dataclasses import asdict
from io import BytesIO
from pathlib import Path
from threading import Event

from pypdf import PdfWriter

from ..application import ApplicationService, TaskSnapshot
from ..config import AppConfig
from ..http import FakeHttpClient, HttpResponse
from ..events import TaskEvent
from ..scanner import CourseInfo
from .controller import DesktopController


def demo_service(config: AppConfig, directory: Path) -> ApplicationService:
    client = FakeHttpClient()
    writer = PdfWriter()
    writer.add_blank_page(width=612, height=792)
    document = BytesIO()
    writer.write(document)
    pdf_bytes = document.getvalue()
    root = "https://moodle.telt.unsw.edu.au/"
    course_data = [
        ("95383", "PHYS1231 · Higher Physics 1B"),
        ("98120", "COMP1511 · Programming Fundamentals"),
        ("95421", "MATH1231 · Mathematics 1B"),
        ("95842", "ARTS1630 · Introductory Japanese"),
    ]
    dashboard = "".join(f'<a href="{root}course/view.php?id={cid}">{name}</a>' for cid, name in course_data)
    client.add_response(root + "my/", HttpResponse(200, dashboard, root + "my/"))
    for cid, name in course_data:
        html = f'<h1 class="page-header-heading">{name}</h1>'
        for week in range(1, 5):
            url = root + f"mod/resource/view.php?id={cid}{week}"
            html += f'<a href="{url}">Week {week:02d} Lecture Notes.pdf</a>'
            client.add_stream(url, [pdf_bytes])
        client.add_response(root + f"course/view.php?id={cid}", HttpResponse(200, html, root + f"course/view.php?id={cid}"))
    return ApplicationService(config, directory, client=client)


def seed_demo(controller: DesktopController, page: str = "courses") -> None:
    """演示数据只写入专用临时目录，不访问用户课件或网络。"""
    controller._demo = True
    service = controller.service
    courses = service.list_courses()
    controller._after_auth(courses)
    for course in courses[:2]:
        controller.toggleCourse(course.id, True)
    if page == "welcome":
        controller.setPage("home")
        controller._set_connection("offline")
        controller.dismissNotice()
    elif page == "scanning":
        controller._page = "courses"
        controller._phase = 1
        for index, row in enumerate(controller._course_rows):
            row["scanState"] = "scanning" if index == 0 else "queued" if row["selected"] else "unscanned"
        controller.coursesChanged.emit()
        controller._on_event(TaskEvent(kind="scan_progress", state="metadata", name=courses[0].name, completed=2, total=4, params={"course_index": 1, "course_total": 2, "resource_name": "Week 03 Lecture Notes.pdf"}))
        controller.phaseChanged.emit()
    elif page in ("preview", "tasks"):
        scans = service.scan_courses(courses[:2], Event())
        controller._scan_progress["active"] = False
        controller.scanProgressChanged.emit()
        controller._after_scan(scans)
        if page == "tasks":
            for index, scan in enumerate(scans):
                snapshot = TaskSnapshot("demo-" + scan.course.id, scan.course.id, scan.course.name, scan.save_dir, "queued", total=4)
                controller._on_event(TaskEvent(kind="task", params={"snapshot": asdict(snapshot)}))
            for index in range(len(scans)):
                controller._task_rows[index].update(state="downloading" if index == 0 else "queued", completed=2 if index == 0 else 0, total=4, new=2 if index == 0 else 0, currentFile="Week 03 Lecture Notes.pdf" if index == 0 else "", fileState="retrying" if index == 0 else "queued", attempt=2 if index == 0 else 0, maxAttempts=3)
            controller._page = "tasks"
            controller._phase = 3
            controller.phaseChanged.emit()
            controller.tasksChanged.emit()
    elif page in ("library", "agent"):
        library = controller.store.directory / "demo-library"
        for course in courses[:2]:
            course_dir = library / course.name.split(" · ")[0]
            course_dir.mkdir(parents=True, exist_ok=True)
            for week in range(1, 4):
                (course_dir / f"Week {week:02d} Lecture Notes.md").write_text(f"# Week {week}\n\nOffline demonstration material.\n", encoding="utf-8")
        controller.store.config.save_dir = str(library)
        controller.library.configure(str(library))
        controller.library.refresh()
        controller._reload_library()
        controller.settingsChanged.emit()
        controller._page = "settings" if page == "agent" else page
    else:
        controller._page = page
    controller.stateChanged.emit()
