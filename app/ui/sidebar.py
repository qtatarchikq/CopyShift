"""Declarative left navigation sidebar with active workspaces and future roadmap categories."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from app.meta import APP_VERSION
from app.ui.icons import svg_pixmap
from app.ui.theme import ThemePalette


@dataclass(frozen=True)
class NavItemSpec:
    page_id: str
    title: str
    icon_name: str
    group: str  # "work" | "upcoming" | "system"
    upcoming: bool = False


NAV_ITEMS: List[NavItemSpec] = [
    NavItemSpec("convert", "Конвертация", "convert", "work"),
    NavItemSpec("id_photo", "Фото на документы", "id_photo", "work"),
    NavItemSpec("watch", "Автопапка", "watch", "work"),
    NavItemSpec("history", "История заказов", "history", "work"),
    NavItemSpec("pdf_tools", "PDF-инструменты", "pdf_tools", "upcoming", upcoming=True),
    NavItemSpec("ai_tools", "ИИ-обработка", "ai_tools", "upcoming", upcoming=True),
    NavItemSpec("print_layouts", "Макеты печати", "print_layout", "upcoming", upcoming=True),
    NavItemSpec("settings", "Настройки", "settings", "system"),
]


class _NavButton(QPushButton):
    def __init__(self, spec: NavItemSpec, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.spec = spec
        self.setObjectName("NavItemBtn")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setProperty("active", "false")
        self.setProperty("upcoming", "true" if spec.upcoming else "false")
        self.setMinimumHeight(38)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(9, 6, 8, 6)
        lay.setSpacing(8)

        self._icon_lbl = QLabel()
        self._icon_lbl.setFixedSize(18, 18)
        self._icon_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

        self._text_lbl = QLabel(spec.title)
        self._text_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

        self._badge_lbl = QLabel()
        self._badge_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._badge_lbl.setVisible(False)
        if spec.upcoming:
            self._badge_lbl.setObjectName("NavSoonBadge")
            self._badge_lbl.setText("Скоро")
            self._badge_lbl.setVisible(True)
        else:
            self._badge_lbl.setObjectName("NavBadge")

        lay.addWidget(self._icon_lbl)
        lay.addWidget(self._text_lbl, 1)
        lay.addWidget(self._badge_lbl)

    def set_active(self, active: bool, palette: ThemePalette) -> None:
        self.setProperty("active", "true" if active else "false")
        self.style().unpolish(self)
        self.style().polish(self)
        self.apply_theme(palette, active)

    def apply_theme(self, palette: ThemePalette, active: bool) -> None:
        if active:
            col = palette.accent if not self.spec.upcoming else palette.text
        else:
            col = palette.text_muted if self.spec.upcoming else palette.text_secondary
        self._icon_lbl.setPixmap(svg_pixmap(self.spec.icon_name, color=col, size=17, accent=palette.accent))
        text_col = palette.accent_text if (active and not self.spec.upcoming) else (
            palette.text if active else (palette.text_muted if self.spec.upcoming else palette.text_secondary)
        )
        weight = "700" if active else ("500" if self.spec.upcoming else "600")
        self._text_lbl.setStyleSheet(f"color: {text_col}; font-weight: {weight}; font-size: 13px;")

    def set_badge(self, text: str, green: bool = False) -> None:
        if self.spec.upcoming:
            return
        if not text:
            self._badge_lbl.setVisible(False)
            return
        self._badge_lbl.setObjectName("NavBadgeGreen" if green else "NavBadge")
        self._badge_lbl.style().unpolish(self._badge_lbl)
        self._badge_lbl.style().polish(self._badge_lbl)
        self._badge_lbl.setText(text)
        self._badge_lbl.setVisible(True)


class NavigationSidebar(QFrame):
    """Fixed-width categorized sidebar rail for CopyShift v2.0."""

    page_selected = Signal(str)

    def __init__(self, palette: ThemePalette, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("NavSidebar")
        self.setFixedWidth(244)
        self._palette = palette
        self._active_id = "convert"
        self._buttons: Dict[str, _NavButton] = {}

        root = QVBoxLayout(self)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(3)

        work_hdr = QLabel("РАБОТА")
        work_hdr.setObjectName("NavSectionHeader")
        root.addWidget(work_hdr)

        for spec in NAV_ITEMS:
            if spec.group == "work":
                btn = self._create_btn(spec)
                root.addWidget(btn)

        root.addSpacing(10)
        soon_hdr = QLabel("СКОРО В COPYSHIFT")
        soon_hdr.setObjectName("NavSectionHeader")
        root.addWidget(soon_hdr)

        for spec in NAV_ITEMS:
            if spec.group == "upcoming":
                btn = self._create_btn(spec)
                root.addWidget(btn)

        root.addStretch(1)

        sep = QFrame()
        sep.setFrameShape(QFrame.Shape.HLine)
        sep.setFixedHeight(1)
        sep.setStyleSheet(f"background-color: {palette.sidebar_border}; border: none;")
        self._sep = sep
        root.addWidget(sep)
        root.addSpacing(6)

        for spec in NAV_ITEMS:
            if spec.group == "system":
                btn = self._create_btn(spec)
                root.addWidget(btn)

        footer = QLabel(f"CopyShift v{APP_VERSION} · Офлайн")
        footer.setObjectName("SidebarFooter")
        root.addWidget(footer)

        self.set_active_page("convert")

    def _create_btn(self, spec: NavItemSpec) -> _NavButton:
        btn = _NavButton(spec, self)
        btn.clicked.connect(lambda _c, pid=spec.page_id: self.page_selected.emit(pid))
        self._buttons[spec.page_id] = btn
        return btn

    def set_active_page(self, page_id: str) -> None:
        self._active_id = page_id
        for pid, btn in self._buttons.items():
            btn.set_active(pid == page_id, self._palette)

    def apply_theme(self, palette: ThemePalette) -> None:
        self._palette = palette
        self._sep.setStyleSheet(f"background-color: {palette.sidebar_border}; border: none;")
        for pid, btn in self._buttons.items():
            btn.apply_theme(palette, pid == self._active_id)

    def set_badge(self, page_id: str, text: str, green: bool = False) -> None:
        btn = self._buttons.get(page_id)
        if btn:
            btn.set_badge(text, green=green)
