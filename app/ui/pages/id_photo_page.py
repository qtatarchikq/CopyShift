"""Full-window native ID Photo Studio tab («Фото на документы» + ONNX AI background) for CopyShift v2.0."""
from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from PIL import Image, ImageEnhance
from PySide6.QtCore import QObject, QPointF, QRectF, Qt, QThread, Signal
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
    QVBoxLayout,
    QWidget,
)

from app.config import IMAGE_INPUTS, get_output_dir
from app.converters.ai_bg import (
    AI_BG_MODELS,
    DEFAULT_BG_MODEL,
    composite_on_background,
    get_ai_bg_status,
    is_onnx_available,
)
from app.converters.id_photo import (
    ID_PHOTO_PRESETS,
    IdSheetLayout,
    compute_id_sheet_layout,
    get_id_photo_preset,
)
from app.converters.images import flatten_to_rgb, load_image
from app.models import IdPhotoGenerateRequest
from app.services import (
    CopyShiftCore,
    IdPhotoBundleResult,
    copy_artifact_to_dest,
    format_bytes,
    open_path_in_os,
    resolve_artifact_path,
    reveal_in_explorer,
)
from app.ui.dialogs import NativePreviewDialog
from app.ui.theme import ThemePalette
from app.ui.widgets import ModernSlider, SegmentedControl, ToggleSwitch, apply_soft_shadow, pil_to_qpixmap, safe_stop_thread


class _AiCutoutWorker(QObject):
    progress = Signal(dict)
    finished = Signal(Path, Path, str)
    failed = Signal(str)

    def __init__(self, core: CopyShiftCore, src_path: Path, model_id: str) -> None:
        super().__init__()
        self._core = core
        self._src_path = src_path
        self._model_id = model_id

    def run(self) -> None:
        try:
            rgba_path = self._core.get_or_create_ai_cutout(
                self._src_path,
                model_id=self._model_id,
                on_progress=lambda st: self.progress.emit(st),
            )
            self.finished.emit(self._src_path, rgba_path, self._model_id)
        except Exception as exc:
            self.failed.emit(str(exc))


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


class IdPhotoCanvasWidget(QWidget):
    """60fps QPainter portrait framing studio matching app/converters/id_photo.py affine math 1:1."""

    transform_changed = Signal()
    file_dropped = Signal(Path)

    def __init__(self, palette: ThemePalette, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._palette = palette
        self.setMinimumSize(360, 420)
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

        self._dragging = False
        self._last_pos = QPointF()

    def apply_theme(self, palette: ThemePalette) -> None:
        self._palette = palette
        self.update()

    def set_source_image(self, img: Optional[Image.Image]) -> None:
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

    def effective_dpi(self) -> int:
        if self._orig_pil is None or self._full_w <= 0 or self._full_h <= 0:
            return 0
        ow, oh = self._full_w, self._full_h
        if self.rotation_90 in (90, 270):
            ow, oh = oh, ow
        w_in = float(self.preset["width_mm"]) / 25.4
        h_in = float(self.preset["height_mm"]) / 25.4
        # Base cover scale maps full photo across frame; higher zoom crops tighter -> fewer source px
        base_scale = max(w_in / max(1, ow), h_in / max(1, oh))
        eff_in_per_px = base_scale * max(0.5, self.zoom)
        if eff_in_per_px <= 0:
            return 0
        return int(round(1.0 / eff_in_per_px))

    def _compute_frame_rect(self) -> QRectF:
        pad = 28.0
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

        # Studio canvas background
        bg_rect = QRectF(0, 0, self.width(), self.height())
        p.fillRect(bg_rect, QColor(self._palette.canvas_bg))

        frame = self._compute_frame_rect()

        if self._display_pm is None or self._src_w <= 0 or self._src_h <= 0:
            # Clean empty drop prompt inside frame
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
                "Перетащите портрет сюда\nили нажмите «Выбрать фото…» сверху",
            )
            p.end()
            return

        # Fill paper background behind photo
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

        # Soft white corner fade preview inside frame
        if self.corner_cut in ("right", "left"):
            p.save()
            p.setClipRect(frame)
            r = frame.width() * 0.34
            corner_pt = QPointF(frame.right() if self.corner_cut == "right" else frame.left(), frame.bottom())
            grad = QRadialGradient(corner_pt, r)
            grad.setColorAt(0.0, QColor(255, 255, 255, 255))
            grad.setColorAt(0.68, QColor(255, 255, 255, 245))
            grad.setColorAt(1.0, QColor(255, 255, 255, 0))
            p.setBrush(grad)
            p.setPen(Qt.PenStyle.NoPen)
            p.drawEllipse(corner_pt, r, r)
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

        p.end()

    def _paint_gost_guides(self, p: QPainter, frame: QRectF) -> None:
        eye_y = frame.top() + frame.height() * float(self.preset["eye_y"])
        top_y = frame.top() + frame.height() * float(self.preset["top_y"])
        chin_y = frame.top() + frame.height() * float(self.preset["chin_y"])
        mid_x = frame.center().x()

        # Vertical center symmetry axis
        p.setPen(QPen(QColor(255, 255, 255, 130), 1, Qt.PenStyle.DashLine))
        p.drawLine(QPointF(mid_x, frame.top()), QPointF(mid_x, frame.bottom()))

        # Head oval guide
        oval_h = chin_y - top_y
        oval_w = min(frame.width() * 0.64, oval_h * 0.72)
        oval_rect = QRectF(mid_x - oval_w / 2.0, top_y, oval_w, oval_h)
        p.setPen(QPen(QColor(56, 189, 248, 210), 1.4, Qt.PenStyle.DashLine))
        p.drawEllipse(oval_rect)

        # Crown & chin lines
        p.setPen(QPen(QColor(251, 191, 36, 215), 1.2, Qt.PenStyle.DotLine))
        p.drawLine(QPointF(frame.left(), top_y), QPointF(frame.right(), top_y))
        p.drawLine(QPointF(frame.left(), chin_y), QPointF(frame.right(), chin_y))

        # Green eye-line (most important for operator alignment!)
        p.setPen(QPen(QColor(34, 197, 94, 240), 1.8, Qt.PenStyle.DashLine))
        p.drawLine(QPointF(frame.left(), eye_y), QPointF(frame.right(), eye_y))

        # Crisp floating pill label for eye-line
        lbl_rect = QRectF(frame.left() + 6, eye_y - 18, 56, 16)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(22, 163, 74, 220))
        p.drawRoundedRect(lbl_rect, 4, 4)
        p.setPen(QColor("#FFFFFF"))
        p.setFont(QFont("Segoe UI", 8, QFont.Weight.Bold))
        p.drawText(lbl_rect, Qt.AlignmentFlag.AlignCenter, "ГЛАЗА")

    # Interactive pan / wheel zoom / keyboard nudge / Drag&Drop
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
        factor = 1.07 if delta > 0 else 1 / 1.07
        self.zoom = max(0.5, min(5.0, self.zoom * factor))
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
    """Live millimeter-proportional schematic of the output print sheet (10×15 or A4)."""

    def __init__(self, palette: ThemePalette, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._palette = palette
        self._layout: Optional[IdSheetLayout] = None
        self._error: str = ""
        self.setFixedHeight(92)

    def apply_theme(self, palette: ThemePalette) -> None:
        self._palette = palette
        self.update()

    def set_layout_info(self, layout: Optional[IdSheetLayout], error: str = "") -> None:
        self._layout = layout
        self._error = error
        self.update()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        # Clean borderless tonal diagram box with delicate native hairline
        outer = QRectF(0.5, 0.5, self.width() - 1, self.height() - 1)
        hair_col = QColor(255, 255, 255, 20) if self._palette.is_dark else QColor(15, 23, 42, 20)
        p.setPen(QPen(hair_col, 1.0))
        p.setBrush(QColor(self._palette.tile_bg))
        p.drawRoundedRect(outer, 10, 10)

        if self._layout is None:
            p.setPen(QColor(self._palette.danger))
            p.setFont(QFont("Inter", 9))
            p.drawText(outer.adjusted(10, 6, -10, -6), Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, self._error)
            p.end()
            return

        ly = self._layout
        # Left side: proportional miniature sheet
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

        # Right side: exact physical specs
        tx = 108
        p.setPen(QColor(self._palette.text))
        p.setFont(QFont("Segoe UI", 9.5, QFont.Weight.Bold))
        sheet_lbl = "Лист 10×15 см" if ly.sheet_w_mm <= 160 else "Лист A4 (210×297)"
        p.drawText(QRectF(tx, 14, self.width() - tx - 10, 20), Qt.AlignmentFlag.AlignLeft, f"{sheet_lbl} · {ly.cols}×{ly.rows}")

        p.setPen(QColor(self._palette.text_secondary))
        p.setFont(QFont("Segoe UI", 8.5))
        p.drawText(
            QRectF(tx, 36, self.width() - tx - 10, 18),
            Qt.AlignmentFlag.AlignLeft,
            f"Размер: {int(ly.sheet_w_mm)}×{int(ly.sheet_h_mm)} мм (1:1)",
        )
        p.setPen(QColor(self._palette.text_muted))
        p.drawText(
            QRectF(tx, 56, self.width() - tx - 10, 18),
            Qt.AlignmentFlag.AlignLeft,
            f"Фото {ly.photo_w_mm:g}×{ly.photo_h_mm:g} мм · поля {ly.origin_x_mm:.1f}/{ly.origin_y_mm:.1f} мм",
        )
        p.end()


class IdPhotoPage(QWidget):
    """Full-window native ID Photo Studio tab."""

    toast_requested = Signal(str, str)
    history_changed = Signal()

    def __init__(self, core: CopyShiftCore, palette: ThemePalette, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._core = core
        self._palette = palette
        self._src_path: Optional[Path] = None
        self._nobg_path: Optional[Path] = None
        self._nobg_model_id: str = ""
        self._preset_id: str = "35x45"
        self._preset_btns: Dict[str, QPushButton] = {}
        self._bg_swatches: Dict[str, QPushButton] = {}
        self._last_result: Optional[IdPhotoBundleResult] = None
        self._ai_busy = False
        self._gen_busy = False
        self._ai_thread: Optional[QThread] = None
        self._gen_thread: Optional[QThread] = None

        self._build_ui()
        self._select_preset("35x45")
        self._refresh_ai_models_ui()
        self.apply_theme(palette)

    def _build_ui(self) -> None:
        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ==== LEFT / CENTER INTERACTIVE STUDIO STAGE ====
        stage_wrap = QWidget()
        stage = QVBoxLayout(stage_wrap)
        stage.setContentsMargins(18, 14, 16, 16)
        stage.setSpacing(10)

        # Clean tonal top toolbar
        bar = QFrame()
        bar.setObjectName("TonalCard")
        bar_lay = QHBoxLayout(bar)
        bar_lay.setContentsMargins(9, 6, 9, 6)
        bar_lay.setSpacing(7)

        btn_pick = QPushButton("Выбрать фото")
        btn_pick.setObjectName("PrimaryBtn")
        btn_pick.setStyleSheet("padding: 5px 10px; font-size: 12px;")
        btn_pick.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_pick.clicked.connect(self._choose_photo)

        self._file_lbl = QLabel("Фото не выбрано")
        self._file_lbl.setObjectName("MutedLabel")
        self._file_lbl.setMinimumWidth(0)
        self._file_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

        self._dpi_badge = QLabel("ГОСТ 1:1")
        self._dpi_badge.setObjectName("PillNeutral")

        self._chk_guides = ToggleSwitch("Сетка", checked=True)
        self._chk_guides.setToolTip("Показать сетку и овал ГОСТ")
        self._chk_guides.toggled.connect(self._toggle_guides)

        btn_rot = QPushButton("↻ 90°")
        btn_rot.setObjectName("SecondaryBtn")
        btn_rot.setStyleSheet("padding: 5px 8px; font-size: 12px;")
        btn_rot.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_rot.setToolTip("Повернуть фото на 90° по часовой")
        btn_rot.clicked.connect(self._rotate_90)

        btn_reset = QPushButton("Сброс")
        btn_reset.setObjectName("GhostBtn")
        btn_reset.setStyleSheet("padding: 5px 7px; font-size: 12px;")
        btn_reset.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_reset.setToolTip("Сбросить масштаб, сдвиг, поворот и цвет")
        btn_reset.clicked.connect(self._reset_framing)

        bar_lay.addWidget(btn_pick)
        bar_lay.addWidget(self._file_lbl, 1)
        bar_lay.addWidget(self._dpi_badge)
        bar_lay.addWidget(self._chk_guides)
        bar_lay.addWidget(btn_rot)
        bar_lay.addWidget(btn_reset)
        stage.addWidget(bar)

        # Interactive QPainter Canvas (clean rounded studio viewport)
        canvas_wrap = QFrame()
        canvas_wrap.setObjectName("Card")
        cw_lay = QVBoxLayout(canvas_wrap)
        cw_lay.setContentsMargins(0, 0, 0, 0)
        self._canvas = IdPhotoCanvasWidget(self._palette)
        self._canvas.transform_changed.connect(self._sync_sliders_from_canvas)
        self._canvas.file_dropped.connect(self.load_photo)
        cw_lay.addWidget(self._canvas, 1)
        stage.addWidget(canvas_wrap, 1)

        # Bottom framing & retouch bar with custom ModernSliders & sliding SegmentedControls
        adj = QFrame()
        adj.setObjectName("TonalCard")
        adj_lay = QGridLayout(adj)
        adj_lay.setContentsMargins(14, 10, 14, 10)
        adj_lay.setHorizontalSpacing(14)
        adj_lay.setVerticalSpacing(7)

        self._lbl_zoom = QLabel("Масштаб: 100%")
        self._lbl_zoom.setObjectName("FieldLabel")
        self._sld_zoom = ModernSlider(Qt.Orientation.Horizontal)
        self._sld_zoom.setRange(50, 500)
        self._sld_zoom.setValue(100)
        self._sld_zoom.valueChanged.connect(self._on_zoom_slider)

        self._lbl_angle = QLabel("Наклон: 0.0°")
        self._lbl_angle.setObjectName("FieldLabel")
        self._sld_angle = ModernSlider(Qt.Orientation.Horizontal)
        self._sld_angle.setRange(-150, 150)
        self._sld_angle.setValue(0)
        self._sld_angle.valueChanged.connect(self._on_angle_slider)

        self._lbl_bright = QLabel("Яркость: 100%")
        self._lbl_bright.setObjectName("FieldLabel")
        self._sld_bright = ModernSlider(Qt.Orientation.Horizontal)
        self._sld_bright.setRange(70, 140)
        self._sld_bright.setValue(100)
        self._sld_bright.valueChanged.connect(self._on_tone_slider)

        self._lbl_contrast = QLabel("Контраст: 100%")
        self._lbl_contrast.setObjectName("FieldLabel")
        self._sld_contrast = ModernSlider(Qt.Orientation.Horizontal)
        self._sld_contrast.setRange(70, 140)
        self._sld_contrast.setValue(100)
        self._sld_contrast.valueChanged.connect(self._on_tone_slider)

        adj_lay.addWidget(self._lbl_zoom, 0, 0)
        adj_lay.addWidget(self._sld_zoom, 0, 1)
        adj_lay.addWidget(self._lbl_angle, 0, 2)
        adj_lay.addWidget(self._sld_angle, 0, 3)

        adj_lay.addWidget(self._lbl_bright, 1, 0)
        adj_lay.addWidget(self._sld_bright, 1, 1)
        adj_lay.addWidget(self._lbl_contrast, 1, 2)
        adj_lay.addWidget(self._sld_contrast, 1, 3)
        adj_lay.setColumnStretch(1, 1)
        adj_lay.setColumnStretch(3, 1)

        style_row = QHBoxLayout()
        style_row.setSpacing(10)
        self._seg_bw = SegmentedControl([("original", "Цветное"), ("grayscale", "Ч/Б")], initial="original")
        self._seg_bw.changed.connect(self._on_style_changed)

        lbl_corner = QLabel("Уголок:")
        lbl_corner.setObjectName("FieldLabel")
        self._seg_corner = SegmentedControl([("none", "Нет"), ("right", "Правый"), ("left", "Левый")], initial="none")
        self._seg_corner.changed.connect(self._on_style_changed)

        style_row.addWidget(self._seg_bw, 2)
        style_row.addWidget(lbl_corner)
        style_row.addWidget(self._seg_corner, 3)
        adj_lay.addLayout(style_row, 2, 0, 1, 4)

        stage.addWidget(adj)
        root.addWidget(stage_wrap, 1)

        # ==== RIGHT SEAMLESS STUDIO INSPECTOR ====
        panel = QFrame()
        panel.setObjectName("InspectorPane")
        panel.setFixedWidth(352)
        p_root = QVBoxLayout(panel)
        p_root.setContentsMargins(16, 14, 16, 16)
        p_root.setSpacing(10)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body = QWidget()
        b_lay = QVBoxLayout(body)
        b_lay.setContentsMargins(0, 0, 2, 0)
        b_lay.setSpacing(11)

        # 1. Document standard
        s1_lbl = QLabel("1 · ФОРМАТ ДОКУМЕНТА")
        s1_lbl.setObjectName("MicroHeader")
        b_lay.addWidget(s1_lbl)

        p_grid = QGridLayout()
        p_grid.setSpacing(6)
        short_subs = {
            "3x4": "Медкнижка, пропуск",
            "35x45": "Паспорт РФ / Виза",
            "4x6": "Удостоверения",
            "5x5": "Виза США",
        }
        for idx, pr in enumerate(ID_PHOTO_PRESETS):
            btn = QPushButton(f"{pr['name']}\n{short_subs.get(pr['id'], '')}")
            btn.setObjectName("FormatCardBtn")
            btn.setCheckable(True)
            btn.setMinimumWidth(0)
            btn.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setMinimumHeight(46)
            btn.setToolTip(pr["subtitle"])
            btn.clicked.connect(lambda _c, pid=pr["id"]: self._select_preset(pid))
            self._preset_btns[pr["id"]] = btn
            p_grid.addWidget(btn, idx // 2, idx % 2)
        b_lay.addLayout(p_grid)

        # 2. Local ONNX AI Background Replacement
        s2_lbl = QLabel("2 · ФОН (ЛОКАЛЬНЫЙ ИИ · ONNX)")
        s2_lbl.setObjectName("MicroHeader")
        b_lay.addWidget(s2_lbl)

        ai_box = QWidget()
        ai_lay = QVBoxLayout(ai_box)
        ai_lay.setContentsMargins(0, 0, 0, 0)
        ai_lay.setSpacing(7)

        self._cmb_ai_model = QComboBox()
        self._cmb_ai_model.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._cmb_ai_model.setMinimumContentsLength(10)
        ai_lay.addWidget(self._cmb_ai_model)

        self._btn_ai_cut = QPushButton("Вырезать и заменить фон (ИИ)")
        self._btn_ai_cut.setObjectName("SecondaryBtn")
        self._btn_ai_cut.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_ai_cut.clicked.connect(self._run_ai_bg_removal)
        ai_lay.addWidget(self._btn_ai_cut)

        self._ai_progress = QProgressBar()
        self._ai_progress.setRange(0, 100)
        self._ai_progress.setVisible(False)
        ai_lay.addWidget(self._ai_progress)

        sw_row = QHBoxLayout()
        sw_row.setSpacing(5)
        for key, title, _hex_col in (
            ("orig", "Ориг", None),
            ("#FFFFFF", "Белый", "#FFFFFF"),
            ("#F0F2F5", "Серый", "#F0F2F5"),
            ("#E2F0FF", "Голуб", "#E2F0FF"),
        ):
            sb = QPushButton(title)
            sb.setObjectName("SwatchBtn")
            sb.setCheckable(True)
            sb.setMinimumWidth(0)
            sb.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            sb.setCursor(Qt.CursorShape.PointingHandCursor)
            sb.clicked.connect(lambda _c, k=key: self._select_bg_swatch(k))
            self._bg_swatches[key] = sb
            sw_row.addWidget(sb, 1)
        self._bg_swatches["orig"].setChecked(True)

        btn_custom_col = QPushButton("+")
        btn_custom_col.setObjectName("SecondaryBtn")
        btn_custom_col.setFixedWidth(32)
        btn_custom_col.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_custom_col.setStyleSheet("padding: 4px 0px; font-weight: 700; font-size: 14px;")
        btn_custom_col.setToolTip("Выбрать свой цвет фона")
        btn_custom_col.clicked.connect(self._pick_custom_bg)
        sw_row.addWidget(btn_custom_col)
        ai_lay.addLayout(sw_row)

        self._ai_hint = QLabel("Локальный CPU без облака · BiRefNet Pro и Silueta предустановлены офлайн")
        self._ai_hint.setObjectName("MutedLabel")
        self._ai_hint.setWordWrap(True)
        self._ai_hint.setStyleSheet("font-size: 11px;")
        ai_lay.addWidget(self._ai_hint)
        b_lay.addWidget(ai_box)

        # 3. Sheet & Print settings
        s3_lbl = QLabel("3 · ЛИСТ ПЕЧАТИ (МАСШТАБ 1:1)")
        s3_lbl.setObjectName("MicroHeader")
        b_lay.addWidget(s3_lbl)

        self._diagram = SheetDiagramWidget(self._palette)
        b_lay.addWidget(self._diagram)

        row_sh = QHBoxLayout()
        row_sh.setSpacing(6)
        self._seg_sheet = SegmentedControl([("10x15", "10×15"), ("a4", "A4")], initial="10x15")
        self._seg_sheet.changed.connect(self._recalc_layout)
        self._seg_count = SegmentedControl([("4", "4 шт"), ("6", "6 шт"), ("8", "8 шт")], initial="6")
        self._seg_count.changed.connect(self._recalc_layout)
        row_sh.addWidget(self._seg_sheet, 2)
        row_sh.addWidget(self._seg_count, 3)
        b_lay.addLayout(row_sh)

        row_gap_cut = QHBoxLayout()
        row_gap_cut.setSpacing(6)
        self._cmb_gap = QComboBox()
        self._cmb_gap.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._cmb_gap.setMinimumContentsLength(8)
        for val, lbl in ((0.0, "Зазор 0 мм"), (2.0, "Зазор 2 мм"), (3.0, "Зазор 3 мм")):
            self._cmb_gap.addItem(lbl, val)
        self._cmb_gap.setCurrentIndex(1)
        self._cmb_gap.currentIndexChanged.connect(self._recalc_layout)

        self._cmb_cut = QComboBox()
        self._cmb_cut.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._cmb_cut.setMinimumContentsLength(8)
        for val, lbl in (("corners", "Линии: уголки"), ("grid", "Линии: сетка"), ("none", "Без линий реза")):
            self._cmb_cut.addItem(lbl, val)
        row_gap_cut.addWidget(self._cmb_gap, 1)
        row_gap_cut.addWidget(self._cmb_cut, 1)
        b_lay.addLayout(row_gap_cut)

        row_fmt_dpi = QHBoxLayout()
        row_fmt_dpi.setSpacing(6)
        self._seg_out = SegmentedControl([("pdf", "PDF"), ("jpg", "JPG"), ("both", "Оба")], initial="pdf")
        self._seg_dpi = SegmentedControl([("300", "300 DPI"), ("600", "600")], initial="300")
        row_fmt_dpi.addWidget(self._seg_out, 3)
        row_fmt_dpi.addWidget(self._seg_dpi, 2)
        b_lay.addLayout(row_fmt_dpi)

        self._chk_digital = ToggleSwitch("Добавить 1 фото для Госуслуг", checked=False)
        b_lay.addWidget(self._chk_digital)

        b_lay.addStretch(1)
        scroll.setWidget(body)
        p_root.addWidget(scroll, 1)

        # Result strip
        self._res_box = QFrame()
        self._res_box.setObjectName("TonalCard")
        self._res_box.setVisible(False)
        rl = QVBoxLayout(self._res_box)
        rl.setContentsMargins(10, 8, 10, 8)
        rl.setSpacing(6)
        self._res_lbl = QLabel("")
        self._res_lbl.setWordWrap(True)
        self._res_lbl.setStyleSheet("font-weight: 700; font-size: 12px;")
        rl.addWidget(self._res_lbl)

        ra = QHBoxLayout()
        ra.setSpacing(6)
        b_open = QPushButton("Открыть")
        b_open.setObjectName("SuccessBtn")
        b_open.setCursor(Qt.CursorShape.PointingHandCursor)
        b_open.clicked.connect(self._open_result)
        b_prev = QPushButton("Просмотр")
        b_prev.setObjectName("SecondaryBtn")
        b_prev.setCursor(Qt.CursorShape.PointingHandCursor)
        b_prev.clicked.connect(self._preview_result)
        b_save = QPushButton("На флешку")
        b_save.setObjectName("SecondaryBtn")
        b_save.setCursor(Qt.CursorShape.PointingHandCursor)
        b_save.clicked.connect(self._save_result)
        ra.addWidget(b_open)
        ra.addWidget(b_prev)
        ra.addWidget(b_save)
        rl.addLayout(ra)
        p_root.addWidget(self._res_box)

        # Sticky Generate CTA
        self._btn_generate = QPushButton("Собрать лист для печати")
        self._btn_generate.setObjectName("PrimaryBtn")
        self._btn_generate.setMinimumHeight(44)
        self._btn_generate.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_generate.clicked.connect(self._generate_sheet)
        apply_soft_shadow(self._btn_generate, blur=14.0, offset_y=3.0, color=QColor(0, 0, 0, 28))
        p_root.addWidget(self._btn_generate)

        root.addWidget(panel)

    # ==== Photo Loading ====
    def _choose_photo(self) -> None:
        exts = " ".join(f"*.{e}" for e in sorted(IMAGE_INPUTS))
        chosen, _ = QFileDialog.getOpenFileName(
            self,
            "Выберите портретное фото",
            "",
            f"Изображения ({exts});;Все файлы (*.*)",
        )
        if chosen:
            self.load_photo(Path(chosen))

    def load_photo(self, path: Path) -> None:
        if not path.is_file():
            return
        try:
            raw = load_image(path, dpi=300)
            rgb = flatten_to_rgb(raw)
            if rgb is not raw:
                raw.close()
        except Exception as exc:
            self.toast_requested.emit(f"Не удалось открыть фото: {exc}", "error")
            return

        self._src_path = path
        self._nobg_path = None
        self._nobg_model_id = ""
        self._res_box.setVisible(False)
        self._file_lbl.setText(path.name)
        self._file_lbl.setToolTip(f"{path} ({rgb.width}×{rgb.height} px)")
        self._canvas.set_source_image(rgb)
        self._select_bg_swatch("orig", silent=True)
        self._sync_sliders_from_canvas()

    # ==== Preset & Layout ====
    def _select_preset(self, preset_id: str) -> None:
        self._preset_id = preset_id
        pr = get_id_photo_preset(preset_id)
        for pid, btn in self._preset_btns.items():
            btn.setChecked(pid == preset_id)
        self._canvas.preset = pr
        self._canvas.update()
        self._seg_sheet.set_value(str(pr["default_sheet"]))
        self._seg_count.set_value(str(pr["default_count"]))
        self._recalc_layout()
        self._update_dpi_badge()

    def _recalc_layout(self) -> None:
        pr = get_id_photo_preset(self._preset_id)
        sheet = self._seg_sheet.value()
        count = int(self._seg_count.value() or 6)
        gap = float(self._cmb_gap.currentData() if self._cmb_gap.currentData() is not None else 2.0)

        try:
            ly = compute_id_sheet_layout(pr["width_mm"], pr["height_mm"], sheet, count, gap)
            self._diagram.set_layout_info(ly)
        except ValueError as exc:
            if sheet == "10x15":
                # Auto-upgrade to A4 smoothly when physical millimeter dimensions exceed 10x15
                self._seg_sheet.set_value("a4")
                try:
                    ly = compute_id_sheet_layout(pr["width_mm"], pr["height_mm"], "a4", count, gap)
                    self._diagram.set_layout_info(ly)
                    self.toast_requested.emit("Автоматически выбран лист A4 (для сохранения 1:1 мм)", "info")
                    return
                except ValueError as exc2:
                    self._diagram.set_layout_info(None, str(exc2))
                    return
            self._diagram.set_layout_info(None, str(exc))

    # ==== Canvas Controls ====
    def _toggle_guides(self, checked: bool) -> None:
        self._canvas.show_guides = checked
        self._canvas.update()

    def _rotate_90(self) -> None:
        self._canvas.rotation_90 = (self._canvas.rotation_90 + 90) % 360
        self._canvas.refresh_preview()
        self._update_dpi_badge()

    def _reset_framing(self) -> None:
        self._canvas.reset_framing()
        self._canvas.refresh_preview()
        self._sync_sliders_from_canvas()

    def _on_zoom_slider(self, val: int) -> None:
        self._canvas.zoom = val / 100.0
        self._lbl_zoom.setText(f"Масштаб: {val}%")
        self._canvas.update()
        self._update_dpi_badge()

    def _on_angle_slider(self, val: int) -> None:
        self._canvas.fine_angle = val / 10.0
        self._lbl_angle.setText(f"Наклон: {self._canvas.fine_angle:+.1f}°")
        self._canvas.update()

    def _on_tone_slider(self) -> None:
        b = self._sld_bright.value()
        c = self._sld_contrast.value()
        self._canvas.brightness = b / 100.0
        self._canvas.contrast = c / 100.0
        self._lbl_bright.setText(f"Яркость: {b}%")
        self._lbl_contrast.setText(f"Контраст: {c}%")
        self._canvas.refresh_preview()

    def _on_style_changed(self) -> None:
        self._canvas.color_mode = self._seg_bw.value()
        self._canvas.corner_cut = self._seg_corner.value()
        self._canvas.refresh_preview()

    def _sync_sliders_from_canvas(self) -> None:
        z_pct = int(round(self._canvas.zoom * 100))
        self._sld_zoom.blockSignals(True)
        self._sld_zoom.setValue(max(50, min(500, z_pct)))
        self._sld_zoom.blockSignals(False)
        self._lbl_zoom.setText(f"Масштаб: {z_pct}%")

        ang = int(round(self._canvas.fine_angle * 10))
        self._sld_angle.blockSignals(True)
        self._sld_angle.setValue(max(-150, min(150, ang)))
        self._sld_angle.blockSignals(False)
        self._lbl_angle.setText(f"Наклон: {self._canvas.fine_angle:+.1f}°")

        self._sld_bright.blockSignals(True)
        self._sld_bright.setValue(int(round(self._canvas.brightness * 100)))
        self._sld_bright.blockSignals(False)
        self._lbl_bright.setText(f"Яркость: {int(round(self._canvas.brightness * 100))}%")

        self._sld_contrast.blockSignals(True)
        self._sld_contrast.setValue(int(round(self._canvas.contrast * 100)))
        self._sld_contrast.blockSignals(False)
        self._lbl_contrast.setText(f"Контраст: {int(round(self._canvas.contrast * 100))}%")

        self._update_dpi_badge()

    def _update_dpi_badge(self) -> None:
        dpi = self._canvas.effective_dpi()
        if dpi <= 0:
            self._dpi_badge.setText("ГОСТ 1:1")
            self._dpi_badge.setToolTip("Точный размер в миллиметрах 1:1")
            self._dpi_badge.setObjectName("PillNeutral")
        elif dpi >= 280:
            self._dpi_badge.setText(f"{dpi} DPI")
            self._dpi_badge.setToolTip(f"{dpi} DPI · Отличное качество для печати")
            self._dpi_badge.setObjectName("PillSuccess")
        elif dpi >= 180:
            self._dpi_badge.setText(f"{dpi} DPI")
            self._dpi_badge.setToolTip(f"{dpi} DPI · Допустимое качество для печати")
            self._dpi_badge.setObjectName("PillWarning")
        else:
            self._dpi_badge.setText(f"{dpi} DPI")
            self._dpi_badge.setToolTip(f"{dpi} DPI · Низкое разрешение — лучше выбрать фото чётче")
            self._dpi_badge.setObjectName("PillDanger")
        self._dpi_badge.style().unpolish(self._dpi_badge)
        self._dpi_badge.style().polish(self._dpi_badge)

    # ==== ONNX AI Background Removal ====
    def refresh_ai_models(self) -> None:
        self._refresh_ai_models_ui()

    def _refresh_ai_models_ui(self) -> None:
        st = get_ai_bg_status()
        cur_data = self._cmb_ai_model.currentData() or DEFAULT_BG_MODEL
        self._cmb_ai_model.clear()
        for m in st["models"]:
            tag = " ✓" if m["installed"] else " ↓"
            self._cmb_ai_model.addItem(f"{m['name']}{tag}", m["id"])
        idx = self._cmb_ai_model.findData(cur_data)
        if idx >= 0:
            self._cmb_ai_model.setCurrentIndex(idx)
        if not is_onnx_available():
            self._btn_ai_cut.setEnabled(False)
            self._ai_hint.setText("ONNX Runtime недоступен в текущей сборке.")

    def _select_bg_swatch(self, key: str, silent: bool = False) -> None:
        if key == "orig":
            for k, btn in self._bg_swatches.items():
                btn.setChecked(k == "orig")
            self._canvas.bg_replace = False
            self._canvas.refresh_preview()
            return

        if self._src_path is None:
            for k, btn in self._bg_swatches.items():
                btn.setChecked(k == "orig")
            if not silent:
                self.toast_requested.emit("Сначала выберите портретное фото", "warning")
            return

        for k, btn in self._bg_swatches.items():
            btn.setChecked(k == key)
        self._canvas.bg_color = key
        cur_model = str(self._cmb_ai_model.currentData() or DEFAULT_BG_MODEL)
        if self._nobg_path and self._nobg_path.is_file() and self._nobg_model_id == cur_model:
            self._canvas.bg_replace = True
            self._canvas.refresh_preview()
        elif not silent:
            self._run_ai_bg_removal(target_hex=key)

    def _pick_custom_bg(self) -> None:
        if self._src_path is None:
            self.toast_requested.emit("Сначала выберите портретное фото", "warning")
            return
        col = QColorDialog.getColor(QColor(self._canvas.bg_color), self, "Выберите цвет фона")
        if col.isValid():
            hex_c = col.name().upper()
            for btn in self._bg_swatches.values():
                btn.setChecked(False)
            self._canvas.bg_color = hex_c
            cur_model = str(self._cmb_ai_model.currentData() or DEFAULT_BG_MODEL)
            if self._nobg_path and self._nobg_path.is_file() and self._nobg_model_id == cur_model:
                self._canvas.bg_replace = True
                self._canvas.refresh_preview()
            else:
                self._run_ai_bg_removal(target_hex=hex_c)

    def _run_ai_bg_removal(self, target_hex: Optional[str] = None) -> None:
        if self._src_path is None:
            self.toast_requested.emit("Сначала выберите портретное фото", "warning")
            return
        if self._ai_busy:
            return
        if target_hex:
            self._canvas.bg_color = target_hex
        elif not self._canvas.bg_replace:
            self._canvas.bg_color = "#FFFFFF"

        model_id = str(self._cmb_ai_model.currentData() or DEFAULT_BG_MODEL)
        self._ai_busy = True
        self._btn_ai_cut.setEnabled(False)
        self._btn_ai_cut.setText("Обработка ИИ на CPU…")
        self._ai_progress.setVisible(True)
        self._ai_progress.setValue(10)

        thread = QThread(self)
        worker = _AiCutoutWorker(self._core, self._src_path, model_id)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.progress.connect(self._on_ai_progress)
        worker.finished.connect(self._on_ai_finished)
        worker.failed.connect(self._on_ai_failed)
        worker.finished.connect(thread.quit)
        worker.failed.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        worker.failed.connect(worker.deleteLater)
        thread.finished.connect(lambda t=thread: self._clear_thread_ref("_ai_thread", "_ai_worker", t))
        thread.finished.connect(thread.deleteLater)
        self._ai_thread = thread
        self._ai_worker = worker
        thread.start()

    def _on_ai_progress(self, status: Dict[str, Any]) -> None:
        pct = int(status.get("progress_pct") or 0)
        self._ai_progress.setValue(max(5, pct))
        if status.get("downloading"):
            self._btn_ai_cut.setText(f"Скачиваем ИИ-модель ({pct}%)…")

    def _on_ai_finished(self, src_path: Path, rgba_path: Path, model_id: str) -> None:
        self._ai_busy = False
        self._btn_ai_cut.setEnabled(True)
        self._btn_ai_cut.setText("Вырезать и заменить фон (ИИ)")
        self._ai_progress.setVisible(False)
        self._refresh_ai_models_ui()
        # Ignore stale cutout if user switched to a different portrait while ONNX was running
        if self._src_path != src_path:
            return
        self._nobg_path = rgba_path
        self._nobg_model_id = model_id

        try:
            with Image.open(rgba_path) as im:
                im.load()
                rgba_copy = im.convert("RGBA")
            self._canvas.bg_replace = True
            self._canvas.set_ai_rgba(rgba_copy)
            for k, btn in self._bg_swatches.items():
                btn.setChecked(k == self._canvas.bg_color)
            self.toast_requested.emit("Фон успешно вырезан! Теперь можно мгновенно менять цвет фона.", "success")
        except Exception as exc:
            self.toast_requested.emit(f"Ошибка отображения маски: {exc}", "error")

    def _on_ai_failed(self, err: str) -> None:
        self._ai_busy = False
        self._btn_ai_cut.setEnabled(True)
        self._btn_ai_cut.setText("Вырезать и заменить фон (ИИ)")
        self._ai_progress.setVisible(False)
        self.toast_requested.emit(err, "error")

    # ==== Generate Bundle ====
    def _generate_sheet(self) -> None:
        if self._src_path is None:
            self._choose_photo()
            return
        if self._gen_busy:
            return

        cut_val = str(self._cmb_cut.currentData() or "corners")
        req = IdPhotoGenerateRequest(
            file_id="studio",
            preset_id=self._preset_id,  # type: ignore[arg-type]
            rotation_90=self._canvas.rotation_90,  # type: ignore[arg-type]
            fine_angle=round(self._canvas.fine_angle, 2),
            zoom=round(self._canvas.zoom, 4),
            pan_x=round(self._canvas.pan_x, 4),
            pan_y=round(self._canvas.pan_y, 4),
            brightness=round(self._canvas.brightness, 2),
            contrast=round(self._canvas.contrast, 2),
            color_mode=self._canvas.color_mode,  # type: ignore[arg-type]
            corner_cut=self._canvas.corner_cut,  # type: ignore[arg-type]
            bg_replace=self._canvas.bg_replace,
            bg_color=self._canvas.bg_color,
            bg_model_id=str(self._cmb_ai_model.currentData() or DEFAULT_BG_MODEL),  # type: ignore[arg-type]
            sheet_size=self._seg_sheet.value(),  # type: ignore[arg-type]
            count=int(self._seg_count.value() or 6),  # type: ignore[arg-type]
            gap_mm=float(self._cmb_gap.currentData() if self._cmb_gap.currentData() is not None else 2.0),
            cut_lines=(cut_val != "none"),
            cut_style=("grid" if cut_val == "grid" else "corners"),
            output_format=self._seg_out.value(),  # type: ignore[arg-type]
            dpi=int(self._seg_dpi.value() or 300),  # type: ignore[arg-type]
            include_single_digital=self._chk_digital.isChecked(),
        )

        self._gen_busy = True
        self._btn_generate.setEnabled(False)
        self._btn_generate.setText("Собираем лист 1:1…")

        thread = QThread(self)
        worker = _IdGenerateWorker(self._core, self._src_path, req, self._nobg_path)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.finished.connect(self._on_generate_done)
        worker.failed.connect(self._on_generate_failed)
        worker.finished.connect(thread.quit)
        worker.failed.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        worker.failed.connect(worker.deleteLater)
        thread.finished.connect(lambda t=thread: self._clear_thread_ref("_gen_thread", "_gen_worker", t))
        thread.finished.connect(thread.deleteLater)
        self._gen_thread = thread
        self._gen_worker = worker
        thread.start()

    def _clear_thread_ref(self, attr_t: str, attr_w: str, thread: QThread) -> None:
        if getattr(self, attr_t, None) is thread:
            setattr(self, attr_t, None)
            setattr(self, attr_w, None)

    def shutdown(self) -> None:
        safe_stop_thread(self._ai_thread, timeout_ms=3000)
        safe_stop_thread(self._gen_thread, timeout_ms=3000)
        self._ai_thread = None
        self._gen_thread = None
        self._canvas.set_source_image(None)

    def _on_generate_done(self, res: IdPhotoBundleResult) -> None:
        self._gen_busy = False
        self._btn_generate.setEnabled(True)
        self._btn_generate.setText("Собрать лист для печати")
        self._last_result = res
        self._res_lbl.setText(f"Готово: {res.title} ({res.sheet_summary})")
        self._res_box.setVisible(True)
        self.history_changed.emit()
        self.toast_requested.emit(f"Лист собран за {res.duration_ms / 1000:.1f} с и добавлен в Историю", "success")

    def _on_generate_failed(self, err: str) -> None:
        self._gen_busy = False
        self._btn_generate.setEnabled(True)
        self._btn_generate.setText("Собрать лист для печати")
        self.toast_requested.emit(f"Не удалось собрать лист: {err}", "error")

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
        p = self._primary_result_path()
        if not p:
            return
        ext = p.suffix.lstrip(".")
        filt = f"Файл .{ext.upper()} (*.{ext});;Все файлы (*.*)" if ext else "Все файлы (*.*)"
        dest, _ = QFileDialog.getSaveFileName(self, "Сохранить лист фото", str(get_output_dir() / p.name), filt)
        if dest:
            try:
                saved = copy_artifact_to_dest(p, Path(dest))
                self.toast_requested.emit(f"Сохранено: {saved.name}", "success")
            except OSError as exc:
                self.toast_requested.emit(str(exc), "error")

    def apply_theme(self, palette: ThemePalette) -> None:
        self._palette = palette
        self._canvas.apply_theme(palette)
        self._diagram.apply_theme(palette)
        for sld in (self._sld_zoom, self._sld_angle, self._sld_bright, self._sld_contrast):
            sld.set_theme(palette.is_dark, palette.accent)
        for seg in (self._seg_bw, self._seg_corner, self._seg_sheet, self._seg_count, self._seg_out, self._seg_dpi):
            seg.set_theme(palette.is_dark, palette.accent)
        for sw in (self._chk_guides, self._chk_digital):
            sw.set_theme(palette.accent, palette.is_dark, palette.text_secondary)
