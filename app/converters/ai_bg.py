"""On-demand & preinstalled local ONNX AI background remover for CopyShift (100% offline)."""
from __future__ import annotations

import threading
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from PIL import Image, ImageFilter

from app.converters.ai_models import (
    AI_MODELS,
    AI_MODELS_DIR,
    DEFAULT_BG_MODEL,
    download_ai_model,
    get_ai_models_status,
    get_model_meta,
    get_model_path,
    get_onnx_session,
    is_model_installed,
    is_onnx_available,
    is_trusted_model_url,
    list_ai_models,
    release_ai_session,
    resolve_model_id,
)
from app.converters.images import flatten_to_rgb, load_image

# Backwards-compatible dictionary of background removal models
AI_BG_MODELS: Dict[str, Dict[str, Any]] = {
    mid: meta for mid, meta in AI_MODELS.items() if meta.get("category") == "bg"
}

_BG_JPEG_WEBP_Q_MIN = 70
_BG_JPEG_WEBP_Q_MAX = 100
_BG_JPEG_SUBSAMPLING_THRESHOLD = 90
_PNG_COMPRESS_LEVEL = 6
_TRIM_PADDING_CAP_PCT = 25.0
_TRIM_PAD_MIN_PX = 2

__all__ = [
    "AI_BG_MODELS",
    "AI_MODELS_DIR",
    "DEFAULT_BG_MODEL",
    "composite_on_background",
    "download_bg_model",
    "get_ai_bg_status",
    "get_model_path",
    "is_model_installed",
    "is_onnx_available",
    "list_ai_bg_models",
    "parse_hex_rgb",
    "release_ai_session",
    "remove_background_to_file",
    "remove_background_to_rgba",
]


def _is_trusted_model_url(url: str) -> bool:
    return is_trusted_model_url(url)


def list_ai_bg_models() -> List[Dict[str, Any]]:
    return list_ai_models(category="bg")


def get_ai_bg_status() -> Dict[str, Any]:
    st = get_ai_models_status(category="bg")
    st["default_model"] = DEFAULT_BG_MODEL
    return st


def download_bg_model(
    model_id: str = DEFAULT_BG_MODEL,
    on_progress: Optional[Callable[[Dict[str, Any]], None]] = None,
    cancel_event: Optional[threading.Event] = None,
) -> Path:
    return download_ai_model(model_id, on_progress=on_progress, cancel_event=cancel_event)


def parse_hex_rgb(hex_color: str, fallback: Tuple[int, int, int] = (255, 255, 255)) -> Tuple[int, int, int]:
    cleaned = (hex_color or "").strip().lstrip("#")
    if len(cleaned) == 3:
        cleaned = "".join(c * 2 for c in cleaned)
    if len(cleaned) == 6:
        try:
            return (int(cleaned[0:2], 16), int(cleaned[2:4], 16), int(cleaned[4:6], 16))
        except ValueError:
            pass
    return fallback


def _preprocess_bg_tensor(rgb: Image.Image, meta: Dict[str, Any]) -> Any:
    """Prepare [1, 3, S, S] float32 NCHW tensor for U2-Net / Silueta / ISNet / BiRefNet."""
    import numpy as np

    size = int(meta.get("input_size", 320))
    norm_mode = str(meta.get("norm", "imagenet_max"))
    resized = rgb.resize((size, size), Image.Resampling.LANCZOS)
    try:
        arr = np.asarray(resized, dtype=np.float32)
        if norm_mode == "imagenet":
            arr = arr / 255.0
            mean = np.array([0.485, 0.456, 0.406], dtype=np.float32)
            std = np.array([0.229, 0.224, 0.225], dtype=np.float32)
            norm = (arr - mean) / std
        elif norm_mode == "centered":
            arr = arr / 255.0
            norm = arr - 0.5
        else:
            max_val = float(arr.max())
            if max_val > 0:
                arr = arr / max_val
            mean = np.array([0.485, 0.456, 0.406], dtype=np.float32)
            std = np.array([0.229, 0.224, 0.225], dtype=np.float32)
            norm = (arr - mean) / std
        return np.ascontiguousarray(norm.transpose((2, 0, 1))[None, :, :, :], dtype=np.float32)
    finally:
        resized.close()


def _postprocess_bg_mask(raw_output: Any, meta: Dict[str, Any]) -> Any:
    """Convert raw ONNX segmentation output into a clean 2D float32 alpha matte in [0, 1]."""
    import numpy as np

    arr = np.asarray(raw_output, dtype=np.float32)
    while arr.ndim > 2:
        arr = arr[0]

    activation = str(meta.get("activation", "minmax"))
    if activation == "sigmoid":
        clipped = np.clip(arr, -60.0, 60.0)
        # Sigmoid outputs are already calibrated foreground probabilities in [0, 1];
        # skip min-max stretching so full-bleed foregrounds/uniform backgrounds aren't distorted.
        mask = 1.0 / (1.0 + np.exp(-clipped))
        return np.clip((mask - 0.03) / 0.94, 0.0, 1.0)

    ma = float(arr.max())
    mi = float(arr.min())
    if ma > mi:
        mask = (arr - mi) / (ma - mi)
    else:
        mask = np.zeros_like(arr, dtype=np.float32)

    return np.clip((mask - 0.05) / 0.90, 0.0, 1.0)


def remove_background_to_rgba(
    img: Image.Image,
    model_id: str = DEFAULT_BG_MODEL,
    on_progress: Optional[Callable[[Dict[str, Any]], None]] = None,
    cancel_event: Optional[threading.Event] = None,
    edge_softness: float = 0.5,
) -> Image.Image:
    """
    Run local ONNX segmentation (BiRefNet Pro 1024px / Silueta / U²-Netp)
    and return an RGBA cutout at the exact original image dimensions.
    """
    import numpy as np

    mid = resolve_model_id(model_id)
    meta = get_model_meta(mid)
    if cancel_event is not None and cancel_event.is_set():
        raise InterruptedError("Удаление фона отменено.")

    session = get_onnx_session(mid, on_progress=on_progress, cancel_event=cancel_event)
    if cancel_event is not None and cancel_event.is_set():
        raise InterruptedError("Удаление фона отменено.")

    rgb = flatten_to_rgb(img)
    orig_w, orig_h = rgb.size
    try:
        inp = _preprocess_bg_tensor(rgb, meta)
        input_name = session.get_inputs()[0].name
        outputs = session.run(None, {input_name: inp})
        del inp
        pred_raw = outputs[-1] if (meta.get("activation") == "sigmoid" and len(outputs) > 1) else outputs[0]
        mask = _postprocess_bg_mask(pred_raw, meta)
        del outputs, pred_raw

        mask_u8 = (mask * 255.0 + 0.5).astype(np.uint8)
        del mask
        mask_small = Image.fromarray(mask_u8, mode="L")
        del mask_u8
        try:
            mask_full = mask_small.resize((orig_w, orig_h), Image.Resampling.LANCZOS)
        finally:
            mask_small.close()

        soft = max(0.0, min(1.0, float(edge_softness)))
        base_rad = 0.35 if int(meta.get("input_size", 320)) >= 1024 else 0.75
        radius = base_rad * (soft * 1.4)
        if radius >= 0.15 and max(orig_w, orig_h) >= 500:
            smoothed = mask_full.filter(ImageFilter.GaussianBlur(radius=radius))
            mask_full.close()
            mask_full = smoothed

        try:
            rgba = rgb.convert("RGBA")
            rgba.putalpha(mask_full)
            return rgba
        finally:
            mask_full.close()
    finally:
        if rgb is not img:
            rgb.close()


def trim_rgba_canvas(
    rgba: Image.Image,
    padding_pct: float = 4.0,
    alpha_threshold: int = 16,
) -> Image.Image:
    """Crop transparent margins around the subject and add clean symmetric padding."""
    src = rgba.convert("RGBA") if rgba.mode != "RGBA" else rgba
    try:
        alpha = src.getchannel("A")
        try:
            # Pillow builds a flat 256-entry LUT for "L" images, so this list form
            # is exactly equivalent to the lambda and keeps pyright's callable
            # overload for "I"/"F" modes out of play.
            threshold_lut = [255 if v >= alpha_threshold else 0 for v in range(256)]
            mask = alpha.point(threshold_lut)
            try:
                bbox = mask.getbbox()
            finally:
                mask.close()
        finally:
            alpha.close()

        if not bbox:
            return src.copy()

        cropped = src.crop(bbox)
        pad_pct = max(0.0, min(_TRIM_PADDING_CAP_PCT, float(padding_pct)))
        if pad_pct <= 0.0:
            return cropped

        cw, ch = cropped.size
        pad = max(_TRIM_PAD_MIN_PX, int(round(max(cw, ch) * (pad_pct / 100.0))))
        canvas = Image.new("RGBA", (cw + pad * 2, ch + pad * 2), (0, 0, 0, 0))
        try:
            canvas.paste(cropped, (pad, pad))
            return canvas
        finally:
            cropped.close()
    finally:
        if src is not rgba:
            src.close()


def composite_on_background(rgba: Image.Image, bg_hex: str = "#FFFFFF") -> Image.Image:
    """Composite an RGBA cutout cleanly onto a crisp solid RGB background."""
    bg_rgb = parse_hex_rgb(bg_hex, (255, 255, 255))
    src = rgba.convert("RGBA") if rgba.mode != "RGBA" else rgba
    try:
        canvas = Image.new("RGB", src.size, bg_rgb)
        canvas.paste(src, mask=src.getchannel("A"))
        return canvas
    finally:
        if src is not rgba:
            src.close()


def process_bg_removal_image(
    img: Image.Image,
    model_id: str = DEFAULT_BG_MODEL,
    bg_mode: str = "transparent",
    bg_color: str = "#FFFFFF",
    auto_trim: bool = False,
    padding_pct: float = 4.0,
    edge_softness: float = 0.5,
    on_progress: Optional[Callable[[Dict[str, Any]], None]] = None,
    cancel_event: Optional[threading.Event] = None,
) -> Image.Image:
    """Full background removal pipeline returning either RGBA (transparent) or RGB (solid color)."""
    rgba = remove_background_to_rgba(
        img,
        model_id=model_id,
        on_progress=on_progress,
        cancel_event=cancel_event,
        edge_softness=edge_softness,
    )
    if auto_trim:
        trimmed = trim_rgba_canvas(rgba, padding_pct=padding_pct)
        rgba.close()
        rgba = trimmed

    if bg_mode == "solid":
        try:
            return composite_on_background(rgba, bg_color)
        finally:
            rgba.close()
    return rgba


def remove_background_to_file(
    src_path: Path,
    out_dir: Path,
    stem: str,
    model_id: str = DEFAULT_BG_MODEL,
    bg_mode: str = "transparent",
    bg_color: str = "#FFFFFF",
    output_format: str = "png",
    auto_trim: bool = False,
    padding_pct: float = 4.0,
    edge_softness: float = 0.5,
    quality: int = 92,
    on_progress: Optional[Callable[[Dict[str, Any]], None]] = None,
    cancel_event: Optional[threading.Event] = None,
) -> Tuple[Path, Tuple[int, int]]:
    """Remove background from src_path and save formatted result into out_dir."""
    fmt = (output_format or "png").lower().lstrip(".")
    if fmt == "jpeg":
        fmt = "jpg"
    effective_mode = "solid" if fmt == "jpg" else bg_mode

    raw = load_image(src_path, dpi=300)
    try:
        res = process_bg_removal_image(
            raw,
            model_id=model_id,
            bg_mode=effective_mode,
            bg_color=bg_color,
            auto_trim=auto_trim,
            padding_pct=padding_pct,
            edge_softness=edge_softness,
            on_progress=on_progress,
            cancel_event=cancel_event,
        )
    finally:
        raw.close()

    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"{stem}_nobg.{fmt}"
    size = res.size
    try:
        if fmt == "jpg":
            rgb = flatten_to_rgb(res, parse_hex_rgb(bg_color))
            try:
                rgb.save(
                    out_path,
                    format="JPEG",
                    quality=max(_BG_JPEG_WEBP_Q_MIN, min(_BG_JPEG_WEBP_Q_MAX, int(quality))),
                    optimize=True,
                    subsampling=0 if quality >= _BG_JPEG_SUBSAMPLING_THRESHOLD else 2,
                    dpi=(300, 300),
                )
            finally:
                if rgb is not res:
                    rgb.close()
        elif fmt == "webp":
            res.save(
                out_path,
                format="WEBP",
                quality=max(_BG_JPEG_WEBP_Q_MIN, min(_BG_JPEG_WEBP_Q_MAX, int(quality))),
                method=4,
                lossless=(quality >= 100),
            )
        else:
            out_path = out_dir / f"{stem}_nobg.png"
            # ``optimize=True`` only brute-forces row filters (≈4x slower, same size).
            res.save(out_path, format="PNG", optimize=False, compress_level=_PNG_COMPRESS_LEVEL, dpi=(300, 300))
    finally:
        res.close()

    return out_path, size
