"""Reusable polished native Qt widgets and image utilities for CopyShift v2.0."""
from __future__ import annotations

from typing import Callable, List, Optional, Tuple

from PIL import Image
from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)


def pil_to_qimage(img: Image.Image) -> QImage:
    """Convert any Pillow image cleanly to a self-owned QImage (safe across GC)."""
    if img.mode == "RGBA":
        data = img.tobytes("raw", "RGBA")
        qimg = QImage(data, img.width, img.height, img.width * 4, QImage.Format.Format_RGBA8888)
        return qimg.copy()
    rgb = img if img.mode == "RGB" else img.convert("RGB")
    try:
        data = rgb.tobytes("raw", "RGB")
        qimg = QImage(data, rgb.width, rgb.height, rgb.width * 3, QImage.Format.Format_RGB888)
        return qimg.copy()
    finally:
        if rgb is not img:
            rgb.close()


def pil_to_qpixmap(img: Image.Image) -> QPixmap:
    return QPixmap.fromImage(pil_to_qimage(img))


class CollapsibleSection(QFrame):
    """Compact disclosure card with live 1-line summary pill, collapsed by default."""

    toggled = Signal(bool)

    def __init__(self, title: str, summary: str = "", expanded: bool = False, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("CollapsibleBox")
        self._title = title
        self._expanded = expanded

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self._header_btn = QPushButton()
        self._header_btn.setObjectName("CollapsibleHeader")
        self._header_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._header_btn.clicked.connect(self.toggle)

        hdr_lay = QHBoxLayout(self._header_btn)
        hdr_lay.setContentsMargins(10, 7, 10, 7)
        hdr_lay.setSpacing(6)

        self._arrow_lbl = QLabel("▾" if expanded else "▸")
        self._arrow_lbl.setFixedWidth(12)
        self._arrow_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

        self._title_lbl = QLabel(title)
        self._title_lbl.setStyleSheet("font-weight: 600; font-size: 12.5px;")
        self._title_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

        self._summary_lbl = QLabel(summary)
        self._summary_lbl.setObjectName("CollapsibleSummary")
        self._summary_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self._summary_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._summary_lbl.setMinimumWidth(0)
        self._summary_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

        hdr_lay.addWidget(self._arrow_lbl)
        hdr_lay.addWidget(self._title_lbl)
        hdr_lay.addWidget(self._summary_lbl, 1)
        self._header_btn.setMinimumHeight(34)

        self._body = QWidget()
        self._body_layout = QVBoxLayout(self._body)
        self._body_layout.setContentsMargins(10, 2, 10, 10)
        self._body_layout.setSpacing(8)
        self._body.setVisible(expanded)

        root.addWidget(self._header_btn)
        root.addWidget(self._body)

    @property
    def content_layout(self) -> QVBoxLayout:
        return self._body_layout

    def set_summary(self, text: str) -> None:
        self._summary_lbl.setText(text)

    def is_expanded(self) -> bool:
        return self._expanded

    def set_expanded(self, expanded: bool) -> None:
        self._expanded = bool(expanded)
        self._body.setVisible(self._expanded)
        self._arrow_lbl.setText("▾" if self._expanded else "▸")
        self.toggled.emit(self._expanded)

    def toggle(self) -> None:
        self.set_expanded(not self._expanded)


class SegmentedControl(QWidget):
    """Horizontal group of crisp pill-style mutually exclusive buttons."""

    changed = Signal(str)

    def __init__(self, items: List[Tuple[str, str]], initial: Optional[str] = None, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        self._buttons: dict[str, QPushButton] = {}

        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)

        for key, label in items:
            btn = QPushButton(label)
            btn.setObjectName("SegBtn")
            btn.setCheckable(True)
            btn.setMinimumWidth(0)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            btn.setMinimumHeight(30)
            btn.clicked.connect(lambda _checked, k=key: self.changed.emit(k))
            self._group.addButton(btn)
            self._buttons[key] = btn
            lay.addWidget(btn)

        if initial and initial in self._buttons:
            self._buttons[initial].setChecked(True)
        elif items:
            self._buttons[items[0][0]].setChecked(True)

    def value(self) -> str:
        for k, btn in self._buttons.items():
            if btn.isChecked():
                return k
        return next(iter(self._buttons.keys()), "")

    def set_value(self, key: str, emit: bool = False) -> None:
        btn = self._buttons.get(key)
        if btn:
            btn.setChecked(True)
            if emit:
                self.changed.emit(key)

    def set_item_enabled(self, key: str, enabled: bool) -> None:
        btn = self._buttons.get(key)
        if btn:
            btn.setEnabled(enabled)


class ToastOverlay(QFrame):
    """Floating non-blocking notification toast pinned inside the main window."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("ToastWidget")
        self.setVisible(False)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 8, 12, 8)
        lay.setSpacing(8)

        self._lbl = QLabel("")
        self._lbl.setWordWrap(True)
        self._lbl.setStyleSheet("font-size: 12.5px; font-weight: 600;")
        lay.addWidget(self._lbl)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.hide)

    def show_message(self, text: str, kind: str = "info", duration_ms: int = 3200) -> None:
        border_map = {
            "info": "#2563EB",
            "success": "#059669",
            "warning": "#D97706",
            "error": "#DC2626",
        }
        col = border_map.get(kind, "#2563EB")
        self.setStyleSheet(f"#ToastWidget {{ border: 1.5px solid {col}; border-radius: 10px; }}")
        self._lbl.setText(text)
        self.adjustSize()
        self.setMaximumWidth(min(460, max(260, self.parentWidget().width() - 48)))
        self.adjustSize()
        self.reposition()
        self.raise_()
        self.show()
        self._timer.start(duration_ms)

    def reposition(self) -> None:
        parent = self.parentWidget()
        if not parent:
            return
        x = max(16, parent.width() - self.width() - 22)
        y = max(56, parent.height() - self.height() - 20)
        self.move(x, y)
