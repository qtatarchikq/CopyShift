"""On-demand local ONNX AI portrait background remover for CopyShift (100% offline after first model fetch)."""
from __future__ import annotations

import gc
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from PIL import Image, ImageFilter

from app.config import _SETTINGS_DIR
from app.converters.images import flatten_to_rgb
from app.meta import APP_NAME, APP_VERSION

AI_MODELS_DIR = _SETTINGS_DIR / "models"

_ALLOWED_MODEL_HOSTS = (
    "github.com",
    "objects.githubusercontent.com",
    "release-assets.githubusercontent.com",
    "github-releases.githubusercontent.com",
)

AI_BG_MODELS: Dict[str, Dict[str, Any]] = {
    "silueta": {
        "id": "silueta",
        "name": "Стандарт (Silueta · 42 МБ)",
        "description": "Быстро (~1 с) и точно вырезает портреты на документы",
        "filename": "silueta.onnx",
        "size_mb": 42.1,
        "url": "https://github.com/danielgatis/rembg/releases/download/v0.0.0/silueta.onnx",
    },
    "u2netp": {
        "id": "u2netp",
        "name": "Лёгкая (U²-Netp · 4.4 МБ)",
        "description": "Мгновенная загрузка и работа даже на слабых ПК",
        "filename": "u2netp.onnx",
        "size_mb": 4.4,
        "url": "https://github.com/danielgatis/rembg/releases/download/v0.0.0/u2netp.onnx",
    },
    "u2net_human_seg": {
        "id": "u2net_human_seg",
        "name": "Портрет Pro (U²-Net Human · 168 МБ)",
        "description": "Максимальная точность для сложных волос и светлой одежды",
        "filename": "u2net_human_seg.onnx",
        "size_mb": 167.8,
        "url": "https://github.com/danielgatis/rembg/releases/download/v0.0.0/u2net_human_seg.onnx",
    },
}

DEFAULT_BG_MODEL = "silueta"

_SESSION_LOCK = threading.Lock()
_DOWNLOAD_LOCK = threading.Lock()
_ACTIVE_SESSION: Any = None
_ACTIVE_MODEL_ID: Optional[str] = None
_DOWNLOAD_STATE: Dict[str, Any] = {
    "downloading": False,
    "model_id": "",
    "progress_pct": 0,
    "downloaded_bytes": 0,
    "total_bytes": 0,
    "error": "",
}


def is_onnx_available() -> bool:
    """Fast check without eagerly importing onnxruntime at startup."""
    import importlib.util

    return (
        importlib.util.find_spec("onnxruntime") is not None
        and importlib.util.find_spec("numpy") is not None
    )


def _is_trusted_model_url(url: str) -> bool:
    try:
        parsed = urllib.parse.urlparse(url)
    except Exception:
        return False
    if parsed.scheme != "https":
        return False
    host = (parsed.hostname or "").lower()
    return any(host == h or host.endswith(f".{h}") for h in _ALLOWED_MODEL_HOSTS)


def get_model_path(model_id: str) -> Path:
    meta = AI_BG_MODELS.get(model_id)
    if not meta:
        raise ValueError(f"Неизвестная ИИ-модель: {model_id}")
    return AI_MODELS_DIR / meta["filename"]


def is_model_installed(model_id: str) -> bool:
    try:
        p = get_model_path(model_id)
        return p.is_file() and p.stat().st_size > 1_000_000
    except Exception:
        return False


def list_ai_bg_models() -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for mid, meta in AI_BG_MODELS.items():
        p = AI_MODELS_DIR / meta["filename"]
        installed = p.is_file() and p.stat().st_size > 1_000_000
        out.append(
            {
                "id": mid,
                "name": meta["name"],
                "description": meta["description"],
                "size_mb": meta["size_mb"],
                "installed": installed,
                "local_size_bytes": p.stat().st_size if installed else 0,
            }
        )
    return out


def get_ai_bg_status() -> Dict[str, Any]:
    with _DOWNLOAD_LOCK:
        dl = dict(_DOWNLOAD_STATE)
    return {
        "onnx_available": is_onnx_available(),
        "default_model": DEFAULT_BG_MODEL,
        "models_dir": str(AI_MODELS_DIR),
        "models": list_ai_bg_models(),
        **dl,
    }


def download_bg_model(
    model_id: str = DEFAULT_BG_MODEL,
    on_progress: Optional[Callable[[Dict[str, Any]], None]] = None,
) -> Path:
    """Download the requested ONNX model once into %APPDATA%\\CopyShift\\models with live progress."""
    meta = AI_BG_MODELS.get(model_id)
    if not meta:
        raise ValueError(f"Неизвестная ИИ-модель: {model_id}")

    dest = AI_MODELS_DIR / meta["filename"]
    if dest.is_file() and dest.stat().st_size > 1_000_000:
        return dest

    url = str(meta["url"])
    if not _is_trusted_model_url(url):
        raise ValueError("Недоверенный адрес загрузки модели.")

    with _DOWNLOAD_LOCK:
        if dest.is_file() and dest.stat().st_size > 1_000_000:
            return dest
        _DOWNLOAD_STATE.update(
            {
                "downloading": True,
                "model_id": model_id,
                "progress_pct": 0,
                "downloaded_bytes": 0,
                "total_bytes": int(meta["size_mb"] * 1024 * 1024),
                "error": "",
            }
        )

    def _emit() -> None:
        if on_progress:
            try:
                on_progress(get_ai_bg_status())
            except Exception:
                pass

    _emit()
    AI_MODELS_DIR.mkdir(parents=True, exist_ok=True)
    part_path = dest.with_suffix(".onnx.part")

    try:
        req = urllib.request.Request(url, headers={"User-Agent": f"{APP_NAME}/{APP_VERSION}"})
        last_emit = 0.0
        with urllib.request.urlopen(req, timeout=30.0) as resp:
            if not _is_trusted_model_url(resp.geturl()):
                raise ValueError("Перенаправление загрузки модели на недоверенный адрес заблокировано.")
            total = int(resp.headers.get("Content-Length") or (meta["size_mb"] * 1024 * 1024))
            downloaded = 0
            with part_path.open("wb") as out_f:
                while True:
                    chunk = resp.read(256 * 1024)
                    if not chunk:
                        break
                    out_f.write(chunk)
                    downloaded += len(chunk)
                    now = time.monotonic()
                    if now - last_emit >= 0.2:
                        last_emit = now
                        pct = min(99, int((downloaded / max(1, total)) * 100))
                        with _DOWNLOAD_LOCK:
                            _DOWNLOAD_STATE.update(
                                {
                                    "downloaded_bytes": downloaded,
                                    "total_bytes": total,
                                    "progress_pct": pct,
                                }
                            )
                        _emit()

        if not part_path.is_file() or part_path.stat().st_size < 1_000_000:
            raise ValueError("Файл ИИ-модели скачался не полностью.")

        os.replace(part_path, dest)
        with _DOWNLOAD_LOCK:
            _DOWNLOAD_STATE.update(
                {
                    "downloading": False,
                    "progress_pct": 100,
                    "error": "",
                }
            )
        _emit()
        return dest
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        part_path.unlink(missing_ok=True)
        err_msg = "Не удалось скачать ИИ-модель — проверьте подключение к интернету (после первой загрузки ИИ работает офлайн)."
        with _DOWNLOAD_LOCK:
            _DOWNLOAD_STATE.update({"downloading": False, "error": err_msg})
        _emit()
        raise RuntimeError(err_msg) from exc
    except Exception as exc:
        part_path.unlink(missing_ok=True)
        with _DOWNLOAD_LOCK:
            _DOWNLOAD_STATE.update({"downloading": False, "error": str(exc)})
        _emit()
        raise


def _get_session(model_id: str) -> Any:
    global _ACTIVE_SESSION, _ACTIVE_MODEL_ID
    if not is_onnx_available():
        raise RuntimeError("Движок ONNX Runtime не установлен в этой сборке.")

    model_path = get_model_path(model_id)
    if not model_path.is_file():
        raise FileNotFoundError(f"ИИ-модель {model_id} ещё не загружена.")

    with _SESSION_LOCK:
        if _ACTIVE_SESSION is not None and _ACTIVE_MODEL_ID == model_id:
            return _ACTIVE_SESSION

        if _ACTIVE_SESSION is not None:
            _ACTIVE_SESSION = None
            _ACTIVE_MODEL_ID = None
            gc.collect()

        import onnxruntime as ort

        sess_opts = ort.SessionOptions()
        sess_opts.intra_op_num_threads = min(4, max(1, os.cpu_count() or 2))
        sess_opts.inter_op_num_threads = 1
        sess_opts.enable_mem_pattern = True
        sess_opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL

        _ACTIVE_SESSION = ort.InferenceSession(
            str(model_path),
            sess_options=sess_opts,
            providers=["CPUExecutionProvider"],
        )
        _ACTIVE_MODEL_ID = model_id
        return _ACTIVE_SESSION


def release_ai_session() -> None:
    global _ACTIVE_SESSION, _ACTIVE_MODEL_ID
    with _SESSION_LOCK:
        if _ACTIVE_SESSION is not None:
            _ACTIVE_SESSION = None
            _ACTIVE_MODEL_ID = None
            gc.collect()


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


def remove_background_to_rgba(
    img: Image.Image,
    model_id: str = DEFAULT_BG_MODEL,
    on_progress: Optional[Callable[[Dict[str, Any]], None]] = None,
) -> Image.Image:
    """
    Run local ONNX U²-Net/Silueta portrait segmentation and return an RGBA cutout
    at the exact original image dimensions.
    """
    import numpy as np

    if not is_model_installed(model_id):
        download_bg_model(model_id, on_progress=on_progress)

    session = _get_session(model_id)
    rgb = flatten_to_rgb(img)
    orig_w, orig_h = rgb.size

    resized = rgb.resize((320, 320), Image.Resampling.LANCZOS)
    try:
        arr = np.asarray(resized, dtype=np.float32)
        max_val = float(arr.max())
        if max_val > 0:
            arr = arr / max_val
        mean = np.array([0.485, 0.456, 0.406], dtype=np.float32)
        std = np.array([0.229, 0.224, 0.225], dtype=np.float32)
        norm = (arr - mean) / std
        inp = np.ascontiguousarray(norm.transpose((2, 0, 1))[None, :, :, :], dtype=np.float32)

        input_name = session.get_inputs()[0].name
        outputs = session.run(None, {input_name: inp})
        pred = outputs[0][:, 0, :, :][0]

        ma = float(pred.max())
        mi = float(pred.min())
        if ma > mi:
            mask = (pred - mi) / (ma - mi)
        else:
            mask = np.zeros_like(pred, dtype=np.float32)

        # Clean portrait matte: suppress faint background haze while preserving soft hair edges
        mask = np.clip((mask - 0.05) / 0.90, 0.0, 1.0)
        mask_u8 = (mask * 255.0 + 0.5).astype(np.uint8)
        mask_small = Image.fromarray(mask_u8, mode="L")
        try:
            mask_full = mask_small.resize((orig_w, orig_h), Image.Resampling.LANCZOS)
        finally:
            mask_small.close()

        # Subtle edge smoothing at high resolution to eliminate stair-stepping from 320px mask
        if max(orig_w, orig_h) >= 600:
            smoothed = mask_full.filter(ImageFilter.GaussianBlur(radius=0.6))
            mask_full.close()
            mask_full = smoothed

        try:
            rgba = rgb.convert("RGBA")
            rgba.putalpha(mask_full)
            return rgba
        finally:
            mask_full.close()
    finally:
        resized.close()
        if rgb is not img:
            rgb.close()


def composite_on_background(rgba: Image.Image, bg_hex: str = "#FFFFFF") -> Image.Image:
    """Composite an RGBA portrait cutout cleanly onto a crisp solid RGB background."""
    bg_rgb = parse_hex_rgb(bg_hex, (255, 255, 255))
    src = rgba.convert("RGBA") if rgba.mode != "RGBA" else rgba
    try:
        canvas = Image.new("RGB", src.size, bg_rgb)
        canvas.paste(src, mask=src.getchannel("A"))
        return canvas
    finally:
        if src is not rgba:
            src.close()
