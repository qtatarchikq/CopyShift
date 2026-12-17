"""Local CPU tiled ONNX photo super-resolution (Real-ESRGAN 4x & SPAN 2x) with seamless overlap feathering."""
from __future__ import annotations

import threading
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple

from PIL import Image, ImageFilter

from app.converters.ai_models import DEFAULT_UPSCALE_MODEL, get_model_meta, get_onnx_session, resolve_model_id
from app.converters.images import flatten_to_rgb, load_image

_MSG_UPSCALE_CANCELLED = "Апскейл отменён пользователем."
# Edge weight of the linear feather ramp so overlapping upscaled tiles blend with zero visible seams
_FEATHER_EDGE_WEIGHT = 0.05
_SAVE_DPI = 300
_PNG_COMPRESS_LEVEL = 6
_JPG_QUALITY_FLOOR = 75
_JPG_SUBSAMPLING_THRESHOLD = 90


def _build_feather_mask(
    h: int,
    w: int,
    fade_left: int,
    fade_top: int,
    fade_right: int,
    fade_bottom: int,
) -> Any:
    """Build a smooth 2D linear feathering weight mask so overlapping upscaled tiles blend with zero seams."""
    import numpy as np

    wx = np.ones(w, dtype=np.float32)
    wy = np.ones(h, dtype=np.float32)

    if fade_left > 0:
        n = min(fade_left, w)
        wx[:n] = np.linspace(_FEATHER_EDGE_WEIGHT, 1.0, n, dtype=np.float32)
    if fade_right > 0:
        n = min(fade_right, w)
        wx[w - n :] = np.minimum(wx[w - n :], np.linspace(1.0, _FEATHER_EDGE_WEIGHT, n, dtype=np.float32))
    if fade_top > 0:
        n = min(fade_top, h)
        wy[:n] = np.linspace(_FEATHER_EDGE_WEIGHT, 1.0, n, dtype=np.float32)
    if fade_bottom > 0:
        n = min(fade_bottom, h)
        wy[h - n :] = np.minimum(wy[h - n :], np.linspace(1.0, _FEATHER_EDGE_WEIGHT, n, dtype=np.float32))

    return wy[:, None] * wx[None, :]


def _compute_tile_starts(length: int, tile_size: int, overlap: int) -> list[int]:
    if length <= tile_size:
        return [0]
    step = max(16, tile_size - overlap)
    starts = list(range(0, max(1, length - tile_size + 1), step))
    last = length - tile_size
    if starts[-1] < last:
        starts.append(last)
    return starts


def upscale_image_ai(
    img: Image.Image,
    model_id: str = DEFAULT_UPSCALE_MODEL,
    tile_size: int = 256,
    overlap: int = 16,
    sharpen_pct: int = 0,
    max_output_side: int = 6400,
    on_progress: Optional[Callable[[Dict[str, Any]], None]] = None,
    cancel_event: Optional[threading.Event] = None,
) -> Tuple[Image.Image, Dict[str, Any]]:
    """
    Upscale an image using local ONNX super-resolution (Real-ESRGAN 4× or SPAN 2×)
    with overlapping tiled inference, live per-tile progress, and instant cancellation.
    """
    import numpy as np

    mid = resolve_model_id(model_id)
    meta = get_model_meta(mid)
    scale = int(meta.get("scale", 2))

    if cancel_event is not None and cancel_event.is_set():
        raise InterruptedError(_MSG_UPSCALE_CANCELLED)

    session = get_onnx_session(mid, on_progress=on_progress, cancel_event=cancel_event)
    input_name = session.get_inputs()[0].name

    has_alpha = img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info)
    alpha_ch: Optional[Image.Image] = None
    if has_alpha:
        rgba_src = img.convert("RGBA")
        alpha_ch = rgba_src.getchannel("A")
        # Composite transparent background onto median opaque subject color to avoid dark/white edge halos
        rgba_arr = np.asarray(rgba_src, dtype=np.uint8)
        opaque = rgba_arr[:, :, 3] > 128
        if np.any(opaque):
            med = np.median(rgba_arr[opaque, :3], axis=0)
            matte_col = (int(med[0]), int(med[1]), int(med[2]))
        else:
            matte_col = (255, 255, 255)
        del rgba_arr, opaque
        rgb_src = Image.new("RGB", rgba_src.size, matte_col)
        rgb_src.paste(rgba_src, mask=alpha_ch)
        rgba_src.close()
    else:
        rgb_src = flatten_to_rgb(img)

    orig_w, orig_h = rgb_src.size
    capped = False
    work_rgb = rgb_src
    work_alpha = alpha_ch

    # Guard against OOM on very large input images when running 4x on office CPUs
    max_in_side = max(64, int(max_output_side // max(1, scale)))
    if max(orig_w, orig_h) > max_in_side:
        ratio = max_in_side / float(max(orig_w, orig_h))
        nw = max(16, int(round(orig_w * ratio)))
        nh = max(16, int(round(orig_h * ratio)))
        work_rgb = rgb_src.resize((nw, nh), Image.Resampling.LANCZOS)
        if work_alpha is not None:
            work_alpha = work_alpha.resize((nw, nh), Image.Resampling.LANCZOS)
        capped = True

    try:
        in_w, in_h = work_rgb.size
        out_w, out_h = in_w * scale, in_h * scale
        arr = np.asarray(work_rgb, dtype=np.float32) / 255.0

        eff_tile = max(64, min(int(tile_size), 512))
        eff_overlap = max(0, min(int(overlap), eff_tile // 4))

        xs = _compute_tile_starts(in_w, eff_tile, eff_overlap)
        ys = _compute_tile_starts(in_h, eff_tile, eff_overlap)
        total_tiles = len(xs) * len(ys)

        if total_tiles == 1:
            if cancel_event is not None and cancel_event.is_set():
                raise InterruptedError(_MSG_UPSCALE_CANCELLED)
            inp = np.ascontiguousarray(arr.transpose((2, 0, 1))[None, :, :, :], dtype=np.float32)
            del arr
            pred = session.run(None, {input_name: inp})[0]
            del inp
            pred_hwc = np.clip(pred[0].transpose((1, 2, 0)), 0.0, 1.0)
            del pred
            out_u8 = np.clip(pred_hwc * 255.0 + 0.5, 0.0, 255.0).astype(np.uint8)
            del pred_hwc
            if on_progress:
                try:
                    on_progress({"stage": "upscale", "done_tiles": 1, "total_tiles": 1, "progress_pct": 99})
                except Exception:
                    pass
            result_img = Image.fromarray(out_u8, mode="RGB")
            del out_u8
        else:
            out_acc = np.zeros((out_h, out_w, 3), dtype=np.float32)
            weight_acc = np.zeros((out_h, out_w, 1), dtype=np.float32)

            done_tiles = 0
            for iy, y0 in enumerate(ys):
                y1 = min(in_h, y0 + eff_tile)
                for ix, x0 in enumerate(xs):
                    if cancel_event is not None and cancel_event.is_set():
                        raise InterruptedError(_MSG_UPSCALE_CANCELLED)

                    x1 = min(in_w, x0 + eff_tile)
                    tile = arr[y0:y1, x0:x1, :]

                    inp = np.ascontiguousarray(tile.transpose((2, 0, 1))[None, :, :, :], dtype=np.float32)
                    pred = session.run(None, {input_name: inp})[0]
                    del inp
                    pred_hwc = np.clip(pred[0].transpose((1, 2, 0)), 0.0, 1.0)
                    del pred

                    oh, ow = pred_hwc.shape[:2]
                    ox0, oy0 = x0 * scale, y0 * scale
                    ox1 = min(out_w, ox0 + ow)
                    oy1 = min(out_h, oy0 + oh)
                    bh, bw = oy1 - oy0, ox1 - ox0
                    if bh <= 0 or bw <= 0:
                        del pred_hwc
                        continue
                    pred_slice = pred_hwc[:bh, :bw, :]

                    fade_l = eff_overlap * scale if ix > 0 else 0
                    fade_t = eff_overlap * scale if iy > 0 else 0
                    fade_r = eff_overlap * scale if ix < len(xs) - 1 else 0
                    fade_b = eff_overlap * scale if iy < len(ys) - 1 else 0
                    wmask = _build_feather_mask(bh, bw, fade_l, fade_t, fade_r, fade_b)[:, :, None]

                    out_acc[oy0:oy1, ox0:ox1, :] += pred_slice * wmask
                    weight_acc[oy0:oy1, ox0:ox1, :] += wmask
                    del pred_hwc, pred_slice, wmask

                    done_tiles += 1
                    if on_progress:
                        try:
                            pct = int(round((done_tiles / max(1, total_tiles)) * 100))
                            on_progress(
                                {
                                    "stage": "upscale",
                                    "done_tiles": done_tiles,
                                    "total_tiles": total_tiles,
                                    "progress_pct": min(99, pct),
                                }
                            )
                        except Exception:
                            pass

            del arr
            merged = out_acc / np.maximum(weight_acc, 1e-6)
            del out_acc, weight_acc
            out_u8 = np.clip(merged * 255.0 + 0.5, 0.0, 255.0).astype(np.uint8)
            del merged
            result_img = Image.fromarray(out_u8, mode="RGB")
            del out_u8

        sp = max(0, min(150, int(sharpen_pct)))
        if sp > 0:
            sharp = result_img.filter(ImageFilter.UnsharpMask(radius=1.0, percent=sp, threshold=2))
            result_img.close()
            result_img = sharp

        if work_alpha is not None:
            up_alpha = work_alpha.resize((out_w, out_h), Image.Resampling.LANCZOS)
            try:
                rgba_out = result_img.convert("RGBA")
                rgba_out.putalpha(up_alpha)
                result_img.close()
                result_img = rgba_out
            finally:
                up_alpha.close()

        info = {
            "model_id": mid,
            "scale": scale,
            "input_size": (orig_w, orig_h),
            "output_size": (out_w, out_h),
            "tiles": total_tiles,
            "capped": capped,
        }
        return result_img, info
    finally:
        if work_rgb is not rgb_src:
            work_rgb.close()
        if rgb_src is not img:
            rgb_src.close()
        if work_alpha is not None and work_alpha is not alpha_ch:
            work_alpha.close()
        if alpha_ch is not None:
            alpha_ch.close()


def upscale_file_ai(
    src_path: Path,
    out_dir: Path,
    stem: str,
    model_id: str = DEFAULT_UPSCALE_MODEL,
    output_format: str = "jpg",
    quality: int = 94,
    sharpen_pct: int = 0,
    tile_size: int = 256,
    on_progress: Optional[Callable[[Dict[str, Any]], None]] = None,
    cancel_event: Optional[threading.Event] = None,
) -> Tuple[Path, Dict[str, Any]]:
    """Load src_path, run tiled ONNX upscaling, and save into out_dir."""
    fmt = (output_format or "jpg").lower().lstrip(".")
    if fmt == "jpeg":
        fmt = "jpg"

    raw = load_image(src_path, dpi=300)
    try:
        up_img, info = upscale_image_ai(
            raw,
            model_id=model_id,
            tile_size=tile_size,
            sharpen_pct=sharpen_pct,
            on_progress=on_progress,
            cancel_event=cancel_event,
        )
    finally:
        raw.close()

    scale = info["scale"]
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"{stem}_{scale}x.{fmt}"
    try:
        if fmt == "png":
            # ``optimize=True`` only brute-forces row filters (≈4x slower, same size).
            up_img.save(
                out_path,
                format="PNG",
                optimize=False,
                compress_level=_PNG_COMPRESS_LEVEL,
                dpi=(_SAVE_DPI, _SAVE_DPI),
            )
        elif fmt == "webp":
            up_img.save(
                out_path,
                format="WEBP",
                quality=max(_JPG_QUALITY_FLOOR, min(100, int(quality))),
                method=4,
                lossless=(quality >= 100),
            )
        else:
            out_path = out_dir / f"{stem}_{scale}x.jpg"
            rgb = flatten_to_rgb(up_img)
            try:
                rgb.save(
                    out_path,
                    format="JPEG",
                    quality=max(_JPG_QUALITY_FLOOR, min(100, int(quality))),
                    optimize=True,
                    subsampling=0 if quality >= _JPG_SUBSAMPLING_THRESHOLD else 2,
                    dpi=(_SAVE_DPI, _SAVE_DPI),
                )
            finally:
                if rgb is not up_img:
                    rgb.close()
    finally:
        up_img.close()

    return out_path, info
