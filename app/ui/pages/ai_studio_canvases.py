"""Interactive QPainter canvases, preview helpers, and generic worker for AI Studio."""
from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from PIL import Image, ImageOps
from PySide6.QtCore import QObject, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QDragEnterEvent,
    QDropEvent,
    QFont,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPolygonF,
    QWheelEvent,
)
from PySide6.QtWidgets import QSizePolicy, QWidget

from app.converters.ai_scan import DEFAULT_FULL_QUAD, PointNorm, order_quad_points
from app.converters.images import load_image
from app.ui.icons import svg_pixmap
from app.ui.theme import ThemePalette
from app.ui.widgets import pil_to_qpixmap


def _render_result_preview_pixmap(path: Path, max_side: int = 1600, page_index: int = 0) -> Optional[QPixmap]:
    """Load a result image or specific page of a result PDF into a display QPixmap."""
    if not path.is_file():
        return None
    ext = path.suffix.lower().lstrip(".")
    try:
        if ext == "pdf":
            import pymupdf

            doc = pymupdf.open(str(path))
            try:
                if len(doc) == 0:
                    return None
                pno = max(0, min(int(page_index), len(doc) - 1))
                page = doc[pno]
                rect = page.rect
                scale = min(max_side / max(1.0, rect.width), max_side / max(1.0, rect.height), 2.5)
                pix = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False)
                im = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
                try:
                    return pil_to_qpixmap(im)
                finally:
                    im.close()
            finally:
                doc.close()

        im = load_image(path, dpi=300)
        try:
            if max(im.size) > max_side:
                im.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
            return pil_to_qpixmap(im)
        finally:
            im.close()
    except Exception:
        return None


def _make_thumb_pixmap(path: Path, size: int = 44) -> QPixmap:
    try:
        ext = path.suffix.lower().lstrip(".")
        if ext in ("jpg", "jpeg"):
            # Fast subsampled JPEG decode via draft() avoids decoding full 12MP images just for a 36px chip
            with Image.open(path) as im:
                im.draft("RGB", (size * 2, size * 2))
                im.load()
                oriented = ImageOps.exif_transpose(im)
                try:
                    oriented.thumbnail((size * 2, size * 2), Image.Resampling.BILINEAR)
                    pm = pil_to_qpixmap(oriented)
                finally:
                    if oriented is not im:
                        oriented.close()
            return pm.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation)
        im = load_image(path, dpi=150)
        try:
            im.thumbnail((size * 2, size * 2), Image.Resampling.BILINEAR)
            pm = pil_to_qpixmap(im)
            return pm.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation)
        finally:
            im.close()
    except Exception:
        pm = QPixmap(size, size)
        pm.fill(QColor("#CBD5E1"))
        return pm


class _GenericWorker(QObject):
    progress = Signal(dict)
    finished = Signal(object)
    failed = Signal(str)
    cancelled = Signal()

    def __init__(self, fn: Callable[[Callable[[Dict[str, Any]], None]], Any]) -> None:
        super().__init__()
        self._fn = fn

    def run(self) -> None:
        try:
            res = self._fn(lambda st: self.progress.emit(st))
            self.finished.emit(res)
        except InterruptedError:
            self.cancelled.emit()
        except Exception as exc:
            self.failed.emit(str(exc))


class BeforeAfterCanvas(QWidget):
    """60fps QPainter interactive split-curtain До/После viewport with checkerboard & zoom."""

    files_dropped = Signal(list)
    zoom_changed = Signal(bool)

    def __init__(self, palette: ThemePalette, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._palette = palette
        self.setMinimumSize(360, 360)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setAcceptDrops(True)
        self.setMouseTracking(True)

        self._before_pm: Optional[QPixmap] = None
        self._after_pm: Optional[QPixmap] = None
        self._split: float = 0.5
        self._zoom_100: bool = False
        self._zoom: float = 1.0
        self._pan = QPointF(0.0, 0.0)
        self._dragging_split: bool = False
        self._dragging_pan: bool = False
        self._last_pos = QPointF()
        self._empty_title = "Перетащите фото или папку сюда"
        self._empty_sub = "Поддержка: JPG, PNG, WebP, HEIC, TIFF, BMP · одиночный и пакетный режимы"

    def apply_theme(self, palette: ThemePalette) -> None:
        self._palette = palette
        self.update()

    def set_empty_copy(self, title: str, subtitle: str) -> None:
        self._empty_title = title
        self._empty_sub = subtitle
        self.update()

    def set_before(self, pm: Optional[QPixmap]) -> None:
        self._before_pm = pm
        self._after_pm = None
        self._split = 0.5
        self._zoom = 1.0
        self._zoom_100 = False
        self._pan = QPointF(0.0, 0.0)
        self.zoom_changed.emit(False)
        self.update()

    def set_after(self, pm: Optional[QPixmap]) -> None:
        self._after_pm = pm
        self._split = 0.5
        self.update()

    def clear_after(self) -> None:
        self._after_pm = None
        self.update()

    def toggle_zoom_100(self) -> bool:
        self._zoom_100 = not self._zoom_100
        self._zoom = 2.0 if self._zoom_100 else 1.0
        self._pan = QPointF(0.0, 0.0)
        self.update()
        return self._zoom_100

    def reset_view(self) -> None:
        self._zoom = 1.0
        self._zoom_100 = False
        self._pan = QPointF(0.0, 0.0)
        self.zoom_changed.emit(False)
        self.update()

    def _compute_image_rect(self) -> QRectF:
        ref = self._after_pm if (self._after_pm and not self._after_pm.isNull()) else self._before_pm
        if ref is None or ref.isNull():
            return QRectF()
        pad = 22.0
        avail_w = max(60.0, self.width() - pad * 2)
        avail_h = max(60.0, self.height() - pad * 2)
        aspect = ref.width() / max(1.0, float(ref.height()))
        if avail_w / avail_h > aspect:
            fh = avail_h
            fw = fh * aspect
        else:
            fw = avail_w
            fh = fw / aspect
        fw *= self._zoom
        fh *= self._zoom
        cx = self.width() / 2.0 + self._pan.x()
        cy = self.height() / 2.0 + self._pan.y()
        return QRectF(cx - fw / 2.0, cy - fh / 2.0, fw, fh)

    @staticmethod
    def _draw_checkerboard(p: QPainter, rect: QRectF, dark: bool) -> None:
        p.save()
        p.setClipRect(rect)
        c1 = QColor(42, 47, 58) if dark else QColor(241, 245, 249)
        c2 = QColor(32, 36, 46) if dark else QColor(226, 232, 240)
        p.fillRect(rect, c1)
        tile = 12
        x0 = int(math.floor(rect.left()))
        y0 = int(math.floor(rect.top()))
        x1 = int(math.ceil(rect.right()))
        y1 = int(math.ceil(rect.bottom()))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(c2)
        for row, y in enumerate(range(y0, y1, tile)):
            start_x = x0 + (tile if row % 2 else 0)
            for x in range(start_x, x1, tile * 2):
                p.drawRect(x, y, tile, tile)
        p.restore()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        bg = QRectF(0, 0, self.width(), self.height())
        p.fillRect(bg, QColor(self._palette.canvas_bg))

        if self._before_pm is None or self._before_pm.isNull():
            box = bg.adjusted(26, 26, -26, -26)
            dash_col = QColor(255, 255, 255, 36) if self._palette.is_dark else QColor(15, 23, 42, 36)
            p.setPen(QPen(dash_col, 1.5, Qt.PenStyle.DashLine))
            p.setBrush(QColor(self._palette.card_bg))
            p.drawRoundedRect(box, 14, 14)

            cx, cy = box.center().x(), box.center().y()
            badge = QRectF(cx - 26, cy - 58, 52, 52)
            p.setPen(Qt.PenStyle.NoPen)
            badge_fill = QColor(self._palette.accent)
            badge_fill.setAlpha(36 if self._palette.is_dark else 22)
            p.setBrush(badge_fill)
            p.drawRoundedRect(badge, 14, 14)
            ico = svg_pixmap("ai_tools", color=self._palette.accent, size=26, accent=self._palette.accent)
            p.drawPixmap(int(cx - 13), int(cy - 45), ico)

            p.setPen(QColor(self._palette.text))
            p.setFont(QFont("Segoe UI", 11, QFont.Weight.DemiBold))
            p.drawText(QRectF(box.left() + 20, cy + 4, box.width() - 40, 26), Qt.AlignmentFlag.AlignCenter, self._empty_title)

            p.setPen(QColor(self._palette.text_muted))
            p.setFont(QFont("Segoe UI", 9))
            p.drawText(
                QRectF(box.left() + 28, cy + 30, box.width() - 56, 38),
                Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap,
                self._empty_sub,
            )
            p.end()
            return

        rect = self._compute_image_rect()
        has_after = self._after_pm is not None and not self._after_pm.isNull()

        # Subtle checkerboard behind image so transparent PNGs look crisp
        self._draw_checkerboard(p, rect, self._palette.is_dark)

        if not has_after:
            p.drawPixmap(rect, self._before_pm, QRectF(self._before_pm.rect()))
        else:
            split_x = rect.left() + rect.width() * self._split
            # Left side: BEFORE
            p.save()
            p.setClipRect(QRectF(rect.left(), rect.top(), max(0.0, split_x - rect.left()), rect.height()))
            p.drawPixmap(rect, self._before_pm, QRectF(self._before_pm.rect()))
            p.restore()

            # Right side: AFTER
            p.save()
            p.setClipRect(QRectF(split_x, rect.top(), max(0.0, rect.right() - split_x), rect.height()))
            p.drawPixmap(rect, self._after_pm, QRectF(self._after_pm.rect()))
            p.restore()

            # Crisp white divider line + draggable Fluent Blue handle
            p.setPen(QPen(QColor(255, 255, 255, 235), 2.0))
            p.drawLine(QPointF(split_x, rect.top()), QPointF(split_x, rect.bottom()))

            handle_y = rect.center().y()
            handle_r = 16.0
            p.setPen(QPen(QColor(255, 255, 255, 240), 2.0))
            p.setBrush(QColor(self._palette.accent))
            p.drawEllipse(QPointF(split_x, handle_y), handle_r, handle_r)
            # Crisp vector left/right chevrons inside split handle
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(self._palette.text_on_accent))
            left_tri = QPolygonF([
                QPointF(split_x - 8.5, handle_y),
                QPointF(split_x - 3.5, handle_y - 4.2),
                QPointF(split_x - 3.5, handle_y + 4.2),
            ])
            right_tri = QPolygonF([
                QPointF(split_x + 8.5, handle_y),
                QPointF(split_x + 3.5, handle_y - 4.2),
                QPointF(split_x + 3.5, handle_y + 4.2),
            ])
            p.drawPolygon(left_tri)
            p.drawPolygon(right_tri)

            # Floating pill badges ("ДО" / "ПОСЛЕ")
            after_bg = QColor(self._palette.accent)
            after_bg.setAlpha(230)
            self._draw_pill(p, rect.left() + 10, rect.top() + 10, "ДО", QColor(20, 24, 32, 190), QColor("#FFFFFF"))
            self._draw_pill(p, rect.right() - 72, rect.top() + 10, "ПОСЛЕ", after_bg, QColor(self._palette.text_on_accent))

        # Subtle border around viewport image
        edge_col = QColor(255, 255, 255, 36) if self._palette.is_dark else QColor(15, 23, 42, 28)
        p.setPen(QPen(edge_col, 1.0))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(rect)
        p.end()

    @staticmethod
    def _draw_pill(p: QPainter, x: float, y: float, text: str, bg: QColor, fg: Optional[QColor] = None) -> None:
        r = QRectF(x, y, 62, 22)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(bg)
        p.drawRoundedRect(r, 6, 6)
        p.setPen(fg if fg is not None else QColor("#FFFFFF"))
        p.setFont(QFont("Segoe UI", 8, QFont.Weight.Bold))
        p.drawText(r, Qt.AlignmentFlag.AlignCenter, text)

    def _split_x_px(self) -> float:
        rect = self._compute_image_rect()
        return rect.left() + rect.width() * self._split

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() != Qt.MouseButton.LeftButton or self._before_pm is None:
            return
        pos = event.position()
        rect = self._compute_image_rect()
        has_after = self._after_pm is not None and not self._after_pm.isNull()
        if has_after and abs(pos.x() - self._split_x_px()) <= 24.0:
            self._dragging_split = True
            self.setCursor(Qt.CursorShape.SplitHCursor)
            event.accept()
            return
        if has_after and rect.contains(pos) and self._zoom <= 1.05:
            # Clicking anywhere on split canvas jumps curtain cleanly
            self._dragging_split = True
            self._split = max(0.02, min(0.98, (pos.x() - rect.left()) / max(1.0, rect.width())))
            self.setCursor(Qt.CursorShape.SplitHCursor)
            self.update()
            event.accept()
            return
        if self._zoom > 1.01:
            self._dragging_pan = True
            self._last_pos = pos
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        pos = event.position()
        rect = self._compute_image_rect()
        if self._dragging_split:
            self._split = max(0.02, min(0.98, (pos.x() - rect.left()) / max(1.0, rect.width())))
            self.update()
            event.accept()
            return
        if self._dragging_pan:
            delta = pos - self._last_pos
            self._last_pos = pos
            rect = self._compute_image_rect()
            max_x = max(0.0, (rect.width() - self.width() + 44.0) / 2.0)
            max_y = max(0.0, (rect.height() - self.height() + 44.0) / 2.0)
            self._pan = QPointF(
                max(-max_x, min(max_x, self._pan.x() + delta.x())),
                max(-max_y, min(max_y, self._pan.y() + delta.y())),
            )
            self.update()
            event.accept()
            return
        has_after = self._after_pm is not None and not self._after_pm.isNull()
        if has_after and abs(pos.x() - self._split_x_px()) <= 20.0:
            self.setCursor(Qt.CursorShape.SplitHCursor)
        elif self._zoom > 1.01:
            self.setCursor(Qt.CursorShape.OpenHandCursor)
        else:
            self.unsetCursor()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._dragging_split or self._dragging_pan:
            self._dragging_split = False
            self._dragging_pan = False
            self.unsetCursor()
            event.accept()

    def wheelEvent(self, event: QWheelEvent) -> None:
        if self._before_pm is None:
            return
        delta = event.angleDelta().y()
        if delta == 0:
            return
        factor = 1.12 if delta > 0 else 1.0 / 1.12
        self._zoom = max(1.0, min(5.0, self._zoom * factor))
        if self._zoom <= 1.01:
            self._pan = QPointF(0.0, 0.0)
            self._zoom_100 = False
        else:
            self._zoom_100 = True
        self.zoom_changed.emit(self._zoom_100)
        self.update()
        event.accept()

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent) -> None:
        paths = [Path(u.toLocalFile()) for u in event.mimeData().urls() if u.isLocalFile() and u.toLocalFile()]
        if paths:
            self.files_dropped.emit(paths)
            event.acceptProposedAction()


class ScanQuadCanvas(QWidget):
    """Interactive QPainter canvas with 4 draggable Fluent Blue corner handles for document perspective correction."""

    corners_changed = Signal(list)
    files_dropped = Signal(list)

    def __init__(self, palette: ThemePalette, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._palette = palette
        self.setMinimumSize(360, 360)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setAcceptDrops(True)
        self.setMouseTracking(True)

        self._pm: Optional[QPixmap] = None
        self._corners: List[PointNorm] = list(DEFAULT_FULL_QUAD)
        self._drag_idx: int = -1
        self._hover_idx: int = -1
        self._show_quad: bool = True

    def apply_theme(self, palette: ThemePalette) -> None:
        self._palette = palette
        self.update()

    def set_image(self, pm: Optional[QPixmap], corners: Optional[List[PointNorm]] = None) -> None:
        self._pm = pm
        self._corners = order_quad_points(corners) if corners else list(DEFAULT_FULL_QUAD)
        self._drag_idx = -1
        self.update()

    def set_corners(self, corners: List[PointNorm]) -> None:
        self._corners = order_quad_points(corners)
        self.update()

    def set_show_quad(self, show: bool) -> None:
        self._show_quad = show
        self.update()

    def corners(self) -> List[PointNorm]:
        return list(self._corners)

    def _image_rect(self) -> QRectF:
        if self._pm is None or self._pm.isNull():
            return QRectF()
        pad = 24.0
        aw = max(60.0, self.width() - pad * 2)
        ah = max(60.0, self.height() - pad * 2)
        aspect = self._pm.width() / max(1.0, float(self._pm.height()))
        if aw / ah > aspect:
            fh = ah
            fw = fh * aspect
        else:
            fw = aw
            fh = fw / aspect
        return QRectF((self.width() - fw) / 2.0, (self.height() - fh) / 2.0, fw, fh)

    def _corner_px(self, rect: QRectF) -> List[QPointF]:
        return [QPointF(rect.left() + x * rect.width(), rect.top() + y * rect.height()) for x, y in self._corners]

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        bg = QRectF(0, 0, self.width(), self.height())
        p.fillRect(bg, QColor(self._palette.canvas_bg))

        if self._pm is None or self._pm.isNull():
            box = bg.adjusted(26, 26, -26, -26)
            dash_col = QColor(255, 255, 255, 36) if self._palette.is_dark else QColor(15, 23, 42, 36)
            p.setPen(QPen(dash_col, 1.5, Qt.PenStyle.DashLine))
            p.setBrush(QColor(self._palette.card_bg))
            p.drawRoundedRect(box, 14, 14)

            p.setPen(QColor(self._palette.text))
            p.setFont(QFont("Segoe UI", 11, QFont.Weight.DemiBold))
            p.drawText(
                box.adjusted(24, -14, -24, 0),
                Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
                "Перетащите фото документа с телефона или скан сюда",
            )
            p.setPen(QColor(self._palette.text_muted))
            p.setFont(QFont("Segoe UI", 9))
            p.drawText(
                box.adjusted(24, 34, -24, 0),
                Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
                "DocAligner Pro автоматически найдёт 4 угла листа, а при желании их можно поправить мышью",
            )
            p.end()
            return

        rect = self._image_rect()
        p.drawPixmap(rect, self._pm, QRectF(self._pm.rect()))

        if self._show_quad:
            pts = self._corner_px(rect)
            poly = QPolygonF(pts)

            # Dim area outside the document quad
            outer_path = QPainterPath()
            outer_path.addRect(rect)
            inner_path = QPainterPath()
            inner_path.addPolygon(poly)
            inner_path.closeSubpath()
            p.fillPath(outer_path.subtracted(inner_path), QColor(15, 23, 42, 115))

            # Subtle Fluent Blue fill + crisp quad border
            quad_fill = QColor(self._palette.accent)
            quad_fill.setAlpha(30 if self._palette.is_dark else 24)
            p.setBrush(quad_fill)
            p.setPen(QPen(QColor(self._palette.accent), 2.2))
            p.drawPolygon(poly)

            # 4 draggable corner handles
            for idx, pt in enumerate(pts):
                active = (idx == self._drag_idx) or (idx == self._hover_idx)
                r = 12.0 if active else 9.5
                if active:
                    p.setPen(Qt.PenStyle.NoPen)
                    halo = QColor(self._palette.accent)
                    halo.setAlpha(68)
                    p.setBrush(halo)
                    p.drawEllipse(pt, r + 6.0, r + 6.0)
                p.setPen(QPen(QColor("#FFFFFF"), 2.2))
                p.setBrush(QColor(self._palette.accent))
                p.drawEllipse(pt, r, r)
                p.setPen(QColor(self._palette.text_on_accent))
                p.setFont(QFont("Segoe UI", 7.5, QFont.Weight.Bold))
                p.drawText(QRectF(pt.x() - r, pt.y() - r, r * 2, r * 2), Qt.AlignmentFlag.AlignCenter, str(idx + 1))

        p.end()

    def _hit_corner(self, pos: QPointF) -> int:
        if not self._show_quad or self._pm is None:
            return -1
        rect = self._image_rect()
        pts = self._corner_px(rect)
        best = -1
        best_d = 22.0
        for idx, pt in enumerate(pts):
            d = math.hypot(pos.x() - pt.x(), pos.y() - pt.y())
            if d < best_d:
                best_d = d
                best = idx
        return best

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            idx = self._hit_corner(event.position())
            if idx >= 0:
                self._drag_idx = idx
                self.setCursor(Qt.CursorShape.ClosedHandCursor)
                self.update()
                event.accept()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        pos = event.position()
        if self._drag_idx >= 0 and self._pm is not None:
            rect = self._image_rect()
            nx = max(0.0, min(1.0, (pos.x() - rect.left()) / max(1.0, rect.width())))
            ny = max(0.0, min(1.0, (pos.y() - rect.top()) / max(1.0, rect.height())))
            self._corners[self._drag_idx] = (nx, ny)
            self.corners_changed.emit(list(self._corners))
            self.update()
            event.accept()
            return
        hit = self._hit_corner(pos)
        if hit != self._hover_idx:
            self._hover_idx = hit
            self.setCursor(Qt.CursorShape.OpenHandCursor if hit >= 0 else Qt.CursorShape.ArrowCursor)
            self.update()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._drag_idx >= 0:
            self._drag_idx = -1
            self._corners = order_quad_points(self._corners)
            self.corners_changed.emit(list(self._corners))
            self.setCursor(Qt.CursorShape.OpenHandCursor)
            self.update()
            event.accept()

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent) -> None:
        paths = [Path(u.toLocalFile()) for u in event.mimeData().urls() if u.isLocalFile() and u.toLocalFile()]
        if paths:
            self.files_dropped.emit(paths)
            event.acceptProposedAction()
