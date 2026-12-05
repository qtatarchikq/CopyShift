"""Seamless categorized left sidebar with raised animated sliding accent indicator pill."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Optional

from PySide6.QtCore import QEasingCurve, Qt, QVariantAnimation, Signal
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
    NavItemSpec("help", "Инструкция", "help", "system"),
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
        self.setMinimumHeight(36)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(13, 5, 8, 5)
        lay.setSpacing(8)

        self._icon_lbl = QLabel()
        self._icon_lbl.setFixedSize(17, 17)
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
        self._icon_lbl.setPixmap(svg_pixmap(self.spec.icon_name, color=col, size=16, accent=palette.accent))
        text_col = palette.text if active else (palette.text_muted if self.spec.upcoming else palette.text_secondary)
        weight = "600" if active else "500"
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
    """Seamless left rail with a raised sliding Indigo accent indicator capsule."""

    page_selected = Signal(str)

    def __init__(self, palette: ThemePalette, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("NavSidebar")
        self.setFixedWidth(250)
        self._palette = palette
        self._active_id = "convert"
        self._buttons: Dict[str, _NavButton] = {}
        self._indicator_y: float = -1.0

        self._ind_anim = QVariantAnimation(self)
        self._ind_anim.setDuration(175)
        self._ind_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._ind_anim.valueChanged.connect(self._on_ind_move)

        root = QVBoxLayout(self)
        root.setContentsMargins(10, 4, 8, 12)
        root.setSpacing(2)

        work_hdr = QLabel("РАБОТА")
        work_hdr.setObjectName("NavSectionHeader")
        root.addWidget(work_hdr)

        for spec in NAV_ITEMS:
            if spec.group == "work":
                root.addWidget(self._create_btn(spec))

        root.addSpacing(12)
        soon_hdr = QLabel("В РАЗРАБОТКЕ")
        soon_hdr.setObjectName("NavSectionHeader")
        root.addWidget(soon_hdr)

        for spec in NAV_ITEMS:
            if spec.group == "upcoming":
                root.addWidget(self._create_btn(spec))

        root.addStretch(1)

        sep = QFrame()
        sep.setFrameShape(QFrame.Shape.HLine)
        sep.setFixedHeight(1)
        sep.setStyleSheet(f"background-color: {palette.hairline}; border: none;")
        self._sep = sep
        root.addWidget(sep)
        root.addSpacing(6)

        for spec in NAV_ITEMS:
            if spec.group == "system":
                root.addWidget(self._create_btn(spec))

        footer = QLabel(f"CopyShift {APP_VERSION} · Офлайн")
        footer.setObjectName("SidebarFooter")
        root.addWidget(footer)

        # Raised floating accent capsule (renders cleanly ON TOP of active white button!)
        self._indicator_pill = QFrame(self)
        self._indicator_pill.setFixedSize(3, 18)
        self._indicator_pill.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._indicator_pill.setStyleSheet(f"background-color: {palette.accent}; border-radius: 1.5px; border: none;")
        self._indicator_pill.raise_()

        self.set_active_page("convert", animate=False)

    def _create_btn(self, spec: NavItemSpec) -> _NavButton:
        btn = _NavButton(spec, self)
        btn.clicked.connect(lambda _c, pid=spec.page_id: self.page_selected.emit(pid))
        self._buttons[spec.page_id] = btn
        return btn

    def _place_pill(self, y: float) -> None:
        if y < 0:
            self._indicator_pill.setVisible(False)
            return
        self._indicator_pill.setVisible(True)
        self._indicator_pill.move(13, int(round(y)))
        self._indicator_pill.raise_()

    def _on_ind_move(self, val: object) -> None:
        self._indicator_y = float(val)  # type: ignore[arg-type]
        self._place_pill(self._indicator_y)

    def _target_indicator_y(self) -> float:
        btn = self._buttons.get(self._active_id)
        if not btn or btn.height() <= 0:
            return -1.0
        return float(btn.y()) + (btn.height() - 18.0) / 2.0

    def set_active_page(self, page_id: str, animate: bool = True) -> None:
        self._active_id = page_id
        for pid, btn in self._buttons.items():
            btn.set_active(pid == page_id, self._palette)

        target_y = self._target_indicator_y()
        if target_y < 0:
            return
        if animate and self._indicator_y >= 0:
            self._ind_anim.stop()
            self._ind_anim.setStartValue(self._indicator_y)
            self._ind_anim.setEndValue(target_y)
            self._ind_anim.start()
        else:
            self._ind_anim.stop()
            self._indicator_y = target_y
            self._place_pill(self._indicator_y)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._indicator_y = self._target_indicator_y()
        self._place_pill(self._indicator_y)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._indicator_y = self._target_indicator_y()
        self._place_pill(self._indicator_y)

    def apply_theme(self, palette: ThemePalette) -> None:
        self._palette = palette
        self._sep.setStyleSheet(f"background-color: {palette.hairline}; border: none;")
        self._indicator_pill.setStyleSheet(f"background-color: {palette.accent}; border-radius: 1.5px; border: none;")
        for pid, btn in self._buttons.items():
            btn.apply_theme(palette, pid == self._active_id)
        self._indicator_pill.raise_()

    def set_badge(self, page_id: str, text: str, green: bool = False) -> None:
        btn = self._buttons.get(page_id)
        if btn:
            btn.set_badge(text, green=green)
