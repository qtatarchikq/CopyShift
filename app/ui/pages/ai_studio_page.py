"""Full-window native ONNX AI Photo & Scan Studio tab («ИИ-обработка фото и сканов») for CopyShift v2.1."""
from __future__ import annotations

import math
import threading
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from PIL import Image
from PySide6.QtCore import QObject, QPointF, QRectF, Qt, QThread, Signal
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
from PySide6.QtWidgets import (
    QColorDialog,
    QComboBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from app.config import IMAGE_INPUTS, get_output_dir
from app.converters.ai_models import (
    AI_MODEL_CATEGORIES,
    AI_MODELS_DIR,
    BUNDLED_MODELS_DIR,
    DEFAULT_BG_MODEL,
    DEFAULT_SCAN_MODEL,
    DEFAULT_UPSCALE_MODEL,
    delete_ai_model,
    download_ai_model,
    get_ai_models_status,
    get_model_meta,
    is_onnx_available,
    release_ai_session,
)
from app.converters.ai_scan import DEFAULT_FULL_QUAD, PointNorm, detect_document_corners, order_quad_points
from app.converters.images import load_image
from app.models import AiBgBatchOptions, AiScanOptions, AiUpscaleOptions
from app.services import (
    AiBatchResult,
    CopyShiftCore,
    copy_artifact_to_dest,
    expand_local_paths,
    format_bytes,
    open_path_in_os,
    resolve_artifact_path,
    reveal_in_explorer,
)
from app.ui.dialogs import NativePreviewDialog
from app.ui.icons import svg_pixmap
from app.ui.theme import ThemePalette
from app.ui.widgets import ModernSlider, SegmentedControl, ToggleSwitch, clear_layout, pil_to_qpixmap, safe_stop_thread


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
                im.thumbnail((size * 2, size * 2), Image.Resampling.BILINEAR)
                pm = pil_to_qpixmap(im)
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
            p.setFont(QFont("Inter", 11, QFont.Weight.DemiBold))
            p.drawText(QRectF(box.left() + 20, cy + 4, box.width() - 40, 26), Qt.AlignmentFlag.AlignCenter, self._empty_title)

            p.setPen(QColor(self._palette.text_muted))
            p.setFont(QFont("Inter", 9))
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
        p.setFont(QFont("Inter", 8, QFont.Weight.Bold))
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
            self._pan += delta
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
        factor = 1.12 if delta > 0 else 1.0 / 1.12
        self._zoom = max(1.0, min(5.0, self._zoom * factor))
        if self._zoom <= 1.01:
            self._pan = QPointF(0.0, 0.0)
            self._zoom_100 = False
        self.update()
        event.accept()

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent) -> None:
        paths = [Path(u.toLocalFile()) for u in event.mimeData().urls() if u.isLocalFile()]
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
            p.setFont(QFont("Inter", 11, QFont.Weight.DemiBold))
            p.drawText(
                box.adjusted(24, -14, -24, 0),
                Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
                "Перетащите фото документа с телефона или скан сюда",
            )
            p.setPen(QColor(self._palette.text_muted))
            p.setFont(QFont("Inter", 9))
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
                p.setFont(QFont("Inter", 7.5, QFont.Weight.Bold))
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
        paths = [Path(u.toLocalFile()) for u in event.mimeData().urls() if u.isLocalFile()]
        if paths:
            self.files_dropped.emit(paths)
            event.acceptProposedAction()


class AiStudioPage(QWidget):
    """Full-window native ONNX AI Photo & Scan Studio (BG Removal, Scan Clean, Upscale 2x/4x, Models Manager)."""

    toast_requested = Signal(str, str)
    history_changed = Signal()
    models_changed = Signal()

    def __init__(self, core: CopyShiftCore, palette: ThemePalette, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._core = core
        self._palette = palette
        self._mode: str = "bg"  # "bg" | "scan" | "upscale" | "models"

        self._files: List[Path] = []
        self._active_idx: int = -1
        self._active_dims: Tuple[int, int] = (0, 0)
        self._corners_map: Dict[str, List[PointNorm]] = {}
        self._result_preview_map: Dict[Tuple[str, str], Tuple[Path, int]] = {}
        self._thumb_cache: Dict[Tuple[str, int], QPixmap] = {}
        self._preview_cache: Optional[Tuple[str, int, Tuple[int, int], QPixmap]] = None
        self._last_result: Optional[AiBatchResult] = None
        self._scan_show_result: bool = False

        self._busy: bool = False
        self._cancel_event: Optional[threading.Event] = None
        self._worker_thread: Optional[QThread] = None
        self._worker_obj: Optional[_GenericWorker] = None

        self._bg_color: str = "#FFFFFF"
        self._bg_swatches: Dict[str, QPushButton] = {}
        self._scan_mode: str = "color_clean"
        self._scan_mode_btns: Dict[str, QPushButton] = {}
        self._upscale_model_id: str = DEFAULT_UPSCALE_MODEL
        self._upscale_btns: Dict[str, QPushButton] = {}
        self._model_cards_widgets: Dict[str, Dict[str, Any]] = {}

        self._build_ui()
        self.refresh_models_ui()
        self._switch_mode("bg")
        self.apply_theme(palette)

    # =========================================================================
    # UI Construction
    # =========================================================================
    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ---- Top studio sub-navigation bar ----
        top_bar = QFrame()
        top_bar.setObjectName("SubNavBar")
        tb_lay = QHBoxLayout(top_bar)
        tb_lay.setContentsMargins(18, 10, 18, 10)
        tb_lay.setSpacing(12)

        self._seg_mode = SegmentedControl(
            [
                ("bg", "Удаление фона"),
                ("scan", "Очистка сканов"),
                ("upscale", "Апскейл 2× / 4×"),
                ("models", "Модели ONNX"),
            ],
            initial="bg",
        )
        self._seg_mode.setMinimumWidth(520)
        self._seg_mode.changed.connect(self._switch_mode)

        self._engine_pill = QLabel("7/7 моделей · Офлайн")
        self._engine_pill.setObjectName("PillSuccess")

        tb_lay.addWidget(self._seg_mode)
        tb_lay.addStretch(1)
        tb_lay.addWidget(self._engine_pill)
        root.addWidget(top_bar)

        # ---- Main content stack: [0] Studio Split (bg/scan/upscale) | [1] Models Manager ----
        self._main_stack = QStackedWidget()
        self._main_stack.addWidget(self._build_studio_split())
        self._main_stack.addWidget(self._build_models_manager())
        root.addWidget(self._main_stack, 1)

    def _build_studio_split(self) -> QWidget:
        wrap = QWidget()
        lay = QHBoxLayout(wrap)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        # ==== LEFT / CENTER STAGE ====
        stage_wrap = QWidget()
        stage = QVBoxLayout(stage_wrap)
        stage.setContentsMargins(18, 12, 16, 14)
        stage.setSpacing(10)

        # Action bar above canvas
        bar = QFrame()
        bar.setObjectName("TonalCard")
        bar_lay = QHBoxLayout(bar)
        bar_lay.setContentsMargins(10, 7, 10, 7)
        bar_lay.setSpacing(8)

        btn_pick = QPushButton("Выбрать фото…")
        btn_pick.setObjectName("PrimaryBtn")
        btn_pick.setStyleSheet("padding: 6px 14px; font-size: 12.5px;")
        btn_pick.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_pick.clicked.connect(self._choose_files)

        self._file_lbl = QLabel("Фото не выбраны · перетащите файлы или целую папку")
        self._file_lbl.setObjectName("MutedLabel")
        self._file_lbl.setMinimumWidth(0)
        self._file_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

        self._dim_pill = QLabel("")
        self._dim_pill.setObjectName("PillNeutral")
        self._dim_pill.setVisible(False)

        self._btn_detect_corners = QPushButton("Найти углы (ИИ)")
        self._btn_detect_corners.setObjectName("SecondaryBtn")
        self._btn_detect_corners.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_detect_corners.clicked.connect(self._run_detect_corners_active)
        self._btn_detect_corners.setVisible(False)

        self._btn_full_quad = QPushButton("Весь кадр")
        self._btn_full_quad.setObjectName("GhostBtn")
        self._btn_full_quad.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_full_quad.clicked.connect(self._reset_active_quad)
        self._btn_full_quad.setVisible(False)

        self._btn_scan_toggle = QPushButton("Правка углов")
        self._btn_scan_toggle.setObjectName("SecondaryBtn")
        self._btn_scan_toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_scan_toggle.clicked.connect(self._toggle_scan_view)
        self._btn_scan_toggle.setVisible(False)

        self._btn_zoom = QPushButton("Лупа 200%")
        self._btn_zoom.setObjectName("SecondaryBtn")
        self._btn_zoom.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_zoom.clicked.connect(self._toggle_zoom)

        bar_lay.addWidget(btn_pick)
        bar_lay.addWidget(self._file_lbl, 1)
        bar_lay.addWidget(self._dim_pill)
        bar_lay.addWidget(self._btn_detect_corners)
        bar_lay.addWidget(self._btn_full_quad)
        bar_lay.addWidget(self._btn_scan_toggle)
        bar_lay.addWidget(self._btn_zoom)
        stage.addWidget(bar)

        # Dual Interactive QPainter Canvas Stack: [0] BeforeAfterCanvas | [1] ScanQuadCanvas
        canvas_card = QFrame()
        canvas_card.setObjectName("Card")
        cc_lay = QVBoxLayout(canvas_card)
        cc_lay.setContentsMargins(0, 0, 0, 0)

        self._canvas_stack = QStackedWidget()
        self._ba_canvas = BeforeAfterCanvas(self._palette)
        self._ba_canvas.files_dropped.connect(self.add_paths)
        self._quad_canvas = ScanQuadCanvas(self._palette)
        self._quad_canvas.files_dropped.connect(self.add_paths)
        self._quad_canvas.corners_changed.connect(self._on_quad_edited)
        self._canvas_stack.addWidget(self._ba_canvas)
        self._canvas_stack.addWidget(self._quad_canvas)
        cc_lay.addWidget(self._canvas_stack, 1)
        stage.addWidget(canvas_card, 1)

        # Bottom Batch Queue Strip
        self._batch_bar = QFrame()
        self._batch_bar.setObjectName("TonalCard")
        self._batch_bar.setVisible(False)
        bb_lay = QHBoxLayout(self._batch_bar)
        bb_lay.setContentsMargins(10, 7, 10, 7)
        bb_lay.setSpacing(8)

        self._batch_count_lbl = QLabel("Файлов: 0")
        self._batch_count_lbl.setStyleSheet("font-weight: 700; font-size: 12px;")

        self._thumb_scroll = QScrollArea()
        self._thumb_scroll.setWidgetResizable(True)
        self._thumb_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._thumb_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self._thumb_scroll.setFixedHeight(58)
        self._thumb_scroll.setStyleSheet("background: transparent; border: none;")

        self._thumb_host = QWidget()
        self._thumb_host.setStyleSheet("background: transparent;")
        self._thumb_lay = QHBoxLayout(self._thumb_host)
        self._thumb_lay.setContentsMargins(0, 0, 0, 0)
        self._thumb_lay.setSpacing(6)
        self._thumb_lay.addStretch(1)
        self._thumb_scroll.setWidget(self._thumb_host)

        btn_add_more = QPushButton("+")
        btn_add_more.setObjectName("SecondaryBtn")
        btn_add_more.setFixedSize(32, 32)
        btn_add_more.setToolTip("Добавить ещё фото в пакет")
        btn_add_more.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_add_more.clicked.connect(self._choose_files)

        btn_clear_all = QPushButton("Очистить")
        btn_clear_all.setObjectName("GhostBtn")
        btn_clear_all.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_clear_all.clicked.connect(self.clear_files)

        bb_lay.addWidget(self._batch_count_lbl)
        bb_lay.addWidget(self._thumb_scroll, 1)
        bb_lay.addWidget(btn_add_more)
        bb_lay.addWidget(btn_clear_all)
        stage.addWidget(self._batch_bar)

        lay.addWidget(stage_wrap, 1)

        # ==== RIGHT SEAMLESS STUDIO INSPECTOR ====
        panel = QFrame()
        panel.setObjectName("InspectorPane")
        panel.setFixedWidth(366)
        p_root = QVBoxLayout(panel)
        p_root.setContentsMargins(16, 14, 16, 16)
        p_root.setSpacing(10)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._insp_stack = QStackedWidget()
        self._insp_stack.addWidget(self._build_bg_inspector())
        self._insp_stack.addWidget(self._build_scan_inspector())
        self._insp_stack.addWidget(self._build_upscale_inspector())
        scroll.setWidget(self._insp_stack)
        p_root.addWidget(scroll, 1)

        # Sticky Progress + Primary CTA + Result Action Strip
        self._prog_lbl = QLabel("")
        self._prog_lbl.setObjectName("MutedLabel")
        self._prog_lbl.setStyleSheet("font-size: 11.5px; font-weight: 600;")
        self._prog_lbl.setWordWrap(True)
        self._prog_lbl.setVisible(False)
        p_root.addWidget(self._prog_lbl)

        prog_row = QHBoxLayout()
        prog_row.setSpacing(6)
        self._prog_bar = QProgressBar()
        self._prog_bar.setRange(0, 100)
        self._prog_bar.setVisible(False)
        self._btn_cancel = QPushButton("Отмена")
        self._btn_cancel.setObjectName("SecondaryBtn")
        self._btn_cancel.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_cancel.setVisible(False)
        self._btn_cancel.clicked.connect(self._cancel_active_job)
        prog_row.addWidget(self._prog_bar, 1)
        prog_row.addWidget(self._btn_cancel)
        p_root.addLayout(prog_row)

        self._btn_run = QPushButton("Вырезать фон (ИИ)")
        self._btn_run.setObjectName("PrimaryBtn")
        self._btn_run.setMinimumHeight(42)
        self._btn_run.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_run.clicked.connect(self._run_current_mode)
        p_root.addWidget(self._btn_run)

        self._res_box = QFrame()
        self._res_box.setObjectName("TonalCard")
        self._res_box.setVisible(False)
        rl = QVBoxLayout(self._res_box)
        rl.setContentsMargins(10, 9, 10, 9)
        rl.setSpacing(6)
        self._res_lbl = QLabel("Готово")
        self._res_lbl.setStyleSheet("font-weight: 700; font-size: 12px;")
        self._res_lbl.setWordWrap(True)
        rl.addWidget(self._res_lbl)

        r_btns = QHBoxLayout()
        r_btns.setSpacing(5)
        for text, cb in (
            ("Открыть", self._open_result),
            ("Просмотр", self._preview_result),
            ("На флешку…", self._save_result),
            ("Папка", self._reveal_result),
        ):
            b = QPushButton(text)
            b.setObjectName("SecondaryBtn")
            b.setStyleSheet("padding: 5px 8px; font-size: 11.5px;")
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(cb)
            r_btns.addWidget(b, 1)
        rl.addLayout(r_btns)
        p_root.addWidget(self._res_box)

        lay.addWidget(panel)
        return wrap

    # ---- Inspector [0]: Background Removal ----
    def _build_bg_inspector(self) -> QWidget:
        w = QWidget()
        b = QVBoxLayout(w)
        b.setContentsMargins(0, 0, 2, 0)
        b.setSpacing(11)

        h1 = QLabel("1 · НЕЙРОСЕТЬ ВЫРЕЗКИ (ONNX)")
        h1.setObjectName("MicroHeader")
        b.addWidget(h1)

        self._cmb_bg_model = QComboBox()
        self._cmb_bg_model.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._cmb_bg_model.setMinimumContentsLength(10)
        self._cmb_bg_model.currentIndexChanged.connect(self._on_bg_model_changed)
        b.addWidget(self._cmb_bg_model)

        self._bg_model_hint = QLabel("BiRefNet Pro 1024px предустановлена и работает 100% офлайн.")
        self._bg_model_hint.setObjectName("MutedLabel")
        self._bg_model_hint.setWordWrap(True)
        self._bg_model_hint.setStyleSheet("font-size: 11.5px;")
        b.addWidget(self._bg_model_hint)

        h2 = QLabel("2 · ФОН И ФОРМАТ ВЫВОДА")
        h2.setObjectName("MicroHeader")
        b.addWidget(h2)

        self._seg_bg_mode = SegmentedControl(
            [("transparent", "Прозрачный"), ("solid", "Однотонный фон")],
            initial="transparent",
        )
        self._seg_bg_mode.changed.connect(self._on_bg_options_changed)
        b.addWidget(self._seg_bg_mode)

        self._bg_color_box = QWidget()
        sw_lay = QHBoxLayout(self._bg_color_box)
        sw_lay.setContentsMargins(0, 0, 0, 0)
        sw_lay.setSpacing(5)
        for hex_c, title in (
            ("#FFFFFF", "Белый"),
            ("#F1F5F9", "Серый"),
            ("#E2F0FF", "Голуб"),
            ("#111827", "Чёрн"),
        ):
            sb = QPushButton(title)
            sb.setObjectName("SwatchBtn")
            sb.setCheckable(True)
            sb.setMinimumWidth(0)
            sb.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            sb.setCursor(Qt.CursorShape.PointingHandCursor)
            sb.clicked.connect(lambda _c, hx=hex_c: self._select_bg_color(hx))
            self._bg_swatches[hex_c] = sb
            sw_lay.addWidget(sb, 1)
        self._bg_swatches["#FFFFFF"].setChecked(True)

        self._btn_custom_bg = QPushButton("+")
        self._btn_custom_bg.setObjectName("SecondaryBtn")
        self._btn_custom_bg.setFixedWidth(32)
        self._btn_custom_bg.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_custom_bg.setStyleSheet("padding: 4px 0px; font-weight: 700; font-size: 14px;")
        self._btn_custom_bg.setToolTip("Выбрать произвольный цвет фона")
        self._btn_custom_bg.clicked.connect(self._pick_bg_color)
        sw_lay.addWidget(self._btn_custom_bg)
        self._bg_color_box.setVisible(False)
        b.addWidget(self._bg_color_box)

        self._seg_bg_fmt = SegmentedControl([("png", "PNG"), ("jpg", "JPG"), ("webp", "WebP")], initial="png")
        self._seg_bg_fmt.changed.connect(self._on_bg_fmt_changed)
        b.addWidget(self._seg_bg_fmt)

        h3 = QLabel("3 · КАДРИРОВАНИЕ И КРАЯ")
        h3.setObjectName("MicroHeader")
        b.addWidget(h3)

        self._chk_bg_trim = ToggleSwitch("Обрезать пустые поля (товары / лого)", checked=False)
        self._chk_bg_trim.toggled.connect(self._on_bg_options_changed)
        b.addWidget(self._chk_bg_trim)

        self._lbl_bg_pad = QLabel("Отступ вокруг объекта: 4%")
        self._lbl_bg_pad.setObjectName("FieldLabel")
        self._sld_bg_pad = ModernSlider(Qt.Orientation.Horizontal)
        self._sld_bg_pad.setRange(0, 20)
        self._sld_bg_pad.setValue(4)
        self._sld_bg_pad.valueChanged.connect(lambda v: self._lbl_bg_pad.setText(f"Отступ вокруг объекта: {v}%"))
        self._lbl_bg_pad.setVisible(False)
        self._sld_bg_pad.setVisible(False)
        b.addWidget(self._lbl_bg_pad)
        b.addWidget(self._sld_bg_pad)

        self._lbl_bg_soft = QLabel("Сглаживание края: 50%")
        self._lbl_bg_soft.setObjectName("FieldLabel")
        self._sld_bg_soft = ModernSlider(Qt.Orientation.Horizontal)
        self._sld_bg_soft.setRange(0, 100)
        self._sld_bg_soft.setValue(50)
        self._sld_bg_soft.valueChanged.connect(lambda v: self._lbl_bg_soft.setText(f"Сглаживание края: {v}%"))
        b.addWidget(self._lbl_bg_soft)
        b.addWidget(self._sld_bg_soft)

        b.addStretch(1)
        return w

    # ---- Inspector [1]: Document Scan Cleanup ----
    def _build_scan_inspector(self) -> QWidget:
        w = QWidget()
        b = QVBoxLayout(w)
        b.setContentsMargins(0, 0, 2, 0)
        b.setSpacing(11)

        h1 = QLabel("1 · ПЕРСПЕКТИВА (DOCALIGNER ИИ)")
        h1.setObjectName("MicroHeader")
        b.addWidget(h1)

        self._chk_scan_persp = ToggleSwitch("Выравнивать перспективу документа", checked=True)
        self._chk_scan_persp.toggled.connect(self._on_scan_persp_toggled)
        b.addWidget(self._chk_scan_persp)

        self._cmb_scan_model = QComboBox()
        self._cmb_scan_model.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._cmb_scan_model.setMinimumContentsLength(10)
        b.addWidget(self._cmb_scan_model)

        self._chk_scan_a4 = ToggleSwitch("Привести пропорции к листу A4", checked=False)
        b.addWidget(self._chk_scan_a4)

        h2 = QLabel("2 · РЕЖИМ ОЧИСТКИ БУМАГИ")
        h2.setObjectName("MicroHeader")
        b.addWidget(h2)

        sgrid = QGridLayout()
        sgrid.setSpacing(6)
        cards = [
            ("color_clean", "Чистый цвет\nПечати и подписи", "Удаляет тени и серый фон, оставляя синие печати и подписи"),
            ("bw_scanner", "Ч/Б как сканер\nЭкономия тонера", "Белоснежный лист и контрастный чёрный текст"),
            ("soft_shadow", "Мягкий свет\nБланки и справки", "Деликатное выравнивание без потери полутонов"),
            ("warp_only", "Только углы\nБез цветокоррекции", "Только выравнивание перспективы листа"),
        ]
        for idx, (mid, caption, tip) in enumerate(cards):
            btn = QPushButton(caption)
            btn.setObjectName("FormatCardBtn")
            btn.setCheckable(True)
            btn.setMinimumWidth(0)
            btn.setMinimumHeight(48)
            btn.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setToolTip(tip)
            btn.clicked.connect(lambda _c, m=mid: self._select_scan_mode(m))
            self._scan_mode_btns[mid] = btn
            sgrid.addWidget(btn, idx // 2, idx % 2)
        self._scan_mode_btns["color_clean"].setChecked(True)
        b.addLayout(sgrid)

        h3 = QLabel("3 · СИЛА ОЧИСТКИ И ЭКСПОРТ")
        h3.setObjectName("MicroHeader")
        b.addWidget(h3)

        self._lbl_scan_str = QLabel("Сила удаления теней: 85%")
        self._lbl_scan_str.setObjectName("FieldLabel")
        self._sld_scan_str = ModernSlider(Qt.Orientation.Horizontal)
        self._sld_scan_str.setRange(20, 100)
        self._sld_scan_str.setValue(85)
        self._sld_scan_str.valueChanged.connect(lambda v: self._lbl_scan_str.setText(f"Сила удаления теней: {v}%"))
        b.addWidget(self._lbl_scan_str)
        b.addWidget(self._sld_scan_str)

        self._chk_scan_sharp = ToggleSwitch("Повысить чёткость мелкого текста", checked=True)
        b.addWidget(self._chk_scan_sharp)

        self._seg_scan_fmt = SegmentedControl([("pdf", "A4 PDF"), ("jpg", "JPG"), ("png", "PNG")], initial="pdf")
        self._seg_scan_fmt.changed.connect(self._on_scan_fmt_changed)
        b.addWidget(self._seg_scan_fmt)

        self._chk_scan_merge = ToggleSwitch("Склеить пачку сканов в один PDF (A4)", checked=True)
        b.addWidget(self._chk_scan_merge)

        b.addStretch(1)
        return w

    # ---- Inspector [2]: Photo Upscaling 2x / 4x ----
    def _build_upscale_inspector(self) -> QWidget:
        w = QWidget()
        b = QVBoxLayout(w)
        b.setContentsMargins(0, 0, 2, 0)
        b.setSpacing(11)

        h1 = QLabel("1 · РЕЖИМ УВЕЛИЧЕНИЯ (ONNX)")
        h1.setObjectName("MicroHeader")
        b.addWidget(h1)

        up_cards = [
            (
                "realesrgan_4x",
                "4× Real-ESRGAN Pro (Максимум)\nЧёткая детализация для печати 10×15 и A4",
            ),
            (
                "span_2x",
                "2× SPAN MultiJPG (Мессенджеры)\nБыстро убирает мыло и квадраты WhatsApp / TG",
            ),
        ]
        for mid, caption in up_cards:
            btn = QPushButton(caption)
            btn.setObjectName("FormatCardBtn")
            btn.setCheckable(True)
            btn.setMinimumHeight(54)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _c, m=mid: self._select_upscale_model(m))
            self._upscale_btns[mid] = btn
            b.addWidget(btn)
        self._upscale_btns[DEFAULT_UPSCALE_MODEL].setChecked(True)

        self._upscale_size_box = QFrame()
        self._upscale_size_box.setObjectName("TonalCard")
        ub_lay = QVBoxLayout(self._upscale_size_box)
        ub_lay.setContentsMargins(10, 8, 10, 8)
        ub_lay.setSpacing(2)
        self._lbl_up_target = QLabel("Итоговое разрешение: выберите фото")
        self._lbl_up_target.setStyleSheet("font-weight: 700; font-size: 12px;")
        self._lbl_up_note = QLabel("Бесшовный тайловый движок CPU с защитой от переполнения памяти (до 6400 px).")
        self._lbl_up_note.setObjectName("MutedLabel")
        self._lbl_up_note.setWordWrap(True)
        self._lbl_up_note.setStyleSheet("font-size: 11px;")
        ub_lay.addWidget(self._lbl_up_target)
        ub_lay.addWidget(self._lbl_up_note)
        b.addWidget(self._upscale_size_box)

        h2 = QLabel("2 · РЕЗКОСТЬ И ФОРМАТ ФАЙЛА")
        h2.setObjectName("MicroHeader")
        b.addWidget(h2)

        self._lbl_up_sharp = QLabel("Доп. резкость под печать: 15%")
        self._lbl_up_sharp.setObjectName("FieldLabel")
        self._sld_up_sharp = ModernSlider(Qt.Orientation.Horizontal)
        self._sld_up_sharp.setRange(0, 100)
        self._sld_up_sharp.setValue(15)
        self._sld_up_sharp.valueChanged.connect(lambda v: self._lbl_up_sharp.setText(f"Доп. резкость под печать: {v}%"))
        b.addWidget(self._lbl_up_sharp)
        b.addWidget(self._sld_up_sharp)

        self._lbl_up_q = QLabel("Качество сохранения: 94%")
        self._lbl_up_q.setObjectName("FieldLabel")
        self._sld_up_q = ModernSlider(Qt.Orientation.Horizontal)
        self._sld_up_q.setRange(80, 100)
        self._sld_up_q.setValue(94)
        self._sld_up_q.valueChanged.connect(lambda v: self._lbl_up_q.setText(f"Качество сохранения: {v}%"))
        b.addWidget(self._lbl_up_q)
        b.addWidget(self._sld_up_q)

        self._seg_up_fmt = SegmentedControl([("jpg", "JPG"), ("png", "PNG"), ("webp", "WebP")], initial="jpg")
        self._seg_up_fmt.changed.connect(self._on_upscale_fmt_changed)
        b.addWidget(self._seg_up_fmt)

        b.addStretch(1)
        return w

    # ---- Full-Width Sub-Tab [3]: Unified ONNX Model Manager ----
    def _build_models_manager(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._mgr_scroll = scroll
        host = QWidget()
        self._mgr_host = host
        root = QVBoxLayout(host)
        root.setContentsMargins(20, 14, 20, 20)
        root.setSpacing(14)

        # Summary header card
        hdr = QFrame()
        hdr.setObjectName("Card")
        hl = QHBoxLayout(hdr)
        hl.setContentsMargins(16, 12, 16, 12)
        hl.setSpacing(12)

        col = QVBoxLayout()
        col.setSpacing(3)
        t = QLabel("Единый менеджер локальных ONNX-моделей")
        t.setObjectName("SectionTitle")
        self._mgr_summary_lbl = QLabel("Загрузка статуса моделей…")
        self._mgr_summary_lbl.setObjectName("MutedLabel")
        self._mgr_summary_lbl.setWordWrap(True)
        col.addWidget(t)
        col.addWidget(self._mgr_summary_lbl)

        btn_open_dir = QPushButton("Папка моделей")
        btn_open_dir.setObjectName("SecondaryBtn")
        btn_open_dir.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_open_dir.clicked.connect(self._open_models_folder)

        btn_free_ram = QPushButton("Освободить RAM")
        btn_free_ram.setObjectName("GhostBtn")
        btn_free_ram.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_free_ram.clicked.connect(self._free_onnx_ram)

        hl.addLayout(col, 1)
        hl.addWidget(btn_open_dir)
        hl.addWidget(btn_free_ram)
        root.addWidget(hdr)

        self._mgr_dl_bar = QProgressBar()
        self._mgr_dl_bar.setRange(0, 100)
        self._mgr_dl_bar.setVisible(False)
        root.addWidget(self._mgr_dl_bar)

        self._mgr_container = QVBoxLayout()
        self._mgr_container.setSpacing(12)
        root.addLayout(self._mgr_container)

        attr = QLabel(
            "Лицензии встроенных нейросетей: BiRefNet (MIT), Silueta (MIT), U²-Netp (Apache-2.0), "
            "DocAligner FastViT & LCNet (Apache-2.0), Real-ESRGAN General x4v3 (BSD-3-Clause), "
            "2xNomosUni_span_multijpg (OpenModelDB / Philip Hofmann, CC-BY-4.0)."
        )
        attr.setObjectName("MutedLabel")
        attr.setWordWrap(True)
        attr.setStyleSheet("font-size: 11px;")
        root.addWidget(attr)
        root.addStretch(1)

        scroll.setWidget(host)
        return scroll

    # =========================================================================
    # Mode Switching & Models Refresh
    # =========================================================================
    def _switch_mode(self, mode: str) -> None:
        self._mode = mode
        self._seg_mode.set_value(mode, emit=False)
        if mode == "models":
            self._main_stack.setCurrentIndex(1)
            self.refresh_models_ui()
            return

        self._main_stack.setCurrentIndex(0)
        insp_idx = {"bg": 0, "scan": 1, "upscale": 2}.get(mode, 0)
        self._insp_stack.setCurrentIndex(insp_idx)

        is_scan = mode == "scan"
        self._btn_detect_corners.setVisible(is_scan)
        self._btn_full_quad.setVisible(is_scan)
        self._btn_zoom.setVisible(not is_scan)

        if mode == "bg":
            self._ba_canvas.set_empty_copy(
                "Перетащите фото товаров, портреты или логотипы",
                "Удаление фона нейросетью BiRefNet Pro 1024px · пакетная обработка за 1 клик",
            )
            self._canvas_stack.setCurrentIndex(0)
            self._btn_scan_toggle.setVisible(False)
        elif mode == "upscale":
            self._ba_canvas.set_empty_copy(
                "Перетащите размытые фото или картинки с мессенджеров",
                "Локальный 4× / 2× апскейл перед печатью 10×15 или A4 · сравнение До / После",
            )
            self._canvas_stack.setCurrentIndex(0)
            self._btn_scan_toggle.setVisible(False)
        else:
            self._ba_canvas.set_empty_copy(
                "Перетащите фото документа с телефона или скан",
                "Выравнивание перспективы DocAligner Pro + удаление теней с сохранением печатей",
            )
            self._refresh_scan_canvas_visibility()

        self._refresh_active_preview()
        self._update_cta_text()
        self._update_upscale_preview_label()

    def _refresh_scan_canvas_visibility(self) -> None:
        if self._mode != "scan":
            return
        active = self._active_file()
        has_res = bool(active and (str(active.resolve()), "scan") in self._result_preview_map)
        self._btn_scan_toggle.setVisible(has_res)
        if self._scan_show_result and has_res:
            self._canvas_stack.setCurrentIndex(0)
            self._btn_scan_toggle.setText("Правка углов")
            self._btn_zoom.setVisible(True)
        else:
            self._canvas_stack.setCurrentIndex(1)
            self._btn_scan_toggle.setText("Показать До/После")
            self._btn_zoom.setVisible(False)

    def _toggle_scan_view(self) -> None:
        self._scan_show_result = not self._scan_show_result
        self._refresh_scan_canvas_visibility()

    def refresh_models_ui(self) -> None:
        st = get_ai_models_status()
        inst = st["installed_count"]
        tot = st["total_count"]
        size_txt = format_bytes(st["total_installed_bytes"])

        if not st["onnx_available"]:
            self._engine_pill.setText("ONNX недоступен")
            self._engine_pill.setObjectName("PillDanger")
        elif inst == tot:
            self._engine_pill.setText(f"{inst}/{tot} моделей · Офлайн")
            self._engine_pill.setObjectName("PillSuccess")
        else:
            self._engine_pill.setText(f"{inst}/{tot} моделей готово")
            self._engine_pill.setObjectName("PillInfo")
        self._engine_pill.style().unpolish(self._engine_pill)
        self._engine_pill.style().polish(self._engine_pill)

        # Sync BG & Scan dropdowns
        self._populate_combo(self._cmb_bg_model, "bg", DEFAULT_BG_MODEL)
        self._populate_combo(self._cmb_scan_model, "scan", DEFAULT_SCAN_MODEL)
        self._on_bg_model_changed()

        # Rebuild Models Manager cards
        self._mgr_summary_lbl.setText(
            f"Движок ONNX Runtime (CPU): {'активен' if st['onnx_available'] else 'недоступен'}  ·  "
            f"Готово к офлайн-работе: {inst} из {tot} ({size_txt})  ·  "
            f"Папка: {BUNDLED_MODELS_DIR if st['bundled_count'] > 0 else AI_MODELS_DIR}"
        )

        clear_layout(self._mgr_container)
        self._model_cards_widgets.clear()

        by_cat: Dict[str, List[Dict[str, Any]]] = {"bg": [], "scan": [], "upscale": []}
        for m in st["models"]:
            by_cat.setdefault(m["category"], []).append(m)

        for cat_id, cat_title, cat_sub in AI_MODEL_CATEGORIES:
            sec = QFrame()
            sec.setObjectName("Card")
            sec.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
            sl = QVBoxLayout(sec)
            sl.setContentsMargins(16, 14, 16, 14)
            sl.setSpacing(10)

            ct = QLabel(cat_title)
            ct.setObjectName("SectionTitle")
            cs = QLabel(cat_sub)
            cs.setObjectName("MutedLabel")
            sl.addWidget(ct)
            sl.addWidget(cs)

            for m in by_cat.get(cat_id, []):
                row = QFrame()
                row.setObjectName("TonalCard")
                row.setMinimumHeight(82)
                row.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
                rl = QHBoxLayout(row)
                rl.setContentsMargins(14, 10, 14, 10)
                rl.setSpacing(12)

                info_col = QVBoxLayout()
                info_col.setSpacing(4)
                top_r = QHBoxLayout()
                top_r.setSpacing(8)
                nl = QLabel(m["name"])
                nl.setStyleSheet("font-weight: 700; font-size: 13px;")
                top_r.addWidget(nl)
                if m["recommended"]:
                    rec = QLabel("По умолчанию")
                    rec.setObjectName("PillInfo")
                    top_r.addWidget(rec)
                top_r.addStretch(1)

                dl = QLabel(m["description"])
                dl.setObjectName("MutedLabel")
                dl.setWordWrap(True)
                dl.setStyleSheet("font-size: 12px;")

                actual_sz = format_bytes(m["local_size_bytes"]) if m["installed"] else f"~{m['size_mb']:.1f} МБ"
                meta_lbl = QLabel(f"Файл: {m['filename']}  ·  {actual_sz}  ·  Лицензия: {m['license']}")
                meta_lbl.setObjectName("MutedLabel")
                meta_lbl.setStyleSheet("font-size: 11px;")

                info_col.addLayout(top_r)
                info_col.addWidget(dl)
                info_col.addWidget(meta_lbl)

                status_pill = QLabel()
                if m["installed"] and m["active_source"] == "bundled":
                    status_pill.setText("Предустановлена")
                    status_pill.setObjectName("PillSuccess")
                elif m["installed"]:
                    status_pill.setText("Готова офлайн")
                    status_pill.setObjectName("PillSuccess")
                else:
                    status_pill.setText("Не загружена")
                    status_pill.setObjectName("PillNeutral")

                act_btn = QPushButton()
                act_btn.setCursor(Qt.CursorShape.PointingHandCursor)
                if not m["installed"]:
                    act_btn.setText("Скачать")
                    act_btn.setObjectName("PrimaryBtn")
                    act_btn.setStyleSheet("padding: 6px 14px; font-size: 12px;")
                    act_btn.clicked.connect(lambda _c, mid=m["id"]: self._download_model_clicked(mid))
                elif m["user_installed"]:
                    act_btn.setText("Удалить копию")
                    act_btn.setObjectName("GhostBtn")
                    act_btn.clicked.connect(lambda _c, mid=m["id"]: self._delete_model_clicked(mid))
                else:
                    act_btn.setText("Готова ✓")
                    act_btn.setObjectName("SecondaryBtn")
                    act_btn.setEnabled(False)

                rl.addLayout(info_col, 1)
                rl.addWidget(status_pill, 0, Qt.AlignmentFlag.AlignVCenter)
                rl.addWidget(act_btn, 0, Qt.AlignmentFlag.AlignVCenter)
                sl.addWidget(row)
                self._model_cards_widgets[m["id"]] = {"btn": act_btn, "pill": status_pill}

            self._mgr_container.addWidget(sec)

        if hasattr(self, "_mgr_host"):
            self._mgr_host.adjustSize()

    def _populate_combo(self, combo: QComboBox, category: str, default_id: str) -> None:
        cur = combo.currentData() or default_id
        combo.clear()
        st = get_ai_models_status(category=category)
        for m in st["models"]:
            tag = " · Готова" if m["installed"] else " · Скачать"
            combo.addItem(f"{m['short_name']}{tag}", m["id"])
        idx = combo.findData(cur)
        if idx >= 0:
            combo.setCurrentIndex(idx)

    # =========================================================================
    # File Queue Management
    # =========================================================================
    def _choose_files(self) -> None:
        exts = " ".join(f"*.{e}" for e in sorted(IMAGE_INPUTS))
        files, _ = QFileDialog.getOpenFileNames(
            self,
            "Выберите изображения для ИИ-обработки",
            str(Path.home()),
            f"Изображения ({exts});;Все файлы (*.*)",
        )
        if files:
            self.add_paths([Path(f) for f in files])

    def add_paths(self, paths: Sequence[Path], switch_mode: Optional[str] = None) -> None:
        if self._busy:
            self.toast_requested.emit("Дождитесь окончания текущей ИИ-обработки", "warning")
            return
        if switch_mode:
            self._switch_mode(switch_mode)
        expanded, _skipped = expand_local_paths(paths)
        img_paths = [p for p in expanded if p.suffix.lower().lstrip(".") in IMAGE_INPUTS]
        if not img_paths:
            self.toast_requested.emit("Поддерживаются изображения (JPG, PNG, WebP, HEIC, TIFF, BMP).", "warning")
            return

        existing = {p.resolve() for p in self._files}
        added = 0
        for p in img_paths:
            rp = p.resolve()
            if rp not in existing:
                self._files.append(rp)
                existing.add(rp)
                added += 1

        if added == 0 and self._files:
            # Focus the first dropped file if already in queue
            first_rp = img_paths[0].resolve()
            if first_rp in self._files:
                self._select_file_index(self._files.index(first_rp))
            return

        self._rebuild_batch_strip()
        if self._active_idx < 0:
            self._select_file_index(0)
        else:
            self._select_file_index(len(self._files) - 1 if added == 1 else self._active_idx)
        self._update_cta_text()

    def clear_files(self) -> None:
        if self._busy:
            return
        self._files.clear()
        self._active_idx = -1
        self._active_dims = (0, 0)
        self._corners_map.clear()
        self._result_preview_map.clear()
        self._thumb_cache.clear()
        self._preview_cache = None
        self._last_result = None
        self._scan_show_result = False
        self._btn_zoom.setText("Лупа 200%")
        self._res_box.setVisible(False)
        self._batch_bar.setVisible(False)
        self._dim_pill.setVisible(False)
        self._file_lbl.setText("Фото не выбраны · перетащите файлы или целую папку")
        self._ba_canvas.set_before(None)
        self._quad_canvas.set_image(None)
        self._rebuild_batch_strip()
        self._update_cta_text()
        self._update_upscale_preview_label()

    def _remove_file_at(self, idx: int) -> None:
        if self._busy or not (0 <= idx < len(self._files)):
            return
        removed = self._files.pop(idx)
        rkey = str(removed.resolve())
        self._corners_map.pop(rkey, None)
        for mk in [k for k in list(self._result_preview_map.keys()) if k[0] == rkey]:
            self._result_preview_map.pop(mk, None)
        for tk in [k for k in list(self._thumb_cache.keys()) if k[0] == rkey]:
            self._thumb_cache.pop(tk, None)
        if self._preview_cache and self._preview_cache[0] == rkey:
            self._preview_cache = None
        if not self._files:
            self.clear_files()
            return
        nxt = min(idx, len(self._files) - 1)
        self._rebuild_batch_strip()
        self._select_file_index(nxt)
        self._update_cta_text()

    def _active_file(self) -> Optional[Path]:
        if 0 <= self._active_idx < len(self._files):
            return self._files[self._active_idx]
        return None

    def _select_file_index(self, idx: int) -> None:
        if not (0 <= idx < len(self._files)):
            return
        self._active_idx = idx
        self._scan_show_result = False
        self._rebuild_batch_strip()
        self._refresh_active_preview()
        self._update_upscale_preview_label()

    def _refresh_active_preview(self) -> None:
        p = self._active_file()
        if p is None:
            self._ba_canvas.set_before(None)
            self._quad_canvas.set_image(None)
            self._btn_zoom.setText("Лупа 200%")
            return

        key = str(p.resolve())
        try:
            mtime_ns = p.stat().st_mtime_ns
        except OSError:
            mtime_ns = 0

        if self._preview_cache and self._preview_cache[0] == key and self._preview_cache[1] == mtime_ns:
            self._active_dims = self._preview_cache[2]
            pm = self._preview_cache[3]
        else:
            try:
                im = load_image(p, dpi=300)
                try:
                    self._active_dims = im.size
                    prev = im.copy()
                    if max(prev.size) > 1500:
                        prev.thumbnail((1500, 1500), Image.Resampling.LANCZOS)
                    pm = pil_to_qpixmap(prev)
                    prev.close()
                finally:
                    im.close()
                self._preview_cache = (key, mtime_ns, self._active_dims, pm)
            except Exception as exc:
                self.toast_requested.emit(f"Не удалось открыть {p.name}: {exc}", "error")
                return

        w, h = self._active_dims
        self._file_lbl.setText(p.name)
        self._dim_pill.setText(f"{w}×{h} px")
        self._dim_pill.setVisible(True)

        self._ba_canvas.set_before(pm)
        self._btn_zoom.setText("Лупа 200%")
        res_entry = self._result_preview_map.get((key, self._mode))
        if res_entry is not None:
            res_path, res_page = res_entry
            if res_path.is_file():
                after_pm = _render_result_preview_pixmap(res_path, page_index=res_page)
                if after_pm is not None:
                    self._ba_canvas.set_after(after_pm)

        quad = self._corners_map.get(key)
        self._quad_canvas.set_image(pm, corners=quad)
        self._quad_canvas.set_show_quad(self._chk_scan_persp.isChecked())
        self._refresh_scan_canvas_visibility()

    def _get_cached_thumb(self, path: Path, size: int = 36) -> QPixmap:
        try:
            ck = (str(path.resolve()), path.stat().st_mtime_ns)
        except OSError:
            ck = (str(path), 0)
        pm = self._thumb_cache.get(ck)
        if pm is None:
            pm = _make_thumb_pixmap(path, size)
            self._thumb_cache[ck] = pm
        return pm

    def _rebuild_batch_strip(self) -> None:
        clear_layout(self._thumb_lay)

        n = len(self._files)
        self._batch_bar.setVisible(n > 0)
        self._batch_count_lbl.setText(f"В пакете: {n}")

        for idx, p in enumerate(self._files):
            chip = QFrame()
            active = idx == self._active_idx
            chip.setObjectName("Card" if active else "TonalCard")
            chip.setFixedHeight(44)
            if active:
                chip.setStyleSheet(f"QFrame#Card {{ border: 1.5px solid {self._palette.accent}; border-radius: 8px; }}")
            cl = QHBoxLayout(chip)
            cl.setContentsMargins(6, 4, 6, 4)
            cl.setSpacing(6)

            th = QLabel()
            th.setFixedSize(36, 36)
            th.setPixmap(self._get_cached_thumb(p, 36))
            th.setCursor(Qt.CursorShape.PointingHandCursor)
            th.mousePressEvent = lambda _e, i=idx: self._select_file_index(i)  # type: ignore[method-assign]

            short_name = p.name if len(p.name) <= 16 else p.name[:13] + "…"
            btn_sel = QPushButton(short_name)
            btn_sel.setObjectName("GhostBtn")
            btn_sel.setStyleSheet("padding: 2px 4px; font-size: 11.5px; font-weight: 600;")
            btn_sel.setCursor(Qt.CursorShape.PointingHandCursor)
            btn_sel.clicked.connect(lambda _c, i=idx: self._select_file_index(i))

            btn_x = QPushButton("×")
            btn_x.setObjectName("GhostBtn")
            btn_x.setFixedSize(20, 20)
            btn_x.setStyleSheet("padding: 0px; font-size: 13px;")
            btn_x.setCursor(Qt.CursorShape.PointingHandCursor)
            btn_x.clicked.connect(lambda _c, i=idx: self._remove_file_at(i))

            cl.addWidget(th)
            cl.addWidget(btn_sel)
            cl.addWidget(btn_x)
            self._thumb_lay.addWidget(chip)

        self._thumb_lay.addStretch(1)

    # =========================================================================
    # Inspector Interactions
    # =========================================================================
    def _on_bg_model_changed(self) -> None:
        mid = str(self._cmb_bg_model.currentData() or DEFAULT_BG_MODEL)
        try:
            meta = get_model_meta(mid)
            self._bg_model_hint.setText(str(meta.get("description") or ""))
        except Exception:
            pass

    def _on_bg_options_changed(self) -> None:
        is_solid = self._seg_bg_mode.value() == "solid"
        self._bg_color_box.setVisible(is_solid)
        show_pad = self._chk_bg_trim.isChecked()
        self._lbl_bg_pad.setVisible(show_pad)
        self._sld_bg_pad.setVisible(show_pad)

    def _on_bg_fmt_changed(self, fmt: str) -> None:
        if fmt == "jpg" and self._seg_bg_mode.value() == "transparent":
            self._seg_bg_mode.set_value("solid", emit=True)
            self.toast_requested.emit("JPG не поддерживает прозрачность — включён однотонный фон.", "info")

    def _select_bg_color(self, hex_c: str) -> None:
        self._bg_color = hex_c
        for k, btn in self._bg_swatches.items():
            btn.setChecked(k == hex_c)
        self._btn_custom_bg.setStyleSheet("padding: 4px 0px; font-weight: 700; font-size: 14px;")

    def _pick_bg_color(self) -> None:
        col = QColorDialog.getColor(QColor(self._bg_color), self, "Выберите цвет фона")
        if col.isValid():
            self._bg_color = col.name().upper()
            for btn in self._bg_swatches.values():
                btn.setChecked(False)
            self._btn_custom_bg.setStyleSheet(
                f"padding: 4px 0px; font-weight: 700; font-size: 14px; border: 2px solid {self._bg_color};"
            )

    def _on_scan_persp_toggled(self, checked: bool) -> None:
        self._quad_canvas.set_show_quad(checked)
        self._cmb_scan_model.setEnabled(checked)
        self._chk_scan_a4.setEnabled(checked)

    def _select_scan_mode(self, mode: str) -> None:
        self._scan_mode = mode
        for k, btn in self._scan_mode_btns.items():
            btn.setChecked(k == mode)
        has_clean = mode != "warp_only"
        self._lbl_scan_str.setEnabled(has_clean)
        self._sld_scan_str.setEnabled(has_clean)

    def _on_scan_fmt_changed(self, fmt: str) -> None:
        self._chk_scan_merge.setVisible(fmt == "pdf")
        self._update_cta_text()

    def _on_upscale_fmt_changed(self, fmt: str) -> None:
        show_q = fmt != "png"
        self._lbl_up_q.setVisible(show_q)
        self._sld_up_q.setVisible(show_q)

    def _on_quad_edited(self, quad: List[PointNorm]) -> None:
        p = self._active_file()
        if p is not None:
            self._corners_map[str(p.resolve())] = list(quad)

    def _reset_active_quad(self) -> None:
        p = self._active_file()
        if p is None:
            return
        self._corners_map[str(p.resolve())] = list(DEFAULT_FULL_QUAD)
        self._quad_canvas.set_corners(list(DEFAULT_FULL_QUAD))

    def _select_upscale_model(self, model_id: str) -> None:
        self._upscale_model_id = model_id
        for k, btn in self._upscale_btns.items():
            btn.setChecked(k == model_id)
        self._update_upscale_preview_label()
        self._update_cta_text()

    def _update_upscale_preview_label(self) -> None:
        w, h = self._active_dims
        meta = get_model_meta(self._upscale_model_id)
        scale = int(meta.get("scale", 4))
        if w <= 0 or h <= 0:
            self._lbl_up_target.setText(f"Масштаб {scale}× · выберите фото для расчёта размера")
            return
        ow, oh = w * scale, h * scale
        capped_note = ""
        if max(ow, oh) > 6400:
            r = 6400.0 / max(ow, oh)
            ow, oh = int(round(ow * r)), int(round(oh * r))
            capped_note = " (ограничено 6400 px)"
        mp = (ow * oh) / 1_000_000.0
        self._lbl_up_target.setText(f"{w}×{h} → {ow}×{oh} px ({mp:.1f} МП){capped_note}")

    def _toggle_zoom(self) -> None:
        z = self._ba_canvas.toggle_zoom_100()
        self._btn_zoom.setText("Вписать" if z else "Лупа 200%")

    def _update_cta_text(self) -> None:
        n = len(self._files)
        if self._mode == "bg":
            self._btn_run.setText(f"Вырезать фон ({n} фото)" if n > 1 else "Вырезать фон (ИИ)")
        elif self._mode == "scan":
            fmt = "A4 PDF" if self._seg_scan_fmt.value() == "pdf" else self._seg_scan_fmt.value().upper()
            self._btn_run.setText(f"Очистить {n} сканов → {fmt}" if n > 1 else f"Очистить скан → {fmt}")
        elif self._mode == "upscale":
            scale = int(get_model_meta(self._upscale_model_id).get("scale", 4))
            self._btn_run.setText(f"Увеличить {n} фото ({scale}×)" if n > 1 else f"Увеличить фото {scale}× (ИИ)")

    # =========================================================================
    # Background Worker Execution (BG / Scan / Corner Detect / Upscale / Models)
    # =========================================================================
    def _start_worker(
        self,
        fn: Callable[[Callable[[Dict[str, Any]], None]], Any],
        on_done: Callable[[Any], None],
        initial_label: str,
    ) -> None:
        if self._busy:
            return
        if not is_onnx_available():
            self.toast_requested.emit("ONNX Runtime недоступен в текущей сборке.", "error")
            return

        self._busy = True
        self._cancel_event = threading.Event()
        self._btn_run.setEnabled(False)
        self._btn_detect_corners.setEnabled(False)
        self._prog_lbl.setText(initial_label)
        self._prog_lbl.setVisible(True)
        self._prog_bar.setValue(5)
        self._prog_bar.setVisible(True)
        self._btn_cancel.setVisible(True)

        thread = QThread(self)
        worker = _GenericWorker(fn)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.progress.connect(self._on_worker_progress)
        worker.finished.connect(lambda res: self._on_worker_done(res, on_done))
        worker.failed.connect(self._on_worker_failed)
        worker.cancelled.connect(self._on_worker_cancelled)
        for sig in (worker.finished, worker.failed, worker.cancelled):
            sig.connect(thread.quit)
            sig.connect(worker.deleteLater)
        thread.finished.connect(lambda t=thread: self._on_worker_thread_done(t))
        thread.finished.connect(thread.deleteLater)
        self._worker_thread = thread
        self._worker_obj = worker
        thread.start()

    def _on_worker_thread_done(self, thread: QThread) -> None:
        if self._worker_thread is thread:
            self._worker_thread = None
            self._worker_obj = None

    def shutdown(self) -> None:
        if self._cancel_event is not None:
            self._cancel_event.set()
        safe_stop_thread(self._worker_thread, timeout_ms=4000)
        self._worker_thread = None
        self._worker_obj = None
        self._thumb_cache.clear()
        self._preview_cache = None

    def _finish_busy_state(self) -> None:
        self._busy = False
        self._cancel_event = None
        self._btn_run.setEnabled(True)
        self._btn_detect_corners.setEnabled(True)
        self._prog_lbl.setVisible(False)
        self._prog_bar.setVisible(False)
        self._btn_cancel.setVisible(False)
        self._mgr_dl_bar.setVisible(False)

    def _on_worker_progress(self, st: Dict[str, Any]) -> None:
        pct = int(st.get("progress_pct") or 0)
        self._prog_bar.setValue(max(3, min(100, pct)))
        if st.get("downloading"):
            dl_b = int(st.get("downloaded_bytes") or 0)
            tot_b = int(st.get("total_bytes") or 0)
            msg = f"Загрузка модели ({pct}%): {format_bytes(dl_b)} / {format_bytes(tot_b)}"
            self._prog_lbl.setText(msg)
            self._mgr_dl_bar.setVisible(True)
            self._mgr_dl_bar.setValue(pct)
        elif st.get("detail"):
            self._prog_lbl.setText(str(st["detail"]))

    def _on_worker_done(self, res: Any, callback: Callable[[Any], None]) -> None:
        self._finish_busy_state()
        callback(res)

    def _on_worker_failed(self, err: str) -> None:
        self._finish_busy_state()
        self.toast_requested.emit(f"Ошибка ИИ-обработки: {err}", "error")

    def _on_worker_cancelled(self) -> None:
        self._finish_busy_state()
        self.toast_requested.emit("Операция отменена.", "info")

    def _cancel_active_job(self) -> None:
        if self._cancel_event is not None:
            self._cancel_event.set()
            self._prog_lbl.setText("Останавливаем обработку…")

    def _run_detect_corners_active(self) -> None:
        p = self._active_file()
        if p is None:
            self._choose_files()
            return
        model_id = str(self._cmb_scan_model.currentData() or DEFAULT_SCAN_MODEL)

        def _job(prog: Callable[[Dict[str, Any]], None]) -> Tuple[Path, List[PointNorm], float]:
            raw = load_image(p, dpi=300)
            try:
                quad, conf = detect_document_corners(raw, model_id=model_id, on_progress=prog, cancel_event=self._cancel_event)
                return p, quad, conf
            finally:
                raw.close()

        def _done(res: Tuple[Path, List[PointNorm], float]) -> None:
            src_p, quad, conf = res
            self._corners_map[str(src_p.resolve())] = quad
            cur_active = self._active_file()
            if cur_active is not None and cur_active.resolve() == src_p.resolve():
                self._quad_canvas.set_corners(quad)
                self._scan_show_result = False
                self._refresh_scan_canvas_visibility()
            if conf >= 0.35:
                self.toast_requested.emit(f"Углы документа найдены (уверенность {int(conf * 100)}%). Можно поправить мышью.", "success")
            else:
                self.toast_requested.emit("Чёткие границы листа не обнаружены — выставлена рамка по краям, поправьте углы вручную.", "warning")

        self._start_worker(_job, _done, "Ищем 4 угла документа (DocAligner)…")

    def _run_current_mode(self) -> None:
        if not self._files:
            self._choose_files()
            return

        paths = list(self._files)
        mode = self._mode
        active_path = self._active_file()

        if mode == "bg":
            opts = AiBgBatchOptions(
                model_id=str(self._cmb_bg_model.currentData() or DEFAULT_BG_MODEL),  # type: ignore[arg-type]
                bg_mode=self._seg_bg_mode.value(),  # type: ignore[arg-type]
                bg_color=self._bg_color,
                output_format=self._seg_bg_fmt.value(),  # type: ignore[arg-type]
                auto_trim=self._chk_bg_trim.isChecked(),
                padding_pct=float(self._sld_bg_pad.value()),
                edge_softness=self._sld_bg_soft.value() / 100.0,
            )

            def _job(prog: Callable[[Dict[str, Any]], None]) -> AiBatchResult:
                return self._core.run_ai_bg_batch(paths, opts, on_progress=prog, cancel_event=self._cancel_event)

            init_lbl = "Удаляем фон нейросетью (ONNX CPU)…"
        elif mode == "scan":
            opts_s = AiScanOptions(
                model_id=str(self._cmb_scan_model.currentData() or DEFAULT_SCAN_MODEL),  # type: ignore[arg-type]
                auto_perspective=self._chk_scan_persp.isChecked(),
                lock_a4=self._chk_scan_a4.isChecked(),
                clean_mode=self._scan_mode,  # type: ignore[arg-type]
                strength=self._sld_scan_str.value() / 100.0,
                sharpen=self._chk_scan_sharp.isChecked(),
                output_format=self._seg_scan_fmt.value(),  # type: ignore[arg-type]
                merge_pdf=self._chk_scan_merge.isChecked(),
            )
            cmap = dict(self._corners_map)

            def _job(prog: Callable[[Dict[str, Any]], None]) -> AiBatchResult:
                return self._core.run_ai_scan_batch(
                    paths,
                    opts_s,
                    corners_map=cmap,
                    on_progress=prog,
                    cancel_event=self._cancel_event,
                )

            init_lbl = "Выравниваем перспективу и чистим скан…"
        else:
            opts_u = AiUpscaleOptions(
                model_id=self._upscale_model_id,  # type: ignore[arg-type]
                output_format=self._seg_up_fmt.value(),  # type: ignore[arg-type]
                quality=int(self._sld_up_q.value()),
                sharpen_pct=int(self._sld_up_sharp.value()),
            )

            def _job(prog: Callable[[Dict[str, Any]], None]) -> AiBatchResult:
                return self._core.run_ai_upscale_batch(paths, opts_u, on_progress=prog, cancel_event=self._cancel_event)

            init_lbl = "Запускаем тайловый ИИ-апскейл на CPU…"

        def _done(res: AiBatchResult) -> None:
            self._last_result = res
            if mode == "scan" and isinstance(res.extra.get("corners"), dict):
                self._corners_map.update(res.extra["corners"])

            # Map outputs back to preview cache for active Before/After comparison (including multi-page merged scan PDFs!)
            if len(res.outputs) == len(paths):
                for src_p, art in zip(paths, res.outputs):
                    ap = resolve_artifact_path(res.output_dir, art.rel_path)
                    if ap:
                        self._result_preview_map[(str(src_p.resolve()), mode)] = (ap, 0)
            elif len(res.outputs) == 1 and res.primary.ext == "pdf":
                ap = resolve_artifact_path(res.output_dir, res.primary.rel_path)
                if ap:
                    for page_idx, src_p in enumerate(paths):
                        self._result_preview_map[(str(src_p.resolve()), mode)] = (ap, page_idx)
            elif active_path is not None:
                ap = resolve_artifact_path(res.output_dir, res.primary.rel_path)
                if ap:
                    self._result_preview_map[(str(active_path.resolve()), mode)] = (ap, 0)

            cur_active = self._active_file() or active_path
            if cur_active is not None:
                preview_entry = self._result_preview_map.get((str(cur_active.resolve()), mode))
                if preview_entry is not None:
                    preview_file, preview_page = preview_entry
                    after_pm = _render_result_preview_pixmap(preview_file, page_index=preview_page)
                    if after_pm is not None:
                        self._ba_canvas.set_after(after_pm)
                if mode == "scan":
                    self._scan_show_result = True
                    quad = self._corners_map.get(str(cur_active.resolve()))
                    if quad:
                        self._quad_canvas.set_corners(quad)
                    self._refresh_scan_canvas_visibility()

            self._res_lbl.setText(f"Готово ({res.duration_ms / 1000:.1f} с): {res.summary}")
            self._res_box.setVisible(True)
            self.refresh_models_ui()
            self.history_changed.emit()
            self.models_changed.emit()
            self.toast_requested.emit(f"Готово за {res.duration_ms / 1000:.1f} с · сохранено в Историю заказов", "success")

        self._start_worker(_job, _done, init_lbl)

    # ---- Model Manager Actions ----
    def _download_model_clicked(self, model_id: str) -> None:
        meta = get_model_meta(model_id)

        def _job(prog: Callable[[Dict[str, Any]], None]) -> Path:
            return download_ai_model(model_id, on_progress=prog, cancel_event=self._cancel_event)

        def _done(_path: Path) -> None:
            self.refresh_models_ui()
            self.models_changed.emit()
            self.toast_requested.emit(f"Модель «{meta['short_name']}» загружена и готова к офлайн-работе!", "success")

        self._start_worker(_job, _done, f"Скачиваем {meta['short_name']}…")

    def _delete_model_clicked(self, model_id: str) -> None:
        if self._busy:
            return
        removed = delete_ai_model(model_id)
        self.refresh_models_ui()
        self.models_changed.emit()
        if removed:
            self.toast_requested.emit("Пользовательская копия модели удалена с диска.", "info")

    def _open_models_folder(self) -> None:
        target = BUNDLED_MODELS_DIR if BUNDLED_MODELS_DIR.is_dir() else AI_MODELS_DIR
        target.mkdir(parents=True, exist_ok=True)
        open_path_in_os(target)

    def _free_onnx_ram(self) -> None:
        release_ai_session()
        self.toast_requested.emit("Активная ONNX-сессия выгружена из оперативной памяти.", "info")

    # =========================================================================
    # Result Strip Actions
    # =========================================================================
    def _primary_result_path(self) -> Optional[Path]:
        if not self._last_result:
            return None
        return resolve_artifact_path(self._last_result.output_dir, self._last_result.primary.rel_path)

    def _open_result(self) -> None:
        p = self._primary_result_path()
        if p:
            open_path_in_os(p)

    def _preview_result(self) -> None:
        p = self._primary_result_path()
        if p:
            NativePreviewDialog(p, parent=self).exec()

    def _save_result(self) -> None:
        if not self._last_result:
            return
        src = self._last_result.zip_path if (self._last_result.zip_path and self._last_result.zip_path.is_file()) else self._primary_result_path()
        if not src:
            return
        ext = src.suffix.lstrip(".")
        filt = f"Файл .{ext.upper()} (*.{ext});;Все файлы (*.*)" if ext else "Все файлы (*.*)"
        dest, _ = QFileDialog.getSaveFileName(self, "Сохранить результат на диск / флешку", str(get_output_dir() / src.name), filt)
        if dest:
            try:
                saved = copy_artifact_to_dest(src, Path(dest))
                self.toast_requested.emit(f"Сохранено: {saved.name}", "success")
            except OSError as exc:
                self.toast_requested.emit(str(exc), "error")

    def _reveal_result(self) -> None:
        if not self._last_result:
            return
        p = self._primary_result_path() or self._last_result.output_dir
        reveal_in_explorer(p)

    # =========================================================================
    # Theme Sync
    # =========================================================================
    def apply_theme(self, palette: ThemePalette) -> None:
        self._palette = palette
        self._ba_canvas.apply_theme(palette)
        self._quad_canvas.apply_theme(palette)
        for seg in (self._seg_mode, self._seg_bg_mode, self._seg_bg_fmt, self._seg_scan_fmt, self._seg_up_fmt):
            seg.set_theme(palette.is_dark, palette.accent)
        for sld in (self._sld_bg_pad, self._sld_bg_soft, self._sld_scan_str, self._sld_up_sharp, self._sld_up_q):
            sld.set_theme(palette.is_dark, palette.accent)
        for sw in (self._chk_bg_trim, self._chk_scan_persp, self._chk_scan_a4, self._chk_scan_sharp, self._chk_scan_merge):
            sw.set_theme(palette.accent, palette.is_dark, palette.text_secondary)
        if self._files:
            self._rebuild_batch_strip()
