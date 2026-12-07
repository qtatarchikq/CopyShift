"""Unified seamless Fluent 2 frameless titlebar for CopyShift (PySide6 / WinUI 3)."""
from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QWidget,
)

from app.meta import APP_NAME, APP_VERSION
from app.ui.icons import svg_icon, svg_pixmap
from app.ui.theme import ThemePalette


class CustomTitleBar(QFrame):
    """Seamless frameless header merging cleanly with the left rail and floating workspace sheet."""

    theme_toggle_requested = Signal()
    help_requested = Signal()
    update_chip_clicked = Signal()
    watch_chip_clicked = Signal()
    minimize_requested = Signal()
    maximize_restore_requested = Signal()
    close_requested = Signal()

    def __init__(self, palette: ThemePalette, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("CustomTitleBar")
        self.setFixedHeight(46)
        self._palette = palette
        self._is_maximized = False
        self._close_hovered = False

        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 4, 12, 2)
        lay.setSpacing(8)

        # Left brand cluster aligned cleanly over sidebar width
        self._brand_box = QWidget()
        self._brand_box.setFixedWidth(228)
        b_lay = QHBoxLayout(self._brand_box)
        b_lay.setContentsMargins(0, 0, 0, 0)
        b_lay.setSpacing(8)

        self._logo_lbl = QLabel()
        self._logo_lbl.setFixedSize(24, 24)
        self._logo_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

        self._brand_lbl = QLabel(APP_NAME)
        self._brand_lbl.setObjectName("BrandNameLabel")
        self._brand_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

        ver_parts = APP_VERSION.split(".")
        self._ver_chip = QLabel(".".join(ver_parts[:2]) if len(ver_parts) >= 2 else APP_VERSION)
        self._ver_chip.setObjectName("VersionChip")
        self._ver_chip.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

        b_lay.addWidget(self._logo_lbl)
        b_lay.addWidget(self._brand_lbl)
        b_lay.addWidget(self._ver_chip)
        b_lay.addStretch(1)

        self._breadcrumb_lbl = QLabel("Конвертация")
        self._breadcrumb_lbl.setObjectName("TitleBreadcrumb")
        self._breadcrumb_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

        lay.addWidget(self._brand_box)
        lay.addWidget(self._breadcrumb_lbl)
        lay.addStretch(1)

        # Live status chips
        self._watch_chip = QPushButton("● Автопапка активна")
        self._watch_chip.setObjectName("TitleStatusChip")
        self._watch_chip.setCursor(Qt.CursorShape.PointingHandCursor)
        self._watch_chip.setVisible(False)
        self._watch_chip.clicked.connect(self.watch_chip_clicked.emit)

        self._update_chip = QPushButton("Обновление")
        self._update_chip.setObjectName("TitleUpdateChip")
        self._update_chip.setCursor(Qt.CursorShape.PointingHandCursor)
        self._update_chip.setVisible(False)
        self._update_chip.clicked.connect(self.update_chip_clicked.emit)

        lay.addWidget(self._watch_chip)
        lay.addWidget(self._update_chip)
        lay.addSpacing(4)

        self._help_btn = QPushButton()
        self._help_btn.setObjectName("TitleIconBtn")
        self._help_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._help_btn.setToolTip("Инструкция оператора (F1)")
        self._help_btn.clicked.connect(self.help_requested.emit)
        lay.addWidget(self._help_btn)

        self._theme_btn = QPushButton()
        self._theme_btn.setObjectName("TitleIconBtn")
        self._theme_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._theme_btn.setToolTip("Переключить светлую / тёмную тему")
        self._theme_btn.clicked.connect(self.theme_toggle_requested.emit)
        lay.addWidget(self._theme_btn)

        self._min_btn = QPushButton()
        self._min_btn.setObjectName("TitleIconBtn")
        self._min_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._min_btn.setToolTip("Свернуть")
        self._min_btn.clicked.connect(self.minimize_requested.emit)

        self._max_btn = QPushButton()
        self._max_btn.setObjectName("TitleIconBtn")
        self._max_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._max_btn.setToolTip("Развернуть / Восстановить")
        self._max_btn.clicked.connect(self.maximize_restore_requested.emit)

        self._close_btn = QPushButton()
        self._close_btn.setObjectName("TitleCloseBtn")
        self._close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._close_btn.setToolTip("Закрыть CopyShift")
        self._close_btn.clicked.connect(self.close_requested.emit)
        self._close_btn.installEventFilter(self)

        lay.addWidget(self._min_btn)
        lay.addWidget(self._max_btn)
        lay.addWidget(self._close_btn)

        self.apply_theme(palette)

    def set_sidebar_compact(self, compact: bool) -> None:
        self._brand_box.setFixedWidth(164 if compact else 228)

    def set_breadcrumb(self, text: str) -> None:
        self._breadcrumb_lbl.setText(text)

    def set_watch_active(self, active: bool, count: int = 0) -> None:
        if active:
            suffix = f" ({count})" if count > 0 else ""
            self._watch_chip.setText(f"● Автопапка{suffix}")
        self._watch_chip.setVisible(active)

    def set_update_available(self, version: str) -> None:
        if version:
            self._update_chip.setText(f"Доступна v{version}")
            self._update_chip.setVisible(True)
        else:
            self._update_chip.setVisible(False)

    def set_maximized_state(self, maximized: bool) -> None:
        self._is_maximized = bool(maximized)
        self._refresh_icons()

    def apply_theme(self, palette: ThemePalette) -> None:
        self._palette = palette
        self._logo_lbl.setPixmap(svg_pixmap("brand", color="#FFFFFF", size=24, accent=palette.accent))
        self._refresh_icons()

    def _refresh_icons(self) -> None:
        p = self._palette
        theme_icon = "sun" if p.is_dark else "moon"
        self._theme_btn.setToolTip("Включить светлую тему" if p.is_dark else "Включить тёмную тему")
        self._help_btn.setIcon(svg_icon("help", color=p.text_secondary, size=15))
        self._theme_btn.setIcon(svg_icon(theme_icon, color=p.text_secondary, size=15))
        self._min_btn.setIcon(svg_icon("minimize", color=p.text_secondary, size=13))
        self._max_btn.setIcon(svg_icon("restore" if self._is_maximized else "maximize", color=p.text_secondary, size=13))
        close_col = "#FFFFFF" if self._close_hovered else p.text_secondary
        self._close_btn.setIcon(svg_icon("close", color=close_col, size=13))

    def eventFilter(self, obj, event) -> bool:
        if obj is self._close_btn:
            if event.type() == QEvent.Type.Enter:
                self._close_hovered = True
                self._refresh_icons()
            elif event.type() == QEvent.Type.Leave:
                self._close_hovered = False
                self._refresh_icons()
        return super().eventFilter(obj, event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            child = self.childAt(event.position().toPoint())
            if not isinstance(child, QPushButton):
                win = self.window()
                if win and win.windowHandle():
                    win.windowHandle().startSystemMove()
                    event.accept()
                    return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            child = self.childAt(event.position().toPoint())
            if not isinstance(child, QPushButton):
                self.maximize_restore_requested.emit()
                event.accept()
                return
        super().mouseDoubleClickEvent(event)
