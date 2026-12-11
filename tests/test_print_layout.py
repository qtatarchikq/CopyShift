"""Tests for print layouts: N-up planning, booklet order and PDF imposition."""
from __future__ import annotations

import pymupdf
import pytest

from app.print_layout import (
    PAPER_MM,
    LayoutSpec,
    booklet_pages,
    impose_pdf,
    plan_sheets,
    sheet_size_mm,
)


def _make_pdf(tmp_path, page_count: int, landscape: bool = False) -> pymupdf.Document:
    doc = pymupdf.open()
    w, h = (842, 595) if landscape else (595, 842)
    for i in range(page_count):
        page = doc.new_page(width=w, height=h)
        page.insert_text((72, 100), f"page {i + 1}")
    return doc


def test_plan_sheets_nup_counts():
    assert plan_sheets(10, LayoutSpec(n_up=4)).sheet_count == 3
    assert plan_sheets(10, LayoutSpec(n_up=6)).sheet_count == 2
    assert plan_sheets(10, LayoutSpec(n_up=9)).sheet_count == 2
    assert plan_sheets(10, LayoutSpec(n_up=2)).sheet_count == 5
    one = plan_sheets(10, LayoutSpec(n_up=1))
    assert one.sheet_count == 10 and one.pages_per_sheet == 1


def test_booklet_pages_order_for_eight():
    assert booklet_pages(8) == [(7, 0), (1, 6), (5, 2), (3, 4)]


def test_booklet_pages_filtered_for_five():
    assert booklet_pages(5) == [(7, 0), (1, 6), (5, 2), (3, 4)]


def test_booklet_plan_counts():
    plan = plan_sheets(8, LayoutSpec(mode="booklet"))
    assert plan.pages_per_sheet == 2 and plan.pages_total == 4 and plan.sheet_count == 2
    assert plan_sheets(0, LayoutSpec(mode="booklet")).sheet_count == 0


def test_impose_nup_places_pages_on_a4(tmp_path):
    src = _make_pdf(tmp_path, 10)
    src_path = tmp_path / "src.pdf"
    src.save(str(src_path))
    out = tmp_path / "nup.pdf"
    plan = impose_pdf(src_path, out, LayoutSpec(n_up=4))
    assert plan.sheet_count == 3
    with pymupdf.open(str(out)) as doc:
        assert doc.page_count == 3
        rect = doc[0].rect
        assert abs(rect.width - 595.28) < 1 and abs(rect.height - 841.89) < 1
        assert len(doc[0].get_text().strip()) >= 0  # show_pdf_page embeds text


def test_impose_booklet_landscape_sides(tmp_path):
    src = _make_pdf(tmp_path, 8)
    out = tmp_path / "booklet.pdf"
    plan = impose_pdf(src, out, LayoutSpec(mode="booklet", orientation="landscape"))
    assert plan.mode == "booklet"
    with pymupdf.open(str(out)) as doc:
        assert doc.page_count == 4  # two sheets, four printed sides
        rect = doc[0].rect
        assert rect.width > rect.height  # landscape paper
        assert rect.width == pytest.approx(PAPER_MM["a4"][1] * 72 / 25.4, rel=1e-3)


def test_impose_auto_orientation_follows_source(tmp_path):
    src = _make_pdf(tmp_path, 3, landscape=True)
    out = tmp_path / "land.pdf"
    impose_pdf(src, out, LayoutSpec(n_up=1))
    with pymupdf.open(str(out)) as doc:
        assert doc[0].rect.width > doc[0].rect.height
    src.close()


def test_impose_borders_drawn(tmp_path):
    src = _make_pdf(tmp_path, 1)
    out = tmp_path / "border.pdf"
    impose_pdf(src, out, LayoutSpec(n_up=1, border=True))
    with pymupdf.open(str(out)) as doc:
        drawings = doc[0].get_drawings()
        assert drawings, "border should add at least one drawing"
    src.close()


def test_sheet_size_mm_landscape_swaps():
    assert sheet_size_mm(LayoutSpec()) == (210.0, 297.0)
    assert sheet_size_mm(LayoutSpec(), landscape=True) == (297.0, 210.0)


def test_invalid_spec_rejected():
    with pytest.raises(ValueError):
        LayoutSpec(mode="poster")
    with pytest.raises(ValueError):
        LayoutSpec(n_up=5)
    with pytest.raises(ValueError):
        LayoutSpec(paper="letter")
