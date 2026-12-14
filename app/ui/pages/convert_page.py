"""Main Conversion workspace tab («Конвертация») for CopyShift v2.0."""
from __future__ import annotations

import logging
import threading
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from PySide6.QtCore import QObject, Qt, QThread, Signal
from PySide6.QtGui import QColor, QDragEnterEvent, QDropEvent, QPixmap, QTransform
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from app.config import (
    ALL_INPUTS,
    COPY_CENTER_PRESETS,
    IMAGE_INPUTS,
    PDF_INPUTS,
    add_custom_preset,
    delete_custom_preset,
    get_all_presets,
)
from app.models import ConversionOptions, HistoryEntry, JobStatus
from app.services import (
    CopyShiftCore,
    QueuedFile,
    format_bytes,
    open_path_in_os,
    resolve_artifact_path,
    reveal_in_explorer,
)
from app.ui.dialogs import CustomPresetDialog, NativePreviewDialog
from app.ui.icons import svg_icon, svg_pixmap
from app.ui.result_actions import save_file_via_dialog, save_files_into_folder
from app.ui.theme import ThemePalette
from app.ui.widgets import (
    AmbientDropZone,
    CollapsibleSection,
    FannedFormatArtwork,
    ModernSlider,
    ToggleSwitch,
    apply_soft_shadow,
    clear_layout,
    is_thread_running,
    safe_stop_thread,
    start_worker_thread,
)

PRIMARY_FORMATS: List[Tuple[str, str, str]] = [
    ("pdf", "PDF", "Печать"),
    ("jpg", "JPG", "Фото"),
    ("png", "PNG", "Чёткий"),
    ("docx", "DOCX", "Word"),
]

SECONDARY_FORMATS: List[Tuple[str, str]] = [
    ("webp", "WEBP"),
    ("tiff", "TIFF"),
    ("xlsx", "XLSX"),
    ("csv", "CSV"),
    ("txt", "TXT"),
    ("bmp", "BMP"),
    ("html", "HTML"),
    ("ico", "ICO"),
]

_PRESET_ICON_META: Dict[str, Tuple[str, str]] = {
    "passport": ("passport", "accent"),
    "grid4": ("print_layout", "emerald"),
    "print-pdf": ("pdf_tools", "accent"),
    "phone-jpg": ("image", "amber"),
    "doc-pdf": ("file", "accent"),
    "bw-scan": ("contrast", "slate"),
    "compress": ("compress", "emerald"),
    "pdf-images": ("image", "amber"),
    "custom": ("star", "purple"),
}


class _IngestWorker(QObject):
    finished = Signal(list, int)

    def __init__(self, core: CopyShiftCore, paths: List[Path]) -> None:
        super().__init__()
        self._core = core
        self._paths = paths

    def run(self) -> None:
        try:
            added, skipped = self._core.ingest_paths(self._paths)
            self.finished.emit(added, skipped)
        except Exception:
            logging.getLogger("copyshift.ui.convert").exception("Ingest worker failed")
            self.finished.emit([], len(self._paths))


class _ConvertWorker(QObject):
    progress = Signal(object)
    finished = Signal(object, object)
    failed = Signal(str)

    def __init__(
        self,
        core: CopyShiftCore,
        files: List[QueuedFile],
        options: ConversionOptions,
        preset_label: str,
        cancel_event: Optional[threading.Event] = None,
    ) -> None:
        super().__init__()
        self._core = core
        self._files = files
        self._options = options
        self._preset_label = preset_label
        self._cancel_event = cancel_event

    def run(self) -> None:
        try:
            job, entry = self._core.run_conversion(
                files=self._files,
                options=self._options,
                preset_label=self._preset_label,
                on_update=lambda snap: self.progress.emit(snap),
                cancel_event=self._cancel_event,
            )
            self.finished.emit(job, entry)
        except Exception as exc:
            self.failed.emit(str(exc))


class _PresetCardButton(QPushButton):
    def __init__(self, preset: Dict[str, Any], palette: ThemePalette, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.preset = preset
        self._palette = palette
        self.setObjectName("PresetBtn")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setProperty("selected", "false")
        self.setToolTip(preset.get("description") or preset["name"])
        self.setMinimumHeight(56)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(7, 6, 7, 6)
        lay.setSpacing(7)

        self._badge = QLabel()
        self._badge.setFixedSize(26, 26)
        self._badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._badge.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

        text_col = QVBoxLayout()
        text_col.setContentsMargins(0, 0, 0, 0)
        text_col.setSpacing(1)

        short_titles = {
            "passport_a4": "Паспорт → A4",
            "four_photos_a4": "4 фото на A4",
            "photos_to_a4_pdf": "Фото → A4 PDF",
            "heic_to_jpg": "HEIC → JPG",
            "docs_to_pdf": "Офис → PDF",
            "bw_laser_print": "Ч/Б для печати",
            "compress_gosuslugi": "Сжать PDF",
            "pdf_to_jpg_300": "PDF → JPG",
        }
        self._title = QLabel(short_titles.get(str(preset.get("id")), preset["name"]))
        self._title.setMinimumWidth(0)
        self._title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._title.setStyleSheet("font-weight: 700; font-size: 12px;")
        self._title.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

        short_sub = self._short_subtitle(preset)
        self._sub = QLabel(short_sub)
        self._sub.setObjectName("MutedLabel")
        self._sub.setMinimumWidth(0)
        self._sub.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._sub.setStyleSheet("font-size: 10.5px;")
        self._sub.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

        text_col.addWidget(self._title)
        text_col.addWidget(self._sub)

        lay.addWidget(self._badge)
        lay.addLayout(text_col, 1)

        self.apply_theme(palette)

    @staticmethod
    def _short_subtitle(preset: Dict[str, Any]) -> str:
        s = preset.get("settings") or {}
        fmt = str(s.get("target_format") or "pdf").upper()
        if s.get("sheet_layout") == "passport_a4":
            return "2 разворота · Ч/Б"
        if s.get("sheet_layout") == "grid_2x2_a4":
            return "Сетка 2×2 · рез"
        if s.get("pdf_compress") in ("medium", "strong"):
            return "Для Госуслуг"
        if s.get("color_mode") == "bw_scan":
            return "Отбеливание"
        if s.get("merge_to_single_pdf"):
            return "В 1 PDF · 300 DPI"
        if fmt == "JPG":
            return f"JPG · {s.get('dpi', 300)} DPI"
        return "Word · Excel · PPT"

    def set_selected(self, selected: bool) -> None:
        self.setProperty("selected", "true" if selected else "false")
        self.style().unpolish(self)
        self.style().polish(self)

    def apply_theme(self, palette: ThemePalette) -> None:
        self._palette = palette
        icon_key, tone = _PRESET_ICON_META.get(str(self.preset.get("icon") or "custom"), ("star", "accent"))
        tone_map = {
            "accent": (palette.accent_soft, palette.accent),
            "emerald": (palette.emerald_soft, palette.emerald_ink),
            "amber": (palette.amber_soft, palette.amber_ink),
            "slate": (palette.slate_soft, palette.slate_ink),
            "purple": (palette.purple_soft, palette.purple_ink),
        }
        bg, fg = tone_map.get(tone, (palette.accent_soft, palette.accent))
        self._badge.setStyleSheet(f"background-color: {bg}; border-radius: 8px;")
        self._badge.setPixmap(svg_pixmap(icon_key, color=fg, size=16, accent=palette.accent))
        self._title.setStyleSheet(f"color: {palette.text}; font-weight: 700; font-size: 12px;")
        self._sub.setStyleSheet(f"color: {palette.text_muted}; font-size: 10.5px;")


class _QueueRowWidget(QFrame):
    rotate_clicked = Signal(str)
    remove_clicked = Signal(str)
    id_photo_clicked = Signal(str)

    def __init__(self, qf: QueuedFile, palette: ThemePalette, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.file_id = qf.id
        self.setObjectName("QueueItemCard")

        lay = QHBoxLayout(self)
        lay.setContentsMargins(8, 6, 8, 6)
        lay.setSpacing(10)

        # Thumbnail or extension badge
        thumb = QLabel()
        thumb.setFixedSize(40, 40)
        thumb.setAlignment(Qt.AlignmentFlag.AlignCenter)
        if qf.thumb_path and qf.thumb_path.is_file():
            pm = QPixmap(str(qf.thumb_path))
            if not pm.isNull():
                if qf.rotation in (90, 180, 270):
                    pm = pm.transformed(QTransform().rotate(qf.rotation), Qt.TransformationMode.SmoothTransformation)
                thumb.setPixmap(
                    pm.scaled(40, 40, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation)
                )
                thumb.setStyleSheet(f"border-radius: 7px; border: 1px solid {palette.card_border};")
            else:
                self._style_ext_thumb(thumb, qf.ext, palette)
        else:
            self._style_ext_thumb(thumb, qf.ext, palette)
        lay.addWidget(thumb)

        # File metadata
        info = QVBoxLayout()
        info.setContentsMargins(0, 0, 0, 0)
        info.setSpacing(2)

        name_lbl = QLabel(qf.original_name)
        name_lbl.setMinimumWidth(0)
        name_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        name_lbl.setStyleSheet("font-weight: 600; font-size: 12.5px;")
        name_lbl.setToolTip(str(qf.path))

        meta_parts = [qf.ext.upper(), format_bytes(qf.size_bytes)]
        if qf.page_count:
            meta_parts.insert(1, f"{qf.page_count} стр.")
        elif qf.width and qf.height:
            meta_parts.insert(1, f"{qf.width}×{qf.height}")
        if qf.rotation:
            meta_parts.append(f"Поворот {qf.rotation}°")
        meta_lbl = QLabel("  ·  ".join(meta_parts))
        meta_lbl.setObjectName("MutedLabel")
        meta_lbl.setMinimumWidth(0)
        meta_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        meta_lbl.setStyleSheet("font-size: 11px;")

        info.addWidget(name_lbl)
        info.addWidget(meta_lbl)
        lay.addLayout(info, 1)

        # Quick actions
        if qf.ext in IMAGE_INPUTS:
            id_btn = QPushButton("Фото 3×4")
            id_btn.setObjectName("GhostBtn")
            id_btn.setStyleSheet("padding: 4px 7px; font-size: 11.5px;")
            id_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            id_btn.setToolTip("Открыть это фото в студии «Фото на документы»")
            id_btn.clicked.connect(lambda: self.id_photo_clicked.emit(self.file_id))
            lay.addWidget(id_btn)

        rot_btn = QPushButton()
        rot_btn.setObjectName("GhostBtn")
        rot_btn.setIcon(svg_icon("rotate", color=palette.text_secondary, size=14))
        rot_btn.setFixedSize(28, 28)
        rot_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        rot_btn.setToolTip("Повернуть на 90°")
        rot_btn.clicked.connect(lambda: self.rotate_clicked.emit(self.file_id))
        lay.addWidget(rot_btn)

        rm_btn = QPushButton()
        rm_btn.setObjectName("GhostBtn")
        rm_btn.setIcon(svg_icon("close", color=palette.text_muted, size=13))
        rm_btn.setFixedSize(28, 28)
        rm_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        rm_btn.setToolTip("Убрать из очереди")
        rm_btn.clicked.connect(lambda: self.remove_clicked.emit(self.file_id))
        lay.addWidget(rm_btn)

    @staticmethod
    def _style_ext_thumb(lbl: QLabel, ext: str, palette: ThemePalette) -> None:
        lbl.setText(ext.upper()[:4])
        lbl.setStyleSheet(
            f"background-color: {palette.accent_soft}; color: {palette.accent_text};"
            f"border-radius: 7px; font-weight: 700; font-size: 10.5px;"
        )


class ConvertPage(QWidget):
    """Primary native workstation tab for fast file conversion."""

    toast_requested = Signal(str, str)
    history_changed = Signal()
    open_id_photo_requested = Signal(Path)

    def __init__(self, core: CopyShiftCore, palette: ThemePalette, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._core = core
        self._palette = palette
        self._active_preset_id: Optional[str] = None
        self._active_preset_name: str = ""
        self._target_format: str = "pdf"
        self._busy = False
        self._last_job: Optional[JobStatus] = None
        self._worker_thread: Optional[QThread] = None
        self._ingest_thread: Optional[QThread] = None
        self._preset_buttons: Dict[str, _PresetCardButton] = {}
        self._format_buttons: Dict[str, QPushButton] = {}
        self._preset_cols: int = 4

        self.setAcceptDrops(True)
        self._build_ui()
        self._apply_default_options()
        self.apply_theme(palette)

    def _build_ui(self) -> None:
        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ==== LEFT WORKSPACE CANVAS ====
        self._left_wrap = QWidget()
        left = QVBoxLayout(self._left_wrap)
        left.setContentsMargins(20, 16, 18, 18)
        left.setSpacing(13)

        # 1. Presets header + responsive 4x2 / 2x4 symmetric tonal tiles
        pres_hdr = QHBoxLayout()
        pres_hdr.setSpacing(8)
        pres_title = QLabel("Быстрые сценарии")
        pres_title.setObjectName("SectionTitle")
        self._pres_hint = QLabel("нажмите, чтобы настроить")
        self._pres_hint.setObjectName("MutedLabel")
        self._pres_hint.setMinimumWidth(0)
        self._pres_hint.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

        self._btn_save_preset = QPushButton("+ Свой сценарий")
        self._btn_save_preset.setObjectName("GhostBtn")
        self._btn_save_preset.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_save_preset.clicked.connect(self._create_custom_preset)

        pres_hdr.addWidget(pres_title)
        pres_hdr.addWidget(self._pres_hint, 1)
        pres_hdr.addWidget(self._btn_save_preset)
        left.addLayout(pres_hdr)

        self._presets_grid_host = QWidget()
        self._presets_grid = QGridLayout(self._presets_grid_host)
        self._presets_grid.setContentsMargins(0, 0, 0, 0)
        self._presets_grid.setHorizontalSpacing(8)
        self._presets_grid.setVerticalSpacing(8)
        left.addWidget(self._presets_grid_host)

        # Custom presets wrapping grid (never overflows horizontally)
        self._custom_strip = QWidget()
        self._custom_strip_lay = QGridLayout(self._custom_strip)
        self._custom_strip_lay.setContentsMargins(0, 0, 0, 0)
        self._custom_strip_lay.setHorizontalSpacing(6)
        self._custom_strip_lay.setVerticalSpacing(6)
        self._custom_strip.setVisible(False)
        left.addWidget(self._custom_strip)

        self._rebuild_presets()

        # 2. Ambient Drop Zone + File Queue Area
        self._drop_frame = AmbientDropZone()
        drop_lay = QVBoxLayout(self._drop_frame)
        drop_lay.setContentsMargins(16, 16, 16, 16)
        drop_lay.setSpacing(10)

        # Empty-state hero view with fanned format artwork
        self._empty_box = QWidget()
        empty_lay = QVBoxLayout(self._empty_box)
        empty_lay.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_lay.setContentsMargins(12, 10, 12, 10)
        empty_lay.setSpacing(9)

        self._artwork = FannedFormatArtwork()

        empty_title = QLabel("Перетащите файлы или папки сюда")
        empty_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_title.setStyleSheet("font-size: 16.5px; font-weight: 700; letter-spacing: -0.3px;")

        empty_sub = QLabel("Фото (JPG, PNG, iPhone HEIC), PDF, Word, Excel, PowerPoint — быстрая обработка без интернета")
        empty_sub.setObjectName("MutedLabel")
        empty_sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_sub.setWordWrap(True)

        pick_row = QHBoxLayout()
        pick_row.setAlignment(Qt.AlignmentFlag.AlignCenter)
        pick_row.setSpacing(9)

        btn_pick_files = QPushButton("Выбрать файлы…")
        btn_pick_files.setObjectName("PrimaryBtn")
        btn_pick_files.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_pick_files.clicked.connect(self._choose_files)
        apply_soft_shadow(btn_pick_files, blur=14.0, offset_y=3.0, color=QColor(0, 0, 0, 26))

        btn_pick_folder = QPushButton("Выбрать папку…")
        btn_pick_folder.setObjectName("SecondaryBtn")
        btn_pick_folder.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_pick_folder.clicked.connect(self._choose_folder)

        pick_row.addWidget(btn_pick_files)
        pick_row.addWidget(btn_pick_folder)

        # 3-step visual workflow strip
        steps_row = QHBoxLayout()
        steps_row.setAlignment(Qt.AlignmentFlag.AlignCenter)
        steps_row.setSpacing(10)
        for num, txt in (
            ("1", "Добавьте файлы"),
            ("2", "Выберите задачу"),
            ("3", "Нажмите старт"),
        ):
            pill = QFrame()
            pill.setObjectName("StepPill")
            p_lay = QHBoxLayout(pill)
            p_lay.setContentsMargins(8, 4, 10, 4)
            p_lay.setSpacing(7)
            n_lbl = QLabel(num)
            n_lbl.setObjectName("StepNum")
            n_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            t_lbl = QLabel(txt)
            t_lbl.setStyleSheet("font-size: 11.5px; font-weight: 500;")
            p_lay.addWidget(n_lbl)
            p_lay.addWidget(t_lbl)
            steps_row.addWidget(pill)

        empty_lay.addWidget(self._artwork, 0, Qt.AlignmentFlag.AlignCenter)
        empty_lay.addSpacing(2)
        empty_lay.addWidget(empty_title)
        empty_lay.addWidget(empty_sub)
        empty_lay.addSpacing(4)
        empty_lay.addLayout(pick_row)
        empty_lay.addSpacing(10)
        empty_lay.addLayout(steps_row)

        # Loaded queue view
        self._queue_box = QWidget()
        self._queue_box.setVisible(False)
        q_lay = QVBoxLayout(self._queue_box)
        q_lay.setContentsMargins(0, 0, 0, 0)
        q_lay.setSpacing(8)

        q_hdr = QHBoxLayout()
        q_hdr.setSpacing(6)
        self._queue_count_lbl = QLabel("Очередь: 0")
        self._queue_count_lbl.setStyleSheet("font-weight: 700; font-size: 13.5px;")
        self._q_drag_hint = QLabel("перетаскивайте для порядка")
        self._q_drag_hint.setObjectName("MutedLabel")

        btn_add_more = QPushButton("+ Добавить файлы")
        btn_add_more.setObjectName("SecondaryBtn")
        btn_add_more.setStyleSheet("padding: 4px 8px; font-size: 12px;")
        btn_add_more.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_add_more.clicked.connect(self._choose_files)

        btn_add_dir = QPushButton("+ Добавить папку")
        btn_add_dir.setObjectName("SecondaryBtn")
        btn_add_dir.setStyleSheet("padding: 4px 8px; font-size: 12px;")
        btn_add_dir.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_add_dir.clicked.connect(self._choose_folder)

        btn_clear_q = QPushButton("Очистить очередь")
        btn_clear_q.setToolTip("Убрать все файлы из очереди конвертации")
        btn_clear_q.setObjectName("GhostBtn")
        btn_clear_q.setStyleSheet("padding: 4px 7px; font-size: 12px;")
        btn_clear_q.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_clear_q.clicked.connect(self._clear_queue)

        q_hdr.addWidget(self._queue_count_lbl)
        q_hdr.addWidget(self._q_drag_hint)
        q_hdr.addStretch(1)
        q_hdr.addWidget(btn_add_more)
        q_hdr.addWidget(btn_add_dir)
        q_hdr.addWidget(btn_clear_q)

        self._queue_list = QListWidget()
        self._queue_list.setSpacing(6)
        self._queue_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._queue_list.setDragDropMode(QListWidget.DragDropMode.InternalMove)
        self._queue_list.setDefaultDropAction(Qt.DropAction.MoveAction)
        self._queue_list.setSelectionMode(QListWidget.SelectionMode.SingleSelection)
        self._queue_list.model().rowsMoved.connect(self._on_queue_reordered)
        self._queue_list.itemDoubleClicked.connect(self._preview_queue_item)

        q_lay.addLayout(q_hdr)
        q_lay.addWidget(self._queue_list, 1)

        drop_lay.addWidget(self._empty_box, 1)
        drop_lay.addWidget(self._queue_box, 1)
        left.addWidget(self._drop_frame, 1)

        # 3. Live Progress & Result Card
        self._result_card = QFrame()
        self._result_card.setObjectName("ResultCard")
        self._result_card.setVisible(False)
        res_lay = QVBoxLayout(self._result_card)
        res_lay.setContentsMargins(12, 10, 12, 10)
        res_lay.setSpacing(8)

        res_top = QHBoxLayout()
        self._res_title = QLabel("Готово")
        self._res_title.setMinimumWidth(0)
        self._res_title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._res_title.setStyleSheet("font-weight: 700; font-size: 13px;")
        self._res_badge = QLabel("")
        self._res_badge.setObjectName("PillSuccess")
        self._btn_res_close = QPushButton("✕")
        self._btn_res_close.setObjectName("GhostBtn")
        self._btn_res_close.setFixedSize(26, 26)
        self._btn_res_close.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_res_close.clicked.connect(lambda: self._result_card.setVisible(False))
        res_top.addWidget(self._res_title, 1)
        res_top.addWidget(self._res_badge)
        res_top.addWidget(self._btn_res_close)

        prog_row = QHBoxLayout()
        prog_row.setSpacing(8)
        self._progress_bar = QProgressBar()
        self._progress_bar.setRange(0, 100)
        self._progress_bar.setVisible(False)
        self._btn_cancel_conv = QPushButton("Отмена")
        self._btn_cancel_conv.setObjectName("SecondaryBtn")
        self._btn_cancel_conv.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_cancel_conv.setVisible(False)
        self._btn_cancel_conv.clicked.connect(self._cancel_conversion)
        prog_row.addWidget(self._progress_bar, 1)
        prog_row.addWidget(self._btn_cancel_conv)

        self._res_actions_row = QHBoxLayout()
        self._res_actions_row.setSpacing(8)
        self._btn_res_open = QPushButton("Открыть")
        self._btn_res_open.setToolTip("Открыть результат в программе по умолчанию")
        self._btn_res_open.setObjectName("SuccessBtn")
        self._btn_res_open.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_res_open.clicked.connect(self._open_last_primary)

        self._btn_res_preview = QPushButton("Просмотр")
        self._btn_res_preview.setObjectName("SecondaryBtn")
        self._btn_res_preview.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_res_preview.clicked.connect(self._preview_last_primary)

        self._btn_res_save = QPushButton("Сохранить…")
        self._btn_res_save.setToolTip("Скопировать результат на флешку или в выбранную папку")
        self._btn_res_save.setObjectName("SecondaryBtn")
        self._btn_res_save.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_res_save.clicked.connect(self._save_last_primary)

        self._btn_res_folder = QPushButton("Открыть папку")
        self._btn_res_folder.setToolTip("Показать папку с результатами в Проводнике")
        self._btn_res_folder.setObjectName("GhostBtn")
        self._btn_res_folder.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_res_folder.clicked.connect(self._open_last_folder)

        self._res_actions_row.addWidget(self._btn_res_open)
        self._res_actions_row.addWidget(self._btn_res_preview)
        self._res_actions_row.addWidget(self._btn_res_save)
        self._res_actions_row.addWidget(self._btn_res_folder)
        self._res_actions_row.addStretch(1)

        res_lay.addLayout(res_top)
        res_lay.addLayout(prog_row)
        res_lay.addLayout(self._res_actions_row)
        left.addWidget(self._result_card)

        root.addWidget(self._left_wrap, 1)

        # ==== RIGHT SEAMLESS PRO INSPECTOR ====
        panel = QFrame()
        panel.setObjectName("InspectorPane")
        panel.setFixedWidth(332)
        p_root = QVBoxLayout(panel)
        p_root.setContentsMargins(16, 16, 16, 16)
        p_root.setSpacing(12)

        # Active mode bar + Reset button
        mode_bar = QFrame()
        mode_bar.setObjectName("ActiveModeBar")
        m_lay = QHBoxLayout(mode_bar)
        m_lay.setContentsMargins(10, 6, 8, 6)
        self._active_mode_lbl = QLabel("Ручной режим · PDF")
        self._active_mode_lbl.setObjectName("ActiveModeLabel")
        btn_reset = QPushButton("Сбросить")
        btn_reset.setObjectName("GhostBtn")
        btn_reset.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_reset.clicked.connect(self._apply_default_options)
        m_lay.addWidget(self._active_mode_lbl, 1)
        m_lay.addWidget(btn_reset)
        p_root.addWidget(mode_bar)

        # Scroll area for inspector controls
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body = QWidget()
        body_lay = QVBoxLayout(body)
        body_lay.setContentsMargins(0, 0, 2, 0)
        body_lay.setSpacing(10)

        # Target format label + 4 primary buttons (2x2)
        fmt_lbl = QLabel("ЦЕЛЕВОЙ ФОРМАТ")
        fmt_lbl.setObjectName("MicroHeader")
        body_lay.addWidget(fmt_lbl)

        fmt_grid = QGridLayout()
        fmt_grid.setSpacing(7)
        for idx, (fmt_key, title_txt, sub_txt) in enumerate(PRIMARY_FORMATS):
            btn = QPushButton(f"{title_txt} · {sub_txt}")
            btn.setObjectName("FormatCardBtn")
            btn.setCheckable(True)
            btn.setMinimumWidth(0)
            btn.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            btn.setMinimumHeight(36)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _c, k=fmt_key: self._select_format(k, user_triggered=True))
            self._format_buttons[fmt_key] = btn
            fmt_grid.addWidget(btn, idx // 2, idx % 2)
        body_lay.addLayout(fmt_grid)

        # Collapsible secondary formats (hairline separated)
        self._more_formats_sec = CollapsibleSection("Другие форматы", "WEBP, TIFF, TXT…", expanded=False)
        sec_grid = QGridLayout()
        sec_grid.setSpacing(5)
        for idx, (fmt_key, title_txt) in enumerate(SECONDARY_FORMATS):
            btn = QPushButton(title_txt)
            btn.setObjectName("FormatCardBtn")
            btn.setCheckable(True)
            btn.setMinimumWidth(0)
            btn.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _c, k=fmt_key: self._select_format(k, user_triggered=True))
            self._format_buttons[fmt_key] = btn
            sec_grid.addWidget(btn, idx // 4, idx % 4)
        self._more_formats_sec.content_layout.addLayout(sec_grid)
        body_lay.addWidget(self._more_formats_sec)

        # Merge PDF block (borderless switch row)
        self._merge_box = QWidget()
        mg_lay = QVBoxLayout(self._merge_box)
        mg_lay.setContentsMargins(4, 4, 4, 4)
        mg_lay.setSpacing(7)
        self._chk_merge = ToggleSwitch("Объединить все в один PDF", checked=False)
        self._chk_merge.toggled.connect(self._on_option_changed)
        self._edit_merged_name = QLineEdit("Документ_печать")
        self._edit_merged_name.setPlaceholderText("Имя итогового PDF")
        self._edit_merged_name.setVisible(False)
        mg_lay.addWidget(self._chk_merge)
        mg_lay.addWidget(self._edit_merged_name)
        body_lay.addWidget(self._merge_box)

        # Section 1: Quality & Color (hairline separated, collapsed by default)
        self._sec_quality = CollapsibleSection("Чёткость и цвет", "Печать · Цветной · 92%", expanded=False)
        q_lay_in = self._sec_quality.content_layout

        row_dpi = QHBoxLayout()
        lbl_dpi = QLabel("Чёткость печати:")
        lbl_dpi.setToolTip("Плотность точек при печати (DPI): 300 — стандарт для принтера, 600 — для фото, 150 — для отправки по почте")
        row_dpi.addWidget(lbl_dpi)
        self._cmb_dpi = QComboBox()
        self._cmb_dpi.setToolTip("Плотность точек при печати (DPI): 300 — стандарт для принтера, 600 — для фото, 150 — для отправки по почте")
        for val, lbl in (
            (150, "Экран / почта (150 DPI)"),
            (200, "Эконом (200 DPI)"),
            (300, "Стандарт печати (300 DPI)"),
            (600, "Макс. для фото (600 DPI)"),
        ):
            self._cmb_dpi.addItem(lbl, val)
        self._cmb_dpi.setCurrentIndex(2)
        self._cmb_dpi.currentIndexChanged.connect(self._on_option_changed)
        row_dpi.addWidget(self._cmb_dpi, 1)
        q_lay_in.addLayout(row_dpi)

        row_col = QHBoxLayout()
        row_col.addWidget(QLabel("Цвет:"))
        self._cmb_color = QComboBox()
        for val, lbl in (("original", "Цветной (как есть)"), ("grayscale", "Оттенки серого"), ("bw_scan", "Ч/Б скан (контраст)")):
            self._cmb_color.addItem(lbl, val)
        self._cmb_color.currentIndexChanged.connect(self._on_option_changed)
        row_col.addWidget(self._cmb_color, 1)
        q_lay_in.addLayout(row_col)

        self._qual_row_w = QWidget()
        ql_h = QHBoxLayout(self._qual_row_w)
        ql_h.setContentsMargins(0, 0, 0, 0)
        self._lbl_qual = QLabel("Качество фото: 92%")
        self._lbl_qual.setToolTip("Чем выше процент, тем чётче картинка и больше размер файла")
        self._sld_qual = ModernSlider(Qt.Orientation.Horizontal)
        self._sld_qual.setRange(40, 100)
        self._sld_qual.setValue(92)
        self._sld_qual.valueChanged.connect(self._on_option_changed)
        ql_h.addWidget(self._lbl_qual)
        ql_h.addWidget(self._sld_qual, 1)
        q_lay_in.addWidget(self._qual_row_w)

        self._chk_strip_meta = ToggleSwitch("Стереть скрытые данные (дату, GPS, автора)", checked=False)
        self._chk_strip_meta.setToolTip("Удаляет служебные данные камеры и автора из фото и PDF (EXIF / метаданные)")
        self._chk_strip_meta.toggled.connect(self._on_option_changed)
        q_lay_in.addWidget(self._chk_strip_meta)

        self._kb_row_w = QWidget()
        kb_h = QHBoxLayout(self._kb_row_w)
        kb_h.setContentsMargins(0, 0, 0, 0)
        kb_h.addWidget(QLabel("Размер файла:"))
        self._cmb_target_kb = QComboBox()
        for val, lbl in (
            (0, "Без ограничения"),
            (200, "≤ 200 КБ (почта)"),
            (500, "≤ 500 КБ"),
            (1000, "≤ 1 МБ"),
            (2000, "≤ 2 МБ"),
        ):
            self._cmb_target_kb.addItem(lbl, val)
        self._cmb_target_kb.currentIndexChanged.connect(self._on_option_changed)
        kb_h.addWidget(self._cmb_target_kb, 1)
        q_lay_in.addWidget(self._kb_row_w)
        body_lay.addWidget(self._sec_quality)

        # Section 2: Print Sheet & PDF
        self._sec_pdf = CollapsibleSection("Лист печати и PDF", "A4 авто · поля 6 мм", expanded=False)
        pdf_in = self._sec_pdf.content_layout

        self._cmb_layout = QComboBox()
        for val, lbl in (
            ("single", "1 файл на страницу"),
            ("passport_a4", "Паспорт (2 разворота на A4)"),
            ("grid_2x2_a4", "4 фото на лист A4 (2×2)"),
            ("grid_2x3_a4", "6 фото на лист A4 (2×3)"),
        ):
            self._cmb_layout.addItem(lbl, val)
        self._cmb_layout.currentIndexChanged.connect(self._on_option_changed)
        pdf_in.addWidget(QLabel("Раскладка на листе:"))
        pdf_in.addWidget(self._cmb_layout)

        row_pg = QHBoxLayout()
        self._cmb_page_size = QComboBox()
        for val, lbl in (
            ("a4_auto", "A4 авто"),
            ("a4_portrait", "A4 книжн."),
            ("a4_landscape", "A4 альб."),
            ("a3_auto", "A3 авто"),
            ("photo_10x15", "Фото 10×15"),
            ("original", "Как исходник"),
        ):
            self._cmb_page_size.addItem(lbl, val)
        self._cmb_page_size.currentIndexChanged.connect(self._on_option_changed)
        self._spn_margin = QSpinBox()
        self._spn_margin.setRange(0, 40)
        self._spn_margin.setValue(6)
        self._spn_margin.setSuffix(" мм")
        self._spn_margin.valueChanged.connect(self._on_option_changed)
        row_pg.addWidget(self._cmb_page_size, 1)
        row_pg.addWidget(self._spn_margin)
        pdf_in.addLayout(row_pg)

        row_comp = QHBoxLayout()
        row_comp.addWidget(QLabel("Сжатие PDF:"))
        self._cmb_compress = QComboBox()
        for val, lbl in (("none", "Без сжатия"), ("light", "Лёгкое"), ("medium", "Среднее (Госуслуги)"), ("strong", "Сильное")):
            self._cmb_compress.addItem(lbl, val)
        self._cmb_compress.currentIndexChanged.connect(self._on_option_changed)
        row_comp.addWidget(self._cmb_compress, 1)
        pdf_in.addLayout(row_comp)

        self._edit_pages = QLineEdit()
        self._edit_pages.setPlaceholderText("Страницы PDF, напр.: 1-3, 5")
        pdf_in.addWidget(self._edit_pages)

        self._chk_cut_lines = ToggleSwitch("Добавить линии реза", checked=False)
        self._chk_cut_lines.toggled.connect(self._on_option_changed)
        self._chk_repeat = ToggleSwitch("Размножить 1 фото на сетку", checked=True)
        self._chk_split_pdf = ToggleSwitch("Разделить PDF по страницам", checked=False)
        self._chk_excel_fit = ToggleSwitch("Вместить Excel по ширине", checked=True)
        for sw in (self._chk_cut_lines, self._chk_repeat, self._chk_split_pdf, self._chk_excel_fit):
            pdf_in.addWidget(sw)
        body_lay.addWidget(self._sec_pdf)

        # Section 3: Image Resize & Rotation
        self._sec_img = CollapsibleSection("Размер фото и поворот", "Оригинал", expanded=False)
        img_in = self._sec_img.content_layout

        self._cmb_resize = QComboBox()
        for val, lbl in (
            ("original", "Не менять размер"),
            ("a4_300", "Под лист A4 (для печати)"),
            ("photo_10x15", "Под фото 10×15 см"),
            ("max_2560", "Для экрана (средний размер)"),
            ("max_1920", "Для мессенджеров (компактный)"),
        ):
            self._cmb_resize.addItem(lbl, val)
        self._cmb_resize.currentIndexChanged.connect(self._on_option_changed)
        img_in.addWidget(self._cmb_resize)

        row_rot = QHBoxLayout()
        row_rot.addWidget(QLabel("Поворот:"))
        self._cmb_rotation = QComboBox()
        for val, lbl in ((0, "0° (не менять)"), (90, "90° по часовой"), (180, "180°"), (270, "270°")):
            self._cmb_rotation.addItem(lbl, val)
        self._cmb_rotation.currentIndexChanged.connect(self._on_option_changed)
        row_rot.addWidget(self._cmb_rotation, 1)
        img_in.addLayout(row_rot)
        body_lay.addWidget(self._sec_img)

        self._chk_deepseek_ocr = ToggleSwitch("Распознать текст со скана (DeepSeek ИИ)", checked=False)
        self._chk_deepseek_ocr.setToolTip(
            "Перепечатывает скан PDF в редактируемый текст и таблицы Word / TXT через облачный ИИ (нужен ключ в Настройках)"
        )
        self._chk_deepseek_ocr.setVisible(False)
        self._chk_deepseek_ocr.toggled.connect(self._on_option_changed)
        body_lay.addWidget(self._chk_deepseek_ocr)

        for cmb in (
            self._cmb_dpi,
            self._cmb_color,
            self._cmb_layout,
            self._cmb_page_size,
            self._cmb_compress,
            self._cmb_resize,
            self._cmb_rotation,
        ):
            cmb.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            cmb.setMinimumContentsLength(8)

        body_lay.addStretch(1)
        scroll.setWidget(body)
        p_root.addWidget(scroll, 1)

        # Sticky bottom Primary CTA with subtle WinUI 3 elevation shadow
        self._btn_convert = QPushButton("Конвертировать в PDF")
        self._btn_convert.setObjectName("PrimaryBtn")
        self._btn_convert.setMinimumHeight(44)
        self._btn_convert.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_convert.clicked.connect(self._start_conversion)
        apply_soft_shadow(self._btn_convert, blur=14.0, offset_y=3.0, color=QColor(0, 0, 0, 28))
        p_root.addWidget(self._btn_convert)

        root.addWidget(panel)

    # ==== Presets ====
    def _rebuild_presets(self) -> None:
        clear_layout(self._presets_grid)
        clear_layout(self._custom_strip_lay)
        self._preset_buttons.clear()

        cols = self._preset_cols
        for idx, preset in enumerate(COPY_CENTER_PRESETS):
            btn = _PresetCardButton(preset, self._palette, self)
            btn.set_selected(preset["id"] == self._active_preset_id)
            btn.clicked.connect(lambda _c, p=preset: self._apply_preset(p))
            self._preset_buttons[preset["id"]] = btn
            self._presets_grid.addWidget(btn, idx // cols, idx % cols)

        customs = [p for p in get_all_presets() if p.get("is_custom")]
        self._custom_strip.setVisible(bool(customs))
        if customs:
            for c_idx, cp in enumerate(customs):
                wrap = QFrame()
                wrap.setObjectName("StepPill")
                wl = QHBoxLayout(wrap)
                wl.setContentsMargins(6, 2, 4, 2)
                wl.setSpacing(4)
                use_btn = QPushButton(f"★ {cp['name']}")
                use_btn.setObjectName("GhostBtn")
                use_btn.setCursor(Qt.CursorShape.PointingHandCursor)
                use_btn.setToolTip(cp.get("description") or cp["name"])
                use_btn.clicked.connect(lambda _c, p=cp: self._apply_preset(p))
                del_btn = QPushButton("×")
                del_btn.setObjectName("GhostBtn")
                del_btn.setFixedSize(20, 20)
                del_btn.setCursor(Qt.CursorShape.PointingHandCursor)
                del_btn.setToolTip("Удалить сценарий")
                del_btn.clicked.connect(lambda _c, pid=cp["id"]: self._delete_custom_preset(pid))
                wl.addWidget(use_btn, 1)
                wl.addWidget(del_btn)
                self._custom_strip_lay.addWidget(wrap, c_idx // 4, c_idx % 4)

    def _apply_preset(self, preset: Dict[str, Any]) -> None:
        s = preset.get("settings") or {}
        self._active_preset_id = str(preset["id"])
        self._active_preset_name = str(preset["name"])

        self._select_format(str(s.get("target_format") or "pdf"), user_triggered=False)
        self._chk_merge.setChecked(bool(s.get("merge_to_single_pdf", False)))
        self._edit_merged_name.setText(str(s.get("merged_filename") or "Документ_печать"))
        self._set_combo_value(self._cmb_dpi, int(s.get("dpi", 300)))
        self._set_combo_value(self._cmb_color, str(s.get("color_mode", "original")))
        self._sld_qual.setValue(int(s.get("quality", 92)))
        self._set_combo_value(self._cmb_layout, str(s.get("sheet_layout", "single")))
        self._set_combo_value(self._cmb_page_size, str(s.get("page_size", "a4_auto")))
        self._spn_margin.setValue(int(s.get("page_margin_mm", 6)))
        self._set_combo_value(self._cmb_compress, str(s.get("pdf_compress", "none")))
        self._edit_pages.setText(str(s.get("page_range", "")))
        self._chk_cut_lines.setChecked(bool(s.get("cut_lines", False)))
        self._chk_repeat.setChecked(bool(s.get("repeat_single_on_sheet", True)))
        self._chk_split_pdf.setChecked(bool(s.get("split_pdf_pages", False)))
        self._chk_excel_fit.setChecked(bool(s.get("fit_excel_width", True)))
        self._set_combo_value(self._cmb_resize, str(s.get("resize_preset", "original")))
        self._set_combo_value(self._cmb_rotation, int(s.get("rotation", 0)))
        self._chk_strip_meta.setChecked(bool(s.get("strip_metadata", False)))
        self._chk_deepseek_ocr.setChecked(bool(s.get("use_deepseek_ocr", False)))

        for pid, btn in self._preset_buttons.items():
            btn.set_selected(pid == self._active_preset_id)
        self._sync_ui_state()
        self.toast_requested.emit(f"Выбран сценарий «{self._active_preset_name}»", "info")

    def _apply_default_options(self) -> None:
        self._active_preset_id = None
        self._active_preset_name = ""
        for btn in self._preset_buttons.values():
            btn.set_selected(False)
        self._select_format("pdf", user_triggered=False)
        self._chk_merge.setChecked(False)
        self._edit_merged_name.setText("Документ_печать")
        self._set_combo_value(self._cmb_dpi, 300)
        self._set_combo_value(self._cmb_color, "original")
        self._sld_qual.setValue(92)
        self._set_combo_value(self._cmb_layout, "single")
        self._set_combo_value(self._cmb_page_size, "a4_auto")
        self._spn_margin.setValue(6)
        self._set_combo_value(self._cmb_compress, "none")
        self._edit_pages.clear()
        self._chk_cut_lines.setChecked(False)
        self._chk_repeat.setChecked(True)
        self._chk_split_pdf.setChecked(False)
        self._chk_excel_fit.setChecked(True)
        self._set_combo_value(self._cmb_resize, "original")
        self._set_combo_value(self._cmb_rotation, 0)
        self._chk_strip_meta.setChecked(False)
        self._chk_deepseek_ocr.setChecked(False)
        self._sync_ui_state()

    def _create_custom_preset(self) -> None:
        opts = self.build_options()
        hint = f"{opts.target_format.upper()} · {opts.dpi} DPI"
        dlg = CustomPresetDialog(hint, self)
        if dlg.exec():
            name, desc = dlg.get_values()
            try:
                add_custom_preset(
                    {
                        "id": f"custom_{uuid.uuid4().hex[:8]}",
                        "name": name,
                        "description": desc,
                        "icon": "custom",
                        "settings": opts.model_dump(),
                    }
                )
                self._rebuild_presets()
                self.toast_requested.emit(f"Сценарий «{name}» сохранён", "success")
            except ValueError as exc:
                self.toast_requested.emit(str(exc), "warning")

    def _delete_custom_preset(self, preset_id: str) -> None:
        if delete_custom_preset(preset_id):
            if preset_id == self._active_preset_id:
                self._active_preset_id = None
                self._active_preset_name = ""
                self._sync_ui_state()
            self._rebuild_presets()
            self.toast_requested.emit("Сценарий удалён", "info")

    # ==== Options & Context-Aware Panel ====
    def _select_format(self, fmt: str, user_triggered: bool = True) -> None:
        self._target_format = fmt.lower()
        for key, btn in self._format_buttons.items():
            btn.setChecked(key == self._target_format)
        if user_triggered:
            self._active_preset_id = None
            self._active_preset_name = ""
            for btn in self._preset_buttons.values():
                btn.set_selected(False)
        self._sync_ui_state()

    def _on_option_changed(self) -> None:
        self._sync_ui_state()

    def _sync_ui_state(self) -> None:
        fmt = self._target_format
        is_pdf = fmt == "pdf"
        is_img = fmt in ("jpg", "png", "webp", "tiff", "bmp", "ico", "avif")
        is_lossy = fmt in ("jpg", "webp", "pdf", "avif")

        layout_val = str(self._cmb_layout.currentData() or "single")
        self._merge_box.setVisible(is_pdf)
        self._edit_merged_name.setVisible(is_pdf and (self._chk_merge.isChecked() or layout_val != "single"))
        self._sec_quality.setVisible(is_pdf or is_img)
        self._qual_row_w.setVisible(is_lossy)
        self._kb_row_w.setVisible(fmt in ("jpg", "webp"))
        self._sec_pdf.setVisible(is_pdf)
        self._sec_img.setVisible(is_img)
        self._chk_deepseek_ocr.setVisible(fmt in ("docx", "txt"))
        sec_keys = {k for k, _ in SECONDARY_FORMATS}
        self._more_formats_sec.set_summary(f"Выбран: {fmt.upper()}" if fmt in sec_keys else "WEBP, TIFF, TXT…")

        dpi = int(self._cmb_dpi.currentData() or 300)
        dpi_short = {150: "Экран", 200: "Эконом", 300: "Печать", 600: "Фото"}.get(dpi, f"{dpi} DPI")
        col_map = {"original": "Цветной", "grayscale": "Серый", "bw_scan": "Ч/Б скан"}
        col_txt = col_map.get(str(self._cmb_color.currentData()), "Цветной")
        qual = self._sld_qual.value()
        self._lbl_qual.setText(f"Качество фото: {qual}%")
        target_kb = int(self._cmb_target_kb.currentData() or 0)
        size_hint = ""
        if target_kb and fmt in ("jpg", "webp"):
            size_hint = f" · ≤ {target_kb} КБ" if target_kb < 1024 else f" · ≤ {target_kb // 1024} МБ"
        q_sum = (
            f"{dpi_short} · {col_txt}"
            + (f" · {qual}%" if is_lossy else "")
            + size_hint
            + (" · без данных" if self._chk_strip_meta.isChecked() else "")
        )
        self._sec_quality.set_summary(q_sum)

        layout_val = str(self._cmb_layout.currentData() or "single")
        if layout_val == "passport_a4":
            p_sum = "Паспорт на A4"
        elif layout_val == "grid_2x2_a4":
            p_sum = "4 на A4 (2×2)"
        elif layout_val == "grid_2x3_a4":
            p_sum = "6 на A4 (2×3)"
        else:
            p_sum = f"{self._cmb_page_size.currentText()} · {self._spn_margin.value()} мм"
        self._sec_pdf.set_summary(p_sum)

        res_txt = self._cmb_resize.currentText().split(" (")[0]
        rot = int(self._cmb_rotation.currentData() or 0)
        self._sec_img.set_summary(f"{res_txt}" + (f" · {rot}°" if rot else ""))

        if self._active_preset_name:
            self._active_mode_lbl.setText(f"Сценарий: {self._active_preset_name}")
        else:
            self._active_mode_lbl.setText(f"Ручной режим  ·  {fmt.upper()}")

        count = len(self._core.get_queue())
        if self._busy:
            self._btn_convert.setText("Конвертация…")
            self._btn_convert.setEnabled(False)
        elif count == 0:
            self._btn_convert.setText(f"Конвертировать в {fmt.upper()}")
            self._btn_convert.setEnabled(True)
        else:
            self._btn_convert.setText(f"Конвертировать ({count}) → {fmt.upper()}")
            self._btn_convert.setEnabled(True)

    @staticmethod
    def _set_combo_value(cmb: QComboBox, val: Any) -> None:
        idx = cmb.findData(val)
        if idx >= 0:
            cmb.setCurrentIndex(idx)

    def build_options(self) -> ConversionOptions:
        return ConversionOptions(
            target_format=self._target_format,
            quality=int(self._sld_qual.value()),
            target_kb=int(self._cmb_target_kb.currentData() or 0),
            dpi=int(self._cmb_dpi.currentData() or 300),
            color_mode=str(self._cmb_color.currentData() or "original"),  # type: ignore[arg-type]
            rotation=int(self._cmb_rotation.currentData() or 0),  # type: ignore[arg-type]
            resize_preset=str(self._cmb_resize.currentData() or "original"),  # type: ignore[arg-type]
            page_size=str(self._cmb_page_size.currentData() or "a4_auto"),  # type: ignore[arg-type]
            page_margin_mm=int(self._spn_margin.value()),
            sheet_layout=str(self._cmb_layout.currentData() or "single"),  # type: ignore[arg-type]
            cut_lines=self._chk_cut_lines.isChecked(),
            repeat_single_on_sheet=self._chk_repeat.isChecked(),
            page_range=self._edit_pages.text().strip(),
            split_pdf_pages=self._chk_split_pdf.isChecked(),
            pdf_compress=str(self._cmb_compress.currentData() or "none"),  # type: ignore[arg-type]
            merge_to_single_pdf=self._chk_merge.isChecked(),
            merged_filename=self._edit_merged_name.text().strip() or "Документ_печать",
            fit_excel_width=self._chk_excel_fit.isChecked(),
            strip_metadata=self._chk_strip_meta.isChecked(),
            use_deepseek_ocr=self._chk_deepseek_ocr.isChecked() and self._target_format in ("docx", "txt"),
        )

    # ==== File Ingestion & Queue ====
    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            self._set_drag_active(True)
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragLeaveEvent(self, event) -> None:
        self._set_drag_active(False)
        super().dragLeaveEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:
        self._set_drag_active(False)
        urls = event.mimeData().urls()
        paths = [Path(u.toLocalFile()) for u in urls if u.isLocalFile() and u.toLocalFile()]
        if paths:
            self.add_paths(paths)
            event.acceptProposedAction()

    def _set_drag_active(self, active: bool) -> None:
        self._drop_frame.set_drag_active(active)

    def _choose_files(self) -> None:
        exts = " ".join(f"*.{e}" for e in sorted(ALL_INPUTS))
        files, _ = QFileDialog.getOpenFileNames(
            self,
            "Выберите файлы для конвертации",
            "",
            f"Поддерживаемые файлы ({exts});;Все файлы (*.*)",
        )
        if files:
            self.add_paths([Path(f) for f in files])

    def _choose_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Выберите папку с файлами")
        if folder:
            self.add_paths([Path(folder)])

    def add_paths(self, paths: List[Path]) -> None:
        if not paths:
            return
        if is_thread_running(self._ingest_thread):
            # Synchronously queue if previous ingest is still running
            added, skipped = self._core.ingest_paths(paths)
            self._on_ingest_done(added, skipped)
            return

        worker = _IngestWorker(self._core, paths)
        worker.finished.connect(self._on_ingest_done)
        self._ingest_thread = start_worker_thread(
            self,
            worker,
            (worker.finished,),
            on_thread_finished=self._on_ingest_thread_done,
        )
        self._ingest_worker = worker

    def _on_ingest_thread_done(self, thread: QThread) -> None:
        if self._ingest_thread is thread:
            self._ingest_thread = None
            self._ingest_worker = None

    def _on_ingest_done(self, added: List[QueuedFile], skipped: int) -> None:
        self.refresh_queue_ui()
        if added:
            msg = f"Добавлено файлов: {len(added)}"
            if skipped:
                msg += f" (пропущено неподдерживаемых: {skipped})"
            self.toast_requested.emit(msg, "success")
        elif skipped:
            self.toast_requested.emit("Не найдено поддерживаемых файлов для конвертации", "warning")

    def refresh_queue_ui(self) -> None:
        queue = self._core.get_queue()
        has_files = len(queue) > 0
        self._empty_box.setVisible(not has_files)
        self._queue_box.setVisible(has_files)

        total_bytes = sum(f.size_bytes for f in queue)
        self._queue_count_lbl.setText(f"Очередь: {len(queue)} · {format_bytes(total_bytes)}")

        self._queue_list.clear()
        for qf in queue:
            item = QListWidgetItem()
            item.setData(Qt.ItemDataRole.UserRole, qf.id)
            row_w = _QueueRowWidget(qf, self._palette)
            row_w.rotate_clicked.connect(self._rotate_file)
            row_w.remove_clicked.connect(self._remove_file)
            row_w.id_photo_clicked.connect(self._send_to_id_photo)
            item.setSizeHint(row_w.sizeHint())
            self._queue_list.addItem(item)
            self._queue_list.setItemWidget(item, row_w)

        self._sync_ui_state()

    def _on_queue_reordered(self) -> None:
        ordered_ids: List[str] = []
        for idx in range(self._queue_list.count()):
            it = self._queue_list.item(idx)
            fid = it.data(Qt.ItemDataRole.UserRole)
            if fid:
                ordered_ids.append(str(fid))
        self._core.reorder_queue(ordered_ids)

    def _rotate_file(self, file_id: str) -> None:
        qf = self._core.get_file(file_id)
        if qf:
            qf.rotation = (qf.rotation + 90) % 360
            self.refresh_queue_ui()

    def _remove_file(self, file_id: str) -> None:
        self._core.remove_file(file_id)
        self.refresh_queue_ui()

    def _clear_queue(self) -> None:
        self._core.clear_queue()
        self.refresh_queue_ui()

    def _send_to_id_photo(self, file_id: str) -> None:
        qf = self._core.get_file(file_id)
        if qf and qf.path.is_file():
            self.open_id_photo_requested.emit(qf.path)

    def _preview_queue_item(self, item: QListWidgetItem) -> None:
        """Double-click on a queued file opens its native preview."""
        file_id = item.data(Qt.ItemDataRole.UserRole)
        qf = self._core.get_file(str(file_id)) if file_id else None
        if not qf or not qf.path.is_file():
            self.toast_requested.emit("Файл не найден на диске", "warning")
            return
        try:
            dlg = NativePreviewDialog(qf.path, parent=self)
            dlg.show()
        except Exception:
            open_path_in_os(qf.path)

    # ==== Conversion Execution ====
    def _start_conversion(self) -> None:
        queue = self._core.get_queue()
        if not queue:
            self._choose_files()
            return
        if self._busy:
            return

        self._busy = True
        self._cancel_event = threading.Event()
        self._last_job = None
        self._result_card.setVisible(True)
        self._res_title.setText(f"Обработка {len(queue)} файл(ов)…")
        self._res_badge.setText("Выполняется")
        self._res_badge.setObjectName("PillInfo")
        self._res_badge.style().unpolish(self._res_badge)
        self._res_badge.style().polish(self._res_badge)
        self._progress_bar.setValue(0)
        self._progress_bar.setVisible(True)
        self._btn_res_close.setVisible(False)
        self._btn_cancel_conv.setEnabled(True)
        self._btn_cancel_conv.setVisible(True)
        self._set_result_actions_visible(False)
        self._sync_ui_state()

        opts = self.build_options()
        worker = _ConvertWorker(self._core, queue, opts, self._active_preset_name, cancel_event=self._cancel_event)
        worker.progress.connect(self._on_job_progress)
        worker.finished.connect(self._on_job_finished)
        worker.failed.connect(self._on_job_failed)
        self._worker_thread = start_worker_thread(
            self,
            worker,
            (worker.finished, worker.failed),
            on_thread_finished=self._on_worker_thread_done,
        )
        self._convert_worker = worker

    def _on_worker_thread_done(self, thread: QThread) -> None:
        if self._worker_thread is thread:
            self._worker_thread = None
            self._convert_worker = None

    def _cancel_conversion(self) -> None:
        ev = getattr(self, "_cancel_event", None)
        if ev is not None and not ev.is_set():
            ev.set()
            self._btn_cancel_conv.setEnabled(False)
            self._res_title.setText("Останавливаем конвертацию…")

    def shutdown(self) -> None:
        ev = getattr(self, "_cancel_event", None)
        if ev is not None:
            ev.set()
        safe_stop_thread(self._ingest_thread, timeout_ms=2000)
        safe_stop_thread(self._worker_thread, timeout_ms=3000)
        self._ingest_thread = None
        self._worker_thread = None

    def _on_job_progress(self, snap: JobStatus) -> None:
        done = snap.completed_files + snap.failed_files
        total = max(1, snap.total_files)
        in_file = 0.0
        if snap.page_total > 0:
            in_file = min(1.0, snap.page_done / snap.page_total)
        pct = min(98, int(((done + in_file) / total) * 100))
        self._progress_bar.setValue(pct)
        file_no = min(done + 1, total)
        if snap.page_total > 1:
            self._res_title.setText(
                f"Файл {file_no} из {total} · страница {snap.page_done} из {snap.page_total}"
            )
        elif snap.current_file:
            self._res_title.setText(f"Файл {file_no} из {total} · {snap.current_file}")
        else:
            self._res_title.setText(f"Обработано {done} из {total}…")

    def _on_job_finished(self, job: JobStatus, _entry: Optional[HistoryEntry]) -> None:
        self._busy = False
        self._cancel_event = None
        self._last_job = job
        self._progress_bar.setValue(100)
        self._progress_bar.setVisible(False)
        self._btn_cancel_conv.setVisible(False)
        self._btn_res_close.setVisible(True)
        self._sync_ui_state()
        self.history_changed.emit()

        sec = job.total_duration_ms / 1000.0
        primary = self._get_last_primary_path()
        if job.status == "cancelled":
            if job.completed_files > 0 and primary and primary.is_file():
                title_txt = f"Остановлено · успело обработаться {job.completed_files} из {job.total_files}"
                self._res_title.setText(title_txt)
                self._res_title.setToolTip(title_txt)
                self._res_badge.setText("Отменено")
                self._res_badge.setObjectName("PillWarning")
                self._set_result_actions_visible(True)
                can_prev = primary.suffix.lower().lstrip(".") in (IMAGE_INPUTS | PDF_INPUTS)
                self._btn_res_preview.setVisible(can_prev)
            else:
                self._res_title.setText("Конвертация отменена")
                self._res_title.setToolTip("Конвертация отменена пользователем")
                self._res_badge.setText("Отменено")
                self._res_badge.setObjectName("PillNeutral")
                self._set_result_actions_visible(False)
            self.toast_requested.emit("Конвертация остановлена пользователем.", "info")
        elif job.completed_files > 0 and primary and primary.is_file():
            artifacts = self._get_last_artifacts()
            extra = max(0, len(artifacts) - 1)
            suffix = f" + ещё {extra} файл(ов)" if extra else ""
            if job.failed_files > 0:
                title_txt = f"Готово {job.completed_files}/{job.total_files} (ошибок: {job.failed_files}): {primary.name}{suffix}"
                self._res_badge.setText(f"{sec:.1f} с · ошибок: {job.failed_files}")
                self._res_badge.setObjectName("PillWarning")
                self.toast_requested.emit(
                    f"Завершено с ошибками: готово {job.completed_files} из {job.total_files}",
                    "warning",
                )
            else:
                title_txt = f"Готово: {primary.name}{suffix}"
                try:
                    total_size = sum(p.stat().st_size for p in artifacts) if artifacts else primary.stat().st_size
                    p_size = format_bytes(total_size)
                except OSError:
                    p_size = "—"
                if extra:
                    self._res_badge.setText(f"{sec:.1f} с · {len(artifacts)} файл(ов) · {p_size}")
                else:
                    self._res_badge.setText(f"{sec:.1f} с · {p_size}")
                self._res_badge.setObjectName("PillSuccess")
                self.toast_requested.emit(f"Конвертация завершена за {sec:.1f} с", "success")
            self._res_title.setText(title_txt)
            tooltip = title_txt
            if extra:
                names = ", ".join(p.name for p in artifacts[:15])
                if len(artifacts) > 15:
                    names += f", … (всего {len(artifacts)})"
                tooltip = f"{title_txt}\n{names}"
            self._res_title.setToolTip(tooltip)
            self._set_result_actions_visible(True)
            can_prev = primary.suffix.lower().lstrip(".") in (IMAGE_INPUTS | PDF_INPUTS)
            self._btn_res_preview.setVisible(can_prev)
        else:
            err = job.error or (job.results[0].error if job.results and job.results[0].error else "Ошибка конвертации")
            self._res_title.setText(f"Ошибка: {err}")
            self._res_title.setToolTip(err)
            self._res_badge.setText("Ошибка")
            self._res_badge.setObjectName("PillDanger")
            self._set_result_actions_visible(False)
            self.toast_requested.emit(err, "error")
        self._res_badge.style().unpolish(self._res_badge)
        self._res_badge.style().polish(self._res_badge)

    def _on_job_failed(self, err: str) -> None:
        self._busy = False
        self._cancel_event = None
        self._progress_bar.setVisible(False)
        self._btn_cancel_conv.setVisible(False)
        self._btn_res_close.setVisible(True)
        self._res_title.setText(f"Ошибка: {err}")
        self._res_badge.setText("Ошибка")
        self._res_badge.setObjectName("PillDanger")
        self._res_badge.style().unpolish(self._res_badge)
        self._res_badge.style().polish(self._res_badge)
        self._set_result_actions_visible(False)
        self._sync_ui_state()
        self.toast_requested.emit(err, "error")

    def _set_result_actions_visible(self, visible: bool) -> None:
        for b in (self._btn_res_open, self._btn_res_preview, self._btn_res_save, self._btn_res_folder):
            b.setVisible(visible)

    def _get_last_primary_path(self) -> Optional[Path]:
        artifacts = self._get_last_artifacts()
        return artifacts[0] if artifacts else None

    def _get_last_artifacts(self) -> List[Path]:
        """All output files of the last job, in page order (a merged output counts as one)."""
        job = self._last_job
        if not job or not job.output_dir:
            return []
        if job.merged_output:
            p = resolve_artifact_path(job.output_dir, job.merged_output.rel_path)
            return [p] if p else []
        artifacts: List[Path] = []
        for res in job.results:
            for art in res.outputs or ():
                p = resolve_artifact_path(job.output_dir, art.rel_path)
                if p is not None:
                    artifacts.append(p)
        return artifacts

    def _open_last_primary(self) -> None:
        artifacts = self._get_last_artifacts()
        if not artifacts:
            return
        # A document yields one file per page: open the folder so the user sees every
        # page instead of only the first one.
        if len(artifacts) > 1 and self._last_job and self._last_job.output_dir:
            open_path_in_os(self._last_job.output_dir)
            return
        open_path_in_os(artifacts[0])

    def _preview_last_primary(self) -> None:
        p = self._get_last_primary_path()
        if p:
            dlg = NativePreviewDialog(p, parent=self)
            dlg.exec()

    def _save_last_primary(self) -> None:
        artifacts = self._get_last_artifacts()
        if not artifacts:
            return
        if len(artifacts) > 1:
            self._save_all_artifacts(artifacts)
            return
        p = artifacts[0]
        saved, error = save_file_via_dialog(self, p, title="Сохранить файл на флешку или диск")
        if error:
            self.toast_requested.emit(f"Не удалось сохранить: {error}", "error")
        elif saved is not None:
            self.toast_requested.emit(f"Сохранено: {saved.name}", "success")

    def _save_all_artifacts(self, artifacts: List[Path]) -> None:
        """Copy every result file (all pages of every input) into a user-chosen folder."""
        job = self._last_job
        start_dir = Path(job.output_dir) if job and job.output_dir else None
        saved, failed, cancelled = save_files_into_folder(self, artifacts, start_dir=start_dir)
        if cancelled:
            return
        if failed:
            self.toast_requested.emit(f"Сохранено {saved} файл(ов), ошибок: {failed}", "warning")
        else:
            self.toast_requested.emit(f"Сохранено файлов: {saved}", "success")

    def _open_last_folder(self) -> None:
        job = self._last_job
        if job and job.output_dir:
            reveal_in_explorer(job.output_dir)
            return
        p = self._get_last_primary_path()
        if p:
            reveal_in_explorer(p)

    def _reflow_responsive(self) -> None:
        lw = self._left_wrap.width()
        if lw <= 0:
            return
        self._pres_hint.setVisible(lw >= 520)
        self._q_drag_hint.setVisible(lw >= 645)
        want_cols = 4 if lw >= 485 else 2
        if want_cols != self._preset_cols:
            self._preset_cols = want_cols
            for idx, preset in enumerate(COPY_CENTER_PRESETS):
                btn = self._preset_buttons.get(preset["id"])
                if btn is not None:
                    self._presets_grid.removeWidget(btn)
                    self._presets_grid.addWidget(btn, idx // want_cols, idx % want_cols)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._reflow_responsive()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._reflow_responsive()

    def apply_theme(self, palette: ThemePalette) -> None:
        self._palette = palette
        self._drop_frame.set_theme(palette.is_dark, palette.accent)
        self._artwork.set_dark(palette.is_dark)
        self._sld_qual.set_theme(palette.is_dark, palette.accent)
        for sw in (
            self._chk_merge,
            self._chk_cut_lines,
            self._chk_repeat,
            self._chk_split_pdf,
            self._chk_excel_fit,
            self._chk_strip_meta,
            self._chk_deepseek_ocr,
        ):
            sw.set_theme(palette.accent, palette.is_dark, palette.text_secondary)
        for sec in (self._more_formats_sec, self._sec_quality, self._sec_pdf, self._sec_img):
            sec.set_theme_color(palette.text_muted)
        for btn in self._preset_buttons.values():
            btn.apply_theme(palette)
        self.refresh_queue_ui()
