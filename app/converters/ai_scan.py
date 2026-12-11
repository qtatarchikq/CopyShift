"""Local ONNX document perspective detector (DocAligner) and pure-NumPy/Pillow scan cleaner (zero OpenCV)."""
from __future__ import annotations

import math
import threading
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from PIL import Image, ImageEnhance, ImageFilter

from app.converters.ai_models import DEFAULT_SCAN_MODEL, get_onnx_session, resolve_model_id
from app.converters.images import append_image_page_to_pdf, flatten_to_rgb
from app.models import ConversionOptions

PointNorm = Tuple[float, float]
DEFAULT_FULL_QUAD: List[PointNorm] = [(0.02, 0.02), (0.98, 0.02), (0.98, 0.98), (0.02, 0.98)]

SCAN_MODES: List[Tuple[str, str, str]] = [
    ("color_clean", "Чистый цвет (печать/подписи)", "Убирает тени и серую бумагу, сохраняя синие печати, штампы и подписи"),
    ("bw_scanner", "Ч/Б как сканер", "Белоснежный фон и чёткий чёрный текст — экономит тонер при печати"),
    ("soft_shadow", "Мягкое осветление", "Деликатное выравнивание теней для глянцевых бланков, справок и фото"),
    ("warp_only", "Только перспектива", "Выравнивает геометрию листа без изменения исходных цветов"),
]


def order_quad_points(pts: Sequence[PointNorm]) -> List[PointNorm]:
    """Order 4 arbitrary 2D points consistently into [TL, TR, BR, BL]."""
    if len(pts) != 4:
        return list(DEFAULT_FULL_QUAD)
    clamped = [(max(0.0, min(1.0, float(x))), max(0.0, min(1.0, float(y)))) for x, y in pts]
    sums = [x + y for x, y in clamped]
    diffs = [y - x for x, y in clamped]
    tl = clamped[min(range(4), key=lambda i: sums[i])]
    br = clamped[max(range(4), key=lambda i: sums[i])]
    tr = clamped[min(range(4), key=lambda i: diffs[i])]
    bl = clamped[max(range(4), key=lambda i: diffs[i])]
    # Guard against duplicate index selection on degenerate quads
    chosen = [tl, tr, br, bl]
    if len({(round(x, 5), round(y, 5)) for x, y in chosen}) < 4:
        # Sort by angle around centroid
        cx = sum(x for x, _ in clamped) / 4.0
        cy = sum(y for _, y in clamped) / 4.0
        by_ang = sorted(clamped, key=lambda p: math.atan2(p[1] - cy, p[0] - cx))
        # Rotate so TL (min x+y) is first
        start = min(range(4), key=lambda i: by_ang[i][0] + by_ang[i][1])
        chosen = by_ang[start:] + by_ang[:start]
    return chosen


def _quad_area_norm(quad: Sequence[PointNorm]) -> float:
    """Shoelace polygon area in normalized [0..1]^2 image space."""
    if len(quad) != 4:
        return 0.0
    area2 = 0.0
    for i in range(4):
        x1, y1 = quad[i]
        x2, y2 = quad[(i + 1) % 4]
        area2 += x1 * y2 - x2 * y1
    return abs(area2) * 0.5


def _is_convex_quad(quad: Sequence[PointNorm]) -> bool:
    if len(quad) != 4:
        return False
    signs: List[float] = []
    for i in range(4):
        x0, y0 = quad[i]
        x1, y1 = quad[(i + 1) % 4]
        x2, y2 = quad[(i + 2) % 4]
        cross = (x1 - x0) * (y2 - y1) - (y1 - y0) * (x2 - x1)
        if abs(cross) < 1e-6:
            return False
        signs.append(cross)
    return all(s > 0 for s in signs) or all(s < 0 for s in signs)


def _extract_corner_from_heatmap(hm: Any) -> Tuple[PointNorm, float]:
    """Extract sub-pixel normalized corner (x, y) and peak confidence from a single 2D DocAligner heatmap."""
    import numpy as np

    h, w = hm.shape
    pmax = float(hm.max())
    if pmax <= 1e-6:
        return (0.5, 0.5), 0.0

    # Restrict centroid computation to the strong peak region so stray distant noise never pulls the corner
    thr = max(0.25, pmax * 0.50)
    ys, xs = np.where(hm >= thr)
    if xs.size == 0:
        flat_idx = int(np.argmax(hm))
        py, px = divmod(flat_idx, w)
        return ((px + 0.5) / w, (py + 0.5) / h), pmax

    # Keep pixels near the global peak to reject secondary false-positive blobs
    peak_idx = int(np.argmax(hm))
    peak_y, peak_x = divmod(peak_idx, w)
    rad = max(6.0, min(w, h) * 0.16)
    near = ((xs - peak_x) ** 2 + (ys - peak_y) ** 2) <= (rad * rad)
    if np.any(near):
        xs = xs[near]
        ys = ys[near]

    weights = hm[ys, xs].astype(np.float64)
    w_sum = float(weights.sum())
    if w_sum <= 0.0:
        return ((peak_x + 0.5) / w, (peak_y + 0.5) / h), pmax

    cx = float((xs * weights).sum() / w_sum)
    cy = float((ys * weights).sum() / w_sum)
    return (max(0.0, min(1.0, (cx + 0.5) / w)), max(0.0, min(1.0, (cy + 0.5) / h))), min(1.0, pmax)


def detect_document_corners(
    img: Image.Image,
    model_id: str = DEFAULT_SCAN_MODEL,
    on_progress: Optional[Callable[[Dict[str, Any]], None]] = None,
    cancel_event: Optional[threading.Event] = None,
) -> Tuple[List[PointNorm], float]:
    """
    Detect the 4 corners [TL, TR, BR, BL] of a photographed document using local DocAligner ONNX.
    Returns (corners_norm, confidence) where corners are normalized to [0..1].
    """
    import numpy as np

    mid = resolve_model_id(model_id)
    if cancel_event is not None and cancel_event.is_set():
        raise InterruptedError("Поиск углов документа отменён.")

    session = get_onnx_session(mid, on_progress=on_progress, cancel_event=cancel_event)
    rgb = flatten_to_rgb(img)
    resized = rgb.resize((256, 256), Image.Resampling.BILINEAR)
    try:
        # DocAligner ONNX models (FastViT-SA24 & LCNet-100) expect RGB float32 normalized to [-1..1] in NCHW
        arr_rgb = (np.asarray(resized, dtype=np.float32) / 127.5) - 1.0
        inp = np.ascontiguousarray(arr_rgb.transpose((2, 0, 1))[None, :, :, :], dtype=np.float32)

        input_name = session.get_inputs()[0].name
        outputs = session.run(None, {input_name: inp})
        heatmaps = np.asarray(outputs[0], dtype=np.float32)
        if heatmaps.ndim == 4:
            heatmaps = heatmaps[0]

        if heatmaps.ndim != 3 or heatmaps.shape[0] < 4:
            return list(DEFAULT_FULL_QUAD), 0.0

        raw_pts: List[PointNorm] = []
        confs: List[float] = []
        for ch in range(4):
            pt, conf = _extract_corner_from_heatmap(heatmaps[ch])
            raw_pts.append(pt)
            confs.append(conf)

        ordered = order_quad_points(raw_pts)
        avg_conf = float(sum(confs) / 4.0)
        area = _quad_area_norm(ordered)
        if avg_conf < 0.25 or area < 0.06 or not _is_convex_quad(ordered):
            return list(DEFAULT_FULL_QUAD), round(avg_conf, 3)

        return ordered, round(avg_conf, 3)
    finally:
        resized.close()
        if rgb is not img:
            rgb.close()


def _solve_perspective_coeffs(
    dst_pts: Sequence[Tuple[float, float]],
    src_pts: Sequence[Tuple[float, float]],
) -> Tuple[float, ...]:
    """
    Compute the 8 PIL PERSPECTIVE transform coefficients mapping destination (x, y) -> source (X, Y):
        X = (a*x + b*y + c) / (g*x + h*y + 1)
        Y = (d*x + e*y + f) / (g*x + h*y + 1)
    """
    import numpy as np

    matrix: List[List[float]] = []
    rhs: List[float] = []
    for (dx, dy), (sx, sy) in zip(dst_pts, src_pts):
        matrix.append([dx, dy, 1.0, 0.0, 0.0, 0.0, -sx * dx, -sx * dy])
        rhs.append(sx)
        matrix.append([0.0, 0.0, 0.0, dx, dy, 1.0, -sy * dx, -sy * dy])
        rhs.append(sy)

    A = np.asarray(matrix, dtype=np.float64)
    B = np.asarray(rhs, dtype=np.float64)
    coeffs = np.linalg.solve(A, B)
    return tuple(float(c) for c in coeffs)


def warp_document_perspective(
    img: Image.Image,
    corners_norm: Sequence[PointNorm],
    lock_a4: bool = False,
    max_side: int = 4200,
) -> Image.Image:
    """Rectify a photographed document quadrilateral into a crisp flat rectangle via exact homography."""
    rgb = flatten_to_rgb(img)
    w, h = rgb.size
    try:
        quad = order_quad_points(corners_norm)
        if _quad_area_norm(quad) < 0.02 or not _is_convex_quad(quad):
            return rgb.copy()

        src_pts = [(x * w, y * h) for x, y in quad]
        tl, tr, br, bl = src_pts

        top_w = math.hypot(tr[0] - tl[0], tr[1] - tl[1])
        bot_w = math.hypot(br[0] - bl[0], br[1] - bl[1])
        left_h = math.hypot(bl[0] - tl[0], bl[1] - tl[1])
        right_h = math.hypot(br[0] - tr[0], br[1] - tr[1])

        dst_w = max(64.0, max(top_w, bot_w))
        dst_h = max(64.0, max(left_h, right_h))

        if lock_a4:
            a4_ratio = 210.0 / 297.0
            if dst_w >= dst_h:
                # Landscape A4
                dst_h = dst_w * a4_ratio
            else:
                # Portrait A4
                dst_w = dst_h * a4_ratio

        scale = min(1.0, float(max_side) / max(dst_w, dst_h))
        out_w = max(64, int(round(dst_w * scale)))
        out_h = max(64, int(round(dst_h * scale)))

        dst_pts = [
            (0.0, 0.0),
            (float(out_w - 1), 0.0),
            (float(out_w - 1), float(out_h - 1)),
            (0.0, float(out_h - 1)),
        ]
        try:
            coeffs = _solve_perspective_coeffs(dst_pts, src_pts)
        except Exception:
            return rgb.copy()
        return rgb.transform(
            (out_w, out_h),
            Image.Transform.PERSPECTIVE,
            coeffs,
            resample=Image.Resampling.BICUBIC,
        )
    finally:
        if rgb is not img:
            rgb.close()


def _estimate_illumination_field(rgb: Image.Image) -> Any:
    """
    Estimate smooth local paper illumination / shadow map using morphological MaxFilter + GaussianBlur
    on a downscaled proxy, then smoothly upscale back to full resolution (zero OpenCV!).
    """
    import numpy as np

    w, h = rgb.size
    proxy_max = 160
    scale = min(1.0, proxy_max / max(1, max(w, h)))
    pw = max(24, int(round(w * scale)))
    ph = max(24, int(round(h * scale)))

    small = rgb.resize((pw, ph), Image.Resampling.BILINEAR)
    try:
        # MaxFilter removes dark ink/text/stamps while preserving smooth shadows and warm paper tint
        closed = small.filter(ImageFilter.MaxFilter(size=11))
        try:
            blurred = closed.filter(ImageFilter.GaussianBlur(radius=6.0))
            try:
                bg_full = blurred.resize((w, h), Image.Resampling.BICUBIC)
                try:
                    return np.asarray(bg_full, dtype=np.float32)
                finally:
                    bg_full.close()
            finally:
                blurred.close()
        finally:
            closed.close()
    finally:
        small.close()


def clean_scan_image(
    img: Image.Image,
    mode: str = "color_clean",
    strength: float = 0.85,
    sharpen: bool = True,
) -> Image.Image:
    """
    Remove shadows, uneven phone lighting, and gray paper background while preserving
    colored stamps & handwritten signatures (in color_clean / soft_shadow) or producing
    toner-saving crisp black-and-white output (in bw_scanner).
    """
    import numpy as np

    rgb = flatten_to_rgb(img)
    try:
        if mode == "warp_only":
            return rgb.copy()

        s = max(0.0, min(1.0, float(strength)))
        src_arr = np.asarray(rgb, dtype=np.float32)
        bg_arr = _estimate_illumination_field(rgb)

        # Divide by smooth background illumination -> uniform bright white paper + intact ink colors!
        div = np.clip((src_arr / np.maximum(bg_arr, 18.0)) * 255.0, 0.0, 255.0)
        del bg_arr

        if mode == "soft_shadow":
            mix = 0.58 * s
            blended = src_arr * (1.0 - mix) + div * mix
            del src_arr, div
            out_u8 = np.clip(blended + 0.5, 0, 255).astype(np.uint8)
            del blended
            out_img = Image.fromarray(out_u8, mode="RGB")
            del out_u8
        elif mode == "bw_scanner":
            # Luminance from shadow-corrected RGB -> crisp scanner white/black level stretch
            lum = 0.299 * div[:, :, 0] + 0.587 * div[:, :, 1] + 0.114 * div[:, :, 2]
            del div
            if s < 0.99:
                orig_lum = 0.299 * src_arr[:, :, 0] + 0.587 * src_arr[:, :, 1] + 0.114 * src_arr[:, :, 2]
                lum = orig_lum * (1.0 - s) + lum * s
                del orig_lum
            del src_arr

            # White-point & black-point stretch (suppresses remaining gray speckles cleanly)
            lo = float(np.percentile(lum, 2.0))
            hi = float(np.percentile(lum, 86.0))
            if hi - lo < 22.0:
                lo = max(0.0, hi - 40.0)
                if hi - lo < 22.0:
                    hi = min(255.0, lo + 40.0)
            stretched = (lum - lo) / max(1.0, hi - lo)
            del lum
            # Push light paper >= 0.85 straight to pure 255 white (saves laser toner!)
            stretched = np.where(stretched >= 0.85, 1.0, stretched / 0.85)
            stretched = np.clip(stretched, 0.0, 1.0)
            # Gentle S-curve darkening ink for razor-sharp letters
            stretched = np.power(stretched, 1.15)
            bw_u8 = (stretched * 255.0 + 0.5).astype(np.uint8)
            del stretched
            gray_img = Image.fromarray(bw_u8, mode="L")
            del bw_u8
            try:
                out_img = gray_img.convert("RGB")
            finally:
                gray_img.close()
        else:
            # "color_clean": clean white paper while keeping blue stamps, red seals, and colored signatures vivid!
            blended = src_arr * (1.0 - s) + div * s
            del src_arr, div
            # Gentle white-point lift: only near-neutral bright paper pixels snap to crisp white
            lum = 0.299 * blended[:, :, 0] + 0.587 * blended[:, :, 1] + 0.114 * blended[:, :, 2]
            chroma = np.max(blended, axis=2) - np.min(blended, axis=2)
            paper_mask = (lum > 218.0) & (chroma < 26.0)
            # Smoothly lift neutral paper to pure 255 without washing out colored stamps
            lift = np.clip((lum - 210.0) / 36.0, 0.0, 1.0) * (1.0 - np.clip(chroma / 32.0, 0.0, 1.0)) * s
            del lum, chroma
            lifted = blended + (255.0 - blended) * lift[:, :, None]
            del blended, lift
            lifted[paper_mask] = np.clip(lifted[paper_mask] * 1.03 + 4.0, 0.0, 255.0)
            del paper_mask
            # Slight ink contrast boost on dark text
            out_u8 = np.clip(lifted + 0.5, 0, 255).astype(np.uint8)
            del lifted
            out_img = Image.fromarray(out_u8, mode="RGB")
            del out_u8
            enh = ImageEnhance.Contrast(out_img).enhance(1.0 + 0.10 * s)
            out_img.close()
            out_img = enh

        if sharpen:
            pct = 135 if mode == "bw_scanner" else 105
            sharp = out_img.filter(ImageFilter.UnsharpMask(radius=1.1, percent=pct, threshold=3))
            out_img.close()
            out_img = sharp

        return out_img
    finally:
        if rgb is not img:
            rgb.close()


def process_scan_image(
    img: Image.Image,
    corners_norm: Optional[Sequence[PointNorm]] = None,
    auto_perspective: bool = True,
    model_id: str = DEFAULT_SCAN_MODEL,
    lock_a4: bool = False,
    clean_mode: str = "color_clean",
    strength: float = 0.85,
    sharpen: bool = True,
    on_progress: Optional[Callable[[Dict[str, Any]], None]] = None,
    cancel_event: Optional[threading.Event] = None,
) -> Tuple[Image.Image, List[PointNorm], float]:
    """Full document scan cleanup pipeline: detect corners (if needed) -> warp perspective -> clean shadows."""
    detected_conf = 1.0
    used_corners = list(corners_norm) if corners_norm is not None else list(DEFAULT_FULL_QUAD)

    if auto_perspective:
        if corners_norm is None:
            used_corners, detected_conf = detect_document_corners(
                img,
                model_id=model_id,
                on_progress=on_progress,
                cancel_event=cancel_event,
            )
        warped = warp_document_perspective(img, used_corners, lock_a4=lock_a4)
    else:
        flat = flatten_to_rgb(img)
        warped = flat.copy() if flat is img else flat

    try:
        cleaned = clean_scan_image(warped, mode=clean_mode, strength=strength, sharpen=sharpen)
        return cleaned, used_corners, detected_conf
    finally:
        warped.close()


def save_scan_image_file(
    img: Image.Image,
    out_dir: Path,
    stem: str,
    output_format: str = "pdf",
    quality: int = 92,
) -> Path:
    """Save a single cleaned scan image as JPG, PNG, or A4 PDF (300 DPI)."""
    fmt = (output_format or "pdf").lower().lstrip(".")
    if fmt == "jpeg":
        fmt = "jpg"
    out_dir.mkdir(parents=True, exist_ok=True)

    if fmt == "pdf":
        import pymupdf

        out_path = out_dir / f"{stem}_scan.pdf"
        opts = ConversionOptions(
            target_format="pdf",
            dpi=300,
            quality=quality,
            page_size="a4_auto",
            fit_mode="contain",
            page_margin_mm=5,
        )
        pdf_doc = pymupdf.open()
        try:
            append_image_page_to_pdf(pdf_doc, img, opts)
            pdf_doc.save(str(out_path), garbage=4, deflate=True)
        finally:
            pdf_doc.close()
        return out_path

    if fmt == "png":
        out_path = out_dir / f"{stem}_scan.png"
        # ``optimize=True`` only brute-forces row filters (≈4x slower, same size).
        img.save(out_path, format="PNG", optimize=False, compress_level=6, dpi=(300, 300))
        return out_path

    out_path = out_dir / f"{stem}_scan.jpg"
    rgb = flatten_to_rgb(img)
    try:
        rgb.save(
            out_path,
            format="JPEG",
            quality=max(75, min(100, int(quality))),
            optimize=True,
            subsampling=0 if quality >= 90 else 2,
            dpi=(300, 300),
        )
    finally:
        if rgb is not img:
            rgb.close()
    return out_path


def save_scans_merged_pdf(
    images: Sequence[Image.Image],
    out_path: Path,
    quality: int = 92,
) -> Path:
    """Save multiple cleaned scans into a single multi-page A4 PDF (300 DPI)."""
    import pymupdf

    out_path.parent.mkdir(parents=True, exist_ok=True)
    opts = ConversionOptions(
        target_format="pdf",
        dpi=300,
        quality=quality,
        page_size="a4_auto",
        fit_mode="contain",
        page_margin_mm=5,
    )
    pdf_doc = pymupdf.open()
    try:
        for img in images:
            append_image_page_to_pdf(pdf_doc, img, opts)
        pdf_doc.save(str(out_path), garbage=4, deflate=True)
    finally:
        pdf_doc.close()
        from app.converters.pdf_tools import release_pdf_memory

        release_pdf_memory()
    return out_path
