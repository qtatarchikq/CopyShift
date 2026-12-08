"""Full-window native ID Photo Studio tab («Фото на документы» 1:1 + Smart GOST Auto-Fit + Calibration + Print 1:1)."""
from __future__ import annotations

import threading
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from PIL import Image
from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtGui import QColor, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QColorDialog,
    QComboBox,
    QDialog,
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

from app.config import IMAGE_INPUTS, get_id_print_config, get_output_dir, save_id_print_config
from app.converters.ai_bg import (
    DEFAULT_BG_MODEL,
    get_ai_bg_status,
    is_onnx_available,
)
from app.converters.ai_face_gost import (
    FaceBiometrics,
    GostAutoFitResult,
    evaluate_gost_compliance,
    solve_gost_framing,
)
from app.converters.id_photo import (
    ID_PHOTO_PRESETS,
    ID_SHEET_SIZES,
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
    open_path_in_os,
    resolve_artifact_path,
)
from app.ui.dialogs import NativePreviewDialog, PrinterCalibrationDialog
from app.ui.pages.id_photo_canvas import (
    IdPhotoCanvasWidget,
    SheetDiagramWidget,
    _AiCutoutWorker,
    _GostAutoFitWorker,
    _IdGenerateWorker,
    _IdPrintRenderWorker,
)
from app.ui.print_service import print_id_photo_sheet
from app.ui.theme import ThemePalette
from app.ui.widgets import (
    ModernSlider,
    SegmentedControl,
    ToggleSwitch,
    apply_soft_shadow,
    clear_layout,
    safe_stop_thread,
)


class IdPhotoPage(QWidget):
    """Full-window native ID Photo Studio tab with 1:1 print accuracy & Smart GOST Auto-Fit."""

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
        self._print_busy = False
        self._gost_busy = False
        self._ai_thread: Optional[QThread] = None
        self._gen_thread: Optional[QThread] = None
        self._print_thread: Optional[QThread] = None
        self._gost_thread: Optional[QThread] = None
        self._gost_cancel_ev: Optional[threading.Event] = None
        self._ai_cancel_ev: Optional[threading.Event] = None
        self._pending_gost_retrigger: Optional[bool] = None

        # Persisted 1:1 calibration & auto-fit preferences
        cfg = get_id_print_config()
        self._scale_x: float = float(cfg["scale_x"])
        self._scale_y: float = float(cfg["scale_y"])
        self._default_sheet: str = str(cfg["sheet_size"])
        self._control_ruler: bool = bool(cfg["control_ruler"])
        self._auto_fit_on_load: bool = bool(cfg["auto_fit_on_load"])

        # Biometric cache & live GOST compliance state
        self._biometrics_cache: Dict[Tuple[Path, int, bool, int], FaceBiometrics] = {}
        self._active_bio: Optional[FaceBiometrics] = None
        self._face_index: int = 0
        self._manual_override: bool = False
        self._uniform_bg_safe: bool = False

        self._build_ui()
        self._select_preset("35x45", initial=True)
        self._refresh_ai_models_ui()
        self._sync_calibration_btn()
        self.apply_theme(palette)

        self._sc_gost = QShortcut(QKeySequence("Ctrl+G"), self)
        self._sc_gost.activated.connect(lambda: self._run_gost_auto_fit(silent_fail=False))

    def _build_ui(self) -> None:
        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ==== LEFT / CENTER INTERACTIVE STUDIO STAGE ====
        stage_wrap = QWidget()
        stage = QVBoxLayout(stage_wrap)
        stage.setContentsMargins(18, 14, 16, 16)
        stage.setSpacing(8)

        # Top toolbar
        bar = QFrame()
        bar.setObjectName("TonalCard")
        bar_lay = QHBoxLayout(bar)
        bar_lay.setContentsMargins(9, 6, 9, 6)
        bar_lay.setSpacing(6)

        btn_pick = QPushButton("Выбрать фото")
        btn_pick.setObjectName("PrimaryBtn")
        btn_pick.setStyleSheet("padding: 5px 10px; font-size: 12px;")
        btn_pick.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_pick.clicked.connect(self._choose_photo)

        self._file_lbl = QLabel("Фото не выбрано")
        self._file_lbl.setObjectName("MutedLabel")
        self._file_lbl.setMinimumWidth(0)
        self._file_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

        self._btn_auto_gost = QPushButton("✦ Авто ГОСТ")
        self._btn_auto_gost.setObjectName("SecondaryBtn")
        self._btn_auto_gost.setStyleSheet("padding: 5px 9px; font-size: 12px; font-weight: 600;")
        self._btn_auto_gost.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_auto_gost.setToolTip("Умный офлайн-автоподгон по ГОСТ (YuNet + 478 точек + зрачки + макушка волос) · Ctrl+G")
        self._btn_auto_gost.clicked.connect(lambda: self._run_gost_auto_fit(silent_fail=False))

        self._btn_next_face = QPushButton("Лицо 1/2 →")
        self._btn_next_face.setObjectName("GhostBtn")
        self._btn_next_face.setStyleSheet("padding: 4px 7px; font-size: 11.5px; font-weight: 600;")
        self._btn_next_face.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_next_face.setToolTip("На фото найдено несколько лиц — нажмите, чтобы переключить")
        self._btn_next_face.setVisible(False)
        self._btn_next_face.clicked.connect(self._cycle_detected_face)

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
        bar_lay.addWidget(self._btn_auto_gost)
        bar_lay.addWidget(self._btn_next_face)
        bar_lay.addWidget(self._dpi_badge)
        bar_lay.addWidget(self._chk_guides)
        bar_lay.addWidget(btn_rot)
        bar_lay.addWidget(btn_reset)
        stage.addWidget(bar)

        # Interactive QPainter Canvas
        canvas_wrap = QFrame()
        canvas_wrap.setObjectName("Card")
        cw_lay = QVBoxLayout(canvas_wrap)
        cw_lay.setContentsMargins(0, 0, 0, 0)
        self._canvas = IdPhotoCanvasWidget(self._palette)
        self._canvas.transform_changed.connect(self._sync_sliders_from_canvas)
        self._canvas.user_interacted.connect(self._mark_manual_override)
        self._canvas.file_dropped.connect(self.load_photo)
        cw_lay.addWidget(self._canvas, 1)
        stage.addWidget(canvas_wrap, 1)

        # Live GOST Compliance HUD strip (visible whenever face biometrics are available)
        self._gost_hud = QFrame()
        self._gost_hud.setObjectName("TonalCard")
        self._gost_hud.setVisible(False)
        self._gost_hud_lay = QHBoxLayout(self._gost_hud)
        self._gost_hud_lay.setContentsMargins(10, 5, 10, 5)
        self._gost_hud_lay.setSpacing(6)
        stage.addWidget(self._gost_hud)

        # Bottom framing & retouch bar
        adj = QFrame()
        adj.setObjectName("TonalCard")
        adj_lay = QGridLayout(adj)
        adj_lay.setContentsMargins(14, 9, 14, 9)
        adj_lay.setHorizontalSpacing(14)
        adj_lay.setVerticalSpacing(6)

        self._lbl_zoom = QLabel("Масштаб: 100%")
        self._lbl_zoom.setObjectName("FieldLabel")
        self._sld_zoom = ModernSlider(Qt.Orientation.Horizontal)
        self._sld_zoom.setRange(50, 500)
        self._sld_zoom.setValue(100)
        self._sld_zoom.valueChanged.connect(self._on_zoom_slider)

        self._lbl_angle = QLabel("Наклон: +0.0°")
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
        b_lay.setSpacing(10)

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

        self._chk_auto_gost = ToggleSwitch("Автоподгон ГОСТ при открытии", checked=self._auto_fit_on_load)
        self._chk_auto_gost.setToolTip("Автоматически находит лицо, зрачки и макушку волос сразу после загрузки фото")
        self._chk_auto_gost.toggled.connect(self._on_auto_gost_pref_changed)
        b_lay.addWidget(self._chk_auto_gost)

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

        self._ai_hint = QLabel("Локальный CPU без облака · BiRefNet Pro и YuNet/FaceMesh офлайн")
        self._ai_hint.setObjectName("MutedLabel")
        self._ai_hint.setWordWrap(True)
        self._ai_hint.setStyleSheet("font-size: 11px;")
        ai_lay.addWidget(self._ai_hint)
        b_lay.addWidget(ai_box)

        # 3. Sheet & 1:1 Print Calibration
        s3_lbl = QLabel("3 · ЛИСТ ПЕЧАТИ И ТОЧНОСТЬ 1:1")
        s3_lbl.setObjectName("MicroHeader")
        b_lay.addWidget(s3_lbl)

        self._diagram = SheetDiagramWidget(self._palette)
        b_lay.addWidget(self._diagram)

        # Paper format combo (4x6" / 10x15 / 13x18 / A4) + Calibration button
        row_paper = QHBoxLayout()
        row_paper.setSpacing(6)
        self._cmb_sheet = QComboBox()
        self._cmb_sheet.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._cmb_sheet.setMinimumContentsLength(10)
        for sid in ("4x6", "10x15", "13x18", "a4"):
            spec = ID_SHEET_SIZES[sid]
            self._cmb_sheet.addItem(spec["label"], sid)
        idx_sh = self._cmb_sheet.findData(self._default_sheet)
        if idx_sh >= 0:
            self._cmb_sheet.setCurrentIndex(idx_sh)
        self._cmb_sheet.currentIndexChanged.connect(self._on_sheet_changed)

        self._btn_calibrate = QPushButton("⚙ Калибр.")
        self._btn_calibrate.setObjectName("SecondaryBtn")
        self._btn_calibrate.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_calibrate.setToolTip("Калибровка масштаба принтера по линейке (если 3.6×4.6 вместо 3.5×4.5)")
        self._btn_calibrate.clicked.connect(self._open_calibration_dialog)

        row_paper.addWidget(self._cmb_sheet, 1)
        row_paper.addWidget(self._btn_calibrate)
        b_lay.addLayout(row_paper)

        row_cnt = QHBoxLayout()
        row_cnt.setSpacing(6)
        self._seg_count = SegmentedControl([("4", "4 шт"), ("6", "6 шт"), ("8", "8 шт")], initial="6")
        self._seg_count.changed.connect(self._recalc_layout)
        self._cmb_gap = QComboBox()
        self._cmb_gap.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._cmb_gap.setMinimumContentsLength(8)
        for val, lbl in ((0.0, "Встык 0 мм"), (2.0, "Зазор 2 мм"), (3.0, "Зазор 3 мм")):
            self._cmb_gap.addItem(lbl, val)
        self._cmb_gap.setCurrentIndex(1)
        self._cmb_gap.currentIndexChanged.connect(self._recalc_layout)
        row_cnt.addWidget(self._seg_count, 3)
        row_cnt.addWidget(self._cmb_gap, 2)
        b_lay.addLayout(row_cnt)

        row_cut_out = QHBoxLayout()
        row_cut_out.setSpacing(6)
        self._cmb_cut = QComboBox()
        self._cmb_cut.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._cmb_cut.setMinimumContentsLength(8)
        for val, lbl in (
            ("corners", "Метки: уголки (снаружи)"),
            ("grid", "Метки: сетка (снаружи)"),
            ("none", "Без линий реза"),
        ):
            self._cmb_cut.addItem(lbl, val)
        row_cut_out.addWidget(self._cmb_cut, 1)
        b_lay.addLayout(row_cut_out)

        row_fmt_dpi = QHBoxLayout()
        row_fmt_dpi.setSpacing(6)
        self._seg_out = SegmentedControl([("pdf", "PDF"), ("jpg", "JPG"), ("both", "Оба")], initial="pdf")
        self._seg_dpi = SegmentedControl([("300", "300 DPI"), ("600", "600")], initial="300")
        row_fmt_dpi.addWidget(self._seg_out, 3)
        row_fmt_dpi.addWidget(self._seg_dpi, 2)
        b_lay.addLayout(row_fmt_dpi)

        self._chk_ruler = ToggleSwitch("Контрольная линейка 50 мм на полях", checked=self._control_ruler)
        self._chk_ruler.setToolTip("Печатает тонкую шкалу 50 мм на свободном крае листа для проверки линейкой")
        self._chk_ruler.toggled.connect(self._on_ruler_toggled)
        b_lay.addWidget(self._chk_ruler)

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
        ra.setSpacing(5)
        b_open = QPushButton("Открыть")
        b_open.setObjectName("SuccessBtn")
        b_open.setStyleSheet("padding: 5px 9px; font-size: 12px;")
        b_open.setCursor(Qt.CursorShape.PointingHandCursor)
        b_open.clicked.connect(self._open_result)
        b_prev = QPushButton("Просмотр")
        b_prev.setObjectName("SecondaryBtn")
        b_prev.setStyleSheet("padding: 5px 8px; font-size: 12px;")
        b_prev.setCursor(Qt.CursorShape.PointingHandCursor)
        b_prev.clicked.connect(self._preview_result)
        b_save = QPushButton("На флешку")
        b_save.setObjectName("SecondaryBtn")
        b_save.setStyleSheet("padding: 5px 8px; font-size: 12px;")
        b_save.setCursor(Qt.CursorShape.PointingHandCursor)
        b_save.clicked.connect(self._save_result)
        ra.addWidget(b_open)
        ra.addWidget(b_prev)
        ra.addWidget(b_save)
        rl.addLayout(ra)
        p_root.addWidget(self._res_box)

        # Sticky bottom actions: Generate Sheet + Direct 1:1 Print!
        cta_row = QHBoxLayout()
        cta_row.setSpacing(7)
        self._btn_generate = QPushButton("Собрать лист")
        self._btn_generate.setObjectName("PrimaryBtn")
        self._btn_generate.setMinimumHeight(44)
        self._btn_generate.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_generate.clicked.connect(self._generate_sheet)
        apply_soft_shadow(self._btn_generate, blur=14.0, offset_y=3.0, color=QColor(0, 0, 0, 28))

        self._btn_print_1to1 = QPushButton("Печать 1:1")
        self._btn_print_1to1.setObjectName("SuccessBtn")
        self._btn_print_1to1.setMinimumHeight(44)
        self._btn_print_1to1.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_print_1to1.setToolTip("Прямая печать на принтер Windows ровно в миллиметрах 1:1 (минуя авто-масштаб браузера/Windows)")
        self._btn_print_1to1.clicked.connect(self._print_direct_1to1)

        cta_row.addWidget(self._btn_generate, 3)
        cta_row.addWidget(self._btn_print_1to1, 2)
        p_root.addLayout(cta_row)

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

    def load_photo(self, path: Path, auto_fit: Optional[bool] = None) -> None:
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

        if self._gost_cancel_ev is not None:
            self._gost_cancel_ev.set()
        if self._ai_cancel_ev is not None:
            self._ai_cancel_ev.set()

        self._src_path = path
        self._nobg_path = None
        self._nobg_model_id = ""
        self._biometrics_cache.clear()
        self._active_bio = None
        self._face_index = 0
        self._manual_override = False
        self._uniform_bg_safe = False
        self._btn_next_face.setVisible(False)
        self._gost_hud.setVisible(False)
        self._res_box.setVisible(False)
        self._file_lbl.setText(path.name)
        self._file_lbl.setToolTip(f"{path} ({rgb.width}×{rgb.height} px)")
        self._canvas.set_source_image(rgb)
        self._select_bg_swatch("orig", silent=True)
        self._sync_sliders_from_canvas()

        want_auto = self._auto_fit_on_load if auto_fit is None else bool(auto_fit)
        if want_auto and is_onnx_available():
            self._run_gost_auto_fit(silent_fail=True)

    # ==== Smart GOST Auto-Fit ====
    def _on_auto_gost_pref_changed(self, checked: bool) -> None:
        self._auto_fit_on_load = bool(checked)
        save_id_print_config({"auto_fit_on_load": self._auto_fit_on_load})

    def _mark_manual_override(self) -> None:
        self._manual_override = True

    def _cycle_detected_face(self) -> None:
        if self._active_bio is None or self._active_bio.faces_count <= 1:
            return
        self._face_index = (self._face_index + 1) % self._active_bio.faces_count
        self._manual_override = False
        self._run_gost_auto_fit(silent_fail=False)

    def _apply_gost_result(self, res: GostAutoFitResult, flash: bool = True, notify: bool = True) -> None:
        self._active_bio = res.biometrics
        self._uniform_bg_safe = res.uniform_bg_safe
        self._canvas.zoom = res.zoom
        self._canvas.pan_x = res.pan_x
        self._canvas.pan_y = res.pan_y
        self._canvas.fine_angle = res.fine_angle
        self._canvas.update()
        if flash and res.biometrics is not None:
            self._canvas.flash_landmarks(res.biometrics, duration_ms=1800)
        self._sync_sliders_from_canvas()

        if res.faces_count > 1:
            self._btn_next_face.setText(f"Лицо {res.face_index + 1}/{res.faces_count} →")
            self._btn_next_face.setVisible(True)
        else:
            self._btn_next_face.setVisible(False)

        self._render_gost_hud(res)

        if notify:
            tilt_txt = f", наклон {res.roll_corrected_deg:+.1f}° выровнен" if abs(res.roll_corrected_deg) >= 0.4 else ""
            msg = f"ГОСТ: голова {res.head_height_mm:.1f} мм, сверху {res.top_margin_mm:.1f} мм{tilt_txt}"
            kind = "warning" if res.warnings else "success"
            self.toast_requested.emit(msg, kind)

    def _render_gost_hud(self, res: Optional[GostAutoFitResult]) -> None:
        clear_layout(self._gost_hud_lay)
        if res is None or not res.checks:
            self._gost_hud.setVisible(False)
            return

        hdr = QLabel("ГОСТ:")
        hdr.setObjectName("FieldLabel")
        hdr.setStyleSheet("font-size: 11px;")
        self._gost_hud_lay.addWidget(hdr)

        crown_note = ""
        if res.biometrics is not None:
            src_map = {
                "rgba_mask": " (макушка по ИИ-маске)",
                "u2netp_mask": " (макушка по силуэту волос)",
                "anatomical": " (анатомическая оценка макушки)",
            }
            crown_note = src_map.get(res.biometrics.crown_source, "")

        for chk in res.checks[:4]:
            icon = "✓" if chk.status == "ok" else ("⚠" if chk.status == "warn" else "✕")
            pill = QLabel(f"{icon} {chk.label} {chk.value}")
            pill.setObjectName(
                "PillSuccess" if chk.status == "ok" else ("PillWarning" if chk.status == "warn" else "PillDanger")
            )
            pill.setStyleSheet("padding: 2px 7px; font-size: 11px;")
            tip = chk.detail + (crown_note if chk.label == "Сверху" else "")
            pill.setToolTip(tip)
            self._gost_hud_lay.addWidget(pill)

        self._gost_hud_lay.addStretch(1)
        self._gost_hud.setVisible(True)

    def _refresh_live_gost_hud(self) -> None:
        if self._active_bio is None or self._src_path is None:
            return
        if self._active_bio.src_w != self._canvas._src_w or self._active_bio.src_h != self._canvas._src_h:
            return
        ow, oh = self._canvas.full_oriented_size()
        res = evaluate_gost_compliance(
            biometrics=self._active_bio,
            preset=self._canvas.preset,
            zoom=self._canvas.zoom,
            pan_x=self._canvas.pan_x,
            pan_y=self._canvas.pan_y,
            fine_angle=self._canvas.fine_angle,
            full_w=ow,
            full_h=oh,
            bg_replace=self._canvas.bg_replace,
            uniform_bg_safe=self._uniform_bg_safe,
        )
        self._render_gost_hud(res)

    def _run_gost_auto_fit(self, silent_fail: bool = False) -> None:
        if self._src_path is None:
            if not silent_fail:
                self.toast_requested.emit("Сначала выберите портретное фото", "warning")
            return
        if not is_onnx_available():
            if not silent_fail:
                self.toast_requested.emit("ONNX Runtime недоступен для автоподгона.", "error")
            return

        rot = self._canvas.rotation_90
        has_rgba = self._canvas._rgba_pil is not None
        cache_key = (self._src_path, rot, has_rgba, self._face_index)
        cached_bio = self._biometrics_cache.get(cache_key)
        if cached_bio is not None and cached_bio.src_w == self._canvas._src_w and cached_bio.src_h == self._canvas._src_h:
            ow, oh = self._canvas.full_oriented_size()
            res = solve_gost_framing(
                biometrics=cached_bio,
                preset=self._canvas.preset,
                full_w=ow,
                full_h=oh,
                bg_replace=self._canvas.bg_replace,
                rgb_img=self._canvas._orig_pil,
            )
            self._manual_override = False
            self._apply_gost_result(res, flash=True, notify=not silent_fail)
            return

        if self._gost_busy:
            # If an old photo's analysis is currently cancelling, queue a retrigger for the new active photo
            if self._gost_cancel_ev is not None and self._gost_cancel_ev.is_set():
                self._pending_gost_retrigger = bool(silent_fail)
            return
        self._pending_gost_retrigger = None
        if not silent_fail:
            self._manual_override = False

        rgb_copy, rgba_copy = self._canvas.get_rotated_working_copies()
        if rgb_copy is None:
            return

        self._gost_busy = True
        self._gost_silent_fail = silent_fail
        self._btn_auto_gost.setEnabled(False)
        self._btn_auto_gost.setText("Анализ ГОСТ…")
        cancel_ev = threading.Event()
        self._gost_cancel_ev = cancel_ev

        thread = QThread(self)
        worker = _GostAutoFitWorker(
            self._src_path,
            rot,
            rgb_copy,
            rgba_copy,
            self._face_index,
            cancel_ev,
        )
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.finished.connect(self._on_gost_finished)
        worker.failed.connect(self._on_gost_failed)
        worker.finished.connect(thread.quit)
        worker.failed.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        worker.failed.connect(worker.deleteLater)
        thread.finished.connect(lambda t=thread: self._clear_thread_ref("_gost_thread", "_gost_worker", t))
        thread.finished.connect(thread.deleteLater)
        self._gost_thread = thread
        self._gost_worker = worker
        thread.start()

    def _on_gost_finished(
        self,
        src_path: Path,
        rot_90: int,
        has_rgba: bool,
        face_idx: int,
        bio: FaceBiometrics,
    ) -> None:
        self._gost_busy = False
        self._btn_auto_gost.setEnabled(True)
        self._btn_auto_gost.setText("✦ Авто ГОСТ")

        if self._src_path != src_path or self._canvas.rotation_90 != rot_90:
            retrigger = self._pending_gost_retrigger
            self._pending_gost_retrigger = None
            if retrigger is not None and self._src_path is not None:
                self._run_gost_auto_fit(silent_fail=retrigger)
            return

        self._pending_gost_retrigger = None
        self._biometrics_cache[(src_path, rot_90, has_rgba, face_idx)] = bio
        # If background auto-fit on load finished after user already dragged/zoomed manually,
        # keep their manual framing intact and only activate the live GOST compliance HUD!
        if getattr(self, "_gost_silent_fail", False) and self._manual_override:
            self._active_bio = bio
            self._refresh_live_gost_hud()
            return

        ow, oh = self._canvas.full_oriented_size()
        res = solve_gost_framing(
            biometrics=bio,
            preset=self._canvas.preset,
            full_w=ow,
            full_h=oh,
            bg_replace=self._canvas.bg_replace,
            rgb_img=self._canvas._orig_pil,
        )
        self._manual_override = False
        self._apply_gost_result(res, flash=True, notify=True)

    def _on_gost_failed(self, src_path: Path, err: str) -> None:
        self._gost_busy = False
        self._btn_auto_gost.setEnabled(True)
        self._btn_auto_gost.setText("✦ Авто ГОСТ")
        retrigger = self._pending_gost_retrigger
        self._pending_gost_retrigger = None
        if err == "__cancelled__" or self._src_path != src_path:
            if retrigger is not None and self._src_path is not None:
                self._run_gost_auto_fit(silent_fail=retrigger)
            return
        if not getattr(self, "_gost_silent_fail", False):
            self.toast_requested.emit(err, "warning")

    # ==== Preset, Sheet & Calibration ====
    def _current_sheet_id(self) -> str:
        return str(self._cmb_sheet.currentData() or "4x6")

    def _set_sheet_id(self, sheet_id: str, persist: bool = False) -> None:
        idx = self._cmb_sheet.findData(sheet_id)
        if idx >= 0:
            self._cmb_sheet.blockSignals(True)
            self._cmb_sheet.setCurrentIndex(idx)
            self._cmb_sheet.blockSignals(False)
            if persist:
                self._default_sheet = sheet_id
                save_id_print_config({"sheet_size": sheet_id})

    def _on_sheet_changed(self) -> None:
        sh = self._current_sheet_id()
        self._default_sheet = sh
        save_id_print_config({"sheet_size": sh})
        self._recalc_layout()

    def _on_ruler_toggled(self, checked: bool) -> None:
        self._control_ruler = bool(checked)
        save_id_print_config({"control_ruler": self._control_ruler})
        self._recalc_layout()

    def _sync_calibration_btn(self) -> None:
        calibrated = abs(self._scale_x - 1.0) >= 0.0005 or abs(self._scale_y - 1.0) >= 0.0005
        if calibrated:
            avg_pct = (self._scale_x + self._scale_y) * 50.0
            self._btn_calibrate.setText(f"⚙ {avg_pct:.1f}%")
            self._btn_calibrate.setToolTip(
                f"Активна калибровка принтера: X = {self._scale_x * 100:.2f}%, Y = {self._scale_y * 100:.2f}% — нажмите для изменения"
            )
        else:
            self._btn_calibrate.setText("⚙ Калибр.")
            self._btn_calibrate.setToolTip("Калибровка масштаба принтера по линейке (если 3.6×4.6 вместо 3.5×4.5)")

    def _open_calibration_dialog(self) -> None:
        pr = get_id_photo_preset(self._preset_id)
        dlg = PrinterCalibrationDialog(
            scale_x=self._scale_x,
            scale_y=self._scale_y,
            sheet_size=self._current_sheet_id(),
            target_w_mm=float(pr["width_mm"]),
            target_h_mm=float(pr["height_mm"]),
            parent=self,
        )
        if dlg.exec() == QDialog.DialogCode.Accepted:
            sx, sy = dlg.get_scale()
            self._scale_x, self._scale_y = sx, sy
            save_id_print_config({"scale_x": sx, "scale_y": sy})
            self._sync_calibration_btn()
            self._recalc_layout()
            if abs(sx - 1.0) < 0.0005 and abs(sy - 1.0) < 0.0005:
                self.toast_requested.emit("Калибровка сброшена на 100% (1:1)", "info")
            else:
                self.toast_requested.emit(
                    f"Калибровка сохранена: X = {sx * 100:.2f}% · Y = {sy * 100:.2f}%",
                    "success",
                )

    def _select_preset(self, preset_id: str, initial: bool = False) -> None:
        self._preset_id = preset_id
        pr = get_id_photo_preset(preset_id)
        for pid, btn in self._preset_btns.items():
            btn.setChecked(pid == preset_id)
        self._canvas.preset = pr
        self._canvas.update()

        if not initial:
            # Keep user's preferred photo sheet unless the new preset (e.g. 5x5) doesn't fit
            cur_sh = self._current_sheet_id()
            if preset_id == "5x5" and cur_sh in ("4x6", "10x15"):
                self._set_sheet_id("a4", persist=False)
            self._seg_count.set_value(str(pr["default_count"]))
        else:
            self._seg_count.set_value(str(pr["default_count"]))

        self._recalc_layout()
        self._update_dpi_badge()

        # Instant (<1ms) GOST re-solve when switching presets if biometrics are already cached
        if self._active_bio is not None and self._src_path is not None:
            ow, oh = self._canvas.full_oriented_size()
            if not self._manual_override and self._auto_fit_on_load:
                res = solve_gost_framing(
                    biometrics=self._active_bio,
                    preset=pr,
                    full_w=ow,
                    full_h=oh,
                    bg_replace=self._canvas.bg_replace,
                    rgb_img=self._canvas._orig_pil,
                )
                self._apply_gost_result(res, flash=True, notify=False)
            else:
                self._refresh_live_gost_hud()

    def _recalc_layout(self) -> None:
        pr = get_id_photo_preset(self._preset_id)
        sheet = self._current_sheet_id()
        count = int(self._seg_count.value() or 6)
        gap = float(self._cmb_gap.currentData() if self._cmb_gap.currentData() is not None else 2.0)

        try:
            ly = compute_id_sheet_layout(
                pr["width_mm"],
                pr["height_mm"],
                sheet,
                count,
                gap,
                scale_x=self._scale_x,
                scale_y=self._scale_y,
            )
            self._diagram.set_layout_info(ly, control_ruler=self._control_ruler)
        except ValueError as exc:
            if sheet in ("4x6", "10x15", "13x18"):
                self._set_sheet_id("a4", persist=False)
                try:
                    ly = compute_id_sheet_layout(
                        pr["width_mm"],
                        pr["height_mm"],
                        "a4",
                        count,
                        gap,
                        scale_x=self._scale_x,
                        scale_y=self._scale_y,
                    )
                    self._diagram.set_layout_info(ly, control_ruler=self._control_ruler)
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
        self._active_bio = None
        self._gost_hud.setVisible(False)
        self._btn_next_face.setVisible(False)
        self._canvas.refresh_preview()
        self._update_dpi_badge()

    def _reset_framing(self) -> None:
        self._manual_override = True
        old_rot = self._canvas.rotation_90
        self._canvas.reset_framing()
        if old_rot != 0:
            has_rgba = self._canvas._rgba_pil is not None
            self._active_bio = (
                self._biometrics_cache.get((self._src_path, 0, has_rgba, 0))
                if self._src_path is not None
                else None
            )
            if self._active_bio is None:
                self._gost_hud.setVisible(False)
                self._btn_next_face.setVisible(False)
        self._canvas.refresh_preview()
        self._sync_sliders_from_canvas()

    def _on_zoom_slider(self, val: int) -> None:
        self._manual_override = True
        self._canvas.zoom = val / 100.0
        self._lbl_zoom.setText(f"Масштаб: {val}%")
        self._canvas.update()
        self._update_dpi_badge()
        self._refresh_live_gost_hud()

    def _on_angle_slider(self, val: int) -> None:
        self._manual_override = True
        self._canvas.fine_angle = val / 10.0
        self._lbl_angle.setText(f"Наклон: {self._canvas.fine_angle:+.1f}°")
        self._canvas.update()
        self._refresh_live_gost_hud()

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
        self._refresh_live_gost_hud()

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
            self._btn_auto_gost.setEnabled(False)
            self._ai_hint.setText("ONNX Runtime недоступен в текущей сборке.")

    def _sync_bg_swatch_checks(self) -> None:
        active_key = self._canvas.bg_color if self._canvas.bg_replace else "orig"
        for k, btn in self._bg_swatches.items():
            btn.setChecked(k == active_key)

    def _select_bg_swatch(self, key: str, silent: bool = False) -> None:
        if key == "orig":
            self._canvas.bg_replace = False
            self._sync_bg_swatch_checks()
            self._canvas.refresh_preview()
            self._refresh_live_gost_hud()
            return

        if self._src_path is None:
            self._sync_bg_swatch_checks()
            if not silent:
                self.toast_requested.emit("Сначала выберите портретное фото", "warning")
            return

        cur_model = str(self._cmb_ai_model.currentData() or DEFAULT_BG_MODEL)
        has_cached = bool(self._nobg_path and self._nobg_path.is_file() and self._nobg_model_id == cur_model)
        if not has_cached and not silent:
            if self._ai_busy:
                self._sync_bg_swatch_checks()
                return
            if not is_onnx_available():
                self._sync_bg_swatch_checks()
                self.toast_requested.emit("ONNX Runtime недоступен в текущей сборке.", "warning")
                return

        for k, btn in self._bg_swatches.items():
            btn.setChecked(k == key)
        self._canvas.bg_color = key
        if has_cached:
            self._canvas.bg_replace = True
            self._canvas.refresh_preview()
            self._refresh_live_gost_hud()
        elif not silent:
            self._run_ai_bg_removal(target_hex=key)

    def _pick_custom_bg(self) -> None:
        if self._src_path is None:
            self.toast_requested.emit("Сначала выберите портретное фото", "warning")
            return
        col = QColorDialog.getColor(QColor(self._canvas.bg_color), self, "Выберите цвет фона")
        if col.isValid():
            hex_c = col.name().upper()
            cur_model = str(self._cmb_ai_model.currentData() or DEFAULT_BG_MODEL)
            has_cached = bool(self._nobg_path and self._nobg_path.is_file() and self._nobg_model_id == cur_model)
            if not has_cached:
                if self._ai_busy:
                    self._sync_bg_swatch_checks()
                    return
                if not is_onnx_available():
                    self._sync_bg_swatch_checks()
                    self.toast_requested.emit("ONNX Runtime недоступен в текущей сборке.", "warning")
                    return
            for btn in self._bg_swatches.values():
                btn.setChecked(False)
            self._canvas.bg_color = hex_c
            if has_cached:
                self._canvas.bg_replace = True
                self._canvas.refresh_preview()
                self._refresh_live_gost_hud()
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

        cancel_ev = threading.Event()
        self._ai_cancel_ev = cancel_ev
        thread = QThread(self)
        worker = _AiCutoutWorker(self._core, self._src_path, model_id, cancel_event=cancel_ev)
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
        if self._src_path != src_path:
            self._sync_bg_swatch_checks()
            return
        self._nobg_path = rgba_path
        self._nobg_model_id = model_id

        try:
            with Image.open(rgba_path) as im:
                im.load()
                rgba_copy = im.convert("RGBA")
            self._canvas.bg_replace = True
            self._canvas.set_ai_rgba(rgba_copy)
            self._sync_bg_swatch_checks()
            self._refresh_live_gost_hud()
            self.toast_requested.emit("Фон успешно вырезан! Теперь можно мгновенно менять цвет фона.", "success")
        except Exception as exc:
            self._sync_bg_swatch_checks()
            self.toast_requested.emit(f"Ошибка отображения маски: {exc}", "error")

    def _on_ai_failed(self, err: str) -> None:
        self._ai_busy = False
        self._btn_ai_cut.setEnabled(True)
        self._btn_ai_cut.setText("Вырезать и заменить фон (ИИ)")
        self._ai_progress.setVisible(False)
        self._sync_bg_swatch_checks()
        if err:
            self.toast_requested.emit(err, "error")

    # ==== Build Request ====
    def _build_generate_request(self) -> IdPhotoGenerateRequest:
        cut_val = str(self._cmb_cut.currentData() or "corners")
        return IdPhotoGenerateRequest(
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
            sheet_size=self._current_sheet_id(),  # type: ignore[arg-type]
            count=int(self._seg_count.value() or 6),  # type: ignore[arg-type]
            gap_mm=float(self._cmb_gap.currentData() if self._cmb_gap.currentData() is not None else 2.0),
            cut_lines=(cut_val != "none"),
            cut_style=("grid" if cut_val == "grid" else "corners"),
            output_format=self._seg_out.value(),  # type: ignore[arg-type]
            dpi=int(self._seg_dpi.value() or 300),  # type: ignore[arg-type]
            include_single_digital=self._chk_digital.isChecked(),
            scale_x=self._scale_x,
            scale_y=self._scale_y,
            control_ruler=self._control_ruler,
        )

    # ==== Generate Bundle ====
    def _generate_sheet(self) -> None:
        if self._src_path is None:
            self._choose_photo()
            return
        if self._gen_busy:
            return

        req = self._build_generate_request()
        self._gen_busy = True
        self._btn_generate.setEnabled(False)
        self._btn_generate.setText("Собираем 1:1…")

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

    # ==== Direct Native Windows 1:1 Print ====
    def _print_direct_1to1(self) -> None:
        if self._src_path is None:
            self._choose_photo()
            return
        if self._print_busy:
            return

        req = self._build_generate_request()
        self._print_busy = True
        self._btn_print_1to1.setEnabled(False)
        self._btn_print_1to1.setText("Подготовка…")

        thread = QThread(self)
        worker = _IdPrintRenderWorker(self._src_path, req, self._nobg_path)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.finished.connect(self._on_print_render_ready)
        worker.failed.connect(self._on_print_render_failed)
        worker.finished.connect(thread.quit)
        worker.failed.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        worker.failed.connect(worker.deleteLater)
        thread.finished.connect(lambda t=thread: self._clear_thread_ref("_print_thread", "_print_worker", t))
        thread.finished.connect(thread.deleteLater)
        self._print_thread = thread
        self._print_worker = worker
        thread.start()

    def _on_print_render_ready(self, photo_img: Image.Image, layout: IdSheetLayout, req: IdPhotoGenerateRequest) -> None:
        self._print_busy = False
        self._btn_print_1to1.setEnabled(True)
        self._btn_print_1to1.setText("Печать 1:1")
        try:
            printed = print_id_photo_sheet(
                parent=self,
                photo_img=photo_img,
                layout=layout,
                cut_lines=req.cut_lines,
                cut_style=req.cut_style,
                control_ruler=req.control_ruler,
                job_title=f"CopyShift — Фото {req.preset_id} ({req.count} шт, 1:1)",
            )
            if printed:
                self.toast_requested.emit("Отправлено на печать ровно в масштабе 1:1 мм", "success")
        except Exception as exc:
            self.toast_requested.emit(f"Ошибка печати: {exc}", "error")
        finally:
            try:
                photo_img.close()
            except Exception:
                pass

    def _on_print_render_failed(self, err: str) -> None:
        self._print_busy = False
        self._btn_print_1to1.setEnabled(True)
        self._btn_print_1to1.setText("Печать 1:1")
        self.toast_requested.emit(f"Не удалось подготовить печать: {err}", "error")

    def _clear_thread_ref(self, attr_t: str, attr_w: str, thread: QThread) -> None:
        if getattr(self, attr_t, None) is thread:
            setattr(self, attr_t, None)
            setattr(self, attr_w, None)

    def shutdown(self) -> None:
        if self._gost_cancel_ev is not None:
            self._gost_cancel_ev.set()
        if self._ai_cancel_ev is not None:
            self._ai_cancel_ev.set()
        safe_stop_thread(self._gost_thread, timeout_ms=3000)
        safe_stop_thread(self._ai_thread, timeout_ms=3000)
        safe_stop_thread(self._gen_thread, timeout_ms=3000)
        safe_stop_thread(self._print_thread, timeout_ms=3000)
        self._gost_thread = None
        self._ai_thread = None
        self._gen_thread = None
        self._print_thread = None
        self._biometrics_cache.clear()
        self._active_bio = None
        self._canvas.set_source_image(None)

    def _on_generate_done(self, res: IdPhotoBundleResult) -> None:
        self._gen_busy = False
        self._btn_generate.setEnabled(True)
        self._btn_generate.setText("Собрать лист")
        self._last_result = res
        self._res_lbl.setText(f"Готово: {res.title} ({res.sheet_summary})")
        self._res_box.setVisible(True)
        self.history_changed.emit()
        self.toast_requested.emit(f"Лист собран за {res.duration_ms / 1000:.1f} с и добавлен в Историю", "success")

    def _on_generate_failed(self, err: str) -> None:
        self._gen_busy = False
        self._btn_generate.setEnabled(True)
        self._btn_generate.setText("Собрать лист")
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
        for seg in (self._seg_bw, self._seg_corner, self._seg_count, self._seg_out, self._seg_dpi):
            seg.set_theme(palette.is_dark, palette.accent)
        for sw in (self._chk_guides, self._chk_auto_gost, self._chk_ruler, self._chk_digital):
            sw.set_theme(palette.accent, palette.is_dark, palette.text_secondary)
