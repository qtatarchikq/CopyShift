"""Native Windows 1:1 millimeter direct printing for CopyShift ID Photo Studio via QtPrintSupport."""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from PIL import Image
from PySide6.QtCore import QMarginsF, QPointF, QRectF, QSizeF, Qt
from PySide6.QtGui import QColor, QFont, QImage, QPageLayout, QPageSize, QPainter, QPen
from PySide6.QtPrintSupport import QPrintDialog, QPrinter
from PySide6.QtWidgets import QDialog, QWidget

from app.converters.id_photo import (
    ControlRulerSpec,
    IdSheetLayout,
    compute_control_ruler_spec,
    compute_exterior_cut_segments_mm,
    get_sheet_spec,
)


def _pil_to_qimage(img: Image.Image) -> QImage:
    rgb = img if img.mode == "RGB" else img.convert("RGB")
    try:
        raw = rgb.tobytes("raw", "RGB")
        qimg = QImage(raw, rgb.width, rgb.height, rgb.width * 3, QImage.Format.Format_RGB888)
        return qimg.copy()
    finally:
        if rgb is not img:
            rgb.close()


def _configure_printer_page(printer: QPrinter, sheet_w_mm: float, sheet_h_mm: float, sheet_id: str) -> None:
    is_landscape = sheet_w_mm > sheet_h_mm
    short_mm = min(sheet_w_mm, sheet_h_mm)
    long_mm = max(sheet_w_mm, sheet_h_mm)

    if sheet_id == "a4":
        page_size = QPageSize(QPageSize.PageSizeId.A4)
    else:
        page_size = QPageSize(
            QSizeF(short_mm, long_mm),
            QPageSize.Unit.Millimeter,
            f"CopyShift_{sheet_id}",
            QPageSize.SizeMatchPolicy.FuzzyMatch,
        )

    orient = QPageLayout.Orientation.Landscape if is_landscape else QPageLayout.Orientation.Portrait
    layout = QPageLayout(page_size, orient, QMarginsF(0.0, 0.0, 0.0, 0.0), QPageLayout.Unit.Millimeter)
    printer.setPageLayout(layout)
    printer.setFullPage(True)


def _draw_ruler_qpainter(
    painter: QPainter,
    ruler: ControlRulerSpec,
    shift_x_mm: float,
    shift_y_mm: float,
    mm_to_x: float,
    mm_to_y: float,
    sheet_w_mm: float = 101.6,
    sheet_h_mm: float = 152.4,
) -> None:
    col = QColor(65, 76, 92)
    pen = QPen(col, max(1.0, 0.20 * mm_to_x))
    painter.setPen(pen)
    steps = int(round(ruler.nominal_mm / 5.0))
    step_mm = ruler.drawn_length_mm / max(1, steps)

    font = QFont("Segoe UI")
    font.setPointSizeF(6.5)
    painter.setFont(font)

    if ruler.orientation == "horizontal":
        x0 = (shift_x_mm + ruler.x0_mm) * mm_to_x
        x1 = (shift_x_mm + ruler.x0_mm + ruler.drawn_length_mm) * mm_to_x
        y = (shift_y_mm + ruler.y0_mm) * mm_to_y
        painter.drawLine(QPointF(x0, y), QPointF(x1, y))
        for i in range(steps + 1):
            tx = (shift_x_mm + ruler.x0_mm + i * step_mm) * mm_to_x
            h = (1.8 if i % 2 == 0 else 1.0) * mm_to_y
            painter.drawLine(QPointF(tx, y - h), QPointF(tx, y + h * 0.35))
        text_w = float(painter.fontMetrics().horizontalAdvance(ruler.label))
        right_bound = (shift_x_mm + sheet_w_mm - 2.0) * mm_to_x
        left_bound = (shift_x_mm + 2.0) * mm_to_x
        tx_pos = x1 + 2.0 * mm_to_x
        ty_pos = y + 0.8 * mm_to_y
        if tx_pos + text_w > right_bound:
            sheet_cx = (shift_x_mm + sheet_w_mm / 2.0) * mm_to_x
            tx_pos = max(left_bound, sheet_cx - text_w / 2.0)
            ty_pos = y + 2.8 * mm_to_y
            if ty_pos > (shift_y_mm + sheet_h_mm - 1.2) * mm_to_y:
                ty_pos = max(2.0 * mm_to_y, y - 2.4 * mm_to_y)
        painter.drawText(QPointF(tx_pos, ty_pos), ruler.label)
    else:
        x = (shift_x_mm + ruler.x0_mm) * mm_to_x
        y0 = (shift_y_mm + ruler.y0_mm) * mm_to_y
        y1 = (shift_y_mm + ruler.y0_mm + ruler.drawn_length_mm) * mm_to_y
        painter.drawLine(QPointF(x, y0), QPointF(x, y1))
        for i in range(steps + 1):
            ty = (shift_y_mm + ruler.y0_mm + i * step_mm) * mm_to_y
            w = (1.8 if i % 2 == 0 else 1.0) * mm_to_x
            painter.drawLine(QPointF(x - w, ty), QPointF(x + w * 0.35, ty))
        painter.drawText(QPointF(max(2.0, x - 3.5 * mm_to_x), y1 + 3.2 * mm_to_y), f"{int(ruler.nominal_mm)} мм")


def print_id_photo_sheet(
    parent: Optional[QWidget],
    photo_img: Image.Image,
    layout: IdSheetLayout,
    cut_lines: bool = True,
    cut_style: str = "corners",
    control_ruler: bool = False,
    job_title: str = "CopyShift — Фото на документы (1:1)",
    output_pdf_path: Optional[Path] = None,
) -> bool:
    """
    Print an ID photo sheet at exact 1:1 physical millimeters via native Windows QPrinter.
    Returns True if printed, False if user cancelled QPrintDialog.
    If `output_pdf_path` is provided, renders directly to PDF without showing a dialog (for testing).
    """
    printer = QPrinter(QPrinter.PrinterMode.HighResolution)
    printer.setDocName(job_title)
    if output_pdf_path is not None:
        output_pdf_path.parent.mkdir(parents=True, exist_ok=True)
        printer.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
        printer.setOutputFileName(str(output_pdf_path))
        printer.setResolution(300)

    _configure_printer_page(printer, layout.sheet_w_mm, layout.sheet_h_mm, layout.sheet_size)

    if output_pdf_path is None:
        dlg = QPrintDialog(printer, parent)
        dlg.setWindowTitle("Прямая печать 1:1 — CopyShift")
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return False
        # Re-enforce zero margins & full-page millimeter coordinates regardless of driver default margins
        printer.setFullPage(True)

    dpi_x = float(printer.logicalDpiX() or printer.resolution() or 300)
    dpi_y = float(printer.logicalDpiY() or printer.resolution() or 300)
    mm_to_x = dpi_x / 25.4
    mm_to_y = dpi_y / 25.4

    full_mm = printer.pageLayout().fullRect(QPageLayout.Unit.Millimeter)
    extra_w = full_mm.width() - layout.sheet_w_mm
    extra_h = full_mm.height() - layout.sheet_h_mm
    shift_x = max(0.0, extra_w / 2.0) if extra_w > 1.0 else 0.0
    if extra_h > 40.0:
        shift_y = 10.0
    elif extra_h > 1.0:
        shift_y = max(0.0, extra_h / 2.0)
    else:
        shift_y = 0.0

    qimg = _pil_to_qimage(photo_img)
    painter = QPainter()
    if not painter.begin(printer):
        raise RuntimeError("Не удалось инициализировать печать на выбранном принтере Windows.")
    try:
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        for x0_mm, y0_mm, x1_mm, y1_mm in layout.slot_rects_mm():
            target = QRectF(
                (shift_x + x0_mm) * mm_to_x,
                (shift_y + y0_mm) * mm_to_y,
                (x1_mm - x0_mm) * mm_to_x,
                (y1_mm - y0_mm) * mm_to_y,
            )
            painter.drawImage(target, qimg)

        if cut_lines:
            line_col = QColor(135, 146, 162)
            solid_pen = QPen(line_col, max(1.0, 0.18 * mm_to_x))
            dashed_pen = QPen(line_col, max(1.0, 0.16 * mm_to_x), Qt.PenStyle.DashLine)
            for x0_mm, y0_mm, x1_mm, y1_mm, dashed in compute_exterior_cut_segments_mm(layout, cut_style):
                painter.setPen(dashed_pen if dashed else solid_pen)
                painter.drawLine(
                    QPointF((shift_x + x0_mm) * mm_to_x, (shift_y + y0_mm) * mm_to_y),
                    QPointF((shift_x + x1_mm) * mm_to_x, (shift_y + y1_mm) * mm_to_y),
                )

        if control_ruler:
            ruler = compute_control_ruler_spec(layout)
            if ruler is not None:
                _draw_ruler_qpainter(
                    painter,
                    ruler,
                    shift_x,
                    shift_y,
                    mm_to_x,
                    mm_to_y,
                    sheet_w_mm=layout.sheet_w_mm,
                    sheet_h_mm=layout.sheet_h_mm,
                )
    finally:
        painter.end()
    return True


def print_calibration_test_sheet(
    parent: Optional[QWidget],
    sheet_size: str = "4x6",
    scale_x: float = 1.0,
    scale_y: float = 1.0,
    output_pdf_path: Optional[Path] = None,
) -> bool:
    """Print the 1:1 calibration test sheet (35×45 mm + 50×50 mm + rulers) directly via QPrinter."""
    spec = get_sheet_spec(sheet_size)
    sw = float(spec["w_mm"])
    sh = float(spec["h_mm"])
    sx = max(0.88, min(1.12, float(scale_x)))
    sy = max(0.88, min(1.12, float(scale_y)))

    printer = QPrinter(QPrinter.PrinterMode.HighResolution)
    printer.setDocName(f"CopyShift — Тест-лист калибровки ({spec['file_tag']})")
    if output_pdf_path is not None:
        output_pdf_path.parent.mkdir(parents=True, exist_ok=True)
        printer.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
        printer.setOutputFileName(str(output_pdf_path))
        printer.setResolution(300)

    _configure_printer_page(printer, sw, sh, spec["id"])

    if output_pdf_path is None:
        dlg = QPrintDialog(printer, parent)
        dlg.setWindowTitle("Печать тест-листа калибровки 1:1 — CopyShift")
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return False
        printer.setFullPage(True)

    dpi_x = float(printer.logicalDpiX() or printer.resolution() or 300)
    dpi_y = float(printer.logicalDpiY() or printer.resolution() or 300)
    mm_to_x = dpi_x / 25.4
    mm_to_y = dpi_y / 25.4

    full_mm = printer.pageLayout().fullRect(QPageLayout.Unit.Millimeter)
    extra_w = full_mm.width() - sw
    extra_h = full_mm.height() - sh
    shift_x = max(0.0, extra_w / 2.0) if extra_w > 1.0 else 0.0
    if extra_h > 40.0:
        shift_y = 10.0
    elif extra_h > 1.0:
        shift_y = max(0.0, extra_h / 2.0)
    else:
        shift_y = 0.0

    painter = QPainter()
    if not painter.begin(printer):
        raise RuntimeError("Не удалось инициализировать печать тест-листа на выбранном принтере.")
    try:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        if shift_x > 0.0 or shift_y > 0.0:
            painter.translate(shift_x * mm_to_x, shift_y * mm_to_y)
        ink = QColor(25, 32, 42)
        blue = QColor(0, 103, 192)
        muted = QColor(105, 118, 134)

        f_title = QFont("Segoe UI", 8, QFont.Weight.Bold)
        f_sub = QFont("Segoe UI", 7)
        f_tick = QFont("Segoe UI", 6)

        painter.setPen(ink)
        painter.setFont(f_title)
        painter.drawText(
            QPointF(8.0 * mm_to_x, 10.0 * mm_to_y),
            f"CopyShift · Калибровка 1:1 ({spec['short_label']})",
        )
        painter.setPen(muted)
        painter.setFont(f_sub)
        painter.drawText(
            QPointF(8.0 * mm_to_x, 14.5 * mm_to_y),
            f"Масштаб X: {sx * 100:.2f}% · Y: {sy * 100:.2f}% — измерьте рамку линейкой",
        )

        # 35×45 mm passport reference box
        bw, bh = 35.0 * sx, 45.0 * sy
        bx0, by0 = (sw - bw) / 2.0, 20.0
        painter.setPen(QPen(blue, max(1.2, 0.28 * mm_to_x)))
        painter.drawRect(QRectF(bx0 * mm_to_x, by0 * mm_to_y, bw * mm_to_x, bh * mm_to_y))
        painter.setPen(QPen(blue, max(0.8, 0.14 * mm_to_x), Qt.PenStyle.DashLine))
        painter.drawLine(QPointF((bx0 + bw / 2.0) * mm_to_x, by0 * mm_to_y), QPointF((bx0 + bw / 2.0) * mm_to_x, (by0 + bh) * mm_to_y))
        painter.drawLine(QPointF(bx0 * mm_to_x, (by0 + bh / 2.0) * mm_to_y), QPointF((bx0 + bw) * mm_to_x, (by0 + bh / 2.0) * mm_to_y))
        painter.setPen(blue)
        painter.setFont(f_title)
        painter.drawText(QPointF((bx0 + 4.0) * mm_to_x, (by0 + 8.0) * mm_to_y), "35.0 × 45.0 мм")

        # 50×50 mm reference square
        qw, qh = 50.0 * sx, 50.0 * sy
        gap_box = 6.5 if sh <= 155.0 else 10.0
        qx0, qy0 = (sw - qw) / 2.0, by0 + bh + gap_box
        painter.setPen(QPen(ink, max(1.2, 0.28 * mm_to_x)))
        painter.drawRect(QRectF(qx0 * mm_to_x, qy0 * mm_to_y, qw * mm_to_x, qh * mm_to_y))
        painter.drawText(QPointF((qx0 + 6.0) * mm_to_x, (qy0 + 8.0) * mm_to_y), "50.0 × 50.0 мм")

        # Horizontal ruler
        h_nom = 80.0 if sw >= 96.0 else 60.0
        h_len = h_nom * sx
        rx0 = (sw - h_len) / 2.0
        ry = min(sh - 7.5, max(qy0 + qh + 6.0, qy0 + qh + 8.5))
        painter.setPen(QPen(ink, max(1.0, 0.20 * mm_to_x)))
        painter.setFont(f_tick)
        painter.drawLine(QPointF(rx0 * mm_to_x, ry * mm_to_y), QPointF((rx0 + h_len) * mm_to_x, ry * mm_to_y))
        for mm in range(int(h_nom) + 1):
            tx = (rx0 + mm * sx) * mm_to_x
            th = (3.0 if mm % 10 == 0 else (2.0 if mm % 5 == 0 else 1.1)) * mm_to_y
            painter.drawLine(QPointF(tx, ry * mm_to_y - th), QPointF(tx, ry * mm_to_y))
            if mm % 10 == 0:
                painter.drawText(QPointF(tx - 1.5 * mm_to_x, (ry + 3.6) * mm_to_y), str(mm))

        # Vertical ruler
        v_nom = 100.0 if sh >= 130.0 else 80.0
        vx, vy0 = 9.0, 20.0
        v_len = v_nom * sy
        painter.drawLine(QPointF(vx * mm_to_x, vy0 * mm_to_y), QPointF(vx * mm_to_x, (vy0 + v_len) * mm_to_y))
        for mm in range(int(v_nom) + 1):
            ty = (vy0 + mm * sy) * mm_to_y
            tw = (3.0 if mm % 10 == 0 else (2.0 if mm % 5 == 0 else 1.1)) * mm_to_x
            painter.drawLine(QPointF(vx * mm_to_x, ty), QPointF(vx * mm_to_x + tw, ty))
            if mm % 20 == 0:
                painter.drawText(QPointF((vx + 3.6) * mm_to_x, ty + 1.4 * mm_to_y), str(mm))
    finally:
        painter.end()
    return True
