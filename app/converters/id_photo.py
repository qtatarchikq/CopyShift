"""Millimeter-exact ID Photo Studio engine («Фото на документы» — 3×4, 3.5×4.5, 4×6, 5×5)."""
from __future__ import annotations

import io
import math
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter

from app.converters.ai_bg import composite_on_background, parse_hex_rgb, remove_background_to_rgba
from app.converters.images import MM_TO_PT, flatten_to_rgb, load_image
from app.converters.pdf_tools import _get_pymupdf, release_pdf_memory
from app.converters.router import _artifact_from_path, _encode_url_path, sanitize_filename
from app.models import IdPhotoGenerateRequest, OutputArtifact

ID_PHOTO_PRESETS: List[Dict[str, Any]] = [
    {
        "id": "3x4",
        "name": "3×4 см",
        "short_code": "3x4",
        "subtitle": "Медкнижка, пропуск, студбилет, военкомат",
        "width_mm": 30.0,
        "height_mm": 40.0,
        "eye_y": 0.42,
        "top_y": 0.11,
        "chin_y": 0.74,
        "default_count": 6,
        "default_sheet": "10x15",
    },
    {
        "id": "35x45",
        "name": "3.5×4.5 см",
        "short_code": "35x45",
        "subtitle": "Паспорт РФ, загранпаспорт, шенгенская виза",
        "width_mm": 35.0,
        "height_mm": 45.0,
        "eye_y": 0.44,
        "top_y": 0.11,
        "chin_y": 0.81,
        "default_count": 6,
        "default_sheet": "10x15",
    },
    {
        "id": "4x6",
        "name": "4×6 см",
        "short_code": "4x6",
        "subtitle": "Удостоверения, личные дела, анкеты",
        "width_mm": 40.0,
        "height_mm": 60.0,
        "eye_y": 0.42,
        "top_y": 0.10,
        "chin_y": 0.72,
        "default_count": 4,
        "default_sheet": "10x15",
    },
    {
        "id": "5x5",
        "name": "5×5 см",
        "short_code": "5x5",
        "subtitle": "Виза США, Green Card, Индия",
        "width_mm": 50.0,
        "height_mm": 50.0,
        "eye_y": 0.41,
        "top_y": 0.12,
        "chin_y": 0.72,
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


@dataclass(frozen=True)
class IdSheetLayout:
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

    def slot_rects_mm(self) -> List[Tuple[float, float, float, float]]:
        rects: List[Tuple[float, float, float, float]] = []
        for idx in range(self.count):
            r = idx // self.cols
            c = idx % self.cols
            x0 = self.origin_x_mm + c * (self.photo_w_mm + self.gap_mm)
            y0 = self.origin_y_mm + r * (self.photo_h_mm + self.gap_mm)
            rects.append((x0, y0, x0 + self.photo_w_mm, y0 + self.photo_h_mm))
        return rects


def _fmt_mm(val: float) -> str:
    return f"{int(val)}" if float(val).is_integer() else f"{val:g}"


def compute_id_sheet_layout(
    photo_w_mm: float,
    photo_h_mm: float,
    sheet_size: str,
    count: int,
    gap_mm: float,
) -> IdSheetLayout:
    """
    Compute exact 1:1 millimeter placement of `count` photos on a `10x15` or `a4` sheet.
    Never shrinks photos below their true physical millimeter dimensions.
    """
    grid_candidates = {
        4: [(2, 2)],
        6: [(3, 2), (2, 3)],
        8: [(4, 2), (2, 4)],
    }.get(count, [(2, 2)])

    if sheet_size == "10x15":
        orientations = [(100.0, 150.0), (150.0, 100.0)]
        best: Optional[Tuple[float, float, float, int, int]] = None
        for sw, sh in orientations:
            for cols, rows in grid_candidates:
                block_w = cols * photo_w_mm + (cols - 1) * gap_mm
                block_h = rows * photo_h_mm + (rows - 1) * gap_mm
                if block_w <= sw + 0.05 and block_h <= sh + 0.05:
                    mx = max(0.0, (sw - block_w) / 2.0)
                    my = max(0.0, (sh - block_h) / 2.0)
                    score = min(mx, my)
                    if best is None or score > best[0]:
                        best = (score, sw, sh, cols, rows)

        if best is None:
            raise ValueError(
                f"На лист 10×15 см физически не помещается {count} фото {_fmt_mm(photo_w_mm)}×{_fmt_mm(photo_h_mm)} мм "
                f"(зазор {_fmt_mm(gap_mm)} мм) без уменьшения реального размера. Выберите лист A4 или уменьшите количество/зазор."
            )

        _, sw, sh, cols, rows = best
        block_w = cols * photo_w_mm + (cols - 1) * gap_mm
        block_h = rows * photo_h_mm + (rows - 1) * gap_mm
        ox = max(0.0, (sw - block_w) / 2.0)
        oy = max(0.0, (sh - block_h) / 2.0)
        return IdSheetLayout(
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
        )

    # A4 portrait (210 × 297 mm): align block cleanly near top so operator can save unused bottom photo paper!
    sw, sh = 210.0, 297.0
    chosen: Optional[Tuple[int, int]] = None
    for cols, rows in grid_candidates:
        block_w = cols * photo_w_mm + (cols - 1) * gap_mm
        block_h = rows * photo_h_mm + (rows - 1) * gap_mm
        if block_w <= sw - 12.0 and block_h <= sh - 16.0:
            chosen = (cols, rows)
            break

    if chosen is None:
        raise ValueError(
            f"Не удалось разместить {count} фото {_fmt_mm(photo_w_mm)}×{_fmt_mm(photo_h_mm)} мм на листе A4."
        )

    cols, rows = chosen
    block_w = cols * photo_w_mm + (cols - 1) * gap_mm
    block_h = rows * photo_h_mm + (rows - 1) * gap_mm
    ox = (sw - block_w) / 2.0
    oy = min(14.0, max(8.0, (sh - block_h) / 2.0))
    return IdSheetLayout(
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
    )


def _apply_corner_fade(img: Image.Image, side: str) -> Image.Image:
    """Apply classic Russian document-photo soft white corner oval in bottom-right or bottom-left."""
    if side not in ("right", "left"):
        return img
    w, h = img.size
    rx = int(round(w * 0.28))
    ry = int(round(w * 0.28))
    blur_r = max(2.0, w * 0.032)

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
        white = Image.new(out.mode, (w, h), 255 if out.mode == "L" else (255, 255, 255))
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
    matching the browser HTML5 Canvas studio preview.
    """
    preset = get_id_photo_preset(req.preset_id)
    out_w = max(60, int(round(preset["width_mm"] * req.dpi / 25.4)))
    out_h = max(60, int(round(preset["height_mm"] * req.dpi / 25.4)))

    bg_fill = parse_hex_rgb(req.bg_color, (255, 255, 255)) if req.bg_replace else (255, 255, 255)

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
        eff_scale = max(0.05, base_scale * float(req.zoom))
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
    x0: int,
    y0: int,
    x1: int,
    y1: int,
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


def _render_sheet_jpg(
    photo_img: Image.Image,
    layout: IdSheetLayout,
    out_path: Path,
    dpi: int,
    cut_lines: bool,
    cut_style: str,
) -> Path:
    mm_to_px = dpi / 25.4
    sheet_w_px = max(100, int(round(layout.sheet_w_mm * mm_to_px)))
    sheet_h_px = max(100, int(round(layout.sheet_h_mm * mm_to_px)))
    photo_rgb = photo_img.convert("RGB") if photo_img.mode != "RGB" else photo_img

    sheet = Image.new("RGB", (sheet_w_px, sheet_h_px), (255, 255, 255))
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

        if cut_lines:
            draw = ImageDraw.Draw(sheet)
            line_col = (145, 155, 168)
            lw = max(1, int(round(dpi / 300.0)))
            tick = max(6, int(round(2.6 * mm_to_px)))
            ext = max(8, int(round(3.5 * mm_to_px)))

            if cut_style == "grid":
                xs = sorted({round(v, 3) for r in rects_mm for v in (r[0], r[2])})
                ys = sorted({round(v, 3) for r in rects_mm for v in (r[1], r[3])})
                min_x = max(2, int(round(xs[0] * mm_to_px)) - ext)
                max_x = min(sheet_w_px - 3, int(round(xs[-1] * mm_to_px)) + ext)
                min_y = max(2, int(round(ys[0] * mm_to_px)) - ext)
                max_y = min(sheet_h_px - 3, int(round(ys[-1] * mm_to_px)) + ext)
                dash_px = max(6, int(round(1.6 * mm_to_px)))
                gap_px = max(5, int(round(1.4 * mm_to_px)))

                for xm in xs:
                    x_px = int(round(xm * mm_to_px))
                    _draw_dashed_line_pil(draw, x_px, min_y, x_px, max_y, line_col, lw, dash_px, gap_px)
                for ym in ys:
                    y_px = int(round(ym * mm_to_px))
                    _draw_dashed_line_pil(draw, min_x, y_px, max_x, y_px, line_col, lw, dash_px, gap_px)
            else:
                # Subtle hairline border + crisp photo-lab corner marks
                border_col = (210, 216, 224)
                for x0_mm, y0_mm, x1_mm, y1_mm in rects_mm:
                    x0 = int(round(x0_mm * mm_to_px))
                    y0 = int(round(y0_mm * mm_to_px))
                    x1 = int(round(x1_mm * mm_to_px))
                    y1 = int(round(y1_mm * mm_to_px))
                    draw.rectangle((x0, y0, x1, y1), outline=border_col, width=lw)
                    # Outer corner crop ticks
                    for cx, sx in ((x0, -1), (x1, 1)):
                        for cy, sy in ((y0, -1), (y1, 1)):
                            nx = max(0, min(sheet_w_px - 1, cx + sx * tick))
                            ny = max(0, min(sheet_h_px - 1, cy + sy * tick))
                            if nx != cx:
                                draw.line((cx, cy, nx, cy), fill=line_col, width=lw)
                            if ny != cy:
                                draw.line((cx, cy, cx, ny), fill=line_col, width=lw)

        sheet.save(
            out_path,
            format="JPEG",
            quality=96,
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
) -> Path:
    pymupdf = _get_pymupdf()
    sheet_w_pt = layout.sheet_w_mm * MM_TO_PT
    sheet_h_pt = layout.sheet_h_mm * MM_TO_PT

    photo_enc = photo_img if photo_img.mode in ("RGB", "L") else flatten_to_rgb(photo_img)
    buf = io.BytesIO()
    doc = pymupdf.open()
    try:
        save_kw = {"format": "JPEG", "quality": 96, "optimize": True, "progressive": False}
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
                xref = page.insert_image(rect, stream=img_bytes)
            else:
                page.insert_image(rect, xref=xref)

        if cut_lines:
            shape = page.new_shape()
            line_col = (0.55, 0.60, 0.66)
            border_col = (0.82, 0.85, 0.88)
            ext_pt = 3.5 * MM_TO_PT
            tick_pt = 2.6 * MM_TO_PT

            if cut_style == "grid":
                xs = sorted({round(v, 3) for r in rects_mm for v in (r[0], r[2])})
                ys = sorted({round(v, 3) for r in rects_mm for v in (r[1], r[3])})
                min_x = max(2.0, xs[0] * MM_TO_PT - ext_pt)
                max_x = min(sheet_w_pt - 2.0, xs[-1] * MM_TO_PT + ext_pt)
                min_y = max(2.0, ys[0] * MM_TO_PT - ext_pt)
                max_y = min(sheet_h_pt - 2.0, ys[-1] * MM_TO_PT + ext_pt)
                for xm in xs:
                    xpt = xm * MM_TO_PT
                    shape.draw_line(pymupdf.Point(xpt, min_y), pymupdf.Point(xpt, max_y))
                for ym in ys:
                    ypt = ym * MM_TO_PT
                    shape.draw_line(pymupdf.Point(min_x, ypt), pymupdf.Point(max_x, ypt))
                shape.finish(color=line_col, width=0.45, dashes="[3.5 3.5] 0")
                shape.commit()
            else:
                # Subtle hairline frame per slot
                bshape = page.new_shape()
                for x0_mm, y0_mm, x1_mm, y1_mm in rects_mm:
                    bshape.draw_rect(
                        pymupdf.Rect(
                            x0_mm * MM_TO_PT,
                            y0_mm * MM_TO_PT,
                            x1_mm * MM_TO_PT,
                            y1_mm * MM_TO_PT,
                        )
                    )
                bshape.finish(color=border_col, width=0.35)
                bshape.commit()

                for x0_mm, y0_mm, x1_mm, y1_mm in rects_mm:
                    x0, y0 = x0_mm * MM_TO_PT, y0_mm * MM_TO_PT
                    x1, y1 = x1_mm * MM_TO_PT, y1_mm * MM_TO_PT
                    for cx, sx in ((x0, -1), (x1, 1)):
                        for cy, sy in ((y0, -1), (y1, 1)):
                            nx = max(1.0, min(sheet_w_pt - 1.0, cx + sx * tick_pt))
                            ny = max(1.0, min(sheet_h_pt - 1.0, cy + sy * tick_pt))
                            if abs(nx - cx) > 0.5:
                                shape.draw_line(pymupdf.Point(cx, cy), pymupdf.Point(nx, cy))
                            if abs(ny - cy) > 0.5:
                                shape.draw_line(pymupdf.Point(cx, cy), pymupdf.Point(cx, ny))
                shape.finish(color=line_col, width=0.5)
                shape.commit()

        doc.save(str(out_path), garbage=4, deflate=True)
        return out_path
    finally:
        doc.close()
        buf.close()
        if photo_enc is not photo_img:
            photo_enc.close()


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
    )

    job_out_dir.mkdir(parents=True, exist_ok=True)
    sheet_tag = "10x15" if req.sheet_size == "10x15" else "A4"
    base_stem = sanitize_filename(
        f"Фото_{preset['short_code']}_{req.count}шт_{sheet_tag}",
        "ID_Photo",
    )

    photo_img = render_cropped_id_photo(src_path, req, nobg_cache_path=nobg_cache_path)
    out_paths: List[Path] = []
    try:
        if req.output_format in ("pdf", "both"):
            pdf_path = job_out_dir / f"{base_stem}.pdf"
            _render_sheet_pdf(photo_img, layout, pdf_path, req.cut_lines, req.cut_style)
            out_paths.append(pdf_path)

        if req.output_format in ("jpg", "both"):
            jpg_path = job_out_dir / f"{base_stem}_{req.dpi}dpi.jpg"
            _render_sheet_jpg(photo_img, layout, jpg_path, req.dpi, req.cut_lines, req.cut_style)
            out_paths.append(jpg_path)

        if req.include_single_digital:
            single_path = job_out_dir / f"Фото_{preset['short_code']}_цифровое.jpg"
            single_img = photo_img if photo_img.mode in ("RGB", "L") else flatten_to_rgb(photo_img)
            try:
                single_kw = {
                    "format": "JPEG",
                    "quality": 96,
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
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
            for p in out_paths:
                zf.write(p, arcname=p.name)
        zip_url = f"/api/jobs/{quote(job_id, safe='')}/download/{_encode_url_path(zip_path.name)}"

    return artifacts, zip_url, layout
