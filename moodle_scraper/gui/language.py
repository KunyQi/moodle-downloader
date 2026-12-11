"""独立的 Qt 语言状态，不改变 CLI/后台线程的全局语言。"""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from PySide6.QtCore import QObject, Property, Signal, Slot

from ..i18n import CATALOGS, resolve_language, translate
from . import catalog, runtime_catalog

for _language, _catalog in CATALOGS.items():
    _catalog.update(catalog._ZH if _language == "zh" else catalog._EN)
    _catalog.update(runtime_catalog._ZH if _language == "zh" else runtime_catalog._EN)


class LanguageController(QObject):
    """QML 通过 revision 重新计算文本绑定，模型与页面实例保持不变。"""

    languageChanged = Signal(str)
    revisionChanged = Signal()

    def __init__(self, language: str = "zh", parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._language = resolve_language(language) or "zh"
        self._revision = 0

    @Property(str, notify=languageChanged)
    def language(self) -> str:
        return self._language

    @Property(int, notify=revisionChanged)
    def revision(self) -> int:
        return self._revision

    @Slot(str)
    def setLanguage(self, language: str) -> None:
        resolved = resolve_language(language)
        if resolved and resolved != self._language:
            self._language = resolved
            self._revision += 1
            self.languageChanged.emit(resolved)
            self.revisionChanged.emit()

    @Slot(str, result=str)
    @Slot(str, "QVariantMap", result=str)
    def text(self, key: str, parameters: Mapping[str, Any] | None = None) -> str:
        return translate(key, language=self._language, **dict(parameters or {}))
