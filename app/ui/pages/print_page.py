"""«Печать» workspace page: N-up sheets, booklets, preview and direct printing.

The page is a thin Qt shell over `app.print_layout` (planning + imposition) and
`QPrinter` (direct printing through the system print dialog).
"""
from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPageLayout, QPageSize, QPainter, QPen, QPixmap
from PySide6.QtPrintSupport import QPrintDialog, QPrinter
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from app.converters.pdf_tools import release_pdf_memory
from app.print_layout import NUP_GRID, LayoutSpec, booklet_pages, impose_pdf, plan_sheets, sheet_size_mm
from app.ui.theme import ThemePalette

_PAPER_PAGE_SIZES = {
    "a4": QPageSize.PageSizeId.A4,
    "a3": QPageSize.PageSizeId.A3,
    "a5": QPageSize.PageSizeId.A5,
}

_MODE_LABELS = [("nup", "Несколько страниц на листе"), ("booklet", "Брошюра / буклет (сгиб пополам)")]
_PAPER_LABELS = [("a4", "A4"), ("a3", "A3"), ("a5", "A5")]
_NUP_LABELS = [(1, "1 страница"), (2, "2 страницы"), (4, "4 страницы"), (6, "6 страниц"), (9, "9 страниц")]
_ORIENT_LABELS = [("auto", "Авто (как в файле)"), ("portrait", "Вертикальная (книжная)"), ("landscape", "Горизонтальная (альбомная)")]


def _plural(count: int, one: str, few: str, many: str) -> str:
    """Russian plural for a noun after a number («1 лист», «2 листа», «5 листов»)."""
    n = abs(int(count))
    if n % 10 == 1 and n % 100 != 11:
        form = one
    elif 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        form = few
    else:
        form = many
    return f"{n} {form}"


class PrintPage(QWidget):
    """Print workspace: choose a PDF, pick a layout, preview, print or save."""

    toast_requested = Signal(str, str)

    def __init__(self, palette: ThemePalette, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._palette = palette
        self._source: Optional[Path] = None
        self._page_count = 0
        self._source_landscape = False
        self._build_ui()

    # ------------------------------------------------------------------ UI

    def _section_title(self, text: str) -> QLabel:
        lbl = QLabel(text)
        lbl.setObjectName("SectionTitle")
        return lbl

    def _muted(self, text: str = "") -> QLabel:
        lbl = QLabel(text)
        lbl.setObjectName("MutedLabel")
        return lbl

    def _button(self, text: str, object_name: str) -> QPushButton:
        btn = QPushButton(text)
        btn.setObjectName(object_name)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        return btn

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        host = QWidget()
        root = QVBoxLayout(host)
        root.setContentsMargins(28, 24, 28, 24)
        root.setSpacing(16)

        head = QVBoxLayout()
        head.setSpacing(2)
        title = QLabel("Печать")
        title.setObjectName("PageTitle")
        head.addWidget(title)
        subtitle = self._muted("Несколько страниц на листе, брошюры (буклеты) и прямая печать PDF с предпросмотром до принтера.")
        subtitle.setWordWrap(True)
        head.addWidget(subtitle)
        root.addLayout(head)

        src_card = QFrame()
        src_card.setObjectName("Card")
        src_lay = QVBoxLayout(src_card)
        src_lay.setContentsMargins(18, 16, 18, 16)
        src_lay.setSpacing(8)
        src_lay.addWidget(self._section_title("Источник PDF"))
        row = QHBoxLayout()
        self._edit_path = QLineEdit()
        self._edit_path.setReadOnly(True)
        self._edit_path.setPlaceholderText("PDF-файл не выбран")
        row.addWidget(self._edit_path, 1)
        self._btn_pick = self._button("Выбрать PDF…", "SecondaryBtn")
        self._btn_pick.clicked.connect(self._pick_source)
        row.addWidget(self._btn_pick)
        src_lay.addLayout(row)
        self._lbl_source_info = self._muted("Выберите PDF — страницы определятся автоматически.")
        self._lbl_source_info.setWordWrap(True)
        src_lay.addWidget(self._lbl_source_info)
        root.addWidget(src_card)

        layout_card = QFrame()
        layout_card.setObjectName("Card")
        lay = QVBoxLayout(layout_card)
        lay.setContentsMargins(18, 16, 18, 16)
        lay.setSpacing(10)
        lay.addWidget(self._section_title("Раскладка"))

        row1 = QHBoxLayout()
        row1.addWidget(QLabel("Режим:"))
        self._cmb_mode = QComboBox()
        for val, label in _MODE_LABELS:
            self._cmb_mode.addItem(label, val)
        self._cmb_mode.currentIndexChanged.connect(self._on_layout_changed)
        row1.addWidget(self._cmb_mode, 1)
        row1.addWidget(QLabel("Бумага:"))
        self._cmb_paper = QComboBox()
        for val, label in _PAPER_LABELS:
            self._cmb_paper.addItem(label, val)
        self._cmb_paper.currentIndexChanged.connect(self._on_layout_changed)
        row1.addWidget(self._cmb_paper, 1)
        lay.addLayout(row1)

        row2 = QHBoxLayout()
        row2.addWidget(QLabel("На листе:"))
        self._cmb_nup = QComboBox()
        for val, label in _NUP_LABELS:
            self._cmb_nup.addItem(label, val)
        self._cmb_nup.setCurrentIndex(2)  # 4-up по умолчанию
        self._cmb_nup.currentIndexChanged.connect(self._on_layout_changed)
        row2.addWidget(self._cmb_nup, 1)
        row2.addWidget(QLabel("Ориентация:"))
        self._cmb_orient = QComboBox()
        for val, label in _ORIENT_LABELS:
            self._cmb_orient.addItem(label, val)
        self._cmb_orient.currentIndexChanged.connect(self._on_layout_changed)
        row2.addWidget(self._cmb_orient, 1)
        lay.addLayout(row2)

        row3 = QHBoxLayout()
        row3.addWidget(QLabel("Отступ от края, мм:"))
        self._sp_margin = QDoubleSpinBox()
        self._sp_margin.setRange(0.0, 40.0)
        self._sp_margin.setValue(8.0)
        self._sp_margin.setSingleStep(1.0)
        self._sp_margin.valueChanged.connect(self._on_layout_changed)
        row3.addWidget(self._sp_margin)
        row3.addWidget(QLabel("Промежуток, мм:"))
        self._sp_gap = QDoubleSpinBox()
        self._sp_gap.setRange(0.0, 40.0)
        self._sp_gap.setValue(4.0)
        self._sp_gap.setSingleStep(1.0)
        self._sp_gap.valueChanged.connect(self._on_layout_changed)
        row3.addWidget(self._sp_gap)
        row3.addStretch(1)
        lay.addLayout(row3)
        self._chk_border = QCheckBox("Тонкие рамки вокруг страниц")
        self._chk_border.toggled.connect(self._on_layout_changed)
        lay.addWidget(self._chk_border)
        root.addWidget(layout_card)

        preview_card = QFrame()
        preview_card.setObjectName("Card")
        prev_lay = QVBoxLayout(preview_card)
        prev_lay.setContentsMargins(18, 16, 18, 16)
        prev_lay.setSpacing(8)
        prev_lay.addWidget(self._section_title("Предпросмотр"))
        self._preview = QLabel()
        self._preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._preview.setMinimumHeight(210)
        self._preview.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        prev_lay.addWidget(self._preview, 1)
        self._lbl_plan = self._muted("")
        self._lbl_plan.setWordWrap(True)
        prev_lay.addWidget(self._lbl_plan)
        root.addWidget(preview_card, 1)

        actions = QHBoxLayout()
        self._btn_print = self._button("Печать…", "PrimaryBtn")
        self._btn_print.clicked.connect(self._print)
        actions.addWidget(self._btn_print)
        self._btn_save = self._button("Сохранить PDF…", "SecondaryBtn")
        self._btn_save.clicked.connect(self._save_pdf)
        actions.addWidget(self._btn_save)
        actions.addStretch(1)
        root.addLayout(actions)

        scroll.setWidget(host)
        outer.addWidget(scroll)

        self._on_layout_changed()

    # ------------------------------------------------------------- helpers

    def _spec(self) -> LayoutSpec:
        mode = self._cmb_mode.currentData()
        spec = LayoutSpec(
            mode=str(mode),
            paper=str(self._cmb_paper.currentData()),
            n_up=int(self._cmb_nup.currentData()),
            gap_mm=float(self._sp_gap.value()),
            margin_mm=float(self._sp_margin.value()),
            border=self._chk_border.isChecked(),
            orientation=str(self._cmb_orient.currentData()),
        )
        return spec

    def _is_booklet(self) -> bool:
        return self._cmb_mode.currentData() == "booklet"

    def _pick_source(self) -> None:
        start = str(self._source.parent) if self._source else str(Path.home())
        path, _ = QFileDialog.getOpenFileName(self, "Выберите PDF для печати", start, "PDF (*.pdf)")
        if path:
            self.set_pdf(Path(path))

    def set_pdf(self, path: Path) -> None:
        """Load a PDF and refresh the page count / preview."""
        try:
            import pymupdf

            with pymupdf.open(str(path)) as doc:
                count = doc.page_count
                src_land = bool(count > 0 and doc[0].rect.width > doc[0].rect.height)
        except Exception as exc:
            self.toast_requested.emit(f"Не удалось открыть PDF: {exc}", "error")
            return
        if count <= 0:
            self.toast_requested.emit("В PDF нет страниц", "warning")
            return
        self._source = path
        self._page_count = count
        self._source_landscape = src_land
        self._edit_path.setText(str(path))
        self._lbl_source_info.setText(f"{path.name} · страниц: {count}")
        self._on_layout_changed()

    def _effective_landscape(self, spec: LayoutSpec) -> bool:
        if spec.mode == "booklet":
            return spec.orientation != "portrait"
        return spec.orientation == "landscape" or (
            spec.orientation == "auto" and self._source_landscape
        )

    # ------------------------------------------------------------ painting

    def _on_layout_changed(self) -> None:
        booklet = self._is_booklet()
        self._cmb_nup.setEnabled(not booklet)
        self._cmb_orient.setEnabled(True)
        if not self._source or self._page_count <= 0:
            self._lbl_plan.setText("Выберите PDF — раскладка рассчитается автоматически.")
            self._preview.setPixmap(QPixmap())
            self._btn_print.setEnabled(False)
            self._btn_save.setEnabled(False)
            return
        spec = self._spec()
        plan = plan_sheets(self._page_count, spec)
        pages, sheets = self._page_count, plan.sheet_count
        if booklet:
            units = f"{_plural(plan.pages_total, 'сторона', 'стороны', 'сторон')} · " \
                    f"{_plural(sheets, 'лист', 'листа', 'листов')} (с двух сторон)"
        else:
            units = f"{_plural(sheets, 'лист', 'листа', 'листов')} по {spec.n_up} на листе"
        landscape = self._effective_landscape(spec)
        w, h = sheet_size_mm(spec, landscape=landscape)
        self._lbl_plan.setText(
            f"{pages} страниц → {units} · {spec.paper.upper()} {int(w)}×{int(h)} мм · "
            f"поля {spec.margin_mm:.0f} мм, зазор {spec.gap_mm:.0f} мм"
        )
        self._btn_print.setEnabled(True)
        self._btn_save.setEnabled(True)
        self._preview.setPixmap(self._render_preview(spec))

    def _render_preview(self, spec: LayoutSpec) -> QPixmap:
        palette = self._palette
        target_w = 300
        side_w, side_h = sheet_size_mm(spec, landscape=self._effective_landscape(spec))
        target_h = int(target_w * side_h / max(1.0, side_w))
        dpr = max(1.0, self.devicePixelRatioF())
        pix = QPixmap(int(target_w * dpr), int(target_h * dpr))
        pix.setDevicePixelRatio(dpr)
        pix.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pix)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(QPen(QColor(palette.card_border), 1))
        painter.setBrush(QColor(palette.surface_alt))
        painter.drawRoundedRect(QRectF(0.5, 0.5, target_w - 1, target_h - 1), 6, 6)

        if spec.mode == "booklet":
            cols, rows = 2, 1
            first_pair = booklet_pages(self._page_count)[0] if self._page_count > 0 else (0, 0)
            slot_labels = [
                str(pno + 1) if pno < self._page_count else "—"
                for pno in first_pair
            ]
        else:
            cols, rows = NUP_GRID[spec.n_up]
            slot_labels = [
                str(idx + 1) if idx < self._page_count else ""
                for idx in range(cols * rows)
            ]
        margin_px = max(4.0, target_w * (spec.margin_mm / max(1.0, side_w)))
        gap_px = max(2.0, target_w * (spec.gap_mm / max(1.0, side_w)))
        inner_w = target_w - 2 * margin_px
        inner_h = target_h - 2 * margin_px
        slot_w = (inner_w - (cols - 1) * gap_px) / cols
        slot_h = (inner_h - (rows - 1) * gap_px) / rows
        accent = QColor(palette.accent)
        fill = QColor(accent)
        fill.setAlpha(28)
        pen = QPen(accent, 1.2, Qt.PenStyle.DashLine)
        painter.setPen(pen)
        painter.setBrush(fill)
        font = painter.font()
        font.setPixelSize(10)
        painter.setFont(font)
        for idx, label in enumerate(slot_labels):
            col = idx % cols
            row = idx // cols
            x = margin_px + col * (slot_w + gap_px)
            y = margin_px + row * (slot_h + gap_px)
            rect = QRectF(x, y, slot_w, slot_h)
            painter.setPen(pen)
            painter.setBrush(fill)
            painter.drawRoundedRect(rect, 3, 3)
            if label:
                painter.setPen(QColor(palette.text_muted))
                painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, label)
        painter.end()
        return pix

    # -------------------------------------------------------------- actions

    def _print(self) -> None:
        if not self._source:
            self.toast_requested.emit("Сначала выберите PDF", "warning")
            return
        spec = self._spec()
        landscape = self._effective_landscape(spec)
        printer = QPrinter(QPrinter.PrinterMode.HighResolution)
        printer.setPageSize(QPageSize(_PAPER_PAGE_SIZES.get(spec.paper, QPageSize.PageSizeId.A4)))
        printer.setPageOrientation(
            QPageLayout.Orientation.Landscape if landscape else QPageLayout.Orientation.Portrait
        )
        printer.setDocName(f"CopyShift — {self._source.name}")
        dialog = QPrintDialog(printer, self)
        dialog.setWindowTitle("Печать")
        if dialog.exec() != QPrintDialog.DialogCode.Accepted:
            return
        try:
            with tempfile.TemporaryDirectory(prefix="copyshift_print_", ignore_cleanup_errors=True) as tmp_dir:
                imposed = Path(tmp_dir) / "print_job.pdf"
                plan = impose_pdf(self._source, imposed, spec)
                import pymupdf

                with pymupdf.open(str(imposed)) as doc:
                    painter = QPainter(printer)
                    if not painter.isActive():
                        raise RuntimeError("Не удалось начать печать на выбранном принтере.")
                    try:
                        for page_index in range(doc.page_count):
                            if page_index > 0:
                                printer.newPage()
                            page_rect = printer.pageRect(QPrinter.Unit.DevicePixel)
                            page = doc[page_index]
                            pw = max(1.0, float(page.rect.width))
                            ph = max(1.0, float(page.rect.height))
                            scale = min(
                                page_rect.width() / pw,
                                page_rect.height() / ph,
                            )
                            zoom = max(0.5, min(scale, 8192.0 / max(pw, ph)))
                            pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
                            img = QImage(
                                pix.samples,
                                pix.width,
                                pix.height,
                                pix.stride,
                                QImage.Format.Format_RGB888,
                            ).copy()
                            del pix
                            draw_w = pw * scale
                            draw_h = ph * scale
                            dx = page_rect.left() + (page_rect.width() - draw_w) / 2.0
                            dy = page_rect.top() + (page_rect.height() - draw_h) / 2.0
                            painter.drawImage(QRectF(dx, dy, draw_w, draw_h), img)
                    finally:
                        painter.end()
            self.toast_requested.emit(f"Отправлено на печать: {_plural(plan.sheet_count, 'лист', 'листа', 'листов')}", "success")
        except Exception as exc:
            self.toast_requested.emit(f"Ошибка печати: {exc}", "error")
        finally:
            release_pdf_memory()

    def _save_pdf(self) -> None:
        if not self._source:
            self.toast_requested.emit("Сначала выберите PDF", "warning")
            return
        default = str(self._source.with_name(f"{self._source.stem}_print.pdf"))
        path, _ = QFileDialog.getSaveFileName(self, "Сохранить PDF для печати", default, "PDF (*.pdf)")
        if not path:
            return
        try:
            impose_pdf(self._source, Path(path), self._spec())
            self.toast_requested.emit("PDF для печати сохранён", "success")
        except Exception as exc:
            self.toast_requested.emit(f"Не удалось сохранить PDF: {exc}", "error")

    # ------------------------------------------------------------ lifecycle

    def apply_theme(self, palette: ThemePalette) -> None:
        self._palette = palette
        if self._source:
            self._preview.setPixmap(self._render_preview(self._spec()))

    def shutdown(self) -> None:
        self._source = None
