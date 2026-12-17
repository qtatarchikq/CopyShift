"""Native modal dialogs for CopyShift (PDF/Image Preview and Custom Preset creation)."""
from __future__ import annotations

from pathlib import Path
from typing import List, Optional, Sequence

from PIL import Image
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QKeyEvent, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from app.config import get_output_dir
from app.converters.id_photo import generate_calibration_test_pdf, get_sheet_spec
from app.converters.images import load_image
from app.converters.pdf_tools import _get_pymupdf, release_pdf_memory
from app.services import copy_artifact_to_dest, format_bytes, open_path_in_os, reveal_in_explorer
from app.ui.icons import svg_pixmap
from app.ui.print_service import print_calibration_test_sheet
from app.ui.theme import get_palette
from app.ui.ui_constants import ALL_FILES_FILTER
from app.ui.widgets import ElidedLabel, pil_to_qpixmap
from app.ui.win_dwm import apply_windows_dwm_style


def _is_parent_dark(parent: Optional[QWidget]) -> bool:
    if parent is None:
        return False
    win = parent.window()
    pal = getattr(win, "_palette", None) or getattr(parent, "_palette", None)
    return bool(getattr(pal, "is_dark", False))


class NativePreviewDialog(QDialog):
    """Zero-WebView native preview dialog rendering images and multi-page PDFs via PyMuPDF."""

    def __init__(
        self,
        file_path: Path,
        title: Optional[str] = None,
        parent: Optional[QWidget] = None,
        files: Optional[Sequence[Path]] = None,
    ) -> None:
        super().__init__(parent)
        self._path = Path(file_path)
        self._files: Optional[List[Path]] = None
        self._file_index = 0
        if files:
            self._files = [Path(f) for f in files if str(f)]
            if self._files and self._path in self._files:
                self._file_index = self._files.index(self._path)
        self._ext = self._path.suffix.lower().lstrip(".")
        self._dark = _is_parent_dark(parent)
        self._pdf_doc = None
        self._page_index = 0
        self._page_count = 1
        self._zoom = 1.0
        self._fit_mode = True
        self._base_pixmap: Optional[QPixmap] = None

        self.setWindowTitle(f"Просмотр — {title or self._path.name}")
        self.resize(960, 720)
        self.setMinimumSize(640, 480)

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(10)

        # Header toolbar
        top = QFrame()
        top.setObjectName("Card")
        top_lay = QHBoxLayout(top)
        top_lay.setContentsMargins(12, 8, 12, 8)
        top_lay.setSpacing(8)

        size_str = format_bytes(self._path.stat().st_size) if self._path.is_file() else ""
        full_title = f"{title or self._path.name}  ·  {size_str}" if size_str else (title or self._path.name)
        self._name_lbl = ElidedLabel(full_title)
        self._name_lbl.setStyleSheet("font-weight: 700; font-size: 13.5px;")
        top_lay.addWidget(self._name_lbl, 1)

        # PDF pagination controls
        self._prev_btn = QPushButton("← Пред.")
        self._prev_btn.setObjectName("SecondaryBtn")
        self._prev_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._prev_btn.clicked.connect(self._go_back)

        self._page_lbl = QLabel("1 / 1")
        self._page_lbl.setObjectName("PillNeutral")

        self._next_btn = QPushButton("След. →")
        self._next_btn.setObjectName("SecondaryBtn")
        self._next_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._next_btn.clicked.connect(self._go_forward)

        for w in (self._prev_btn, self._page_lbl, self._next_btn):
            w.setVisible(False)
            top_lay.addWidget(w)

        # Zoom controls
        self._fit_btn = QPushButton("Вписать")
        self._fit_btn.setObjectName("FormatCardBtn")
        self._fit_btn.setCheckable(True)
        self._fit_btn.setChecked(True)
        self._fit_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._fit_btn.clicked.connect(self._enable_fit)

        self._zoom_out_btn = QPushButton("−")
        self._zoom_out_btn.setObjectName("SecondaryBtn")
        self._zoom_out_btn.setFixedWidth(34)
        self._zoom_out_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._zoom_out_btn.setToolTip("Уменьшить")
        self._zoom_out_btn.clicked.connect(lambda: self._step_zoom(0.8))

        self._zoom_in_btn = QPushButton("+")
        self._zoom_in_btn.setObjectName("SecondaryBtn")
        self._zoom_in_btn.setFixedWidth(34)
        self._zoom_in_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._zoom_in_btn.setToolTip("Увеличить")
        self._zoom_in_btn.clicked.connect(lambda: self._step_zoom(1.25))

        top_lay.addWidget(self._fit_btn)
        top_lay.addWidget(self._zoom_out_btn)
        top_lay.addWidget(self._zoom_in_btn)
        root.addWidget(top)

        # Scrollable preview canvas
        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self._img_lbl = QLabel("Загрузка…")
        self._img_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._img_lbl.setStyleSheet("padding: 12px;")
        self._scroll.setWidget(self._img_lbl)
        root.addWidget(self._scroll, 1)

        # Bottom action bar
        bot = QHBoxLayout()
        bot.setSpacing(8)

        open_btn = QPushButton("Открыть / Печать")
        open_btn.setObjectName("PrimaryBtn")
        open_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        open_btn.clicked.connect(lambda: open_path_in_os(self._path))

        save_btn = QPushButton("Сохранить как…")
        save_btn.setObjectName("SecondaryBtn")
        save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        save_btn.clicked.connect(self._save_as)

        folder_btn = QPushButton("Показать в папке")
        folder_btn.setObjectName("SecondaryBtn")
        folder_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        folder_btn.clicked.connect(lambda: reveal_in_explorer(self._path))

        close_btn = QPushButton("Закрыть")
        close_btn.setObjectName("GhostBtn")
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        close_btn.clicked.connect(self.accept)

        bot.addWidget(open_btn)
        bot.addWidget(save_btn)
        bot.addWidget(folder_btn)
        bot.addStretch(1)
        bot.addWidget(close_btn)
        root.addLayout(bot)

        self._load_source()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        apply_windows_dwm_style(self, dark_mode=self._dark)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if self._files:
            if event.key() in (Qt.Key.Key_Left, Qt.Key.Key_PageUp):
                self._go_file(self._file_index - 1)
                event.accept()
                return
            if event.key() in (Qt.Key.Key_Right, Qt.Key.Key_PageDown):
                self._go_file(self._file_index + 1)
                event.accept()
                return
            return super().keyPressEvent(event)
        if self._pdf_doc is not None and self._page_count > 1:
            if event.key() in (Qt.Key.Key_Left, Qt.Key.Key_PageUp):
                self._go_page(self._page_index - 1)
                event.accept()
                return
            if event.key() in (Qt.Key.Key_Right, Qt.Key.Key_PageDown):
                self._go_page(self._page_index + 1)
                event.accept()
                return
        super().keyPressEvent(event)

    def _go_back(self) -> None:
        if self._files:
            self._go_file(self._file_index - 1)
        else:
            self._go_page(self._page_index - 1)

    def _go_forward(self) -> None:
        if self._files:
            self._go_file(self._file_index + 1)
        else:
            self._go_page(self._page_index + 1)

    def _go_file(self, idx: int) -> None:
        if not self._files:
            return
        self._file_index = max(0, min(idx, len(self._files) - 1))
        self._path = self._files[self._file_index]
        self._ext = self._path.suffix.lower().lstrip(".")
        if self._pdf_doc is not None:
            try:
                self._pdf_doc.close()
            except Exception:
                pass
            self._pdf_doc = None
        self._page_index = 0
        self._page_count = 1
        self._base_pixmap = None
        size_str = format_bytes(self._path.stat().st_size) if self._path.is_file() else ""
        full_title = f"{self._path.name}  ·  {size_str}" if size_str else self._path.name
        self._name_lbl.setText(full_title)
        self.setWindowTitle(f"Просмотр — {self._path.name}")
        self._load_source()

    def _load_source(self) -> None:
        if self._files:
            self._page_lbl.setText(f"{self._file_index + 1} / {len(self._files)}")
            for w in (self._prev_btn, self._page_lbl, self._next_btn):
                w.setVisible(True)
            self._prev_btn.setEnabled(self._file_index > 0)
            self._next_btn.setEnabled(self._file_index < len(self._files) - 1)
        if not self._path.is_file():
            self._img_lbl.setText("Файл не найден на диске.")
            return
        try:
            if self._ext == "pdf":
                pymupdf = _get_pymupdf()
                doc = pymupdf.open(str(self._path))
                if doc.needs_pass:
                    doc.close()
                    self._img_lbl.setText("PDF защищён паролем — предпросмотр недоступен.")
                    return
                if len(doc) == 0:
                    doc.close()
                    self._img_lbl.setText("PDF-файл не содержит страниц.")
                    return
                self._pdf_doc = doc
                self._page_count = len(self._pdf_doc)
                if self._files:
                    self._page_lbl.setText(f"{self._file_index + 1} / {len(self._files)}")
                    self._prev_btn.setVisible(True)
                    self._page_lbl.setVisible(True)
                    self._next_btn.setVisible(True)
                    self._prev_btn.setEnabled(self._file_index > 0)
                    self._next_btn.setEnabled(self._file_index < len(self._files) - 1)
                else:
                    show_nav = self._page_count > 1
                    self._prev_btn.setVisible(show_nav)
                    self._page_lbl.setVisible(show_nav)
                    self._next_btn.setVisible(show_nav)
                self._render_pdf_page(0)
            else:
                # Cap preview raster dimensions at 2400 px so zooming to 3.5x never allocates
                # multi-GB pixmaps; JPEG draft decode makes this cheap for 12–48 MP photos.
                img = load_image(self._path, dpi=150, max_side=2400)
                try:
                    # Cap preview raster dimensions at 2400 px so zooming to 3.5x never allocates multi-GB pixmaps
                    if max(img.size) > 2400:
                        img.thumbnail((2400, 2400), Image.Resampling.LANCZOS)
                    self._base_pixmap = pil_to_qpixmap(img)
                finally:
                    img.close()
                if self._files:
                    self._page_lbl.setText(f"{self._file_index + 1} / {len(self._files)}")
                    self._prev_btn.setVisible(True)
                    self._page_lbl.setVisible(True)
                    self._next_btn.setVisible(True)
                    self._prev_btn.setEnabled(self._file_index > 0)
                    self._next_btn.setEnabled(self._file_index < len(self._files) - 1)
                self._update_display_pixmap()
        except Exception as exc:
            self._img_lbl.setText(f"Не удалось открыть предпросмотр:\n{exc}")

    def _render_pdf_page(self, index: int) -> None:
        if self._pdf_doc is None or len(self._pdf_doc) == 0:
            return
        self._page_index = max(0, min(index, len(self._pdf_doc) - 1))
        if self._files:
            self._page_lbl.setText(f"{self._file_index + 1} / {len(self._files)}")
            self._prev_btn.setEnabled(self._file_index > 0)
            self._next_btn.setEnabled(self._file_index < len(self._files) - 1)
        else:
            self._page_lbl.setText(f"{self._page_index + 1} / {self._page_count}")
            self._prev_btn.setEnabled(self._page_index > 0)
            self._next_btn.setEnabled(self._page_index < self._page_count - 1)
        try:
            page = self._pdf_doc[self._page_index]
            pymupdf = _get_pymupdf()
            rect = page.rect
            max_dim = max(1.0, float(rect.width), float(rect.height))
            # Render at 160 DPI for standard pages, capping giant A0/poster sheets at 2200 px to prevent OOM
            scale = min(160.0 / 72.0, 2200.0 / max_dim)
            pix = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False)
            qimg = QImage(pix.samples, pix.width, pix.height, pix.stride, QImage.Format.Format_RGB888).copy()
            self._base_pixmap = QPixmap.fromImage(qimg)
            self._update_display_pixmap()
        except Exception as exc:
            self._base_pixmap = None
            self._img_lbl.clear()
            self._img_lbl.setText(f"Не удалось отобразить страницу {self._page_index + 1}:\n{exc}")

    def _go_page(self, idx: int) -> None:
        self._render_pdf_page(idx)

    def _enable_fit(self) -> None:
        self._fit_mode = True
        self._fit_btn.setChecked(True)
        self._update_display_pixmap()

    def _step_zoom(self, factor: float) -> None:
        if self._fit_mode and self._base_pixmap is not None and not self._base_pixmap.isNull():
            vp = self._scroll.viewport().size()
            bw = max(1, self._base_pixmap.width())
            bh = max(1, self._base_pixmap.height())
            fit_scale = min(max(200, vp.width() - 32) / bw, max(200, vp.height() - 32) / bh)
            self._zoom = max(0.10, min(3.5, fit_scale))
        self._fit_mode = False
        self._fit_btn.setChecked(False)
        self._zoom = max(0.10, min(3.5, self._zoom * factor))
        self._update_display_pixmap()

    def _update_display_pixmap(self) -> None:
        if self._base_pixmap is None or self._base_pixmap.isNull():
            return
        if self._fit_mode:
            vp = self._scroll.viewport().size()
            target_w = max(200, vp.width() - 32)
            target_h = max(200, vp.height() - 32)
            scaled = self._base_pixmap.scaled(
                target_w,
                target_h,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            self._img_lbl.setPixmap(scaled)
        else:
            w = max(80, int(self._base_pixmap.width() * self._zoom))
            h = max(80, int(self._base_pixmap.height() * self._zoom))
            scaled = self._base_pixmap.scaled(
                w,
                h,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            self._img_lbl.setPixmap(scaled)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self._fit_mode:
            self._update_display_pixmap()

    def _save_as(self) -> None:
        ext = self._path.suffix.lstrip(".")
        filt = f"Файл .{ext.upper()} (*.{ext});;{ALL_FILES_FILTER}" if ext else ALL_FILES_FILTER
        dest, _ = QFileDialog.getSaveFileName(
            self,
            "Сохранить файл как…",
            str(get_output_dir() / self._path.name),
            filt,
        )
        if dest:
            try:
                copy_artifact_to_dest(self._path, Path(dest))
            except OSError as exc:
                QMessageBox.warning(self, "Не удалось сохранить", f"Ошибка записи файла:\n{exc}")

    def _release_resources(self) -> None:
        if self._pdf_doc is not None:
            try:
                self._pdf_doc.close()
            except Exception:
                pass
            self._pdf_doc = None
            release_pdf_memory()
        self._base_pixmap = None
        self._img_lbl.clear()

    def done(self, r: int) -> None:
        self._release_resources()
        super().done(r)
        self.deleteLater()

    def closeEvent(self, event) -> None:
        self._release_resources()
        super().closeEvent(event)


class CustomPresetDialog(QDialog):
    """Simple dialog to save current conversion parameters as a reusable custom preset."""

    def __init__(self, summary_hint: str, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._dark = _is_parent_dark(parent)
        self.setWindowTitle("Сохранить свой сценарий")
        self.setFixedWidth(420)

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(10)

        title = QLabel("Новый быстрый сценарий")
        title.setStyleSheet("font-size: 15px; font-weight: 700;")
        root.addWidget(title)

        hint = QLabel(f"Сохранит текущие настройки: {summary_hint}")
        hint.setObjectName("MutedLabel")
        hint.setWordWrap(True)
        root.addWidget(hint)

        lbl_name = QLabel("Название (коротко, для кнопки):")
        lbl_name.setObjectName("FieldLabel")
        self._name_edit = QLineEdit()
        self._name_edit.setPlaceholderText("Например: Договор Ч/Б A4")
        self._name_edit.setMaxLength(44)

        lbl_desc = QLabel("Пояснение (необязательно):")
        lbl_desc.setObjectName("FieldLabel")
        self._desc_edit = QLineEdit()
        self._desc_edit.setPlaceholderText("Короткая подсказка при наведении")
        self._desc_edit.setMaxLength(110)

        root.addWidget(lbl_name)
        root.addWidget(self._name_edit)
        root.addWidget(lbl_desc)
        root.addWidget(self._desc_edit)

        row = QHBoxLayout()
        row.addStretch(1)
        cancel_btn = QPushButton("Отмена")
        cancel_btn.setObjectName("SecondaryBtn")
        cancel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        cancel_btn.clicked.connect(self.reject)

        save_btn = QPushButton("Сохранить сценарий")
        save_btn.setObjectName("PrimaryBtn")
        save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        save_btn.setDefault(True)
        save_btn.clicked.connect(self._on_accept)

        row.addWidget(cancel_btn)
        row.addWidget(save_btn)
        root.addLayout(row)
        self._name_edit.setFocus()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        apply_windows_dwm_style(self, dark_mode=self._dark)

    def _on_accept(self) -> None:
        if not self._name_edit.text().strip():
            self._name_edit.setFocus()
            return
        self.accept()

    def get_values(self) -> tuple[str, str]:
        return self._name_edit.text().strip(), self._desc_edit.text().strip()


class PrinterCalibrationDialog(QDialog):
    """Precision 1:1 millimeter printer calibration dialog with ruler calculator & test sheet print."""

    def __init__(
        self,
        scale_x: float = 1.0,
        scale_y: float = 1.0,
        sheet_size: str = "4x6",
        target_w_mm: float = 35.0,
        target_h_mm: float = 45.0,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._dark = _is_parent_dark(parent)
        self._sheet_size = sheet_size
        self._syncing_axes = False
        self.setWindowTitle("Калибровка масштаба принтера (1:1)")
        self.setFixedWidth(486)

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(12)

        title = QLabel("Калибровка принтера 1:1")
        title.setStyleSheet("font-size: 16px; font-weight: 700;")
        root.addWidget(title)

        sub = QLabel(
            "Если принтер печатает 3.6×4.6 см вместо 3.5×4.5 см (вылет «Без полей» или погрешность протяжки), "
            "введите реальный замер линейкой — CopyShift автоматически скомпенсирует масштаб."
        )
        sub.setObjectName("MutedLabel")
        sub.setWordWrap(True)
        root.addWidget(sub)

        # ---- Card 1: Ruler Calculator ----
        calc_card = QFrame()
        calc_card.setObjectName("Card")
        cl = QVBoxLayout(calc_card)
        cl.setContentsMargins(14, 12, 14, 12)
        cl.setSpacing(8)

        c_hdr = QLabel("1 · Калькулятор по линейке")
        c_hdr.setObjectName("SectionTitle")
        cl.addWidget(c_hdr)

        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(7)

        self._spn_exp_w = QDoubleSpinBox()
        self._spn_exp_w.setRange(10.0, 200.0)
        self._spn_exp_w.setDecimals(1)
        self._spn_exp_w.setSingleStep(0.5)
        self._spn_exp_w.setSuffix(" мм")
        self._spn_exp_w.setValue(target_w_mm)

        self._spn_exp_h = QDoubleSpinBox()
        self._spn_exp_h.setRange(10.0, 200.0)
        self._spn_exp_h.setDecimals(1)
        self._spn_exp_h.setSingleStep(0.5)
        self._spn_exp_h.setSuffix(" мм")
        self._spn_exp_h.setValue(target_h_mm)

        self._spn_meas_w = QDoubleSpinBox()
        self._spn_meas_w.setRange(10.0, 220.0)
        self._spn_meas_w.setDecimals(1)
        self._spn_meas_w.setSingleStep(0.1)
        self._spn_meas_w.setSuffix(" мм")
        self._spn_meas_w.setValue(target_w_mm)

        self._spn_meas_h = QDoubleSpinBox()
        self._spn_meas_h.setRange(10.0, 220.0)
        self._spn_meas_h.setDecimals(1)
        self._spn_meas_h.setSingleStep(0.1)
        self._spn_meas_h.setSuffix(" мм")
        self._spn_meas_h.setValue(target_h_mm)

        for sp in (self._spn_exp_w, self._spn_exp_h, self._spn_meas_w, self._spn_meas_h):
            sp.valueChanged.connect(self._update_calc_preview)

        lbl_exp = QLabel("Задано (Ш × В):")
        lbl_exp.setObjectName("FieldLabel")
        lbl_meas = QLabel("Вышло по линейке:")
        lbl_meas.setObjectName("FieldLabel")

        grid.addWidget(lbl_exp, 0, 0)
        grid.addWidget(self._spn_exp_w, 0, 1)
        grid.addWidget(QLabel("×"), 0, 2, Qt.AlignmentFlag.AlignCenter)
        grid.addWidget(self._spn_exp_h, 0, 3)

        grid.addWidget(lbl_meas, 1, 0)
        grid.addWidget(self._spn_meas_w, 1, 1)
        grid.addWidget(QLabel("×"), 1, 2, Qt.AlignmentFlag.AlignCenter)
        grid.addWidget(self._spn_meas_h, 1, 3)
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(3, 1)
        cl.addLayout(grid)

        calc_foot = QHBoxLayout()
        calc_foot.setSpacing(8)
        self._calc_lbl = QLabel("Введите замер с распечатки (например, 36.0 × 46.0 мм)")
        self._calc_lbl.setObjectName("MutedLabel")
        self._calc_lbl.setWordWrap(True)

        self._btn_apply_calc = QPushButton("Применить расчёт")
        self._btn_apply_calc.setObjectName("SecondaryBtn")
        self._btn_apply_calc.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_apply_calc.clicked.connect(self._apply_ruler_calc)

        calc_foot.addWidget(self._calc_lbl, 1)
        calc_foot.addWidget(self._btn_apply_calc)
        cl.addLayout(calc_foot)
        root.addWidget(calc_card)

        # ---- Card 2: Exact Scale (%) ----
        scale_card = QFrame()
        scale_card.setObjectName("Card")
        sl = QVBoxLayout(scale_card)
        sl.setContentsMargins(14, 12, 14, 12)
        sl.setSpacing(8)

        s_hdr_row = QHBoxLayout()
        s_hdr = QLabel("2 · Поправка масштаба (%)")
        s_hdr.setObjectName("SectionTitle")
        btn_reset = QPushButton("Сбросить 100%")
        btn_reset.setObjectName("GhostBtn")
        btn_reset.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_reset.clicked.connect(self._reset_100)
        s_hdr_row.addWidget(s_hdr)
        s_hdr_row.addStretch(1)
        s_hdr_row.addWidget(btn_reset)
        sl.addLayout(s_hdr_row)

        ax_row = QHBoxLayout()
        ax_row.setSpacing(10)
        self._spn_sx = QDoubleSpinBox()
        self._spn_sx.setRange(88.0, 112.0)
        self._spn_sx.setDecimals(2)
        self._spn_sx.setSingleStep(0.1)
        self._spn_sx.setSuffix(" %")
        self._spn_sx.setValue(round(scale_x * 100.0, 2))
        self._spn_sx.valueChanged.connect(self._on_sx_changed)

        self._spn_sy = QDoubleSpinBox()
        self._spn_sy.setRange(88.0, 112.0)
        self._spn_sy.setDecimals(2)
        self._spn_sy.setSingleStep(0.1)
        self._spn_sy.setSuffix(" %")
        self._spn_sy.setValue(round(scale_y * 100.0, 2))
        self._spn_sy.valueChanged.connect(self._on_sy_changed)

        lx = QLabel("Ширина (X):")
        lx.setObjectName("FieldLabel")
        ly = QLabel("Высота (Y):")
        ly.setObjectName("FieldLabel")
        ax_row.addWidget(lx)
        ax_row.addWidget(self._spn_sx, 1)
        ax_row.addWidget(ly)
        ax_row.addWidget(self._spn_sy, 1)
        sl.addLayout(ax_row)

        self._chk_lock = QCheckBox("Связать X и Y одинаково")
        self._chk_lock.setChecked(abs(scale_x - scale_y) < 0.0005)
        sl.addWidget(self._chk_lock)
        root.addWidget(scale_card)

        # ---- Card 3: Calibration Test Sheet ----
        test_card = QFrame()
        test_card.setObjectName("TonalCard")
        tl = QVBoxLayout(test_card)
        tl.setContentsMargins(14, 10, 14, 10)
        tl.setSpacing(8)

        sheet_lbl = get_sheet_spec(self._sheet_size)["short_label"]
        t_lbl = QLabel(f"3 · Тест-лист с рамками 35×45 и 50×50 мм ({sheet_lbl})")
        t_lbl.setObjectName("FieldLabel")
        tl.addWidget(t_lbl)

        t_row = QHBoxLayout()
        t_row.setSpacing(8)
        btn_print_test = QPushButton("Напечатать тест-лист (1:1)")
        btn_print_test.setObjectName("SecondaryBtn")
        btn_print_test.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_print_test.clicked.connect(self._print_test_sheet)

        btn_pdf_test = QPushButton("Сохранить тест-лист PDF")
        btn_pdf_test.setObjectName("GhostBtn")
        btn_pdf_test.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_pdf_test.clicked.connect(self._save_test_pdf)

        t_row.addWidget(btn_print_test, 1)
        t_row.addWidget(btn_pdf_test)
        tl.addLayout(t_row)
        root.addWidget(test_card)

        # Dialog buttons
        foot = QHBoxLayout()
        foot.addStretch(1)
        btn_cancel = QPushButton("Отмена")
        btn_cancel.setObjectName("SecondaryBtn")
        btn_cancel.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_cancel.clicked.connect(self.reject)

        btn_save = QPushButton("Сохранить калибровку")
        btn_save.setObjectName("PrimaryBtn")
        btn_save.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_save.setDefault(True)
        btn_save.clicked.connect(self.accept)

        foot.addWidget(btn_cancel)
        foot.addWidget(btn_save)
        root.addLayout(foot)

        self._update_calc_preview()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        apply_windows_dwm_style(self, dark_mode=self._dark)

    def _on_sx_changed(self, val: float) -> None:
        if self._chk_lock.isChecked() and not self._syncing_axes:
            self._syncing_axes = True
            try:
                self._spn_sy.setValue(val)
            finally:
                self._syncing_axes = False
        self._update_calc_preview()

    def _on_sy_changed(self, val: float) -> None:
        if self._chk_lock.isChecked() and not self._syncing_axes:
            self._syncing_axes = True
            try:
                self._spn_sx.setValue(val)
            finally:
                self._syncing_axes = False
        self._update_calc_preview()

    def _compute_proposed_pct(self) -> tuple[float, float]:
        cur_x = self._spn_sx.value() / 100.0
        cur_y = self._spn_sy.value() / 100.0
        ew, eh = self._spn_exp_w.value(), self._spn_exp_h.value()
        mw, mh = self._spn_meas_w.value(), self._spn_meas_h.value()
        nx = max(0.88, min(1.12, cur_x * (ew / max(1.0, mw))))
        ny = max(0.88, min(1.12, cur_y * (eh / max(1.0, mh))))
        return round(nx * 100.0, 2), round(ny * 100.0, 2)

    def _update_calc_preview(self) -> None:
        ew, eh = self._spn_exp_w.value(), self._spn_exp_h.value()
        mw, mh = self._spn_meas_w.value(), self._spn_meas_h.value()
        if abs(mw - ew) < 0.05 and abs(mh - eh) < 0.05:
            self._calc_lbl.setText("Введите замер с распечатки (например, 36.0 × 46.0 мм)")
            self._btn_apply_calc.setEnabled(False)
            return
        nx_pct, ny_pct = self._compute_proposed_pct()
        self._calc_lbl.setText(f"Новая поправка: X = {nx_pct:.2f}% · Y = {ny_pct:.2f}%")
        self._btn_apply_calc.setEnabled(True)

    def _apply_ruler_calc(self) -> None:
        nx_pct, ny_pct = self._compute_proposed_pct()
        self._syncing_axes = True
        try:
            self._chk_lock.setChecked(abs(nx_pct - ny_pct) < 0.05)
            self._spn_sx.setValue(nx_pct)
            self._spn_sy.setValue(ny_pct)
            # Reset measured inputs to nominal so pressing Apply twice won't double-compensate
            self._spn_meas_w.setValue(self._spn_exp_w.value())
            self._spn_meas_h.setValue(self._spn_exp_h.value())
        finally:
            self._syncing_axes = False
        self._update_calc_preview()

    def _reset_100(self) -> None:
        self._syncing_axes = True
        try:
            self._spn_sx.setValue(100.0)
            self._spn_sy.setValue(100.0)
        finally:
            self._syncing_axes = False
        self._update_calc_preview()

    def _print_test_sheet(self) -> None:
        sx, sy = self.get_scale()
        try:
            print_calibration_test_sheet(self, sheet_size=self._sheet_size, scale_x=sx, scale_y=sy)
        except Exception as exc:
            QMessageBox.warning(self, "Ошибка печати", f"Не удалось напечатать тест-лист:\n{exc}")

    def _save_test_pdf(self) -> None:
        sx, sy = self.get_scale()
        default_name = f"CopyShift_Calibration_{self._sheet_size}.pdf"
        dest, _ = QFileDialog.getSaveFileName(
            self,
            "Сохранить тест-лист калибровки PDF",
            str(get_output_dir() / default_name),
            "PDF (*.pdf)",
        )
        if not dest:
            return
        try:
            saved = generate_calibration_test_pdf(Path(dest), sheet_size=self._sheet_size, scale_x=sx, scale_y=sy)
            open_path_in_os(saved)
        except Exception as exc:
            QMessageBox.warning(self, "Ошибка сохранения", f"Не удалось создать тест-лист:\n{exc}")

    def get_scale(self) -> tuple[float, float]:
        return round(self._spn_sx.value() / 100.0, 5), round(self._spn_sy.value() / 100.0, 5)


class WhatsNewDialog(QDialog):
    """Release-notes dialog («Что нового») listing the highlights of one version."""

    def __init__(
        self,
        version: str,
        items: list[tuple[str, str]],
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._dark = _is_parent_dark(parent)
        self._version = version
        self._items: list[tuple[str, str]] = list(items)
        palette = getattr(parent, "_palette", None)
        if palette is None:
            palette = get_palette("dark" if self._dark else "light")

        self.setWindowTitle(f"Что нового в CopyShift {version}")
        self.setMinimumSize(520, 400)
        self.resize(600, 600)

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(12)

        header = QHBoxLayout()
        header.setSpacing(10)
        icon_lbl = QLabel()
        icon_lbl.setPixmap(svg_pixmap("star", color=palette.accent, size=26, accent=palette.accent))
        icon_lbl.setFixedSize(28, 28)
        icon_lbl.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignHCenter)
        header.addWidget(icon_lbl, 0)

        header_text = QVBoxLayout()
        header_text.setSpacing(2)
        title = QLabel(f"Что нового в CopyShift {version}")
        title.setStyleSheet("font-size: 16px; font-weight: 700;")
        subtitle = QLabel("Ключевые изменения этого обновления")
        subtitle.setObjectName("MutedLabel")
        header_text.addWidget(title)
        header_text.addWidget(subtitle)
        header.addLayout(header_text, 1)
        root.addLayout(header)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        body = QWidget()
        body_lay = QVBoxLayout(body)
        body_lay.setContentsMargins(0, 0, 0, 0)
        body_lay.setSpacing(8)
        if self._items:
            for item_title, item_desc in self._items:
                card = QFrame()
                card.setObjectName("Card")
                card_lay = QVBoxLayout(card)
                card_lay.setContentsMargins(14, 10, 14, 10)
                card_lay.setSpacing(3)

                item_lbl = QLabel(item_title)
                item_lbl.setObjectName("SectionTitle")
                item_lbl.setWordWrap(True)

                desc_lbl = QLabel(item_desc)
                desc_lbl.setObjectName("MutedLabel")
                desc_lbl.setWordWrap(True)

                card_lay.addWidget(item_lbl)
                card_lay.addWidget(desc_lbl)
                body_lay.addWidget(card)
        else:
            empty_lbl = QLabel("Для этой версии нет новых возможностей.")
            empty_lbl.setObjectName("MutedLabel")
            empty_lbl.setWordWrap(True)
            body_lay.addWidget(empty_lbl)
        body_lay.addStretch(1)
        scroll.setWidget(body)
        root.addWidget(scroll, 1)

        footer = QHBoxLayout()
        footer.addStretch(1)
        ok_btn = QPushButton("Понятно")
        ok_btn.setObjectName("PrimaryBtn")
        ok_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        ok_btn.setDefault(True)
        ok_btn.clicked.connect(self.accept)
        footer.addWidget(ok_btn)
        root.addLayout(footer)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        apply_windows_dwm_style(self, dark_mode=self._dark)
