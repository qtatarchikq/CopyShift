from __future__ import annotations

import io
import math
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, cast

from PIL import Image, ImageEnhance, ImageFilter, ImageOps

from app.converters.capabilities import ensure_heif_registered, is_avif_save_available
from app.models import ConversionOptions

MM_TO_PT = 72.0 / 25.4

PAGE_SIZES_MM = {
    "a4_portrait": (210.0, 297.0),
    "a4_landscape": (297.0, 210.0),
    "a4_auto": (210.0, 297.0),
    "a3_auto": (297.0, 420.0),
    "photo_10x15": (100.0, 150.0),
}

RESIZE_TARGETS = {
    "a4_300": (2480, 3508),
    "photo_10x15": (1181, 1772),
    "max_2560": (2560, 2560),
    "max_1920": (1920, 1920),
}

_SVG_HEAD_PROBE_BYTES = 4096
_SVG_RENDER_MAX_SIDE = 8192.0
_EXIF_TAG_ORIENTATION = 274
_THUMB_LOAD_DPI = 150
_THUMB_JPEG_QUALITY = 82
# JPEG quality caps when re-encoding an image into a PDF page
_PDF_EMBED_Q_CAP_MEDIUM = 76
_PDF_EMBED_Q_CAP_STRONG = 60
# ICO export limits
_ICO_MAX_SIDE = 256
_ICO_MIN_SIDE = 16
_ICO_SIZES = (16, 24, 32, 48, 64, 128, 256)
# Target-size encoder tuning (see save_with_target_size)
_TARGET_SIZE_MIN_BYTES = 1024
_QUALITY_FLOOR = 35
_QUALITY_SEARCH_CAP = 95
_QUALITY_DEFAULT = 92
_JPEG_SUBSAMPLING_THRESHOLD = 90
_FALLBACK_PROBE_QUALITY = 75
_MAX_DOWNSAMPLE_ROUNDS = 4
_MIN_EDGE_PX = 16
_DOWNSAMPLE_RATIO_MARGIN = 0.97


def load_image(src_path: Path, dpi: int = 300, *, max_side: Optional[int] = None) -> Image.Image:
    """Load any supported raster or SVG image with automatic EXIF orientation fix and minimal RAM.

    With `max_side`, JPEG sources are decoded through Pillow's `draft()` mode: libjpeg's DCT
    scaling (1/2, 1/4, 1/8) is applied before decoding, so a 24 MP photo that is only needed at
    preview size is never decoded pixel-for-pixel. Non-JPEG formats are unaffected.
    """
    ext = src_path.suffix.lower().lstrip(".")
    if ext in ("heic", "heif"):
        ensure_heif_registered()

    if ext == "svg":
        import pymupdf

        raw_svg = src_path.read_bytes()
        head_lower = raw_svg[:_SVG_HEAD_PROBE_BYTES].lower()
        if b"<!entity" in head_lower:
            raise ValueError("SVG содержит небезопасные XML-сущности (<!ENTITY>) и был отклонён.")

        doc = pymupdf.open(stream=raw_svg, filetype="svg")
        try:
            if len(doc) == 0 or doc[0].rect.width < 1 or doc[0].rect.height < 1:
                raise ValueError("SVG-файл пустой или имеет нулевой размер.")
            pdf_bytes = doc.convert_to_pdf()
        finally:
            doc.close()
        pdf_doc = pymupdf.open("pdf", pdf_bytes)
        try:
            page = pdf_doc[0]
            max_dim = max(1.0, float(page.rect.width), float(page.rect.height))
            scale = max(0.05, min(max(1.0, dpi / 72.0), _SVG_RENDER_MAX_SIDE / max_dim))
            pix = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=True)
            img = Image.frombytes("RGBA", (pix.width, pix.height), pix.samples)
            del pix
            return img
        finally:
            pdf_doc.close()

    with Image.open(src_path) as raw:
        if max_side is not None and ext in ("jpg", "jpeg"):
            # draft() only reduces when BOTH decoded dimensions cover the requested size, so
            # ask for the actual frame scaled to `max_side` (not a square): a landscape photo
            # then still decodes at 1/2 instead of falling back to full resolution. EXIF
            # transpose runs afterwards.
            w, h = raw.size
            ratio = min(1.0, max_side / float(max(w, h, 1)))
            raw.draft("RGB", (max(1, int(w * ratio)), max(1, int(h * ratio))))
        raw.load()
        transposed = ImageOps.exif_transpose(raw)
        # Avoid allocating a redundant copy if exif_transpose already created a new image
        if transposed is raw:
            return raw.copy()
        return transposed


def probe_image(src_path: Path) -> Tuple[Optional[int], Optional[int]]:
    """Fast header-only dimension probe without decoding pixels."""
    ext = src_path.suffix.lower().lstrip(".")
    if ext in ("heic", "heif"):
        ensure_heif_registered()
    if ext == "svg":
        try:
            import pymupdf

            raw_svg = src_path.read_bytes()
            if b"<!entity" in raw_svg[:_SVG_HEAD_PROBE_BYTES].lower():
                return None, None
            doc = pymupdf.open(stream=raw_svg, filetype="svg")
            try:
                if len(doc) == 0:
                    return None, None
                rect = doc[0].rect
                return int(round(rect.width)), int(round(rect.height))
            finally:
                doc.close()
        except Exception:
            return None, None
    try:
        with Image.open(src_path) as raw:
            w, h = raw.size
            exif = raw.getexif()
            orientation = exif.get(_EXIF_TAG_ORIENTATION, 1) if exif else 1
            if orientation in (5, 6, 7, 8):
                w, h = h, w
            return w, h
    except Exception:
        return None, None


def create_image_thumbnail(src_path: Path, thumb_path: Path, max_size: int = 240) -> bool:
    img: Optional[Image.Image] = None
    rgb: Optional[Image.Image] = None
    try:
        img = load_image(src_path, dpi=_THUMB_LOAD_DPI, max_side=max_size)
        rgb = flatten_to_rgb(img)
        rgb.thumbnail((max_size, max_size), Image.Resampling.LANCZOS)
        rgb.save(thumb_path, format="JPEG", quality=_THUMB_JPEG_QUALITY, optimize=True)
        return True
    except Exception:
        return False
    finally:
        if rgb is not None and rgb is not img:
            rgb.close()
        if img is not None:
            img.close()


def flatten_to_rgb(img: Image.Image, bg_color: Tuple[int, int, int] = (255, 255, 255)) -> Image.Image:
    """Flatten RGBA/LA/P/16-bit images cleanly onto a crisp white sheet for printing/JPEG."""
    if img.mode == "RGB":
        return img
    if img.mode in ("I;16", "I;16B", "I;16L", "I;16N"):
        # Pillow's point() for I;16 requires an affine expression (x * scale + offset)
        gray8 = img.point(lambda x: x * (1.0 / 256.0)).convert("L")
        try:
            return gray8.convert("RGB")
        finally:
            gray8.close()
    if img.mode in ("I", "F"):
        # For "I"/"F" modes Pillow always returns a (float, float) extrema pair.
        lo, hi = cast("Tuple[float, float]", img.getextrema())
        if not (math.isfinite(lo) and math.isfinite(hi)):
            lo, hi = 0.0, 255.0
        span = float(hi - lo) if hi > lo else 1.0
        scale = 255.0 / span
        gray8 = img.point(lambda x: (x - lo) * scale).convert("L")
        try:
            return gray8.convert("RGB")
        finally:
            gray8.close()
    if img.mode in ("L", "CMYK", "1"):
        return img.convert("RGB")
    if img.mode in ("RGBA", "LA", "PA", "RGBa") or (img.mode == "P" and "transparency" in img.info):
        rgba = img.convert("RGBA")
        try:
            background = Image.new("RGB", rgba.size, bg_color)
            background.paste(rgba, mask=rgba.getchannel("A"))
            return background
        finally:
            if rgba is not img:
                rgba.close()
    return img.convert("RGB")


def _histogram_percentile(hist: List[int], pct: float) -> int:
    total = sum(hist)
    if total <= 0:
        return 0
    target = total * (pct / 100.0)
    acc = 0
    for val, count in enumerate(hist):
        acc += count
        if acc >= target:
            return val
    return 255


def enhance_bw_scan(img: Image.Image) -> Image.Image:
    """
    Zero-numpy copy-center document scan optimizer using C-backed Pillow LUT:
    - Converts phone photos/scans to clean grayscale
    - Whitens gray paper background (saving laser toner!)
    - Darkens ink/text and sharpens edges for crisp printing
    """
    rgb = flatten_to_rgb(img)
    gray = rgb.convert("L")
    if rgb is not img:
        rgb.close()

    try:
        hist = gray.histogram()
        low = _histogram_percentile(hist, 2.5)
        high = _histogram_percentile(hist, 86.0)

        if high - low < 20:
            stretched = ImageOps.autocontrast(gray, cutoff=1)
        else:
            span = float(high - low)
            lut = []
            for i in range(256):
                norm = (i - low) / span
                if norm <= 0.0:
                    lut.append(0)
                elif norm >= 0.84:
                    lut.append(255)
                else:
                    lut.append(int(norm * 255.0 + 0.5))
            stretched = gray.point(lut)
    finally:
        gray.close()

    try:
        sharp = stretched.filter(ImageFilter.UnsharpMask(radius=1.2, percent=135, threshold=3))
    finally:
        stretched.close()

    try:
        return ImageEnhance.Contrast(sharp).enhance(1.12)
    finally:
        sharp.close()


def apply_image_transforms(img: Image.Image, options: ConversionOptions) -> Image.Image:
    """Apply rotation, resize, and color mode while closing replaced intermediates."""
    cur = img

    if options.rotation in (90, 180, 270):
        rotated = cur.rotate(-options.rotation, expand=True)
        if cur is not img:
            cur.close()
        cur = rotated

    if options.resize_preset == "custom" and (options.custom_width or options.custom_height):
        if cur.mode in ("P", "1"):
            conv = cur.convert("RGBA") if (cur.mode == "P" and "transparency" in cur.info) else flatten_to_rgb(cur)
            if cur is not img:
                cur.close()
            cur = conv
        cw = options.custom_width or cur.width
        ch = options.custom_height or cur.height
        if cur is img:
            cur = cur.copy()
        cur.thumbnail((cw, ch), Image.Resampling.LANCZOS)
    elif options.resize_preset in RESIZE_TARGETS:
        if cur.mode in ("P", "1"):
            conv = cur.convert("RGBA") if (cur.mode == "P" and "transparency" in cur.info) else flatten_to_rgb(cur)
            if cur is not img:
                cur.close()
            cur = conv
        tw, th = RESIZE_TARGETS[options.resize_preset]
        if (cur.width > cur.height and tw < th) or (cur.height > cur.width and tw > th):
            tw, th = th, tw
        if cur is img:
            cur = cur.copy()
        cur.thumbnail((tw, th), Image.Resampling.LANCZOS)

    if options.color_mode == "grayscale":
        rgb = flatten_to_rgb(cur)
        gray = rgb.convert("L")
        if rgb is not cur:
            rgb.close()
        if cur is not img:
            cur.close()
        cur = gray
    elif options.color_mode == "bw_scan":
        bw = enhance_bw_scan(cur)
        if cur is not img:
            cur.close()
        cur = bw

    return cur


def _resolve_page_rect_pt(
    img_w: int,
    img_h: int,
    page_size: str,
    dpi: int,
) -> Tuple[float, float]:
    if page_size == "original":
        scale = 72.0 / max(72, dpi)
        return max(1.0, img_w * scale), max(1.0, img_h * scale)

    w_mm, h_mm = PAGE_SIZES_MM.get(page_size, (210.0, 297.0))
    if page_size in ("a4_auto", "a3_auto", "photo_10x15"):
        if img_w > img_h and w_mm < h_mm:
            w_mm, h_mm = h_mm, w_mm
        elif img_h > img_w and w_mm > h_mm:
            w_mm, h_mm = h_mm, w_mm

    return w_mm * MM_TO_PT, h_mm * MM_TO_PT


def append_image_page_to_pdf(
    pdf_doc,
    img: Image.Image,
    options: ConversionOptions,
) -> None:
    """Encode an image efficiently and place it onto a new page in pdf_doc."""
    import pymupdf

    work_img = img if img.mode in ("RGB", "L") else flatten_to_rgb(img)
    buf = io.BytesIO()
    try:
        page_w, page_h = _resolve_page_rect_pt(work_img.width, work_img.height, options.page_size, options.dpi)
        page = pdf_doc.new_page(width=page_w, height=page_h)

        margin_pt = 0.0 if options.page_size == "original" else options.page_margin_mm * MM_TO_PT
        avail_w = page_w if margin_pt <= 0 else max(1.0, page_w - 2 * margin_pt)
        avail_h = page_h if margin_pt <= 0 else max(1.0, page_h - 2 * margin_pt)

        img_ratio = work_img.width / max(1, work_img.height)
        box_ratio = avail_w / avail_h

        cropped_cover: Optional[Image.Image] = None
        if options.fit_mode == "cover":
            # Center-crop cleanly to the exact printable box ratio so margins are never violated
            iw, ih = work_img.size
            if img_ratio > box_ratio:
                keep_w = max(1, int(round(ih * box_ratio)))
                left = max(0, (iw - keep_w) // 2)
                cropped_cover = work_img.crop((left, 0, min(iw, left + keep_w), ih))
            elif img_ratio < box_ratio:
                keep_h = max(1, int(round(iw / box_ratio)))
                top = max(0, (ih - keep_h) // 2)
                cropped_cover = work_img.crop((0, top, iw, min(ih, top + keep_h)))
            enc_img = cropped_cover if cropped_cover is not None else work_img
            target_rect = pymupdf.Rect(margin_pt, margin_pt, margin_pt + avail_w, margin_pt + avail_h)
        else:
            enc_img = work_img
            if img_ratio > box_ratio:
                draw_w = avail_w
                draw_h = avail_w / img_ratio
            else:
                draw_h = avail_h
                draw_w = avail_h * img_ratio
            x0 = (page_w - draw_w) / 2.0
            y0 = (page_h - draw_h) / 2.0
            target_rect = pymupdf.Rect(x0, y0, x0 + draw_w, y0 + draw_h)

        try:
            if options.quality >= 100 and options.color_mode != "original":
                enc_img.save(buf, format="PNG", optimize=True)
            else:
                q = options.quality
                if options.pdf_compress == "medium":
                    q = min(q, _PDF_EMBED_Q_CAP_MEDIUM)
                elif options.pdf_compress == "strong":
                    q = min(q, _PDF_EMBED_Q_CAP_STRONG)
                enc_img.save(buf, format="JPEG", quality=q, optimize=True, progressive=False)
            page.insert_image(target_rect, stream=buf.getvalue())
        finally:
            if cropped_cover is not None:
                cropped_cover.close()
    finally:
        buf.close()
        if work_img is not img:
            work_img.close()


def _extract_safe_metadata(raw_img: Image.Image) -> Tuple[Optional[bytes], Optional[bytes]]:
    """Extract normalized EXIF (with Orientation reset to 1) and ICC profile from a loaded image."""
    exif_bytes: Optional[bytes] = None
    try:
        exif = raw_img.getexif()
        if exif:
            # Pixels are already rotated by exif_transpose(); keep Orientation=1 so viewers never double-rotate
            if _EXIF_TAG_ORIENTATION in exif:
                exif[_EXIF_TAG_ORIENTATION] = 1
            raw_exif = exif.tobytes()
            if raw_exif:
                exif_bytes = raw_exif
    except Exception:
        exif_bytes = None

    icc_raw = raw_img.info.get("icc_profile")
    icc_bytes = bytes(icc_raw) if isinstance(icc_raw, (bytes, bytearray)) and len(icc_raw) > 0 else None
    return exif_bytes, icc_bytes


def _clear_image_info_metadata(img: Image.Image) -> None:
    """Remove lingering EXIF/ICC/XMP/comment metadata from Pillow image.info before saving."""
    for key in ("exif", "icc_profile", "xmp", "XML:com.adobe.xmp", "comment", "photoshop", "iptc"):
        img.info.pop(key, None)


def _compatible_icc_profile(icc_bytes: Optional[bytes], mode: str) -> Optional[bytes]:
    """Return icc_bytes only when its ICC header color space matches output image mode."""
    if not icc_bytes or len(icc_bytes) < 20:
        return None
    space = icc_bytes[16:20]
    if mode in ("RGB", "RGBA"):
        return icc_bytes if space == b"RGB " else None
    if mode == "CMYK":
        return icc_bytes if space == b"CMYK" else None
    if mode in ("L", "LA"):
        return icc_bytes if space == b"GRAY" else None
    return None


def _has_alpha_channel(img: Image.Image) -> bool:
    return img.mode in ("RGBA", "LA", "PA", "RGBa") or (img.mode == "P" and "transparency" in img.info)


def _attach_preserved_metadata(
    kwargs: Dict[str, Any],
    exif_bytes: Optional[bytes],
    icc_bytes: Optional[bytes],
    mode: str,
) -> None:
    """Add preserved EXIF/ICC profile to save kwargs; skip ICC incompatible with the output mode."""
    if exif_bytes:
        kwargs["exif"] = exif_bytes
    safe_icc = _compatible_icc_profile(icc_bytes, mode)
    if safe_icc:
        kwargs["icc_profile"] = safe_icc


def save_with_target_size(
    img: Image.Image,
    out_path: Path,
    fmt: str,
    target_kb: int,
    save_kwargs: Dict[str, Any],
) -> None:
    """Write a JPEG/WebP image at or below ``target_kb`` using binary search over quality.

    Probes are encoded in memory so the final file is written exactly once; the
    quality floor of 35 keeps the result readable while the search stays O(log n).
    """
    target_bytes = max(_TARGET_SIZE_MIN_BYTES, int(target_kb) * 1024)
    fmt_upper = "JPEG" if fmt in ("jpg", "jpeg") else "WEBP"
    kwargs = {k: v for k, v in save_kwargs.items() if k not in ("format", "quality", "subsampling")}

    def _probe(probe_img: Image.Image, quality: int) -> bytes:
        probe_kwargs = dict(kwargs)
        if fmt_upper == "JPEG" and probe_img.mode == "RGB":
            probe_kwargs["subsampling"] = 0 if quality >= _JPEG_SUBSAMPLING_THRESHOLD else 2
        buf = io.BytesIO()
        try:
            probe_img.save(buf, format=fmt_upper, quality=quality, **probe_kwargs)
            return buf.getvalue()
        finally:
            buf.close()

    hi = max(_QUALITY_FLOOR, min(_QUALITY_SEARCH_CAP, int(save_kwargs.get("quality", _QUALITY_DEFAULT))))
    lo = _QUALITY_FLOOR
    best: Optional[bytes] = None
    while lo <= hi:
        q = (lo + hi) // 2
        data = _probe(img, q)
        if len(data) <= target_bytes:
            best = data
            lo = q + 1
        else:
            hi = q - 1
    if best is None:
        # Very large photos can exceed the cap even at the quality floor: shrink
        # proportionally until the encoded size fits, then fall back to q=35.
        work = img
        try:
            for _ in range(_MAX_DOWNSAMPLE_ROUNDS):
                data = _probe(work, _FALLBACK_PROBE_QUALITY)
                if len(data) <= target_bytes:
                    best = data
                    break
                ratio = (target_bytes / max(1, len(data))) ** 0.5 * _DOWNSAMPLE_RATIO_MARGIN
                new_size = (
                    max(_MIN_EDGE_PX, int(work.width * ratio)),
                    max(_MIN_EDGE_PX, int(work.height * ratio)),
                )
                if new_size[0] >= work.width and new_size[1] >= work.height:
                    new_size = (max(_MIN_EDGE_PX, work.width - 1), max(_MIN_EDGE_PX, work.height - 1))
                resized = work.resize(new_size, Image.Resampling.LANCZOS)
                if work is not img:
                    work.close()
                work = resized
            if best is None:
                best = _probe(work, _QUALITY_FLOOR)
        finally:
            if work is not img:
                work.close()
    out_path.write_bytes(best)


def convert_image_file(
    src_path: Path,
    out_dir: Path,
    stem: str,
    target_format: str,
    options: ConversionOptions,
) -> Tuple[List[Path], str]:
    """Convert an image file to target_format while freeing image buffers immediately."""
    fmt = target_format.lower().lstrip(".")
    if fmt == "jpeg":
        fmt = "jpg"

    raw_img = load_image(src_path, dpi=options.dpi)
    exif_bytes: Optional[bytes] = None
    icc_bytes: Optional[bytes] = None
    if not options.strip_metadata:
        exif_bytes, icc_bytes = _extract_safe_metadata(raw_img)
    try:
        img = apply_image_transforms(raw_img, options)
    except Exception:
        raw_img.close()
        raise
    if img is not raw_img:
        raw_img.close()
    if options.strip_metadata:
        _clear_image_info_metadata(img)

    dpi_tuple = (options.dpi, options.dpi)
    out_img: Optional[Image.Image] = None

    try:
        if fmt == "pdf":
            import pymupdf

            out_path = out_dir / f"{stem}.pdf"
            pdf_doc = pymupdf.open()
            try:
                append_image_page_to_pdf(pdf_doc, img, options)
                if options.strip_metadata:
                    pdf_doc.set_metadata({})
                    try:
                        pdf_doc.del_xml_metadata()
                    except Exception:
                        pass
                pdf_doc.save(str(out_path), garbage=4, deflate=True)
            finally:
                pdf_doc.close()
            return [out_path], "Pillow + PyMuPDF"

        if fmt == "jpg":
            out_path = out_dir / f"{stem}.jpg"
            out_img = img if img.mode == "L" else flatten_to_rgb(img)
            if options.strip_metadata:
                _clear_image_info_metadata(out_img)
            save_kwargs: Dict[str, Any] = {
                "format": "JPEG",
                "quality": options.quality,
                "optimize": True,
                "progressive": False,
                "dpi": dpi_tuple,
            }
            if options.quality >= 90 and out_img.mode == "RGB":
                save_kwargs["subsampling"] = 0
            if not options.strip_metadata:
                _attach_preserved_metadata(save_kwargs, exif_bytes, icc_bytes, out_img.mode)
            if options.target_kb > 0:
                save_with_target_size(out_img, out_path, "jpg", options.target_kb, save_kwargs)
            else:
                out_img.save(out_path, **save_kwargs)
            return [out_path], "Pillow (JPEG)"

        if fmt == "png":
            out_path = out_dir / f"{stem}.png"
            if img.mode in ("1", "L", "LA", "P", "RGB", "RGBA", "I;16", "I;16B"):
                out_img = img
            elif img.mode in ("PA", "RGBa"):
                out_img = img.convert("RGBA")
            else:
                out_img = flatten_to_rgb(img)
            if options.strip_metadata:
                _clear_image_info_metadata(out_img)
            png_kwargs: Dict[str, Any] = {
                "format": "PNG",
                # ``optimize=True`` brute-forces row filters: ~4-5x slower for the same
                # file size on large pages, so rely on the zlib level alone.
                "optimize": False,
                "compress_level": 6,
                "dpi": dpi_tuple,
            }
            if not options.strip_metadata:
                _attach_preserved_metadata(png_kwargs, exif_bytes, icc_bytes, out_img.mode)
            out_img.save(out_path, **png_kwargs)
            return [out_path], "Pillow (PNG)"

        if fmt == "webp":
            out_path = out_dir / f"{stem}.webp"
            if img.mode in ("RGB", "RGBA", "L"):
                out_img = img
            elif _has_alpha_channel(img):
                out_img = img.convert("RGBA")
            else:
                out_img = flatten_to_rgb(img)
            if options.strip_metadata:
                _clear_image_info_metadata(out_img)
            webp_kwargs: Dict[str, Any] = {
                "format": "WEBP",
                "quality": options.quality,
                "method": 4,
                "lossless": (options.quality == 100),
            }
            if not options.strip_metadata:
                _attach_preserved_metadata(webp_kwargs, exif_bytes, icc_bytes, out_img.mode)
            if options.target_kb > 0:
                webp_kwargs["lossless"] = False
                save_with_target_size(out_img, out_path, "webp", options.target_kb, webp_kwargs)
            else:
                out_img.save(out_path, **webp_kwargs)
            return [out_path], "Pillow (WebP)"

        if fmt == "tiff":
            out_path = out_dir / f"{stem}.tiff"
            if img.mode in ("RGB", "RGBA", "L", "CMYK"):
                out_img = img
            elif _has_alpha_channel(img):
                out_img = img.convert("RGBA")
            else:
                out_img = flatten_to_rgb(img)
            if options.strip_metadata:
                _clear_image_info_metadata(out_img)
            tiff_kwargs: Dict[str, Any] = {
                "format": "TIFF",
                "compression": "tiff_deflate",
                "dpi": dpi_tuple,
            }
            if not options.strip_metadata:
                _attach_preserved_metadata(tiff_kwargs, exif_bytes, icc_bytes, out_img.mode)
            out_img.save(out_path, **tiff_kwargs)
            return [out_path], "Pillow (TIFF)"

        if fmt == "bmp":
            out_path = out_dir / f"{stem}.bmp"
            out_img = img if img.mode == "L" else flatten_to_rgb(img)
            out_img.save(out_path, format="BMP", dpi=dpi_tuple)
            return [out_path], "Pillow (BMP)"

        if fmt == "ico":
            out_path = out_dir / f"{stem}.ico"
            if img.mode in ("I;16", "I;16B", "I;16L", "I;16N", "I", "F"):
                norm_rgb = flatten_to_rgb(img)
                try:
                    out_img = norm_rgb.convert("RGBA")
                finally:
                    if norm_rgb is not img:
                        norm_rgb.close()
            else:
                out_img = img.convert("RGBA")
            # Downscale to max 256px BEFORE squaring to avoid allocating a huge temporary RGBA canvas
            out_img.thumbnail((_ICO_MAX_SIDE, _ICO_MAX_SIDE), Image.Resampling.LANCZOS)
            side = max(_ICO_MIN_SIDE, max(out_img.width, out_img.height))
            square = Image.new("RGBA", (side, side), (0, 0, 0, 0))
            try:
                square.paste(out_img, ((side - out_img.width) // 2, (side - out_img.height) // 2))
                sizes = [(s, s) for s in _ICO_SIZES if s <= side] or [(side, side)]
                square.save(out_path, format="ICO", sizes=sizes)
            finally:
                square.close()
            return [out_path], "Pillow (ICO)"

        if fmt == "avif":
            if is_avif_save_available():
                out_path = out_dir / f"{stem}.avif"
                if img.mode in ("RGB", "RGBA"):
                    out_img = img
                elif _has_alpha_channel(img):
                    out_img = img.convert("RGBA")
                else:
                    out_img = flatten_to_rgb(img)
                if options.strip_metadata:
                    _clear_image_info_metadata(out_img)
                avif_kwargs: Dict[str, Any] = {"format": "AVIF", "quality": options.quality}
                if not options.strip_metadata:
                    _attach_preserved_metadata(avif_kwargs, exif_bytes, icc_bytes, out_img.mode)
                out_img.save(out_path, **avif_kwargs)
                return [out_path], "Pillow (AVIF)"
            raise ValueError("Кодирование в AVIF недоступно — используйте WebP или JPG.")

        if fmt in ("heic", "heif"):
            if ensure_heif_registered():
                out_path = out_dir / f"{stem}.heic"
                out_img = flatten_to_rgb(img)
                if options.strip_metadata:
                    _clear_image_info_metadata(out_img)
                heif_kwargs: Dict[str, Any] = {"format": "HEIF", "quality": options.quality}
                if not options.strip_metadata:
                    _attach_preserved_metadata(heif_kwargs, exif_bytes, icc_bytes, out_img.mode)
                out_img.save(out_path, **heif_kwargs)
                return [out_path], "pillow-heif"
            raise ValueError("Кодирование в HEIC недоступно — установите pillow-heif.")

        raise ValueError(f"Неподдерживаемый целевой формат изображения: {target_format}")
    finally:
        if out_img is not None and out_img is not img:
            out_img.close()
        img.close()
