"""Millimeter-exact ID Photo Studio engine («Фото на документы» — 3×4, 3.5×4.5, 4×6, 5×5) with 1:1 calibration."""
from __future__ import annotations

import io
import math
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont

from app.converters.ai_bg import composite_on_background, parse_hex_rgb, remove_background_to_rgba
from app.converters.images import MM_TO_PT, flatten_to_rgb, load_image
from app.converters.pdf_tools import _get_pymupdf, release_pdf_memory
from app.converters.router import _artifact_from_path, sanitize_filename
from app.models import IdPhotoGenerateRequest, OutputArtifact

# Shared WYSIWYG soft white corner fade constants (used by both export & live canvas preview)
CORNER_FADE_RADIUS_RATIO = 0.28
CORNER_FADE_BLUR_RATIO = 0.032

_WHITE_RGB: Tuple[int, int, int] = (255, 255, 255)
_SHEET_JPEG_QUALITY = 96
_ZIP_COMPRESSLEVEL = 6
_BASE_LINE_DPI = 300.0  # baseline for the 1 px sheet line width
# Inner gap cross-ticks sit this far inside the photo block (strictly within white gutters)
_GUTTER_TICK_INSET_MM = 0.35

# Real physical paper formats (4x6" = 101.6×152.4 mm matches standard Epson/Canon/HP/Lomond photo paper!)
ID_SHEET_SIZES: Dict[str, Dict[str, Any]] = {
    "4x6": {
        "id": "4x6",
        "label": "4×6″ (102×152 мм)",
        "short_label": "4×6″ (102×152)",
        "file_tag": "4x6",
        "w_mm": 101.6,
        "h_mm": 152.4,
        "auto_orient": True,
    },
    "10x15": {
        "id": "10x15",
        "label": "10×15 см (100×150 мм)",
        "short_label": "10×15 см",
        "file_tag": "10x15",
        "w_mm": 100.0,
        "h_mm": 150.0,
        "auto_orient": True,
    },
    "13x18": {
        "id": "13x18",
        "label": "13×18 см (127×178 мм)",
        "short_label": "13×18 см",
        "file_tag": "13x18",
        "w_mm": 127.0,
        "h_mm": 177.8,
        "auto_orient": True,
    },
    "a4": {
        "id": "a4",
        "label": "A4 (210×297 мм)",
        "short_label": "A4",
        "file_tag": "A4",
        "w_mm": 210.0,
        "h_mm": 297.0,
        "auto_orient": False,
    },
}

ID_PHOTO_PRESETS: List[Dict[str, Any]] = [
    {
        "id": "3x4",
        "name": "3×4 см",
        "short_code": "3x4",
        "subtitle": "Медкнижка, пропуск, студбилет, военкомат",
        "width_mm": 30.0,
        "height_mm": 40.0,
        # Official Russian 30×40 mm studio proportions
        "head_target_mm": 29.5,
        "head_min_mm": 27.0,
        "head_max_mm": 32.0,
        "top_target_mm": 3.0,
        "top_min_mm": 2.0,
        "top_max_mm": 4.5,
        "eye_min_bottom_mm": 20.5,
        "eye_max_bottom_mm": 26.5,
        "eye_target_bottom_mm": 22.8,
        "eye_y": 0.43,
        "top_y": 0.075,
        "chin_y": 0.8125,
        "default_count": 6,
        "default_sheet": "4x6",
    },
    {
        "id": "35x45",
        "name": "3.5×4.5 см",
        "short_code": "35x45",
        "subtitle": "Паспорт РФ (МВД № 773), загран, Шенген (ICAO)",
        "width_mm": 35.0,
        "height_mm": 45.0,
        # Official Приказ МВД РФ № 773 + ICAO Doc 9303: head 32-36 mm, width 18-25 mm, top 5 ± 1 mm
        "head_target_mm": 33.5,
        "head_min_mm": 32.0,
        "head_max_mm": 36.0,
        "face_width_min_mm": 18.0,
        "face_width_max_mm": 25.0,
        "top_target_mm": 5.0,
        "top_min_mm": 4.0,
        "top_max_mm": 6.0,
        "eye_min_bottom_mm": 22.0,
        "eye_max_bottom_mm": 29.0,
        "eye_target_bottom_mm": 24.1,
        "eye_y": 0.465,
        "top_y": 0.111,
        "chin_y": 0.856,
        "default_count": 6,
        "default_sheet": "4x6",
    },
    {
        "id": "4x6",
        "name": "4×6 см",
        "short_code": "4x6",
        "subtitle": "Удостоверения, личные дела, анкеты",
        "width_mm": 40.0,
        "height_mm": 60.0,
        "head_target_mm": 36.0,
        "head_min_mm": 32.0,
        "head_max_mm": 40.0,
        "top_target_mm": 5.5,
        "top_min_mm": 4.0,
        "top_max_mm": 8.0,
        "eye_min_bottom_mm": 34.0,
        "eye_max_bottom_mm": 42.0,
        "eye_target_bottom_mm": 38.0,
        "eye_y": 0.37,
        "top_y": 0.092,
        "chin_y": 0.692,
        "default_count": 4,
        "default_sheet": "4x6",
    },
    {
        "id": "5x5",
        "name": "5×5 см",
        "short_code": "5x5",
        "subtitle": "Виза США (2×2″), Green Card, Индия",
        "width_mm": 50.0,
        "height_mm": 50.0,
        # Official US Dept of State 2x2": head 25-35 mm, eyes 28-35 mm from bottom
        "head_target_mm": 31.5,
        "head_min_mm": 25.0,
        "head_max_mm": 35.0,
        "top_target_mm": 5.5,
        "top_min_mm": 4.0,
        "top_max_mm": 10.0,
        "eye_min_bottom_mm": 28.0,
        "eye_max_bottom_mm": 35.0,
        "eye_target_bottom_mm": 31.0,
        "eye_y": 0.38,
        "top_y": 0.11,
        "chin_y": 0.74,
        "default_count": 4,
        "default_sheet": "a4",
    },
]

_PRESET_MAP: Dict[str, Dict[str, Any]] = {p["id"]: p for p in ID_PHOTO_PRESETS}


def get_id_photo_preset(preset_id: str) -> Dict[str, Any]:
    preset = _PRESET_MAP.get(preset_id)
    if not preset:
        raise ValueError(f"Неизвестный формат фото на документы: {preset_id}")
    return preset


def get_sheet_spec(sheet_size: str) -> Dict[str, Any]:
    key = (sheet_size or "4x6").strip().lower()
    if key not in ID_SHEET_SIZES:
        raise ValueError(f"Неизвестный формат листа печати: {sheet_size}")
    return ID_SHEET_SIZES[key]


@dataclass(frozen=True)
class IdSheetLayout:
    sheet_size: str
    sheet_w_mm: float
    sheet_h_mm: float
    cols: int
    rows: int
    count: int
    photo_w_mm: float
    photo_h_mm: float
    gap_mm: float
    origin_x_mm: float
    origin_y_mm: float
    scale_x: float = 1.0
    scale_y: float = 1.0

    @property
    def eff_photo_w_mm(self) -> float:
        return self.photo_w_mm * self.scale_x

    @property
    def eff_photo_h_mm(self) -> float:
        return self.photo_h_mm * self.scale_y

    @property
    def eff_gap_x_mm(self) -> float:
        return self.gap_mm * self.scale_x

    @property
    def eff_gap_y_mm(self) -> float:
        return self.gap_mm * self.scale_y

    @property
    def is_calibrated(self) -> bool:
        return abs(self.scale_x - 1.0) >= 0.0005 or abs(self.scale_y - 1.0) >= 0.0005

    def slot_rects_mm(self) -> List[Tuple[float, float, float, float]]:
        rects: List[Tuple[float, float, float, float]] = []
        pw = self.eff_photo_w_mm
        ph = self.eff_photo_h_mm
        gx = self.eff_gap_x_mm
        gy = self.eff_gap_y_mm
        for idx in range(self.count):
            r = idx // self.cols
            c = idx % self.cols
            x0 = self.origin_x_mm + c * (pw + gx)
            y0 = self.origin_y_mm + r * (ph + gy)
            rects.append((x0, y0, x0 + pw, y0 + ph))
        return rects


@dataclass(frozen=True)
class ControlRulerSpec:
    orientation: str  # "horizontal" | "vertical"
    x0_mm: float
    y0_mm: float
    drawn_length_mm: float
    nominal_mm: float
    label: str


def _fmt_mm(val: float) -> str:
    return f"{int(val)}" if float(val).is_integer() else f"{val:.1f}".rstrip("0").rstrip(".")


def compute_id_sheet_layout(
    photo_w_mm: float,
    photo_h_mm: float,
    sheet_size: str,
    count: int,
    gap_mm: float,
    scale_x: float = 1.0,
    scale_y: float = 1.0,
) -> IdSheetLayout:
    """
    Compute exact 1:1 millimeter placement of `count` photos on `4x6`, `10x15`, `13x18`, or `a4`.
    Applies optional printer calibration factors (`scale_x`, `scale_y`) around the sheet center
    without ever silently shrinking photos to force them onto an incompatible sheet.
    """
    spec = get_sheet_spec(sheet_size)
    sx = max(0.88, min(1.12, float(scale_x)))
    sy = max(0.88, min(1.12, float(scale_y)))
    eff_w = photo_w_mm * sx
    eff_h = photo_h_mm * sy
    eff_gx = gap_mm * sx
    eff_gy = gap_mm * sy

    grid_candidates = {
        4: [(2, 2)],
        6: [(3, 2), (2, 3)],
        8: [(4, 2), (2, 4)],
    }.get(count, [(2, 2)])

    if spec["auto_orient"]:
        orientations = [(spec["w_mm"], spec["h_mm"]), (spec["h_mm"], spec["w_mm"])]
        best: Optional[Tuple[float, float, float, int, int]] = None
        for sw, sh in orientations:
            for cols, rows in grid_candidates:
                block_w = cols * eff_w + (cols - 1) * eff_gx
                block_h = rows * eff_h + (rows - 1) * eff_gy
                if block_w <= sw + 0.08 and block_h <= sh + 0.08:
                    mx = max(0.0, (sw - block_w) / 2.0)
                    my = max(0.0, (sh - block_h) / 2.0)
                    score = min(mx, my)
                    if best is None or score > best[0]:
                        best = (score, sw, sh, cols, rows)

        if best is None:
            raise ValueError(
                f"На лист {spec['short_label']} физически не помещается {count} фото {_fmt_mm(photo_w_mm)}×{_fmt_mm(photo_h_mm)} мм "
                f"(зазор {_fmt_mm(gap_mm)} мм) без уменьшения реального размера. Выберите лист 13×18 / A4 или уменьшите количество/зазор."
            )

        _, sw, sh, cols, rows = best
        block_w = cols * eff_w + (cols - 1) * eff_gx
        block_h = rows * eff_h + (rows - 1) * eff_gy
        ox = max(0.0, (sw - block_w) / 2.0)
        oy = max(0.0, (sh - block_h) / 2.0)
        return IdSheetLayout(
            sheet_size=spec["id"],
            sheet_w_mm=sw,
            sheet_h_mm=sh,
            cols=cols,
            rows=rows,
            count=count,
            photo_w_mm=photo_w_mm,
            photo_h_mm=photo_h_mm,
            gap_mm=gap_mm,
            origin_x_mm=ox,
            origin_y_mm=oy,
            scale_x=sx,
            scale_y=sy,
        )

    # A4 portrait (210 × 297 mm): align block cleanly near top so operator saves bottom photo paper!
    sw, sh = spec["w_mm"], spec["h_mm"]
    chosen: Optional[Tuple[int, int]] = None
    for cols, rows in grid_candidates:
        block_w = cols * eff_w + (cols - 1) * eff_gx
        block_h = rows * eff_h + (rows - 1) * eff_gy
        if block_w <= sw - 10.0 and block_h <= sh - 14.0:
            chosen = (cols, rows)
            break

    if chosen is None:
        raise ValueError(
            f"Не удалось разместить {count} фото {_fmt_mm(photo_w_mm)}×{_fmt_mm(photo_h_mm)} мм на листе {spec['short_label']}."
        )

    cols, rows = chosen
    block_w = cols * eff_w + (cols - 1) * eff_gx
    block_h = rows * eff_h + (rows - 1) * eff_gy
    ox = (sw - block_w) / 2.0
    oy = min(14.0, max(8.0, (sh - block_h) / 2.0))
    return IdSheetLayout(
        sheet_size=spec["id"],
        sheet_w_mm=sw,
        sheet_h_mm=sh,
        cols=cols,
        rows=rows,
        count=count,
        photo_w_mm=photo_w_mm,
        photo_h_mm=photo_h_mm,
        gap_mm=gap_mm,
        origin_x_mm=ox,
        origin_y_mm=oy,
        scale_x=sx,
        scale_y=sy,
    )


def compute_control_ruler_spec(layout: IdSheetLayout) -> Optional[ControlRulerSpec]:
    """Find the best free margin outside the photo block for a 50 mm (or 30 mm) 1:1 verification ruler."""
    rects = layout.slot_rects_mm()
    if not rects:
        return None
    min_x = min(r[0] for r in rects)
    max_x = max(r[2] for r in rects)
    min_y = min(r[1] for r in rects)
    max_y = max(r[3] for r in rects)

    bottom_margin = layout.sheet_h_mm - max_y
    top_margin = min_y
    right_margin = layout.sheet_w_mm - max_x
    left_margin = min_x

    def _pick_nominal(avail: float, scale: float) -> Optional[float]:
        for cand in (50.0, 30.0, 20.0):
            if cand * scale <= avail - 8.0:
                return cand
        return None

    cal_suffix = (
        f" · X:{layout.scale_x * 100:.1f}% Y:{layout.scale_y * 100:.1f}%"
        if layout.is_calibrated
        else ""
    )

    # Prefer generous margins (>= 10 mm) first so the control ruler stays well inside non-borderless print area!
    if bottom_margin >= 10.0:
        nom = _pick_nominal(layout.sheet_w_mm, layout.scale_x)
        if nom is not None:
            drawn = nom * layout.scale_x
            x0 = (layout.sheet_w_mm - drawn) / 2.0
            y0 = min(layout.sheet_h_mm - 5.0, max_y + min(9.5, bottom_margin * 0.5))
            return ControlRulerSpec("horizontal", x0, y0, drawn, nom, f"{int(nom)} мм (1:1){cal_suffix}")

    if right_margin >= 9.0:
        nom = _pick_nominal(layout.sheet_h_mm, layout.scale_y)
        if nom is not None:
            drawn = nom * layout.scale_y
            x0 = max_x + min(7.5, right_margin * 0.52)
            y0 = (layout.sheet_h_mm - drawn) / 2.0
            return ControlRulerSpec("vertical", x0, y0, drawn, nom, f"{int(nom)} мм")

    if bottom_margin >= 5.2:
        nom = _pick_nominal(layout.sheet_w_mm, layout.scale_x)
        if nom is not None:
            drawn = nom * layout.scale_x
            x0 = (layout.sheet_w_mm - drawn) / 2.0
            y0 = min(layout.sheet_h_mm - 2.6, max_y + min(8.5, bottom_margin * 0.55))
            return ControlRulerSpec("horizontal", x0, y0, drawn, nom, f"{int(nom)} мм (1:1){cal_suffix}")

    if right_margin >= 6.0:
        nom = _pick_nominal(layout.sheet_h_mm, layout.scale_y)
        if nom is not None:
            drawn = nom * layout.scale_y
            x0 = max_x + min(6.5, right_margin * 0.5)
            y0 = (layout.sheet_h_mm - drawn) / 2.0
            return ControlRulerSpec("vertical", x0, y0, drawn, nom, f"{int(nom)} мм")

    if left_margin >= 6.0:
        nom = _pick_nominal(layout.sheet_h_mm, layout.scale_y)
        if nom is not None:
            drawn = nom * layout.scale_y
            x0 = max(2.8, left_margin * 0.5)
            y0 = (layout.sheet_h_mm - drawn) / 2.0
            return ControlRulerSpec("vertical", x0, y0, drawn, nom, f"{int(nom)} мм")

    if top_margin >= 5.2:
        nom = _pick_nominal(layout.sheet_w_mm, layout.scale_x)
        if nom is not None:
            drawn = nom * layout.scale_x
            x0 = (layout.sheet_w_mm - drawn) / 2.0
            y0 = max(2.6, top_margin * 0.5)
            return ControlRulerSpec("horizontal", x0, y0, drawn, nom, f"{int(nom)} мм (1:1){cal_suffix}")

    return None


def compute_exterior_cut_segments_mm(
    layout: IdSheetLayout,
    cut_style: str,
) -> List[Tuple[float, float, float, float, bool]]:
    """
    Compute clean EXTERIOR cut-mark line segments `(x0, y0, x1, y1, is_dashed)` in mm.
    Guarantees zero ink is drawn INSIDE any photo slot boundary (offset >= 0.35 mm outside)!
    """
    rects = layout.slot_rects_mm()
    if not rects:
        return []

    sw, sh = layout.sheet_w_mm, layout.sheet_h_mm
    block_x0 = min(r[0] for r in rects)
    block_x1 = max(r[2] for r in rects)
    block_y0 = min(r[1] for r in rects)
    block_y1 = max(r[3] for r in rects)

    xs = sorted({round(v, 3) for r in rects for v in (r[0], r[2])})
    ys = sorted({round(v, 3) for r in rects for v in (r[1], r[3])})

    segments: List[Tuple[float, float, float, float, bool]] = []
    offset_mm = 0.42
    outer_tick_mm = 2.6

    if cut_style == "grid":
        # Full exterior extension ticks + dashed lines strictly in margins/gaps (never across faces!)
        ext_mm = 3.8
        # Vertical cut lines: draw outside top/bottom of block and inside horizontal gaps between rows
        y_intervals: List[Tuple[float, float]] = []
        top_start = max(0.8, block_y0 - ext_mm)
        if block_y0 - offset_mm > top_start + 0.3:
            y_intervals.append((top_start, block_y0 - offset_mm))
        bot_end = min(sh - 0.8, block_y1 + ext_mm)
        if bot_end > block_y1 + offset_mm + 0.3:
            y_intervals.append((block_y1 + offset_mm, bot_end))
        # Gaps between photo rows
        row_ys = sorted({(round(r[1], 3), round(r[3], 3)) for r in rects})
        for i in range(len(row_ys) - 1):
            g0 = row_ys[i][1] + offset_mm
            g1 = row_ys[i + 1][0] - offset_mm
            if g1 > g0 + 0.25:
                y_intervals.append((g0, g1))

        for x in xs:
            for ya, yb in y_intervals:
                segments.append((x, ya, x, yb, True))

        # Horizontal cut lines: draw outside left/right of block and inside vertical gaps between columns
        x_intervals: List[Tuple[float, float]] = []
        left_start = max(0.8, block_x0 - ext_mm)
        if block_x0 - offset_mm > left_start + 0.3:
            x_intervals.append((left_start, block_x0 - offset_mm))
        right_end = min(sw - 0.8, block_x1 + ext_mm)
        if right_end > block_x1 + offset_mm + 0.3:
            x_intervals.append((block_x1 + offset_mm, right_end))
        col_xs = sorted({(round(r[0], 3), round(r[2], 3)) for r in rects})
        for i in range(len(col_xs) - 1):
            g0 = col_xs[i][1] + offset_mm
            g1 = col_xs[i + 1][0] - offset_mm
            if g1 > g0 + 0.25:
                x_intervals.append((g0, g1))

        for y in ys:
            for xa, xb in x_intervals:
                segments.append((xa, y, xb, y, True))
        return segments

    # cut_style == "corners": crisp exterior crop ticks strictly outside every slot!
    # 1. Outer perimeter alignment ticks along EVERY cut column/row (works even when gap_mm == 0!)
    for x in xs:
        y_top_a = max(0.8, block_y0 - outer_tick_mm - offset_mm)
        y_top_b = block_y0 - offset_mm
        if y_top_b > y_top_a + 0.3:
            segments.append((x, y_top_a, x, y_top_b, False))
        y_bot_a = block_y1 + offset_mm
        y_bot_b = min(sh - 0.8, block_y1 + offset_mm + outer_tick_mm)
        if y_bot_b > y_bot_a + 0.3:
            segments.append((x, y_bot_a, x, y_bot_b, False))

    for y in ys:
        x_left_a = max(0.8, block_x0 - outer_tick_mm - offset_mm)
        x_left_b = block_x0 - offset_mm
        if x_left_b > x_left_a + 0.3:
            segments.append((x_left_a, y, x_left_b, y, False))
        x_right_a = block_x1 + offset_mm
        x_right_b = min(sw - 0.8, block_x1 + offset_mm + outer_tick_mm)
        if x_right_b > x_right_a + 0.3:
            segments.append((x_right_a, y, x_right_b, y, False))

    # 2. Interior gap cross-ticks strictly inside white gutters (never touching photo borders!)
    gx = layout.eff_gap_x_mm
    gy = layout.eff_gap_y_mm
    if gx >= 1.1:
        col_xs = sorted({(round(r[0], 3), round(r[2], 3)) for r in rects})
        for i in range(len(col_xs) - 1):
            xa = col_xs[i][1] + _GUTTER_TICK_INSET_MM
            xb = col_xs[i + 1][0] - _GUTTER_TICK_INSET_MM
            if xb > xa + 0.25:
                for y in ys:
                    segments.append((xa, y, xb, y, False))
    if gy >= 1.1:
        row_ys = sorted({(round(r[1], 3), round(r[3], 3)) for r in rects})
        for i in range(len(row_ys) - 1):
            ya = row_ys[i][1] + _GUTTER_TICK_INSET_MM
            yb = row_ys[i + 1][0] - _GUTTER_TICK_INSET_MM
            if yb > ya + 0.25:
                for x in xs:
                    segments.append((x, ya, x, yb, False))

    return segments


def _apply_corner_fade(img: Image.Image, side: str) -> Image.Image:
    """Apply classic Russian document-photo soft white corner oval in bottom-right or bottom-left."""
    if side not in ("right", "left"):
        return img
    w, h = img.size
    rx = int(round(w * CORNER_FADE_RADIUS_RATIO))
    ry = int(round(w * CORNER_FADE_RADIUS_RATIO))
    blur_r = max(2.0, w * CORNER_FADE_BLUR_RATIO)

    mask = Image.new("L", (w, h), 0)
    draw = ImageDraw.Draw(mask)
    if side == "right":
        draw.ellipse((w - rx, h - ry, w + rx, h + ry), fill=255)
    else:
        draw.ellipse((-rx, h - ry, rx, h + ry), fill=255)

    soft_mask = mask.filter(ImageFilter.GaussianBlur(radius=blur_r))
    mask.close()
    try:
        out = img.copy()
        white = Image.new(out.mode, (w, h), 255 if out.mode == "L" else _WHITE_RGB)
        try:
            out.paste(white, (0, 0), mask=soft_mask)
        finally:
            white.close()
        return out
    finally:
        soft_mask.close()


def render_cropped_id_photo(
    src_path: Path,
    req: IdPhotoGenerateRequest,
    nobg_cache_path: Optional[Path] = None,
) -> Image.Image:
    """
    Render a single high-resolution ID photo using the exact WYSIWYG affine matrix
    matching IdPhotoCanvasWidget preview 1:1.
    """
    preset = get_id_photo_preset(req.preset_id)
    out_w = max(60, int(round(preset["width_mm"] * req.dpi / 25.4)))
    out_h = max(60, int(round(preset["height_mm"] * req.dpi / 25.4)))

    bg_fill = parse_hex_rgb(req.bg_color, _WHITE_RGB) if req.bg_replace else _WHITE_RGB

    raw_img: Optional[Image.Image] = None
    work_rgb: Optional[Image.Image] = None
    rotated: Optional[Image.Image] = None
    cropped: Optional[Image.Image] = None
    try:
        if req.bg_replace:
            if nobg_cache_path and nobg_cache_path.is_file():
                with Image.open(nobg_cache_path) as cached_rgba:
                    cached_rgba.load()
                    work_rgb = composite_on_background(cached_rgba, req.bg_color)
            else:
                raw_img = load_image(src_path, dpi=req.dpi)
                rgba_cut = remove_background_to_rgba(raw_img, model_id=req.bg_model_id)
                try:
                    work_rgb = composite_on_background(rgba_cut, req.bg_color)
                finally:
                    rgba_cut.close()
        else:
            raw_img = load_image(src_path, dpi=req.dpi)
            work_rgb = flatten_to_rgb(raw_img)

        if req.rotation_90 in (90, 180, 270):
            rotated = work_rgb.rotate(-req.rotation_90, expand=True)
        else:
            rotated = work_rgb

        src_w, src_h = rotated.size
        base_scale = max(out_w / max(1, src_w), out_h / max(1, src_h))
        eff_scale = max(1e-5, base_scale * float(req.zoom))
        cx = out_w * (0.5 + float(req.pan_x))
        cy = out_h * (0.5 + float(req.pan_y))
        theta = math.radians(float(req.fine_angle))
        cos_t = math.cos(theta)
        sin_t = math.sin(theta)

        a = cos_t / eff_scale
        b = sin_t / eff_scale
        c = src_w / 2.0 - a * cx - b * cy
        d = -sin_t / eff_scale
        e = cos_t / eff_scale
        f = src_h / 2.0 - d * cx - e * cy

        cropped = rotated.transform(
            (out_w, out_h),
            Image.Transform.AFFINE,
            (a, b, c, d, e, f),
            resample=Image.Resampling.BICUBIC,
            fillcolor=bg_fill,
        )

        cur = cropped
        if abs(req.brightness - 1.0) >= 0.01:
            nxt = ImageEnhance.Brightness(cur).enhance(req.brightness)
            if cur is not cropped:
                cur.close()
            cur = nxt
        if abs(req.contrast - 1.0) >= 0.01:
            nxt = ImageEnhance.Contrast(cur).enhance(req.contrast)
            if cur is not cropped:
                cur.close()
            cur = nxt

        # Subtle print-clarity sharpening for crisp eyes/facial contours at 300/600 DPI
        sharp = cur.filter(ImageFilter.UnsharpMask(radius=0.8, percent=65, threshold=3))
        if cur is not cropped:
            cur.close()
        cur = sharp

        if req.color_mode == "grayscale":
            gray = cur.convert("L")
            cur.close()
            cur = gray

        if req.corner_cut in ("right", "left"):
            with_corner = _apply_corner_fade(cur, req.corner_cut)
            cur.close()
            cur = with_corner

        if cur is cropped:
            cropped = None
        return cur
    finally:
        if cropped is not None:
            cropped.close()
        if rotated is not None and rotated is not work_rgb:
            rotated.close()
        if work_rgb is not None and work_rgb is not raw_img:
            work_rgb.close()
        if raw_img is not None:
            raw_img.close()


def _draw_dashed_line_pil(
    draw: ImageDraw.ImageDraw,
    x0: float,
    y0: float,
    x1: float,
    y1: float,
    color: Tuple[int, int, int],
    width: int,
    dash_px: int,
    gap_px: int,
) -> None:
    dx = x1 - x0
    dy = y1 - y0
    length = math.hypot(dx, dy)
    if length < 1:
        return
    ux, uy = dx / length, dy / length
    pos = 0.0
    step = dash_px + gap_px
    while pos < length:
        end = min(length, pos + dash_px)
        draw.line(
            (x0 + ux * pos, y0 + uy * pos, x0 + ux * end, y0 + uy * end),
            fill=color,
            width=width,
        )
        pos += step


def _ruler_draw_label(label: str) -> str:
    """ASCII-safe ruler caption for PIL/PDF text drawing."""
    return label.replace("мм", "mm").replace("·", "|")


def _draw_control_ruler_pil(
    draw: ImageDraw.ImageDraw,
    ruler: ControlRulerSpec,
    mm_to_px: float,
    dpi: int,
) -> None:
    col = (70, 82, 98)
    lw = max(1, int(round(dpi / _BASE_LINE_DPI)))
    maj_h = max(4, int(round(1.8 * mm_to_px)))
    min_h = max(2, int(round(1.0 * mm_to_px)))
    steps = int(round(ruler.nominal_mm / 5.0))
    step_mm = ruler.drawn_length_mm / max(1, steps)
    font_px = max(10, int(round(6.5 * dpi / 72.0)))
    try:
        font = ImageFont.load_default(size=font_px)
    except TypeError:
        font = ImageFont.load_default()
    canvas_w, canvas_h = draw.im.size

    if ruler.orientation == "horizontal":
        x0 = ruler.x0_mm * mm_to_px
        x1 = (ruler.x0_mm + ruler.drawn_length_mm) * mm_to_px
        y = ruler.y0_mm * mm_to_px
        draw.line((x0, y, x1, y), fill=col, width=lw)
        for i in range(steps + 1):
            tx = (ruler.x0_mm + i * step_mm) * mm_to_px
            h = maj_h if (i % 2 == 0) else min_h
            draw.line((tx, y - h, tx, y + h * 0.4), fill=col, width=lw)
        pil_label = _ruler_draw_label(ruler.label)
        bbox = draw.textbbox((0, 0), pil_label, font=font)
        tw = float(bbox[2] - bbox[0])
        th = float(bbox[3] - bbox[1])
        lx = x1 + 2.2 * mm_to_px
        ly = y - th * 0.55
        if lx + tw > canvas_w - 2.0 * mm_to_px:
            lx = max(2.0 * mm_to_px, (canvas_w - tw) / 2.0)
            ly = y + maj_h * 0.55
            if ly + th > canvas_h - 1.0 * mm_to_px:
                ly = max(1.0 * mm_to_px, y - maj_h - th - 2.0)
        draw.text((lx, ly), pil_label, fill=col, font=font)
    else:
        x = ruler.x0_mm * mm_to_px
        y0 = ruler.y0_mm * mm_to_px
        y1 = (ruler.y0_mm + ruler.drawn_length_mm) * mm_to_px
        draw.line((x, y0, x, y1), fill=col, width=lw)
        for i in range(steps + 1):
            ty = (ruler.y0_mm + i * step_mm) * mm_to_px
            w = maj_h if (i % 2 == 0) else min_h
            draw.line((x - w, ty, x + w * 0.4, ty), fill=col, width=lw)
        v_label = f"{int(ruler.nominal_mm)}mm"
        bbox = draw.textbbox((0, 0), v_label, font=font)
        tw = float(bbox[2] - bbox[0])
        th = float(bbox[3] - bbox[1])
        lx = max(2.0, min(canvas_w - tw - 2.0, x - tw * 0.5))
        ly = min(canvas_h - th - 2.0, y1 + 1.5 * mm_to_px)
        draw.text((lx, ly), v_label, fill=col, font=font)


def _draw_control_ruler_pdf(page: Any, ruler: ControlRulerSpec, pymupdf: Any) -> None:
    shape = page.new_shape()
    col = (0.28, 0.33, 0.40)
    steps = int(round(ruler.nominal_mm / 5.0))
    step_mm = ruler.drawn_length_mm / max(1, steps)

    if ruler.orientation == "horizontal":
        x0 = ruler.x0_mm * MM_TO_PT
        x1 = (ruler.x0_mm + ruler.drawn_length_mm) * MM_TO_PT
        y = ruler.y0_mm * MM_TO_PT
        shape.draw_line(pymupdf.Point(x0, y), pymupdf.Point(x1, y))
        for i in range(steps + 1):
            tx = (ruler.x0_mm + i * step_mm) * MM_TO_PT
            h = (1.8 if i % 2 == 0 else 1.0) * MM_TO_PT
            shape.draw_line(pymupdf.Point(tx, y - h), pymupdf.Point(tx, y + h * 0.35))
        shape.finish(color=col, width=0.55)
        shape.commit()
        pdf_label = _ruler_draw_label(ruler.label)
        tw = float(pymupdf.get_text_length(pdf_label, fontname="helv", fontsize=6.5))
        tx_pos = x1 + 2.2 * MM_TO_PT
        ty_pos = y + 1.8
        if tx_pos + tw > page.rect.width - 2.0 * MM_TO_PT:
            tx_pos = max(2.0 * MM_TO_PT, (page.rect.width - tw) / 2.0)
            ty_pos = y + 2.6 * MM_TO_PT
            if ty_pos > page.rect.height - 1.5 * MM_TO_PT:
                ty_pos = max(7.0, y - 2.4 * MM_TO_PT)
        page.insert_text(
            pymupdf.Point(tx_pos, ty_pos),
            pdf_label,
            fontsize=6.5,
            color=col,
            fontname="helv",
        )
    else:
        x = ruler.x0_mm * MM_TO_PT
        y0 = ruler.y0_mm * MM_TO_PT
        y1 = (ruler.y0_mm + ruler.drawn_length_mm) * MM_TO_PT
        shape.draw_line(pymupdf.Point(x, y0), pymupdf.Point(x, y1))
        for i in range(steps + 1):
            ty = (ruler.y0_mm + i * step_mm) * MM_TO_PT
            w = (1.8 if i % 2 == 0 else 1.0) * MM_TO_PT
            shape.draw_line(pymupdf.Point(x - w, ty), pymupdf.Point(x + w * 0.35, ty))
        shape.finish(color=col, width=0.55)
        shape.commit()
        page.insert_text(
            pymupdf.Point(max(2.0, x - 3.5 * MM_TO_PT), min(page.rect.height - 2.0, y1 + 3.2 * MM_TO_PT)),
            f"{int(ruler.nominal_mm)}mm",
            fontsize=6.0,
            color=col,
            fontname="helv",
        )


def _render_sheet_jpg(
    photo_img: Image.Image,
    layout: IdSheetLayout,
    out_path: Path,
    dpi: int,
    cut_lines: bool,
    cut_style: str,
    control_ruler: bool = False,
) -> Path:
    mm_to_px = dpi / 25.4
    sheet_w_px = max(100, int(round(layout.sheet_w_mm * mm_to_px)))
    sheet_h_px = max(100, int(round(layout.sheet_h_mm * mm_to_px)))
    photo_rgb = photo_img.convert("RGB") if photo_img.mode != "RGB" else photo_img

    sheet = Image.new("RGB", (sheet_w_px, sheet_h_px), _WHITE_RGB)
    try:
        rects_mm = layout.slot_rects_mm()
        for x0_mm, y0_mm, x1_mm, y1_mm in rects_mm:
            px0 = int(round(x0_mm * mm_to_px))
            py0 = int(round(y0_mm * mm_to_px))
            pw = max(1, int(round((x1_mm - x0_mm) * mm_to_px)))
            ph = max(1, int(round((y1_mm - y0_mm) * mm_to_px)))
            tile = photo_rgb if photo_rgb.size == (pw, ph) else photo_rgb.resize((pw, ph), Image.Resampling.LANCZOS)
            try:
                sheet.paste(tile, (px0, py0))
            finally:
                if tile is not photo_rgb:
                    tile.close()

        draw = ImageDraw.Draw(sheet)
        if cut_lines:
            line_col = (140, 150, 165)
            lw = max(1, int(round(dpi / _BASE_LINE_DPI)))
            dash_px = max(5, int(round(1.5 * mm_to_px)))
            gap_px = max(4, int(round(1.3 * mm_to_px)))
            for x0_mm, y0_mm, x1_mm, y1_mm, dashed in compute_exterior_cut_segments_mm(layout, cut_style):
                ax, ay = x0_mm * mm_to_px, y0_mm * mm_to_px
                bx, by = x1_mm * mm_to_px, y1_mm * mm_to_px
                if dashed:
                    _draw_dashed_line_pil(draw, ax, ay, bx, by, line_col, lw, dash_px, gap_px)
                else:
                    draw.line((ax, ay, bx, by), fill=line_col, width=lw)

        if control_ruler:
            ruler = compute_control_ruler_spec(layout)
            if ruler is not None:
                _draw_control_ruler_pil(draw, ruler, mm_to_px, dpi)

        sheet.save(
            out_path,
            format="JPEG",
            quality=_SHEET_JPEG_QUALITY,
            subsampling=0,
            optimize=True,
            progressive=False,
            dpi=(dpi, dpi),
        )
        return out_path
    finally:
        sheet.close()
        if photo_rgb is not photo_img:
            photo_rgb.close()


def _render_sheet_pdf(
    photo_img: Image.Image,
    layout: IdSheetLayout,
    out_path: Path,
    cut_lines: bool,
    cut_style: str,
    control_ruler: bool = False,
) -> Path:
    pymupdf = _get_pymupdf()
    sheet_w_pt = layout.sheet_w_mm * MM_TO_PT
    sheet_h_pt = layout.sheet_h_mm * MM_TO_PT

    photo_enc = photo_img if photo_img.mode in ("RGB", "L") else flatten_to_rgb(photo_img)
    buf = io.BytesIO()
    doc = pymupdf.open()
    try:
        save_kw: Dict[str, Any] = {
            "format": "JPEG",
            "quality": _SHEET_JPEG_QUALITY,
            "optimize": True,
            "progressive": False,
        }
        if photo_enc.mode == "RGB":
            save_kw["subsampling"] = 0
        photo_enc.save(buf, **save_kw)
        img_bytes = buf.getvalue()

        page = doc.new_page(width=sheet_w_pt, height=sheet_h_pt)
        rects_mm = layout.slot_rects_mm()

        # Reuse the exact same image XObject across all slots on the sheet (tiny, sharp PDF!)
        xref = 0
        for x0_mm, y0_mm, x1_mm, y1_mm in rects_mm:
            rect = pymupdf.Rect(
                x0_mm * MM_TO_PT,
                y0_mm * MM_TO_PT,
                x1_mm * MM_TO_PT,
                y1_mm * MM_TO_PT,
            )
            if xref == 0:
                xref = page.insert_image(rect, stream=img_bytes, keep_proportion=False)
            else:
                page.insert_image(rect, xref=xref, keep_proportion=False)

        if cut_lines:
            segs = compute_exterior_cut_segments_mm(layout, cut_style)
            solid_segs = [s for s in segs if not s[4]]
            dashed_segs = [s for s in segs if s[4]]
            line_col = (0.52, 0.57, 0.64)

            if solid_segs:
                shape = page.new_shape()
                for x0_mm, y0_mm, x1_mm, y1_mm, _ in solid_segs:
                    shape.draw_line(
                        pymupdf.Point(x0_mm * MM_TO_PT, y0_mm * MM_TO_PT),
                        pymupdf.Point(x1_mm * MM_TO_PT, y1_mm * MM_TO_PT),
                    )
                shape.finish(color=line_col, width=0.5)
                shape.commit()

            if dashed_segs:
                dshape = page.new_shape()
                for x0_mm, y0_mm, x1_mm, y1_mm, _ in dashed_segs:
                    dshape.draw_line(
                        pymupdf.Point(x0_mm * MM_TO_PT, y0_mm * MM_TO_PT),
                        pymupdf.Point(x1_mm * MM_TO_PT, y1_mm * MM_TO_PT),
                    )
                dshape.finish(color=line_col, width=0.45, dashes="[3.2 3.2] 0")
                dshape.commit()

        if control_ruler:
            ruler = compute_control_ruler_spec(layout)
            if ruler is not None:
                _draw_control_ruler_pdf(page, ruler, pymupdf)

        doc.save(str(out_path), garbage=4, deflate=True)
        return out_path
    finally:
        doc.close()
        buf.close()
        if photo_enc is not photo_img:
            photo_enc.close()


def generate_calibration_test_pdf(
    out_path: Path,
    sheet_size: str = "4x6",
    scale_x: float = 1.0,
    scale_y: float = 1.0,
) -> Path:
    """
    Generate a precision 1:1 printer calibration test sheet with a 35×45 mm passport reference frame,
    a 50×50 mm reference square, and calibrated 1 mm/5 mm/10 mm cross-rulers.
    """
    spec = get_sheet_spec(sheet_size)
    sw = float(spec["w_mm"])
    sh = float(spec["h_mm"])
    sx = max(0.88, min(1.12, float(scale_x)))
    sy = max(0.88, min(1.12, float(scale_y)))

    pymupdf = _get_pymupdf()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    doc = pymupdf.open()
    try:
        page = doc.new_page(width=sw * MM_TO_PT, height=sh * MM_TO_PT)
        ink = (0.12, 0.16, 0.22)
        blue = (0.0, 0.40, 0.75)
        muted = (0.45, 0.50, 0.58)

        # Header note (ASCII-safe Helvetica + clear metric numbers)
        page.insert_text(
            pymupdf.Point(8.0 * MM_TO_PT, 10.0 * MM_TO_PT),
            f"CopyShift 1:1 Calibration ({spec['file_tag']} | {sw:g}x{sh:g} mm)",
            fontsize=8.5,
            color=ink,
            fontname="hebo",
        )
        page.insert_text(
            pymupdf.Point(8.0 * MM_TO_PT, 14.5 * MM_TO_PT),
            f"Scale X: {sx * 100:.2f}%   Scale Y: {sy * 100:.2f}%   Print at 100% / Actual Size",
            fontsize=7.2,
            color=muted,
            fontname="helv",
        )

        # 1. Exact 35×45 mm Passport reference box (calibrated)
        box_w = 35.0 * sx
        box_h = 45.0 * sy
        bx0 = (sw - box_w) / 2.0
        by0 = 20.0
        s1 = page.new_shape()
        s1.draw_rect(pymupdf.Rect(bx0 * MM_TO_PT, by0 * MM_TO_PT, (bx0 + box_w) * MM_TO_PT, (by0 + box_h) * MM_TO_PT))
        # Center crosshairs inside 35×45
        s1.draw_line(
            pymupdf.Point((bx0 + box_w / 2.0) * MM_TO_PT, by0 * MM_TO_PT),
            pymupdf.Point((bx0 + box_w / 2.0) * MM_TO_PT, (by0 + box_h) * MM_TO_PT),
        )
        s1.draw_line(
            pymupdf.Point(bx0 * MM_TO_PT, (by0 + box_h / 2.0) * MM_TO_PT),
            pymupdf.Point((bx0 + box_w) * MM_TO_PT, (by0 + box_h / 2.0) * MM_TO_PT),
        )
        s1.finish(color=blue, width=0.8)
        s1.commit()
        page.insert_text(
            pymupdf.Point((bx0 + 4.0) * MM_TO_PT, (by0 + 7.5) * MM_TO_PT),
            "35.0 x 45.0 mm",
            fontsize=8.0,
            color=blue,
            fontname="hebo",
        )

        # 2. Exact 50×50 mm reference square below
        sq_w = 50.0 * sx
        sq_h = 50.0 * sy
        qx0 = (sw - sq_w) / 2.0
        gap_box = 6.5 if sh <= 155.0 else 10.0
        qy0 = by0 + box_h + gap_box
        s2 = page.new_shape()
        s2.draw_rect(pymupdf.Rect(qx0 * MM_TO_PT, qy0 * MM_TO_PT, (qx0 + sq_w) * MM_TO_PT, (qy0 + sq_h) * MM_TO_PT))
        s2.finish(color=ink, width=0.8)
        s2.commit()
        page.insert_text(
            pymupdf.Point((qx0 + 6.0) * MM_TO_PT, (qy0 + 8.0) * MM_TO_PT),
            "50.0 x 50.0 mm",
            fontsize=8.0,
            color=ink,
            fontname="hebo",
        )

        # 3. Horizontal 80 mm precision ruler near bottom
        h_nom = 80.0 if sw >= 96.0 else 60.0
        h_len = h_nom * sx
        rx0 = (sw - h_len) / 2.0
        ry = min(sh - 7.5, max(qy0 + sq_h + 6.0, qy0 + sq_h + 8.5))
        sr = page.new_shape()
        sr.draw_line(pymupdf.Point(rx0 * MM_TO_PT, ry * MM_TO_PT), pymupdf.Point((rx0 + h_len) * MM_TO_PT, ry * MM_TO_PT))
        for mm in range(int(h_nom) + 1):
            tx = (rx0 + mm * sx) * MM_TO_PT
            th = (3.0 if mm % 10 == 0 else (2.0 if mm % 5 == 0 else 1.1)) * MM_TO_PT
            sr.draw_line(pymupdf.Point(tx, ry * MM_TO_PT - th), pymupdf.Point(tx, ry * MM_TO_PT))
            if mm % 10 == 0:
                page.insert_text(pymupdf.Point(tx - 2.0, (ry + 3.4) * MM_TO_PT), str(mm), fontsize=6.0, color=ink, fontname="helv")
        sr.finish(color=ink, width=0.5)
        sr.commit()

        # 4. Vertical 100 mm precision ruler along left edge
        v_nom = 100.0 if sh >= 130.0 else 80.0
        vx = 9.0
        vy0 = 20.0
        v_len = v_nom * sy
        sv = page.new_shape()
        sv.draw_line(pymupdf.Point(vx * MM_TO_PT, vy0 * MM_TO_PT), pymupdf.Point(vx * MM_TO_PT, (vy0 + v_len) * MM_TO_PT))
        for mm in range(int(v_nom) + 1):
            ty = (vy0 + mm * sy) * MM_TO_PT
            tw = (3.0 if mm % 10 == 0 else (2.0 if mm % 5 == 0 else 1.1)) * MM_TO_PT
            sv.draw_line(pymupdf.Point(vx * MM_TO_PT, ty), pymupdf.Point(vx * MM_TO_PT + tw, ty))
            if mm % 20 == 0:
                page.insert_text(pymupdf.Point((vx + 3.5) * MM_TO_PT, ty + 1.8), str(mm), fontsize=5.8, color=ink, fontname="helv")
        sv.finish(color=ink, width=0.5)
        sv.commit()

        doc.save(str(out_path), garbage=4, deflate=True)
        return out_path
    finally:
        doc.close()
        release_pdf_memory()


def generate_id_photo_bundle(
    src_path: Path,
    original_name: str,
    job_out_dir: Path,
    job_id: str,
    req: IdPhotoGenerateRequest,
    nobg_cache_path: Optional[Path] = None,
) -> Tuple[List[OutputArtifact], Optional[str], IdSheetLayout]:
    """
    Generate the exact-millimeter ID photo sheet(s) + optional single digital photo.
    Returns (artifacts, zip_url, layout).
    """
    preset = get_id_photo_preset(req.preset_id)
    layout = compute_id_sheet_layout(
        photo_w_mm=preset["width_mm"],
        photo_h_mm=preset["height_mm"],
        sheet_size=req.sheet_size,
        count=req.count,
        gap_mm=req.gap_mm,
        scale_x=req.scale_x,
        scale_y=req.scale_y,
    )

    job_out_dir.mkdir(parents=True, exist_ok=True)
    sheet_tag = get_sheet_spec(req.sheet_size)["file_tag"]
    base_stem = sanitize_filename(
        f"Фото_{preset['short_code']}_{req.count}шт_{sheet_tag}",
        "ID_Photo",
    )

    photo_img = render_cropped_id_photo(src_path, req, nobg_cache_path=nobg_cache_path)
    out_paths: List[Path] = []
    try:
        if req.output_format in ("pdf", "both"):
            pdf_path = job_out_dir / f"{base_stem}.pdf"
            _render_sheet_pdf(photo_img, layout, pdf_path, req.cut_lines, req.cut_style, req.control_ruler)
            out_paths.append(pdf_path)

        if req.output_format in ("jpg", "both"):
            jpg_path = job_out_dir / f"{base_stem}_{req.dpi}dpi.jpg"
            _render_sheet_jpg(photo_img, layout, jpg_path, req.dpi, req.cut_lines, req.cut_style, req.control_ruler)
            out_paths.append(jpg_path)

        if req.include_single_digital:
            single_path = job_out_dir / f"Фото_{preset['short_code']}_цифровое.jpg"
            single_img = photo_img if photo_img.mode in ("RGB", "L") else flatten_to_rgb(photo_img)
            try:
                single_kw: Dict[str, Any] = {
                    "format": "JPEG",
                    "quality": _SHEET_JPEG_QUALITY,
                    "optimize": True,
                    "progressive": False,
                    "dpi": (req.dpi, req.dpi),
                }
                if single_img.mode == "RGB":
                    single_kw["subsampling"] = 0
                single_img.save(single_path, **single_kw)
            finally:
                if single_img is not photo_img:
                    single_img.close()
            out_paths.append(single_path)
    finally:
        photo_img.close()
        release_pdf_memory()

    artifacts = [_artifact_from_path(p, job_id, job_out_dir) for p in out_paths]
    zip_url: Optional[str] = None
    if len(out_paths) >= 2:
        zip_path = job_out_dir / f"CopyShift_{job_id[:8]}.zip"
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=_ZIP_COMPRESSLEVEL) as zf:
            for p in out_paths:
                zf.write(p, arcname=p.name)
        zip_url = zip_path.name

    return artifacts, zip_url, layout
