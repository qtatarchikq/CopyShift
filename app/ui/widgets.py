"""Custom QPainter Pro desktop controls with smooth micro-animations for CopyShift v2.0."""
from __future__ import annotations

from typing import List, Optional, Tuple

from PIL import Image
from PySide6.QtCore import (
    QEasingCurve,
    QPointF,
    QRectF,
    Qt,
    QThread,
    QTimer,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QFont,
    QImage,
    QLinearGradient,
    QMouseEvent,
    QPainter,
    QPen,
    QPixmap,
    QRadialGradient,
)
from PySide6.QtWidgets import (
    QFrame,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel,
    QLayout,
    QPushButton,
    QSizePolicy,
    QSlider,
    QVBoxLayout,
    QWidget,
)
from shiboken6 import isValid as qt_is_valid


def clear_layout(layout: QLayout) -> None:
    """Immediately detach, hide, and schedule deletion of all widgets/sublayouts (zero Qt ghosting)."""
    while layout.count():
        item = layout.takeAt(0)
        if item is None:
            continue
        w = item.widget()
        if w is not None:
            w.hide()
            w.setParent(None)
            w.deleteLater()
        else:
            sub = item.layout()
            if sub is not None:
                clear_layout(sub)


def is_thread_running(thread: Optional[QThread]) -> bool:
    """Safe check that never raises RuntimeError on an already-deleted C++ QThread."""
    return thread is not None and qt_is_valid(thread) and thread.isRunning()


def safe_stop_thread(thread: Optional[QThread], timeout_ms: int = 3000) -> None:
    """Gracefully quit and wait for a QThread on widget shutdown to prevent Qt abort crashes."""
    if thread is None or not qt_is_valid(thread):
        return
    try:
        if thread.isRunning():
            thread.quit()
            thread.wait(timeout_ms)
    except RuntimeError:
        pass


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


def apply_soft_shadow(
    widget: QWidget,
    blur: float = 18.0,
    offset_y: float = 4.0,
    color: QColor = QColor(15, 23, 42, 22),
) -> QGraphicsDropShadowEffect:
    eff = QGraphicsDropShadowEffect(widget)
    eff.setBlurRadius(blur)
    eff.setOffset(0.0, offset_y)
    eff.setColor(color)
    widget.setGraphicsEffect(eff)
    return eff


class ToggleSwitch(QWidget):
    """Smooth animated pill toggle switch (macOS / Linear / WinUI 3 craft) painted with QPainter."""

    toggled = Signal(bool)

    def __init__(
        self,
        text: str = "",
        checked: bool = False,
        accent: str = "#4F46E5",
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._checked = bool(checked)
        self._accent = QColor(accent)
        self._dark = False
        self._offset = 1.0 if self._checked else 0.0
        self._hovered = False
        self._text = text

        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumHeight(24)

        self._anim = QVariantAnimation(self)
        self._anim.setDuration(155)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.valueChanged.connect(self._on_anim_val)

        if text:
            lay = QHBoxLayout(self)
            lay.setContentsMargins(0, 1, 0, 1)
            lay.setSpacing(9)
            self._track_spacer = QWidget()
            self._track_spacer.setFixedSize(36, 20)
            self._track_spacer.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            self._lbl = QLabel(text)
            self._lbl.setStyleSheet("font-size: 12.5px; font-weight: 500;")
            self._lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            lay.addWidget(self._track_spacer)
            lay.addWidget(self._lbl, 1)
        else:
            self.setFixedSize(36, 20)
            self._lbl = None

    def set_theme(self, accent: str, dark: bool, text_color: Optional[str] = None) -> None:
        self._accent = QColor(accent)
        self._dark = dark
        if self._lbl is not None and text_color:
            self._lbl.setStyleSheet(f"color: {text_color}; font-size: 12.5px; font-weight: 500;")
        self.update()

    def isChecked(self) -> bool:
        return self._checked

    def setChecked(self, checked: bool, animate: bool = False) -> None:
        val = bool(checked)
        changed = val != self._checked
        self._checked = val
        target = 1.0 if val else 0.0
        if animate:
            self._anim.stop()
            self._anim.setStartValue(self._offset)
            self._anim.setEndValue(target)
            self._anim.start()
        else:
            self._anim.stop()
            self._offset = target
            self.update()
        if changed:
            self.toggled.emit(self._checked)

    def _on_anim_val(self, val: object) -> None:
        self._offset = float(val)  # type: ignore[arg-type]
        self.update()

    def enterEvent(self, event) -> None:
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.isEnabled():
            self.setChecked(not self._checked, animate=True)
            event.accept()
            return
        super().mousePressEvent(event)

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        tw, th = 36.0, 20.0
        ty = (self.height() - th) / 2.0
        track = QRectF(0.0, ty, tw, th)

        off_col = QColor("#2D3240" if self._dark else ("#C4CAD6" if self._hovered else "#D1D6E0"))
        on_col = self._accent
        t = self._offset
        r = int(off_col.red() + (on_col.red() - off_col.red()) * t)
        g = int(off_col.green() + (on_col.green() - off_col.green()) * t)
        b = int(off_col.blue() + (on_col.blue() - off_col.blue()) * t)
        fill = QColor(r, g, b)
        if not self.isEnabled():
            fill.setAlpha(110)

        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(fill)
        p.drawRoundedRect(track, th / 2.0, th / 2.0)

        # Crisp floating thumb with subtle shadow
        diam = 16.0
        margin = 2.0
        cx = margin + (tw - diam - margin * 2.0) * t
        cy = ty + margin

        # Soft shadow beneath thumb
        p.setBrush(QColor(15, 23, 42, 42))
        p.drawEllipse(QRectF(cx, cy + 1.0, diam, diam))

        p.setBrush(QColor("#FFFFFF"))
        p.drawEllipse(QRectF(cx, cy, diam, diam))
        p.end()


class SegmentedControl(QWidget):
    """Linear / macOS-grade sliding capsule segmented bar rendered with QPainter."""

    changed = Signal(str)

    def __init__(
        self,
        items: List[Tuple[str, str]],
        initial: Optional[str] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._items = list(items)
        self._keys = [k for k, _ in self._items]
        self._labels = [lbl for _, lbl in self._items]
        self._disabled: set[str] = set()
        self._index = 0
        if initial and initial in self._keys:
            self._index = self._keys.index(initial)
        self._pill_pos = float(self._index)
        self._hover_idx = -1
        self._dark = False
        self._accent = QColor("#4F46E5")

        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMouseTracking(True)
        self.setFixedHeight(32)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

        self._anim = QVariantAnimation(self)
        self._anim.setDuration(165)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.valueChanged.connect(self._on_anim_val)

    def set_theme(self, dark: bool, accent: str = "#4F46E5") -> None:
        self._dark = dark
        self._accent = QColor(accent)
        self.update()

    def value(self) -> str:
        return self._keys[self._index] if self._keys else ""

    def set_value(self, key: str, emit: bool = False, animate: bool = False) -> None:
        if key not in self._keys:
            return
        idx = self._keys.index(key)
        self._index = idx
        if animate:
            self._anim.stop()
            self._anim.setStartValue(self._pill_pos)
            self._anim.setEndValue(float(idx))
            self._anim.start()
        else:
            self._anim.stop()
            self._pill_pos = float(idx)
            self.update()
        if emit:
            self.changed.emit(key)

    def set_item_enabled(self, key: str, enabled: bool) -> None:
        if enabled:
            self._disabled.discard(key)
        else:
            self._disabled.add(key)
        self.update()

    def _on_anim_val(self, val: object) -> None:
        self._pill_pos = float(val)  # type: ignore[arg-type]
        self.update()

    def _idx_at(self, x: float) -> int:
        n = max(1, len(self._items))
        pad = 3.0
        seg_w = max(1.0, (self.width() - pad * 2) / n)
        idx = int((x - pad) // seg_w)
        return max(0, min(n - 1, idx))

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        self._hover_idx = self._idx_at(event.position().x())
        self.update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:
        self._hover_idx = -1
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._items:
            idx = self._idx_at(event.position().x())
            key = self._keys[idx]
            if key not in self._disabled and idx != self._index:
                self.set_value(key, emit=True, animate=True)
            event.accept()
            return
        super().mousePressEvent(event)

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        n = max(1, len(self._items))
        pad = 3.0
        w = float(self.width())
        h = float(self.height())
        seg_w = (w - pad * 2) / n

        # Recessed soft pill trough
        trough_bg = QColor("#181B24" if self._dark else "#EAECEF")
        trough_border = QColor(255, 255, 255, 16) if self._dark else QColor(15, 23, 42, 14)
        p.setPen(QPen(trough_border, 1.0))
        p.setBrush(trough_bg)
        p.drawRoundedRect(QRectF(0.5, 0.5, w - 1.0, h - 1.0), 9.0, 9.0)

        # Sliding elevated active capsule
        px = pad + self._pill_pos * seg_w
        pill = QRectF(px, pad, seg_w, h - pad * 2)
        if not self._dark:
            # Soft contact shadow under white capsule
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(15, 23, 42, 18))
            p.drawRoundedRect(pill.translated(0, 1.0), 6.5, 6.5)

        pill_bg = QColor("#2B3040" if self._dark else "#FFFFFF")
        pill_edge = QColor(255, 255, 255, 22) if self._dark else QColor(15, 23, 42, 14)
        p.setPen(QPen(pill_edge, 1.0))
        p.setBrush(pill_bg)
        p.drawRoundedRect(pill, 6.5, 6.5)

        # Labels
        for i, label in enumerate(self._labels):
            rect = QRectF(pad + i * seg_w, pad, seg_w, h - pad * 2)
            active = i == self._index
            disabled = self._keys[i] in self._disabled
            if disabled:
                col = QColor("#4B5563" if self._dark else "#9CA3AF")
            elif active:
                col = QColor("#F8FAFC" if self._dark else "#111318")
            elif i == self._hover_idx:
                col = QColor("#E2E8F0" if self._dark else "#374151")
            else:
                col = QColor("#8A93A5" if self._dark else "#64748B")

            f = QFont(self.font())
            f.setPixelSize(12)
            f.setWeight(QFont.Weight.DemiBold if active else QFont.Weight.Medium)
            p.setFont(f)
            p.setPen(col)
            p.drawText(rect, Qt.AlignmentFlag.AlignCenter, label)
        p.end()


class ModernSlider(QSlider):
    """Precision circular-knob studio slider painted cleanly with QPainter (zero boxy Qt handle)."""

    def __init__(self, orientation: Qt.Orientation = Qt.Orientation.Horizontal, parent: Optional[QWidget] = None) -> None:
        super().__init__(orientation, parent)
        self._hovered = False
        self._pressed = False
        self._dark = False
        self._accent = QColor("#4F46E5")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedHeight(22)

    def set_theme(self, dark: bool, accent: str = "#4F46E5") -> None:
        self._dark = dark
        self._accent = QColor(accent)
        self.update()

    def enterEvent(self, event) -> None:
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._pressed = True
            self._set_val_from_x(event.position().x())
            self.update()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._pressed:
            self._set_val_from_x(event.position().x())
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._pressed:
            self._pressed = False
            self.update()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def _set_val_from_x(self, x: float) -> None:
        pad = 9.0
        span = max(1.0, self.width() - pad * 2)
        ratio = max(0.0, min(1.0, (x - pad) / span))
        val = int(round(self.minimum() + ratio * (self.maximum() - self.minimum())))
        self.setValue(val)

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        pad = 9.0
        cy = self.height() / 2.0
        track_h = 4.0
        span = max(1.0, self.width() - pad * 2)
        denom = max(1, self.maximum() - self.minimum())
        ratio = (self.value() - self.minimum()) / denom
        kx = pad + ratio * span

        # Background track
        bg_col = QColor("#282D3A" if self._dark else "#DFE3EC")
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(bg_col)
        p.drawRoundedRect(QRectF(pad, cy - track_h / 2.0, span, track_h), 2.0, 2.0)

        # Active track
        p.setBrush(self._accent)
        p.drawRoundedRect(QRectF(pad, cy - track_h / 2.0, max(2.0, kx - pad), track_h), 2.0, 2.0)

        # Subtle hover/active glow halo
        r = 7.5 if (self._hovered or self._pressed) else 6.8
        if self._hovered or self._pressed:
            halo = QColor(self._accent)
            halo.setAlpha(45 if self._pressed else 28)
            p.setBrush(halo)
            p.drawEllipse(QPointF(kx, cy), r + 3.5, r + 3.5)

        # Soft shadow under white circular knob
        p.setBrush(QColor(15, 23, 42, 42))
        p.drawEllipse(QPointF(kx, cy + 1.0), r, r)

        # Pure white knob with refined ring
        p.setPen(QPen(self._accent if (self._hovered or self._pressed) else QColor("#CBD2DF" if not self._dark else "#475569"), 1.5))
        p.setBrush(QColor("#FFFFFF"))
        p.drawEllipse(QPointF(kx, cy), r, r)
        p.end()


class CollapsibleSection(QFrame):
    """Borderless Linear/Figma-style inspector disclosure separated only by a hairline divider."""

    toggled = Signal(bool)

    def __init__(self, title: str, summary: str = "", expanded: bool = False, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("InspectorSection")
        self._title = title
        self._expanded = expanded

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self._header_btn = QPushButton()
        self._header_btn.setObjectName("InspectorHeader")
        self._header_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._header_btn.clicked.connect(self.toggle)

        hdr_lay = QHBoxLayout(self._header_btn)
        hdr_lay.setContentsMargins(6, 7, 6, 7)
        hdr_lay.setSpacing(6)

        self._arrow_lbl = QLabel("▾" if expanded else "▸")
        self._arrow_lbl.setFixedWidth(12)
        self._arrow_lbl.setObjectName("CollapsibleSummary")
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
        self._body_layout.setContentsMargins(6, 4, 6, 10)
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


class FannedFormatArtwork(QWidget):
    """Bespoke 3-card fanned vector artwork (PDF / JPG / DOCX) painted with QPainter for the Drop Zone."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._dark = False
        self.setFixedSize(164, 72)

    def set_dark(self, dark: bool) -> None:
        self._dark = dark
        self.update()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        cards = [
            (-11.0, 42.0, 38.0, "PDF", "#EF4444", "#FEE2E2" if not self._dark else "#3B1B22"),
            (11.0, 122.0, 38.0, "DOC", "#4F46E5", "#E0E7FF" if not self._dark else "#1F2242"),
            (0.0, 82.0, 33.0, "JPG", "#D97706", "#FEF3C7" if not self._dark else "#382914"),
        ]
        card_bg = QColor("#222632" if self._dark else "#FFFFFF")
        card_edge = QColor(255, 255, 255, 24) if self._dark else QColor(15, 23, 42, 20)
        line_col = QColor(255, 255, 255, 24) if self._dark else QColor(15, 23, 42, 18)

        for angle, cx, cy, tag, fg_hex, pill_hex in cards:
            p.save()
            p.translate(cx, cy)
            p.rotate(angle)
            rect = QRectF(-24, -28, 48, 56)

            # Soft shadow
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(15, 23, 42, 26 if not self._dark else 70))
            p.drawRoundedRect(rect.translated(0, 3), 9, 9)

            # Card body
            p.setPen(QPen(card_edge, 1.0))
            p.setBrush(card_bg)
            p.drawRoundedRect(rect, 9, 9)

            # Format pill inside card
            pill = QRectF(-16, -18, 32, 16)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(pill_hex))
            p.drawRoundedRect(pill, 4.5, 4.5)

            f = QFont(self.font())
            f.setPixelSize(9)
            f.setWeight(QFont.Weight.Bold)
            p.setFont(f)
            p.setPen(QColor(fg_hex))
            p.drawText(pill, Qt.AlignmentFlag.AlignCenter, tag)

            # Abstract content skeleton lines
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(line_col)
            p.drawRoundedRect(QRectF(-15, 5, 30, 3.5), 1.5, 1.5)
            p.drawRoundedRect(QRectF(-15, 12, 21, 3.5), 1.5, 1.5)
            p.restore()
        p.end()


class AmbientDropZone(QFrame):
    """Elevated modern drop zone with soft radial spotlight glow and crisp animated drag state."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._dark = False
        self._drag_active = False
        self._accent = QColor("#4F46E5")
        self.setObjectName("AmbientDropZone")

    def set_theme(self, dark: bool, accent: str = "#4F46E5") -> None:
        self._dark = dark
        self._accent = QColor(accent)
        self.update()

    def set_drag_active(self, active: bool) -> None:
        self._drag_active = bool(active)
        self.update()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        r = QRectF(1.0, 1.0, self.width() - 2.0, self.height() - 2.0)

        # Base tonal fill
        base = QColor("#151821" if self._dark else "#F9FAFC")
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(base)
        p.drawRoundedRect(r, 14.0, 14.0)

        # Ambient radial spotlight glow from center-top
        grad = QRadialGradient(QPointF(r.center().x(), r.top() + r.height() * 0.36), max(r.width(), r.height()) * 0.55)
        glow = QColor(self._accent)
        glow.setAlpha(42 if self._drag_active else (18 if self._dark else 16))
        grad.setColorAt(0.0, glow)
        grad.setColorAt(1.0, QColor(0, 0, 0, 0))
        p.setBrush(grad)
        p.drawRoundedRect(r, 14.0, 14.0)

        # Subtle dashed border (becomes crisp glowing accent border when dragging files)
        if self._drag_active:
            pen = QPen(self._accent, 2.0, Qt.PenStyle.SolidLine)
        else:
            edge_col = QColor(255, 255, 255, 24) if self._dark else QColor(15, 23, 42, 26)
            pen = QPen(edge_col, 1.25, Qt.PenStyle.DashLine)
            pen.setDashPattern([5, 5])
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(r, 14.0, 14.0)
        p.end()


class ToastOverlay(QFrame):
    """High-contrast Sonner/Linear-style floating pill toast pinned at bottom-right."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("ToastWidget")
        self.setVisible(False)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 9, 16, 9)
        lay.setSpacing(9)

        self._dot = QLabel("●")
        self._dot.setStyleSheet("font-size: 10px; color: #6366F1;")

        self._lbl = QLabel("")
        self._lbl.setWordWrap(True)
        self._lbl.setStyleSheet("font-size: 12.5px; font-weight: 500; color: #F8FAFC;")
        lay.addWidget(self._dot)
        lay.addWidget(self._lbl)

        apply_soft_shadow(self, blur=24.0, offset_y=6.0, color=QColor(15, 23, 42, 70))

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.hide)

    def show_message(self, text: str, kind: str = "info", duration_ms: int = 3200) -> None:
        dot_map = {
            "info": "#818CF8",
            "success": "#34D399",
            "warning": "#FBBF24",
            "error": "#F87171",
        }
        self._dot.setStyleSheet(f"font-size: 10px; color: {dot_map.get(kind, '#818CF8')};")
        self._lbl.setText(text)
        self.adjustSize()
        parent = self.parentWidget()
        if parent is not None:
            self.setMaximumWidth(min(460, max(260, parent.width() - 48)))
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
