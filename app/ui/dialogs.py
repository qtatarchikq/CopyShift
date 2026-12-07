"""Native modal dialogs for CopyShift (PDF/Image Preview and Custom Preset creation)."""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QKeyEvent, QPixmap
from PySide6.QtWidgets import (
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from app.config import get_output_dir
from app.converters.images import load_image
from app.converters.pdf_tools import _get_pymupdf, release_pdf_memory
from app.services import copy_artifact_to_dest, format_bytes, open_path_in_os, reveal_in_explorer
from app.ui.widgets import pil_to_qpixmap
from app.ui.win_dwm import apply_windows_dwm_style


def _is_parent_dark(parent: Optional[QWidget]) -> bool:
    if parent is None:
        return False
    win = parent.window()
    pal = getattr(win, "_palette", None) or getattr(parent, "_palette", None)
    return bool(getattr(pal, "is_dark", False))


class NativePreviewDialog(QDialog):
    """Zero-WebView native preview dialog rendering images and multi-page PDFs via PyMuPDF."""

    def __init__(self, file_path: Path, title: Optional[str] = None, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._path = Path(file_path)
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
        self._name_lbl = QLabel(full_title)
        self._name_lbl.setToolTip(str(self._path))
        self._name_lbl.setMinimumWidth(0)
        self._name_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._name_lbl.setStyleSheet("font-weight: 700; font-size: 13.5px;")
        top_lay.addWidget(self._name_lbl, 1)

        # PDF pagination controls
        self._prev_btn = QPushButton("◂ Пред.")
        self._prev_btn.setObjectName("SecondaryBtn")
        self._prev_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._prev_btn.clicked.connect(lambda: self._go_page(self._page_index - 1))

        self._page_lbl = QLabel("1 / 1")
        self._page_lbl.setObjectName("PillNeutral")

        self._next_btn = QPushButton("След. ▸")
        self._next_btn.setObjectName("SecondaryBtn")
        self._next_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._next_btn.clicked.connect(lambda: self._go_page(self._page_index + 1))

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

    def _load_source(self) -> None:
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
                show_nav = self._page_count > 1
                self._prev_btn.setVisible(show_nav)
                self._page_lbl.setVisible(show_nav)
                self._next_btn.setVisible(show_nav)
                self._render_pdf_page(0)
            else:
                img = load_image(self._path, dpi=150)
                try:
                    self._base_pixmap = pil_to_qpixmap(img)
                finally:
                    img.close()
                self._update_display_pixmap()
        except Exception as exc:
            self._img_lbl.setText(f"Не удалось открыть предпросмотр:\n{exc}")

    def _render_pdf_page(self, index: int) -> None:
        if self._pdf_doc is None or len(self._pdf_doc) == 0:
            return
        self._page_index = max(0, min(index, len(self._pdf_doc) - 1))
        page = self._pdf_doc[self._page_index]
        pix = page.get_pixmap(dpi=160, alpha=False)
        qimg = QImage(pix.samples, pix.width, pix.height, pix.stride, QImage.Format.Format_RGB888).copy()
        self._base_pixmap = QPixmap.fromImage(qimg)
        self._page_lbl.setText(f"{self._page_index + 1} / {self._page_count}")
        self._prev_btn.setEnabled(self._page_index > 0)
        self._next_btn.setEnabled(self._page_index < self._page_count - 1)
        self._update_display_pixmap()

    def _go_page(self, idx: int) -> None:
        self._render_pdf_page(idx)

    def _enable_fit(self) -> None:
        self._fit_mode = True
        self._fit_btn.setChecked(True)
        self._update_display_pixmap()

    def _step_zoom(self, factor: float) -> None:
        self._fit_mode = False
        self._fit_btn.setChecked(False)
        self._zoom = max(0.25, min(3.5, self._zoom * factor))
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
        filt = f"Файл .{ext.upper()} (*.{ext});;Все файлы (*.*)" if ext else "Все файлы (*.*)"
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

    def done(self, r: int) -> None:
        self._release_resources()
        super().done(r)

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
