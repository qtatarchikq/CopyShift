"""Custom QPainter Pro desktop controls with smooth micro-animations for CopyShift v2.0."""
from __future__ import annotations

from typing import Any, Callable, List, Optional, Sequence, Tuple

from PIL import Image
from PySide6.QtCore import (
    QEasingCurve,
    QEvent,
    QPointF,
    QRectF,
    QSize,
    Qt,
    QThread,
    QTimer,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QImage,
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

from app.ui.icons import svg_pixmap
from app.ui.ui_constants import ACCENT_BLUE


class ElidedLabel(QLabel):
    """QLabel that shortens long text with '…' instead of clipping it, with full text in tooltip."""

    def __init__(self, text: str = "", parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._full_text = text
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._apply_elide()

    def setText(self, text: str) -> None:
        self._full_text = text
        self._apply_elide()

    def fullText(self) -> str:
        return self._full_text

    def _apply_elide(self) -> None:
        self.setToolTip(self._full_text)
        width = self.width()
        if width <= 0:
            super().setText(self._full_text)
            return
        elided = self.fontMetrics().elidedText(self._full_text, Qt.TextElideMode.ElideRight, max(0, width - 2))
        super().setText(elided)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._apply_elide()

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange):
            self._apply_elide()


class ElidedButton(QPushButton):
    """QPushButton that shortens its label with '…' instead of clipping it, with full text in tooltip."""

    def __init__(self, text: str = "", parent: Optional[QWidget] = None) -> None:
        super().__init__(text, parent)
        self._full_text = text
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.setToolTip(text)
        self._apply_elide()

    def setText(self, text: str) -> None:
        self._full_text = text
        self.setToolTip(text)
        self._apply_elide()

    def _apply_elide(self) -> None:
        width = self.width()
        if width <= 0:
            super().setText(self._full_text)
            return
        avail = max(0, width - 20)
        fm = self.fontMetrics()
        elided = "\n".join(fm.elidedText(line, Qt.TextElideMode.ElideRight, avail) for line in self._full_text.split("\n"))
        if super().text() != elided:
            super().setText(elided)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._apply_elide()

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange):
            self._apply_elide()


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


def start_worker_thread(
    owner: QWidget,
    worker: Any,
    terminal_signals: Sequence[Any],
    *,
    on_thread_finished: Optional[Callable[[QThread], None]] = None,
) -> QThread:
    """Start a worker QObject in its own QThread with the standard lifecycle wiring.

    `terminal_signals` are the worker signals that end the job (`finished`, `failed`,
    `cancelled`): each one quits the thread and schedules the worker for deletion.
    Connect domain handlers before calling this so they run before the quit; clear the
    page's thread/worker references from `on_thread_finished`.
    """
    thread = QThread(owner)
    worker.moveToThread(thread)
    thread.started.connect(worker.run)
    for sig in terminal_signals:
        sig.connect(thread.quit)
        sig.connect(worker.deleteLater)
    if on_thread_finished is not None:
        thread.finished.connect(lambda t=thread: on_thread_finished(t))
    thread.finished.connect(thread.deleteLater)
    thread.start()
    return thread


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
    """Authentic Windows 11 WinUI 3 ToggleSwitch (outlined OFF / Fluent Blue ON) painted with QPainter."""

    toggled = Signal(bool)

    def __init__(
        self,
        text: str = "",
        checked: bool = False,
        accent: str = ACCENT_BLUE,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._checked = bool(checked)
        self._accent = QColor(accent)
        self._dark = False
        self._offset = 1.0 if self._checked else 0.0
        self._hovered = False
        self._pressed = False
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
            lay.setSpacing(10)
            self._track_spacer = QWidget()
            self._track_spacer.setFixedSize(40, 20)
            self._track_spacer.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            self._lbl = QLabel(text)
            self._lbl.setStyleSheet("font-size: 12.5px; font-weight: 500;")
            self._lbl.setWordWrap(True)
            self._lbl.setMinimumWidth(0)
            self._lbl.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
            self._lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            lay.addWidget(self._track_spacer, 0, Qt.AlignmentFlag.AlignVCenter)
            lay.addWidget(self._lbl, 1)
        else:
            self.setFixedSize(40, 20)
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

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.EnabledChange:
            en = self.isEnabled()
            self.setCursor(Qt.CursorShape.PointingHandCursor if en else Qt.CursorShape.ArrowCursor)
            if not en:
                self._hovered = False
                self._pressed = False
            self.update()

    def enterEvent(self, event) -> None:
        if self.isEnabled():
            self._hovered = True
            self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.isEnabled():
            self._pressed = True
            self.update()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._pressed:
            self._pressed = False
            if event.button() == Qt.MouseButton.LeftButton and self.isEnabled() and self.rect().contains(event.position().toPoint()):
                self.setChecked(not self._checked, animate=True)
            else:
                self.update()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        tw, th = 40.0, 20.0
        ty = (self.height() - th) / 2.0
        track = QRectF(0.75, ty + 0.75, tw - 1.5, th - 1.5)
        t = self._offset

        # WinUI 3 track: outlined hollow capsule when OFF, solid Fluent Blue when ON
        off_fill = QColor(255, 255, 255, 16 if self._hovered else 8) if self._dark else QColor(0, 0, 0, 14 if self._hovered else 6)
        on_fill = QColor(self._accent)
        if self._hovered and t > 0.5:
            on_fill = on_fill.lighter(108) if not self._dark else on_fill.darker(106)

        # Interpolate fill from off_fill to on_fill
        r = int(off_fill.red() + (on_fill.red() - off_fill.red()) * t)
        g = int(off_fill.green() + (on_fill.green() - off_fill.green()) * t)
        b = int(off_fill.blue() + (on_fill.blue() - off_fill.blue()) * t)
        a = int(off_fill.alpha() + (255 - off_fill.alpha()) * t)
        fill = QColor(r, g, b, a if self.isEnabled() else int(a * 0.45))

        off_border = QColor("#9D9D9D" if self._dark else "#7A7A7A")
        br = int(off_border.red() + (on_fill.red() - off_border.red()) * t)
        bg_c = int(off_border.green() + (on_fill.green() - off_border.green()) * t)
        bb = int(off_border.blue() + (on_fill.blue() - off_border.blue()) * t)
        border_col = QColor(br, bg_c, bb, 255 if self.isEnabled() else 100)

        p.setPen(QPen(border_col, 1.25))
        p.setBrush(fill)
        p.drawRoundedRect(track, (th - 1.5) / 2.0, (th - 1.5) / 2.0)

        # WinUI 3 thumb: expands subtly on hover & stretches horizontally on press
        diam = 14.0 if (self._hovered or self._pressed) else 12.0
        thumb_w = diam + (3.0 if self._pressed else 0.0)
        pad_x = 4.0 if diam <= 12.0 else 3.0
        travel = max(1.0, tw - thumb_w - pad_x * 2.0)
        tx = pad_x + travel * t
        cy = ty + (th - diam) / 2.0

        off_thumb = QColor("#CECECE" if self._dark else "#5C5C5C")
        on_thumb = QColor("#000000" if self._dark else "#FFFFFF")
        tr = int(off_thumb.red() + (on_thumb.red() - off_thumb.red()) * t)
        tg = int(off_thumb.green() + (on_thumb.green() - off_thumb.green()) * t)
        tb = int(off_thumb.blue() + (on_thumb.blue() - off_thumb.blue()) * t)

        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(tr, tg, tb, 255 if self.isEnabled() else 120))
        p.drawRoundedRect(QRectF(tx, cy, thumb_w, diam), diam / 2.0, diam / 2.0)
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
        self._accent = QColor(ACCENT_BLUE)

        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMouseTracking(True)
        self.setFixedHeight(32)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

        self._anim = QVariantAnimation(self)
        self._anim.setDuration(165)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.valueChanged.connect(self._on_anim_val)

    def _compute_natural_width(self) -> int:
        n = max(1, len(self._labels))
        f = QFont(self.font())
        f.setPixelSize(12)
        f.setWeight(QFont.Weight.DemiBold)
        fm = QFontMetrics(f)
        max_lbl_w = max((fm.horizontalAdvance(lbl) for lbl in self._labels), default=36)
        seg_w = max(44, max_lbl_w + 20)
        return int(seg_w * n + 8)

    def minimumSizeHint(self) -> QSize:
        return QSize(min(self._compute_natural_width(), 150), 32)

    def sizeHint(self) -> QSize:
        return QSize(self._compute_natural_width() + 16, 32)

    def set_theme(self, dark: bool, accent: str = ACCENT_BLUE) -> None:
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
        idx = self._idx_at(event.position().x())
        self._hover_idx = idx
        is_dis = (0 <= idx < len(self._keys)) and (self._keys[idx] in self._disabled)
        self.setCursor(Qt.CursorShape.ArrowCursor if is_dis else Qt.CursorShape.PointingHandCursor)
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

        # WinUI 3 recessed segmented trough
        trough_bg = QColor("#1D1E20" if self._dark else "#EAECEE")
        trough_border = QColor(255, 255, 255, 16) if self._dark else QColor(0, 0, 0, 14)
        p.setPen(QPen(trough_border, 1.0))
        p.setBrush(trough_bg)
        p.drawRoundedRect(QRectF(0.5, 0.5, w - 1.0, h - 1.0), 7.0, 7.0)

        # Sliding elevated active WinUI 3 tab card
        px = pad + self._pill_pos * seg_w
        pill = QRectF(px, pad, seg_w, h - pad * 2)
        if not self._dark:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(0, 0, 0, 16))
            p.drawRoundedRect(pill.translated(0, 1.0), 5.0, 5.0)

        pill_bg = QColor("#323336" if self._dark else "#FFFFFF")
        pill_edge = QColor(255, 255, 255, 26) if self._dark else QColor(0, 0, 0, 14)
        p.setPen(QPen(pill_edge, 1.0))
        p.setBrush(pill_bg)
        p.drawRoundedRect(pill, 5.0, 5.0)

        # Signature subtle Fluent Blue bottom accent indicator pill inside active segment
        bar_w = min(22.0, max(12.0, seg_w * 0.28))
        bar_rect = QRectF(pill.center().x() - bar_w / 2.0, pill.bottom() - 2.6, bar_w, 2.2)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(self._accent)
        p.drawRoundedRect(bar_rect, 1.1, 1.1)

        # Labels
        for i, label in enumerate(self._labels):
            rect = QRectF(pad + i * seg_w, pad - 0.5, seg_w, h - pad * 2 - 1.0)
            active = i == self._index
            disabled = self._keys[i] in self._disabled
            if disabled:
                col = QColor("#5A5A5A" if self._dark else "#9A9A9A")
            elif active:
                col = QColor("#FFFFFF" if self._dark else "#1A1A1A")
            elif i == self._hover_idx:
                col = QColor("#E4E4E4" if self._dark else "#333333")
            else:
                col = QColor("#A0A0A0" if self._dark else "#5C5C5C")

            f = QFont(self.font())
            f.setPixelSize(12)
            f.setWeight(QFont.Weight.DemiBold if active else QFont.Weight.Medium)
            p.setFont(f)
            p.setPen(col)
            p.drawText(rect, Qt.AlignmentFlag.AlignCenter, label)
        p.end()


class ModernSlider(QSlider):
    """Authentic Windows 11 WinUI 3 Slider with concentric Fluent Blue bullseye thumb."""

    def __init__(self, orientation: Qt.Orientation = Qt.Orientation.Horizontal, parent: Optional[QWidget] = None) -> None:
        super().__init__(orientation, parent)
        self._hovered = False
        self._pressed = False
        self._dark = False
        self._accent = QColor(ACCENT_BLUE)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedHeight(24)

    def set_theme(self, dark: bool, accent: str = ACCENT_BLUE) -> None:
        self._dark = dark
        self._accent = QColor(accent)
        self.update()

    def enterEvent(self, event) -> None:
        if self.isEnabled():
            self._hovered = True
            self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.isEnabled():
            self._pressed = True
            self._set_val_from_x(event.position().x())
            self.update()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._pressed and self.isEnabled():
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
        pad = 10.0
        span = max(1.0, self.width() - pad * 2)
        ratio = max(0.0, min(1.0, (x - pad) / span))
        val = int(round(self.minimum() + ratio * (self.maximum() - self.minimum())))
        self.setValue(val)

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        pad = 10.0
        cy = self.height() / 2.0
        track_h = 4.0
        span = max(1.0, self.width() - pad * 2)
        denom = max(1, self.maximum() - self.minimum())
        ratio = (self.value() - self.minimum()) / denom
        kx = pad + ratio * span

        # Background track (WinUI 3 ControlStrongFill)
        bg_col = QColor("#555555" if self._dark else "#C6C9CE")
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(bg_col)
        p.drawRoundedRect(QRectF(pad, cy - track_h / 2.0, span, track_h), 2.0, 2.0)

        # Active Fluent Blue track
        p.setBrush(self._accent)
        p.drawRoundedRect(QRectF(pad, cy - track_h / 2.0, max(2.0, kx - pad), track_h), 2.0, 2.0)

        # Signature WinUI 3 concentric bullseye thumb
        outer_r = 9.0
        # Soft contact shadow under outer ring
        p.setBrush(QColor(0, 0, 0, 36))
        p.drawEllipse(QPointF(kx, cy + 1.0), outer_r, outer_r)

        outer_fill = QColor("#454545" if self._dark else "#FFFFFF")
        outer_ring = QColor(255, 255, 255, 30) if self._dark else QColor(0, 0, 0, 36)
        p.setPen(QPen(outer_ring, 1.0))
        p.setBrush(outer_fill)
        p.drawEllipse(QPointF(kx, cy), outer_r, outer_r)

        # Inner Fluent Blue dot expands on hover and shrinks slightly on press
        inner_r = 3.8 if self._pressed else (5.8 if self._hovered else 4.8)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(self._accent)
        p.drawEllipse(QPointF(kx, cy), inner_r, inner_r)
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

        self._arrow_lbl = QLabel()
        self._arrow_lbl.setFixedSize(14, 14)
        self._arrow_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._arrow_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._chevron_color = "#717680"
        self._refresh_chevron()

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
        self._summary_text = summary
        self._title_text = title
        self._header_btn.setToolTip(f"{title} — {summary}" if summary else title)

    @property
    def content_layout(self) -> QVBoxLayout:
        return self._body_layout

    def set_summary(self, text: str) -> None:
        self._summary_text = text
        self._header_btn.setToolTip(f"{self._title_text} — {text}" if text else self._title_text)
        self._update_elided()

    def _update_elided(self) -> None:
        available = self._header_btn.width() - 12 - 14 - 3 * 6 - 6
        if available <= 0:
            return
        fm_title = self._title_lbl.fontMetrics()
        title_w = fm_title.horizontalAdvance(self._title_text)
        if title_w > int(available * 0.6):
            title_w = int(available * 0.6)
        elided_title = fm_title.elidedText(self._title_text, Qt.TextElideMode.ElideRight, max(0, title_w))
        self._title_lbl.setText(elided_title)
        summary_avail = available - fm_title.horizontalAdvance(elided_title) - 6
        if summary_avail < 24 or not self._summary_text:
            self._summary_lbl.setText("")
            return
        fm_sum = self._summary_lbl.fontMetrics()
        self._summary_lbl.setText(fm_sum.elidedText(self._summary_text, Qt.TextElideMode.ElideRight, summary_avail))

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._update_elided()

    def is_expanded(self) -> bool:
        return self._expanded

    def _refresh_chevron(self) -> None:
        ico = "chevron_down" if self._expanded else "chevron_right"
        self._arrow_lbl.setPixmap(svg_pixmap(ico, color=self._chevron_color, size=12))

    def set_theme_color(self, color: str) -> None:
        self._chevron_color = color
        self._refresh_chevron()

    def set_expanded(self, expanded: bool) -> None:
        self._expanded = bool(expanded)
        self._body.setVisible(self._expanded)
        self._refresh_chevron()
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
            (-11.0, 42.0, 38.0, "PDF", "#C42B1C" if not self._dark else "#FF99A4", "#FDE7E9" if not self._dark else "#442726"),
            (11.0, 122.0, 38.0, "DOC", "#0067C0" if not self._dark else "#60CDFF", "#E8F3FC" if not self._dark else "#183249"),
            (0.0, 82.0, 33.0, "JPG", "#9D5D00" if not self._dark else "#FCE100", "#FFF4CE" if not self._dark else "#433519"),
        ]
        card_bg = QColor("#2D2D30" if self._dark else "#FFFFFF")
        card_edge = QColor(255, 255, 255, 26) if self._dark else QColor(0, 0, 0, 22)
        line_col = QColor(255, 255, 255, 26) if self._dark else QColor(0, 0, 0, 18)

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
        self._accent = QColor(ACCENT_BLUE)
        self.setObjectName("AmbientDropZone")

    def set_theme(self, dark: bool, accent: str = ACCENT_BLUE) -> None:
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

        # WinUI 3 subtle surface fill
        base = QColor("#252629" if self._dark else "#F6F8FB")
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(base)
        p.drawRoundedRect(r, 10.0, 10.0)

        # Ambient Fluent Blue radial spotlight glow
        grad = QRadialGradient(QPointF(r.center().x(), r.top() + r.height() * 0.36), max(r.width(), r.height()) * 0.55)
        glow = QColor(self._accent)
        glow.setAlpha(44 if self._drag_active else (18 if self._dark else 16))
        grad.setColorAt(0.0, glow)
        grad.setColorAt(1.0, QColor(0, 0, 0, 0))
        p.setBrush(grad)
        p.drawRoundedRect(r, 10.0, 10.0)

        # Crisp WinUI 3 dashed border (turns solid Fluent Blue on drag)
        if self._drag_active:
            pen = QPen(self._accent, 2.0, Qt.PenStyle.SolidLine)
        else:
            edge_col = QColor(255, 255, 255, 26) if self._dark else QColor(0, 0, 0, 26)
            pen = QPen(edge_col, 1.25, Qt.PenStyle.DashLine)
            pen.setDashPattern([5, 5])
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(r, 10.0, 10.0)
        p.end()


class ToastOverlay(QFrame):
    """Windows 11 WinUI 3 InfoBar-styled floating toast pinned at bottom-right."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("ToastWidget")
        self.setVisible(False)
        self._dark = False

        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 9, 14, 9)
        lay.setSpacing(10)

        self._badge = QLabel("i")
        self._badge.setFixedSize(20, 20)
        self._badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._badge.setStyleSheet("border-radius: 10px; font-size: 11px; font-weight: 700; background: #0067C0; color: #FFFFFF;")

        self._lbl = QLabel("")
        self._lbl.setWordWrap(True)
        self._lbl.setStyleSheet("font-size: 12.5px; font-weight: 500; color: #1A1A1A;")
        lay.addWidget(self._badge)
        lay.addWidget(self._lbl)

        apply_soft_shadow(self, blur=24.0, offset_y=6.0, color=QColor(0, 0, 0, 50))

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.hide)

    def apply_theme(self, dark: bool) -> None:
        self._dark = bool(dark)
        fg = "#FFFFFF" if self._dark else "#1A1A1A"
        self._lbl.setStyleSheet(f"font-size: 12.5px; font-weight: 500; color: {fg};")

    def show_message(self, text: str, kind: str = "info", duration_ms: int = 3200) -> None:
        if self._dark:
            meta = {
                "info": ("i", "#60CDFF", "#000000"),
                "success": ("✓", "#6CCB5F", "#000000"),
                "warning": ("!", "#FCE100", "#000000"),
                "error": ("✕", "#FF99A4", "#000000"),
            }
        else:
            meta = {
                "info": ("i", "#0067C0", "#FFFFFF"),
                "success": ("✓", "#0F7B0F", "#FFFFFF"),
                "warning": ("!", "#9D5D00", "#FFFFFF"),
                "error": ("✕", "#C42B1C", "#FFFFFF"),
            }
        glyph, bg, fg = meta.get(kind, meta["info"])
        self._badge.setText(glyph)
        self._badge.setStyleSheet(
            f"border-radius: 10px; font-size: 11px; font-weight: 700; background-color: {bg}; color: {fg};"
        )
        txt_col = "#FFFFFF" if self._dark else "#1A1A1A"
        self._lbl.setStyleSheet(f"font-size: 12.5px; font-weight: 500; color: {txt_col};")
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
