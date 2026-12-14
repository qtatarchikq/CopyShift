"""Print layouts for CopyShift «Печать»: N-up sheets, booklets and PDF imposition.

The module is deliberately Qt-free so it can be unit-tested without a GUI; the
«Печать» page builds its schematic preview with QPainter and calls `impose_pdf`
to produce the printable PDF that is then sent to `QPrinter` (or saved).

Coordinates are millimetres at the public API level and PDF points inside.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Dict, List, Optional, Tuple, Union

import pymupdf

from app.converters.pdf_tools import release_pdf_memory

# Paper sizes in millimetres (portrait orientation).
PAPER_MM: Dict[str, Tuple[float, float]] = {
    "a4": (210.0, 297.0),
    "a3": (297.0, 420.0),
    "a5": (148.0, 210.0),
}
MM_TO_PT = 72.0 / 25.4
# Slots per sheet for the classic N-up layouts.
NUP_GRID: Dict[int, Tuple[int, int]] = {1: (1, 1), 2: (2, 1), 4: (2, 2), 6: (2, 3), 9: (3, 3)}

PdfSource = Union[str, Path, "pymupdf.Document"]


@dataclass(frozen=True)
class LayoutSpec:
    """What the «Печать» page asks for.

    mode: "nup" — repeat pages N-up; "booklet" — 2-up signatures for duplex printing.
    orientation: "auto" chooses landscape when the source pages are landscape.
    """

    mode: str = "nup"
    paper: str = "a4"
    n_up: int = 1
    gap_mm: float = 4.0
    margin_mm: float = 8.0
    border: bool = False
    orientation: str = "auto"

    def __post_init__(self) -> None:  # noqa: D401 - dataclass validation
        if self.mode not in ("nup", "booklet"):
            raise ValueError(f"unknown layout mode: {self.mode!r}")
        if self.paper not in PAPER_MM:
            raise ValueError(f"unknown paper: {self.paper!r}")
        if self.n_up not in NUP_GRID:
            raise ValueError(f"unsupported n_up: {self.n_up!r}")
        if self.orientation not in ("auto", "portrait", "landscape"):
            raise ValueError(f"unknown orientation: {self.orientation!r}")


@dataclass(frozen=True)
class PrintPlan:
    """Result of planning a print job."""

    sheet_count: int
    pages_per_sheet: int
    pages_total: int
    landscape: bool
    mode: str


def booklet_pages(page_count: int) -> List[Tuple[int, int]]:
    """Booklet imposition pairs (0-based page indexes), front/back per signature.

    Pages are padded to a multiple of four; each returned tuple is one printed
    side holding two logical pages side by side, in the order sheets come out of
    a duplex printer.
    """
    padded = max(4, int(math.ceil(page_count / 4.0)) * 4)
    pairs: List[Tuple[int, int]] = []
    for sheet in range(padded // 4):
        pairs.append((padded - 1 - sheet * 2, sheet * 2))
        pairs.append((sheet * 2 + 1, padded - 2 - sheet * 2))
    return [p for p in pairs if p[0] < page_count or p[1] < page_count]


def plan_sheets(page_count: int, spec: LayoutSpec) -> PrintPlan:
    """Compute the number of printed sheets for `page_count` source pages."""
    if page_count <= 0:
        return PrintPlan(sheet_count=0, pages_per_sheet=1, pages_total=0, landscape=False, mode=spec.mode)
    if spec.mode == "booklet":
        sides = len(booklet_pages(page_count))
        return PrintPlan(
            sheet_count=int(math.ceil(sides / 2.0)),
            pages_per_sheet=2,
            pages_total=sides,
            landscape=spec.orientation != "portrait",
            mode="booklet",
        )
    cols, rows = NUP_GRID[spec.n_up]
    slots = cols * rows
    sheets = int(math.ceil(page_count / slots))
    return PrintPlan(
        sheet_count=sheets,
        pages_per_sheet=slots,
        pages_total=sheets,
        landscape=spec.orientation == "landscape",
        mode="nup",
    )


def _layout_rect(
    sheet_w: float, sheet_h: float, cols: int, rows: int, gap: float, margin: float
) -> Tuple[float, float, float, float]:
    """Slot size (w, h) and top-left origin (x0, y0) in PyMuPDF top-down points."""
    usable_w = sheet_w - 2 * margin - (cols - 1) * gap
    usable_h = sheet_h - 2 * margin - (rows - 1) * gap
    return max(1.0, usable_w / cols), max(1.0, usable_h / rows), margin, margin


def _slot_rect(
    index: int, cols: int, rows: int, slot_w: float, slot_h: float, gap: float, x0: float, y0: float
) -> pymupdf.Rect:
    col = index % cols
    row = index // cols
    x = x0 + col * (slot_w + gap)
    y = y0 + row * (slot_h + gap)
    return pymupdf.Rect(x, y, x + slot_w, y + slot_h)


def _open_source(src: PdfSource) -> Tuple[pymupdf.Document, bool]:
    if isinstance(src, (str, Path)):
        return pymupdf.open(str(src)), True
    return src, False


def _source_is_landscape(doc: pymupdf.Document) -> bool:
    if doc.page_count == 0:
        return False
    rect = doc[0].rect
    return rect.width > rect.height


def impose_pdf(src: PdfSource, dest: Union[str, Path], spec: Optional[LayoutSpec] = None) -> PrintPlan:
    """Write a printable PDF to `dest` and return the plan that was used.

    «N-up» repeats/places `n_up` source pages per sheet in reading order; «booklet»
    lays out duplex signatures (see `booklet_pages`). Every placed page is drawn
    vectorially via `show_pdf_page` with `keep_proportion=True`; borders are vector
    rectangles.
    """
    spec = spec or LayoutSpec()
    doc, close_src = _open_source(src)
    work_doc: Optional[pymupdf.Document] = None
    try:
        page_count = doc.page_count
        if spec.mode == "booklet":
            landscape = spec.orientation != "portrait"
        else:
            landscape = spec.orientation == "landscape" or (
                spec.orientation == "auto" and _source_is_landscape(doc)
            )

        # Normalize /Rotate 90/180/270 pages so show_pdf_page never clips half of a rotated scan
        src_doc = doc
        if any(doc[p].rotation != 0 for p in range(page_count)):
            if close_src:
                for p in range(page_count):
                    if doc[p].rotation != 0:
                        doc[p].remove_rotation()
            else:
                work_doc = pymupdf.open()
                work_doc.insert_pdf(doc)
                for p in range(len(work_doc)):
                    if work_doc[p].rotation != 0:
                        work_doc[p].remove_rotation()
                src_doc = work_doc

        paper_w, paper_h = PAPER_MM[spec.paper]
        if landscape:
            paper_w, paper_h = paper_h, paper_w
        sheet_w, sheet_h = paper_w * MM_TO_PT, paper_h * MM_TO_PT
        margin, gap = spec.margin_mm * MM_TO_PT, spec.gap_mm * MM_TO_PT
        out = pymupdf.open()
        try:
            if spec.mode == "booklet":
                plan = replace(plan_sheets(page_count, spec), landscape=landscape)
                cols, rows = 2, 1
                pairs = booklet_pages(page_count)
                slot_w, slot_h, x0, y0 = _layout_rect(sheet_w, sheet_h, cols, rows, gap, margin)
                for left, right in pairs:
                    page = out.new_page(width=sheet_w, height=sheet_h)
                    for slot, pno in enumerate((left, right)):
                        if pno >= page_count:
                            continue
                        rect = _slot_rect(slot, cols, rows, slot_w, slot_h, gap, x0, y0)
                        page.show_pdf_page(rect, src_doc, pno, keep_proportion=True)
                        if spec.border:
                            page.draw_rect(rect, color=(0.6, 0.6, 0.6), width=0.5)
            else:
                plan = replace(plan_sheets(page_count, spec), landscape=landscape)
                cols, rows = NUP_GRID[spec.n_up]
                slots = cols * rows
                slot_w, slot_h, x0, y0 = _layout_rect(sheet_w, sheet_h, cols, rows, gap, margin)
                for start in range(0, page_count, slots):
                    page = out.new_page(width=sheet_w, height=sheet_h)
                    for slot, pno in enumerate(range(start, min(start + slots, page_count))):
                        rect = _slot_rect(slot, cols, rows, slot_w, slot_h, gap, x0, y0)
                        page.show_pdf_page(rect, src_doc, pno, keep_proportion=True)
                        if spec.border:
                            page.draw_rect(rect, color=(0.6, 0.6, 0.6), width=0.5)
            out.save(str(dest), garbage=3, deflate=True)
        finally:
            out.close()
        return plan
    finally:
        if work_doc is not None:
            work_doc.close()
        if close_src:
            doc.close()
        release_pdf_memory()


def sheet_size_mm(spec: LayoutSpec, landscape: bool = False) -> Tuple[float, float]:
    """Printable sheet size in millimetres (landscape swaps the sides)."""
    w, h = PAPER_MM[spec.paper]
    return (h, w) if landscape else (w, h)
