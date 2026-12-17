"""Interactive QPainter canvas, sheet diagram, and background workers for ID Photo Studio."""
from __future__ import annotations

import math
import threading
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from PIL import Image, ImageEnhance
from PySide6.QtCore import QObject, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QDragEnterEvent,
    QDropEvent,
    QFont,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
    QWheelEvent,
)
from PySide6.QtWidgets import QSizePolicy, QWidget

from app.config import IMAGE_INPUTS
from app.converters.ai_bg import composite_on_background
from app.converters.ai_face_gost import FaceBiometrics, analyze_face_biometrics
from app.converters.id_photo import (
    CORNER_FADE_BLUR_RATIO,
    CORNER_FADE_RADIUS_RATIO,
    ID_SHEET_SIZES,
    IdSheetLayout,
    compute_control_ruler_spec,
    compute_id_sheet_layout,
    get_id_photo_preset,
    render_cropped_id_photo,
)
from app.models import IdPhotoGenerateRequest
from app.services import CopyShiftCore
from app.ui.theme import ThemePalette
from app.ui.widgets import pil_to_qpixmap


class _AiCutoutWorker(QObject):
    progress = Signal(dict)
    finished = Signal(Path, Path, str)
    failed = Signal(str)

    def __init__(
        self,
        core: CopyShiftCore,
        src_path: Path,
        model_id: str,
        cancel_event: Optional[threading.Event] = None,
    ) -> None:
        super().__init__()
        self._core = core
        self._src_path = src_path
        self._model_id = model_id
        self._cancel_event = cancel_event

    def run(self) -> None:
        try:
            rgba_path = self._core.get_or_create_ai_cutout(
                self._src_path,
                model_id=self._model_id,
                on_progress=lambda st: self.progress.emit(st),
                cancel_event=self._cancel_event,
            )
            self.finished.emit(self._src_path, rgba_path, self._model_id)
        except InterruptedError:
            self.failed.emit("")
        except Exception as exc:
            self.failed.emit(str(exc))


class _GostAutoFitWorker(QObject):
    finished = Signal(Path, int, bool, int, object)
    failed = Signal(Path, str)

    def __init__(
        self,
        src_path: Path,
        rotation_90: int,
        rgb_copy: Image.Image,
        rgba_copy: Optional[Image.Image],
        face_index: int,
        cancel_event: threading.Event,
    ) -> None:
        super().__init__()
        self._src_path = src_path
        self._rotation_90 = rotation_90
        self._rgb_copy = rgb_copy
        self._rgba_copy = rgba_copy
        self._face_index = face_index
        self._cancel_event = cancel_event

    def run(self) -> None:
        try:
            bio = analyze_face_biometrics(
                self._rgb_copy,
                rgba_img=self._rgba_copy,
                face_index=self._face_index,
                use_silhouette_crown=True,
                cancel_event=self._cancel_event,
            )
            self.finished.emit(
                self._src_path,
                self._rotation_90,
                self._rgba_copy is not None,
                self._face_index,
                bio,
            )
        except InterruptedError:
            self.failed.emit(self._src_path, "__cancelled__")
        except Exception as exc:
            self.failed.emit(self._src_path, str(exc))
        finally:
            try:
                self._rgb_copy.close()
            except Exception:
                pass
            if self._rgba_copy is not None:
                try:
                    self._rgba_copy.close()
                except Exception:
                    pass


class _IdGenerateWorker(QObject):
    finished = Signal(object)
    failed = Signal(str)

    def __init__(
        self,
        core: CopyShiftCore,
        src_path: Path,
        req: IdPhotoGenerateRequest,
        nobg_cache_path: Optional[Path],
    ) -> None:
        super().__init__()
        self._core = core
        self._src_path = src_path
        self._req = req
        self._nobg_cache_path = nobg_cache_path

    def run(self) -> None:
        try:
            res = self._core.generate_id_photo(
                src_path=self._src_path,
                req=self._req,
                nobg_cache_path=self._nobg_cache_path,
            )
            self.finished.emit(res)
        except Exception as exc:
            self.failed.emit(str(exc))


class _IdPrintRenderWorker(QObject):
    finished = Signal(object, object, object)  # photo_img, layout, req
    failed = Signal(str)

    def __init__(
        self,
        src_path: Path,
        req: IdPhotoGenerateRequest,
        nobg_cache_path: Optional[Path],
    ) -> None:
        super().__init__()
        self._src_path = src_path
        self._req = req
        self._nobg_cache_path = nobg_cache_path

    def run(self) -> None:
        try:
            preset = get_id_photo_preset(self._req.preset_id)
            layout = compute_id_sheet_layout(
                photo_w_mm=preset["width_mm"],
                photo_h_mm=preset["height_mm"],
                sheet_size=self._req.sheet_size,
                count=self._req.count,
                gap_mm=self._req.gap_mm,
                scale_x=self._req.scale_x,
                scale_y=self._req.scale_y,
            )
            photo_img = render_cropped_id_photo(self._src_path, self._req, nobg_cache_path=self._nobg_cache_path)
            self.finished.emit(photo_img, layout, self._req)
        except Exception as exc:
            self.failed.emit(str(exc))


class IdPhotoCanvasWidget(QWidget):
    """60fps QPainter portrait framing studio matching app/converters/id_photo.py affine math 1:1."""

    transform_changed = Signal()
    user_interacted = Signal()
    file_dropped = Signal(Path)

    def __init__(self, palette: ThemePalette, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._palette = palette
        self.setMinimumSize(340, 360)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAcceptDrops(True)
        self.setCursor(Qt.CursorShape.OpenHandCursor)

        self._orig_pil: Optional[Image.Image] = None
        self._rgba_pil: Optional[Image.Image] = None
        self._display_pm: Optional[QPixmap] = None
        self._full_w = 0
        self._full_h = 0
        self._src_w = 0
        self._src_h = 0

        self.preset: Dict[str, Any] = get_id_photo_preset("35x45")
        self.rotation_90: int = 0
        self.fine_angle: float = 0.0
        self.zoom: float = 1.0
        self.pan_x: float = 0.0
        self.pan_y: float = 0.0
        self.brightness: float = 1.0
        self.contrast: float = 1.0
        self.color_mode: str = "original"
        self.corner_cut: str = "none"
        self.bg_replace: bool = False
        self.bg_color: str = "#FFFFFF"
        self.show_guides: bool = True

        # Temporary visual overlay markers shown briefly after Smart GOST Auto-Fit
        self._flash_biometrics: Optional[FaceBiometrics] = None
        self._flash_timer = QTimer(self)
        self._flash_timer.setSingleShot(True)
        self._flash_timer.timeout.connect(self._clear_landmark_flash)

        self._dragging = False
        self._last_pos = QPointF()

    def apply_theme(self, palette: ThemePalette) -> None:
        self._palette = palette
        self.update()

    def flash_landmarks(self, bio: Optional[FaceBiometrics], duration_ms: int = 1800) -> None:
        self._flash_biometrics = bio
        self._flash_timer.stop()
        if bio is not None and duration_ms > 0:
            self._flash_timer.start(duration_ms)
        self.update()

    def _clear_landmark_flash(self) -> None:
        self._flash_biometrics = None
        self.update()

    def set_source_image(self, img: Optional[Image.Image]) -> None:
        self._clear_landmark_flash()
        if self._orig_pil is not None:
            self._orig_pil.close()
            self._orig_pil = None
        if self._rgba_pil is not None:
            self._rgba_pil.close()
            self._rgba_pil = None
        if img is not None:
            self._full_w, self._full_h = img.size
            if max(img.size) > 1400:
                img.thumbnail((1400, 1400), Image.Resampling.LANCZOS)
            self._orig_pil = img
        else:
            self._full_w = 0
            self._full_h = 0
        self.bg_replace = False
        self.reset_framing()
        self._rebuild_display_pixmap()

    def set_ai_rgba(self, rgba_img: Optional[Image.Image]) -> None:
        if self._rgba_pil is not None:
            self._rgba_pil.close()
            self._rgba_pil = None
        if rgba_img is not None:
            if max(rgba_img.size) > 1400:
                rgba_img.thumbnail((1400, 1400), Image.Resampling.LANCZOS)
            self._rgba_pil = rgba_img
        self._rebuild_display_pixmap()

    def get_rotated_working_copies(self) -> Tuple[Optional[Image.Image], Optional[Image.Image]]:
        """Return thread-safe rotated RGB (and optional RGBA) copies for background GOST analysis."""
        if self._orig_pil is None:
            return None, None
        rgb = self._orig_pil.copy()
        if self.rotation_90 in (90, 180, 270):
            r_rgb = rgb.rotate(-self.rotation_90, expand=True)
            rgb.close()
            rgb = r_rgb
        rgba: Optional[Image.Image] = None
        if self._rgba_pil is not None:
            rgba = self._rgba_pil.copy()
            if self.rotation_90 in (90, 180, 270):
                r_rgba = rgba.rotate(-self.rotation_90, expand=True)
                rgba.close()
                rgba = r_rgba
        return rgb, rgba

    def reset_framing(self) -> None:
        self.rotation_90 = 0
        self.fine_angle = 0.0
        self.zoom = 1.0
        self.pan_x = 0.0
        self.pan_y = 0.0
        self.brightness = 1.0
        self.contrast = 1.0
        self.transform_changed.emit()
        self.update()

    def _rebuild_display_pixmap(self) -> None:
        if self._orig_pil is None:
            self._display_pm = None
            self._src_w = 0
            self._src_h = 0
            self.update()
            return

        if self.bg_replace and self._rgba_pil is not None:
            base = composite_on_background(self._rgba_pil, self.bg_color)
        else:
            base = self._orig_pil.copy()

        try:
            if self.rotation_90 in (90, 180, 270):
                rot = base.rotate(-self.rotation_90, expand=True)
                base.close()
                base = rot
            if abs(self.brightness - 1.0) >= 0.01:
                b = ImageEnhance.Brightness(base).enhance(self.brightness)
                base.close()
                base = b
            if abs(self.contrast - 1.0) >= 0.01:
                c = ImageEnhance.Contrast(base).enhance(self.contrast)
                base.close()
                base = c
            if self.color_mode == "grayscale":
                gray_l = base.convert("L")
                try:
                    g = gray_l.convert("RGB")
                finally:
                    gray_l.close()
                base.close()
                base = g
            self._src_w, self._src_h = base.size
            self._display_pm = pil_to_qpixmap(base)
        finally:
            base.close()
        self.update()

    def refresh_preview(self) -> None:
        self._rebuild_display_pixmap()

    def full_oriented_size(self) -> Tuple[int, int]:
        ow, oh = self._full_w, self._full_h
        if self.rotation_90 in (90, 270):
            ow, oh = oh, ow
        return ow, oh

    def effective_dpi(self) -> int:
        if self._orig_pil is None or self._full_w <= 0 or self._full_h <= 0:
            return 0
        ow, oh = self.full_oriented_size()
        w_in = float(self.preset["width_mm"]) / 25.4
        h_in = float(self.preset["height_mm"]) / 25.4
        base_scale = max(w_in / max(1, ow), h_in / max(1, oh))
        eff_in_per_px = base_scale * max(0.5, self.zoom)
        if eff_in_per_px <= 0:
            return 0
        return int(round(1.0 / eff_in_per_px))

    def _compute_frame_rect(self) -> QRectF:
        pad = 24.0
        avail_w = max(80.0, self.width() - pad * 2)
        avail_h = max(80.0, self.height() - pad * 2)
        aspect = float(self.preset["width_mm"]) / float(self.preset["height_mm"])
        if avail_w / avail_h > aspect:
            fh = avail_h
            fw = fh * aspect
        else:
            fw = avail_w
            fh = fw / aspect
        return QRectF((self.width() - fw) / 2.0, (self.height() - fh) / 2.0, fw, fh)

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        bg_rect = QRectF(0, 0, self.width(), self.height())
        p.fillRect(bg_rect, QColor(self._palette.canvas_bg))

        frame = self._compute_frame_rect()

        if self._display_pm is None or self._src_w <= 0 or self._src_h <= 0:
            dash_col = QColor(255, 255, 255, 36) if self._palette.is_dark else QColor(15, 23, 42, 40)
            p.setPen(QPen(dash_col, 1.5, Qt.PenStyle.DashLine))
            p.setBrush(QColor(self._palette.card_bg))
            p.drawRoundedRect(frame, 12, 12)
            p.setPen(QColor(self._palette.text_secondary))
            font = QFont("Segoe UI", 11, QFont.Weight.DemiBold)
            p.setFont(font)
            p.drawText(
                frame.adjusted(18, 0, -18, 0),
                Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
                "Перетащите портрет сюда\nили нажмите «Выбрать фото» сверху",
            )
            p.end()
            return

        bg_col = QColor(self.bg_color) if self.bg_replace else QColor("#FFFFFF")
        p.fillRect(frame, bg_col)

        # Exact WYSIWYG affine placement matching render_cropped_id_photo()
        base_scale = max(frame.width() / self._src_w, frame.height() / self._src_h)
        eff_scale = max(0.05, base_scale * self.zoom)
        cx = frame.left() + frame.width() * (0.5 + self.pan_x)
        cy = frame.top() + frame.height() * (0.5 + self.pan_y)

        p.save()
        p.translate(cx, cy)
        p.rotate(self.fine_angle)
        p.scale(eff_scale, eff_scale)
        p.drawPixmap(QPointF(-self._src_w / 2.0, -self._src_h / 2.0), self._display_pm)
        p.restore()

        # 1:1 WYSIWYG soft white corner fade matching _apply_corner_fade() radius & Gaussian blur
        if self.corner_cut in ("right", "left"):
            p.save()
            p.setClipRect(frame)
            r_outer = frame.width() * (CORNER_FADE_RADIUS_RATIO + CORNER_FADE_BLUR_RATIO * 2.0)
            mid_stop = CORNER_FADE_RADIUS_RATIO / max(1e-4, CORNER_FADE_RADIUS_RATIO + CORNER_FADE_BLUR_RATIO * 2.0)
            inner_stop = max(
                0.0,
                (CORNER_FADE_RADIUS_RATIO - CORNER_FADE_BLUR_RATIO * 1.5)
                / max(1e-4, CORNER_FADE_RADIUS_RATIO + CORNER_FADE_BLUR_RATIO * 2.0),
            )
            corner_pt = QPointF(frame.right() if self.corner_cut == "right" else frame.left(), frame.bottom())
            grad = QRadialGradient(corner_pt, r_outer)
            grad.setColorAt(0.0, QColor(255, 255, 255, 255))
            grad.setColorAt(inner_stop, QColor(255, 255, 255, 252))
            grad.setColorAt(mid_stop, QColor(255, 255, 255, 132))
            grad.setColorAt(1.0, QColor(255, 255, 255, 0))
            p.setBrush(grad)
            p.setPen(Qt.PenStyle.NoPen)
            p.drawEllipse(corner_pt, r_outer, r_outer)
            p.restore()

        # Dark mask outside crop frame
        mask_path = QPainterPath()
        mask_path.addRect(bg_rect)
        hole = QPainterPath()
        hole.addRect(frame)
        p.fillPath(mask_path.subtracted(hole), QColor(15, 23, 42, 140))

        # Crisp frame border
        p.setPen(QPen(QColor("#FFFFFF"), 2))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(frame)

        # GOST guides overlay
        if self.show_guides:
            self._paint_gost_guides(p, frame)

        # Brief biometric target confirmation flash right after Smart GOST Auto-Fit
        if (
            self._flash_biometrics is not None
            and self._flash_biometrics.src_w == self._src_w
            and self._flash_biometrics.src_h == self._src_h
        ):
            self._paint_biometric_flash(p, frame, cx, cy, eff_scale, self._flash_biometrics)

        p.end()

    def _paint_biometric_flash(
        self,
        p: QPainter,
        frame: QRectF,
        cx: float,
        cy: float,
        eff_scale: float,
        bio: FaceBiometrics,
    ) -> None:
        th = math.radians(self.fine_angle)
        cos_t, sin_t = math.cos(th), math.sin(th)

        def _proj(pt: Tuple[float, float]) -> QPointF:
            dx = pt[0] - self._src_w / 2.0
            dy = pt[1] - self._src_h / 2.0
            rx = dx * cos_t - dy * sin_t
            ry = dx * sin_t + dy * cos_t
            return QPointF(cx + eff_scale * rx, cy + eff_scale * ry)

        p.save()
        p.setClipRect(frame)
        il = _proj(bio.left_iris)
        ir = _proj(bio.right_iris)
        crown = _proj(bio.crown)
        chin = _proj(bio.chin)

        # Iris alignment line & pupil rings
        p.setPen(QPen(QColor(34, 197, 94, 230), 1.5))
        p.drawLine(il, ir)
        p.setBrush(QColor(34, 197, 94, 180))
        p.drawEllipse(il, 4.0, 4.0)
        p.drawEllipse(ir, 4.0, 4.0)

        # Crown & chin horizontal ticks
        p.setPen(QPen(QColor(56, 189, 248, 240), 2.0))
        p.drawLine(QPointF(crown.x() - 18, crown.y()), QPointF(crown.x() + 18, crown.y()))
        p.drawLine(QPointF(chin.x() - 16, chin.y()), QPointF(chin.x() + 16, chin.y()))
        p.restore()

    def _paint_gost_guides(self, p: QPainter, frame: QRectF) -> None:
        eye_y = frame.top() + frame.height() * float(self.preset["eye_y"])
        top_y = frame.top() + frame.height() * float(self.preset["top_y"])
        chin_y = frame.top() + frame.height() * float(self.preset["chin_y"])
        mid_x = frame.center().x()

        p.setPen(QPen(QColor(255, 255, 255, 130), 1, Qt.PenStyle.DashLine))
        p.drawLine(QPointF(mid_x, frame.top()), QPointF(mid_x, frame.bottom()))

        oval_h = chin_y - top_y
        oval_w = min(frame.width() * 0.64, oval_h * 0.72)
        oval_rect = QRectF(mid_x - oval_w / 2.0, top_y, oval_w, oval_h)
        p.setPen(QPen(QColor(56, 189, 248, 210), 1.4, Qt.PenStyle.DashLine))
        p.drawEllipse(oval_rect)

        p.setPen(QPen(QColor(251, 191, 36, 215), 1.2, Qt.PenStyle.DotLine))
        p.drawLine(QPointF(frame.left(), top_y), QPointF(frame.right(), top_y))
        p.drawLine(QPointF(frame.left(), chin_y), QPointF(frame.right(), chin_y))

        # Subtle legal eye-band corridor + crisp green eye-line
        h_mm = float(self.preset["height_mm"])
        eye_min_b = float(self.preset.get("eye_min_bottom_mm", h_mm * (1.0 - float(self.preset["eye_y"])) - 2.0))
        eye_max_b = float(self.preset.get("eye_max_bottom_mm", h_mm * (1.0 - float(self.preset["eye_y"])) + 2.0))
        band_top = frame.top() + frame.height() * (1.0 - eye_max_b / h_mm)
        band_bot = frame.top() + frame.height() * (1.0 - eye_min_b / h_mm)
        if band_bot > band_top + 2.0:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(34, 197, 94, 24))
            p.drawRect(QRectF(frame.left(), band_top, frame.width(), band_bot - band_top))

        p.setPen(QPen(QColor(34, 197, 94, 240), 1.8, Qt.PenStyle.DashLine))
        p.drawLine(QPointF(frame.left(), eye_y), QPointF(frame.right(), eye_y))

        lbl_rect = QRectF(frame.left() + 6, eye_y - 18, 56, 16)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(22, 163, 74, 220))
        p.drawRoundedRect(lbl_rect, 4, 4)
        p.setPen(QColor("#FFFFFF"))
        p.setFont(QFont("Segoe UI", 8, QFont.Weight.Bold))
        p.drawText(lbl_rect, Qt.AlignmentFlag.AlignCenter, "ГЛАЗА")

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._display_pm is not None:
            self._dragging = True
            self._last_pos = event.position()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            self.setFocus()
            event.accept()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._dragging:
            delta = event.position() - self._last_pos
            self._last_pos = event.position()
            frame = self._compute_frame_rect()
            self.pan_x = max(-1.8, min(1.8, self.pan_x + delta.x() / max(1.0, frame.width())))
            self.pan_y = max(-1.8, min(1.8, self.pan_y + delta.y() / max(1.0, frame.height())))
            self.user_interacted.emit()
            self.transform_changed.emit()
            self.update()
            event.accept()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._dragging:
            self._dragging = False
            self.setCursor(Qt.CursorShape.OpenHandCursor)
            event.accept()

    def wheelEvent(self, event: QWheelEvent) -> None:
        if self._display_pm is None:
            return
        delta = event.angleDelta().y()
        if delta == 0:
            return
        factor = 1.07 if delta > 0 else 1 / 1.07
        self.zoom = max(0.5, min(5.0, self.zoom * factor))
        self.user_interacted.emit()
        self.transform_changed.emit()
        self.update()
        event.accept()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if self._display_pm is None:
            super().keyPressEvent(event)
            return
        step = 0.008 if (event.modifiers() & Qt.KeyboardModifier.ShiftModifier) else 0.015
        if event.key() == Qt.Key.Key_Left:
            self.pan_x = max(-1.8, self.pan_x - step)
        elif event.key() == Qt.Key.Key_Right:
            self.pan_x = min(1.8, self.pan_x + step)
        elif event.key() == Qt.Key.Key_Up:
            self.pan_y = max(-1.8, self.pan_y - step)
        elif event.key() == Qt.Key.Key_Down:
            self.pan_y = min(1.8, self.pan_y + step)
        else:
            super().keyPressEvent(event)
            return
        self.user_interacted.emit()
        self.transform_changed.emit()
        self.update()

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent) -> None:
        for u in event.mimeData().urls():
            if u.isLocalFile():
                p = Path(u.toLocalFile())
                if p.is_file() and p.suffix.lower().lstrip(".") in IMAGE_INPUTS:
                    self.file_dropped.emit(p)
                    event.acceptProposedAction()
                    return


class SheetDiagramWidget(QWidget):
    """Live millimeter-proportional schematic of the output print sheet (4×6″, 10×15, 13×18, A4)."""

    def __init__(self, palette: ThemePalette, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._palette = palette
        self._layout: Optional[IdSheetLayout] = None
        self._error: str = ""
        self._control_ruler: bool = False
        self.setFixedHeight(92)

    def apply_theme(self, palette: ThemePalette) -> None:
        self._palette = palette
        self.update()

    def set_layout_info(
        self,
        layout: Optional[IdSheetLayout],
        error: str = "",
        control_ruler: bool = False,
    ) -> None:
        self._layout = layout
        self._error = error
        self._control_ruler = control_ruler
        self.update()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        outer = QRectF(0.5, 0.5, self.width() - 1, self.height() - 1)
        hair_col = QColor(255, 255, 255, 20) if self._palette.is_dark else QColor(15, 23, 42, 20)
        p.setPen(QPen(hair_col, 1.0))
        p.setBrush(QColor(self._palette.tile_bg))
        p.drawRoundedRect(outer, 10, 10)

        if self._layout is None:
            p.setPen(QColor(self._palette.danger))
            p.setFont(QFont("Segoe UI", int(8.5)))
            p.drawText(
                outer.adjusted(10, 6, -10, -6),
                Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
                self._error,
            )
            p.end()
            return

        ly = self._layout
        box = QRectF(10, 10, 88, self.height() - 20)
        scale = min(box.width() / ly.sheet_w_mm, box.height() / ly.sheet_h_mm)
        sw = ly.sheet_w_mm * scale
        sh = ly.sheet_h_mm * scale
        sx = box.left() + (box.width() - sw) / 2.0
        sy = box.top() + (box.height() - sh) / 2.0

        sheet_edge = QColor(255, 255, 255, 40) if self._palette.is_dark else QColor(15, 23, 42, 36)
        p.setPen(QPen(sheet_edge, 1.0))
        p.setBrush(QColor("#FFFFFF"))
        p.drawRect(QRectF(sx, sy, sw, sh))

        slot_fill = QColor(self._palette.accent)
        slot_fill.setAlpha(46 if self._palette.is_dark else 26)
        p.setPen(QPen(QColor(self._palette.accent), 0.9))
        p.setBrush(slot_fill)
        for x0, y0, x1, y1 in ly.slot_rects_mm():
            r = QRectF(sx + x0 * scale, sy + y0 * scale, (x1 - x0) * scale, (y1 - y0) * scale)
            p.drawRect(r)

        if self._control_ruler:
            ruler = compute_control_ruler_spec(ly)
            if ruler is not None:
                p.setPen(QPen(QColor("#D97706"), 1.3))
                if ruler.orientation == "horizontal":
                    rx0 = sx + ruler.x0_mm * scale
                    ry0 = sy + ruler.y0_mm * scale
                    p.drawLine(QPointF(rx0, ry0), QPointF(rx0 + ruler.drawn_length_mm * scale, ry0))
                else:
                    rx0 = sx + ruler.x0_mm * scale
                    ry0 = sy + ruler.y0_mm * scale
                    p.drawLine(QPointF(rx0, ry0), QPointF(rx0, ry0 + ruler.drawn_length_mm * scale))

        tx = 108
        p.setPen(QColor(self._palette.text))
        p.setFont(QFont("Segoe UI", int(9.0), QFont.Weight.Bold))
        sheet_lbl = ID_SHEET_SIZES.get(ly.sheet_size, {}).get("short_label", ly.sheet_size)
        p.drawText(QRectF(tx, 12, self.width() - tx - 8, 19), Qt.AlignmentFlag.AlignLeft, f"{sheet_lbl} · {ly.cols}×{ly.rows}")

        p.setPen(QColor(self._palette.text_secondary))
        p.setFont(QFont("Segoe UI", int(8.2)))
        p.drawText(
            QRectF(tx, 33, self.width() - tx - 8, 17),
            Qt.AlignmentFlag.AlignLeft,
            f"Лист: {ly.sheet_w_mm:g}×{ly.sheet_h_mm:g} мм (1:1)",
        )

        if ly.is_calibrated:
            p.setPen(QColor(self._palette.warning))
            line3 = f"Калибр.: X {ly.scale_x * 100:.1f}% · Y {ly.scale_y * 100:.1f}%"
        else:
            p.setPen(QColor(self._palette.text_muted))
            line3 = f"Фото {ly.photo_w_mm:g}×{ly.photo_h_mm:g} мм · поля {ly.origin_x_mm:.1f}/{ly.origin_y_mm:.1f}"
        p.drawText(QRectF(tx, 53, self.width() - tx - 8, 18), Qt.AlignmentFlag.AlignLeft, line3)
        p.end()
