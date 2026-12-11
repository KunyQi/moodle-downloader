"""与界面及当前语言无关的任务事件。"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class TaskEvent:
    """跨线程传递的状态数据；文案由消费者按当前语言格式化。"""

    task_id: str = ""
    course_id: str = ""
    kind: str = ""
    state: str = ""
    key: str = ""
    params: dict[str, object] = field(default_factory=dict)
    resource_url: str = ""
    name: str = ""
    path: str = ""
    completed: int = 0
    total: int = 0
    error: str = ""
