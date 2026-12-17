"""Unified local ONNX AI model registry, bundled/user resolver, downloader, and LRU CPU session manager."""
from __future__ import annotations

import gc
import hashlib
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import psutil

from app.config import _SETTINGS_DIR, APP_DIR, BUNDLE_DIR, get_ai_perf_mode
from app.logging_setup import get_logger
from app.meta import APP_NAME, APP_VERSION

_LOG = get_logger("ai_models")

# Writable user models folder (%APPDATA%\CopyShift\models)
AI_MODELS_DIR = _SETTINGS_DIR / "models"
# Preinstalled read-only bundled models folder shipped inside CopyShift installer (<app>\models)
BUNDLED_MODELS_DIR = APP_DIR / "models"
_ALT_BUNDLED_MODELS_DIR = BUNDLE_DIR / "models"

_ALLOWED_MODEL_HOSTS = (
    "github.com",
    "raw.githubusercontent.com",
    "media.githubusercontent.com",
    "objects.githubusercontent.com",
    "release-assets.githubusercontent.com",
    "github-releases.githubusercontent.com",
    "huggingface.co",
    "hf.co",
)

# Legacy aliases for backwards compatibility with older saved settings / scripts
MODEL_ALIASES: Dict[str, str] = {
    "u2net_human_seg": "birefnet_lite",
    "isnet_general": "birefnet_lite",
}

# Obsolete legacy model filenames from pre-v2.1 releases replaced by bundled BiRefNet Pro
OBSOLETE_MODEL_FILENAMES: Tuple[str, ...] = (
    "u2net_human_seg.onnx",
    "isnet-general-use.onnx",
)

AI_MODEL_CATEGORIES: List[Tuple[str, str, str]] = [
    ("bg", "Удаление фона", "Вырезка портретов, товаров и логотипов в прозрачный PNG или на однотонный фон"),
    ("scan", "Очистка сканов и перспектива", "Нейросетевой поиск 4 углов листа на фото с телефона и выравнивание документа"),
    ("upscale", "Апскейл и резкость фото", "Локальное 2× / 4× увеличение и очистка сжатия мессенджеров перед печатью"),
    ("face", "Автоподгон лица по ГОСТ", "Офлайн-поиск лиц, 478 точек и зрачков для точного кадрирования фото на документы 1:1"),
]

AI_MODELS: Dict[str, Dict[str, Any]] = {
    # --- Background Removal ---
    "birefnet_lite": {
        "id": "birefnet_lite",
        "category": "bg",
        "name": "Максимум (BiRefNet Pro · 214 МБ)",
        "short_name": "BiRefNet Pro (1024px)",
        "description": "Флагманская модель 1024×1024: идеальные волосы, мех, товары, логотипы и сложные контуры",
        "filename": "BiRefNet-general-bb_swin_v1_tiny-epoch_232.onnx",
        "size_mb": 214.0,
        "min_bytes": 180_000_000,
        "url": "https://github.com/danielgatis/rembg/releases/download/v0.0.0/BiRefNet-general-bb_swin_v1_tiny-epoch_232.onnx",
        "md5": "4fab47adc4ff364be1713e97b7e66334",
        "license": "MIT",
        "attribution": "BiRefNet (Zheng et al., MIT)",
        "recommended": True,
        "input_size": 1024,
        "norm": "imagenet",
        "activation": "sigmoid",
    },
    "silueta": {
        "id": "silueta",
        "category": "bg",
        "name": "Быстрая (Silueta · 42 МБ)",
        "short_name": "Silueta (Быстрая)",
        "description": "Отличный баланс скорости (~0.8 с) и точности для поточной пакетной вырезки и фото на документы",
        "filename": "silueta.onnx",
        "size_mb": 42.1,
        "min_bytes": 35_000_000,
        "url": "https://github.com/danielgatis/rembg/releases/download/v0.0.0/silueta.onnx",
        "license": "MIT",
        "attribution": "Silueta / U²-Net (MIT)",
        "recommended": False,
        "input_size": 320,
        "norm": "imagenet_max",
        "activation": "minmax",
    },
    "u2netp": {
        "id": "u2netp",
        "category": "bg",
        "name": "Лёгкая (U²-Netp · 4.4 МБ)",
        "short_name": "U²-Netp (Лёгкая)",
        "description": "Мгновенная обработка даже на слабых офисных ПК",
        "filename": "u2netp.onnx",
        "size_mb": 4.4,
        "min_bytes": 3_500_000,
        "url": "https://github.com/danielgatis/rembg/releases/download/v0.0.0/u2netp.onnx",
        "license": "Apache-2.0",
        "attribution": "U²-Netp (Apache-2.0)",
        "recommended": False,
        "input_size": 320,
        "norm": "imagenet_max",
        "activation": "minmax",
    },
    # --- Document Scan Perspective Detection ---
    "docaligner_pro": {
        "id": "docaligner_pro",
        "category": "scan",
        "name": "Максимум (DocAligner FastViT · 83 МБ)",
        "short_name": "DocAligner Pro",
        "description": "Максимальная точность поиска 4 углов документа даже на светлом столе, при тенях и бликах",
        "filename": "docaligner-fastvit-sa24.onnx",
        "size_mb": 83.1,
        "min_bytes": 75_000_000,
        "url": "https://huggingface.co/kittypdf/DocAligner-ONNX/resolve/main/docaligner-fastvit-sa24.onnx",
        "sha256": "7f9f5a8935b2eb22b3ee0245d34996063f54562df390d34714af2d76928695bc",
        "license": "Apache-2.0",
        "attribution": "DocAligner FastViT-SA24 (Apache-2.0)",
        "recommended": True,
        "input_size": 256,
    },
    "docaligner_fast": {
        "id": "docaligner_fast",
        "category": "scan",
        "name": "Быстрая (DocAligner LCNet · 4.8 МБ)",
        "short_name": "DocAligner Быстрая",
        "description": "Мгновенный поиск границ документа (~0.1 с) для пакетного сканирования десятков страниц",
        "filename": "docaligner-lcnet100.onnx",
        "size_mb": 4.8,
        "min_bytes": 4_000_000,
        "url": "https://huggingface.co/kittypdf/DocAligner-ONNX/resolve/main/docaligner-lcnet100.onnx",
        "sha256": "f4117b786e3a18470f3865c93f3c2bd69d9b998edd60f385574a5c665e79594e",
        "license": "Apache-2.0",
        "attribution": "DocAligner LCNet-100 (Apache-2.0)",
        "recommended": False,
        "input_size": 256,
    },
    # --- Photo Super-Resolution / Upscaling ---
    "realesrgan_4x": {
        "id": "realesrgan_4x",
        "category": "upscale",
        "name": "4× Максимум (Real-ESRGAN v3 · 4.9 МБ)",
        "short_name": "4× Real-ESRGAN Pro",
        "description": "Мощное 4× увеличение детализации и чёткости фото перед печатью 10×15 или A4",
        "filename": "realesr-general-x4v3.onnx",
        "size_mb": 4.9,
        "min_bytes": 4_000_000,
        "url": "https://huggingface.co/CoderViking/realesr-general-x4v3-onnx/resolve/main/realesr-general-x4v3.onnx",
        "license": "BSD-3-Clause",
        "attribution": "Real-ESRGAN General x4v3 (Tencent ARC, BSD-3-Clause)",
        "recommended": True,
        "scale": 4,
    },
    "span_2x": {
        "id": "span_2x",
        "category": "upscale",
        "name": "2× Мессенджеры (SPAN MultiJPG · 1.7 МБ)",
        "short_name": "2× SPAN (Чистка JPEG)",
        "description": "Быстрое 2× увеличение + удаление артефактов сильного сжатия WhatsApp и Telegram",
        "filename": "2xNomosUni_span_multijpg_fp32_opset17.onnx",
        "size_mb": 1.7,
        "min_bytes": 1_200_000,
        "url": "https://huggingface.co/nesaorg/2xNomosUni_span_multijpg_fp32_opset17/resolve/main/2xNomosUni_span_multijpg_fp32_opset17.onnx",
        "license": "CC-BY-4.0",
        "attribution": "2xNomosUni_span_multijpg (OpenModelDB / Philip Hofmann, CC-BY-4.0)",
        "recommended": False,
        "scale": 2,
    },
    # --- Face Detection & 478-Point Landmarks (Smart GOST ID Photo Framing) ---
    "yunet_face": {
        "id": "yunet_face",
        "category": "face",
        "name": "Детектор лиц (YuNet Dynamic · 0.2 МБ)",
        "short_name": "YuNet Face (MIT)",
        "description": "Сверхбыстрый поиск всех лиц и 5 опорных точек на фото любого размера (~10 мс на CPU)",
        "filename": "face_detection_yunet_2026may.onnx",
        "size_mb": 0.22,
        "min_bytes": 180_000,
        "url": "https://github.com/opencv/opencv_zoo/raw/refs/heads/main/models/face_detection_yunet/face_detection_yunet_2026may.onnx",
        "sha256": "ebafce4e3c118d6554634be5c27ab333b4c047a9a8c3faf1d7cf93101c22f0f0",
        "license": "MIT",
        "attribution": "OpenCV Model Zoo YuNet (MIT)",
        "recommended": True,
        "micro_cache": True,
    },
    "mediapipe_face_mesh": {
        "id": "mediapipe_face_mesh",
        "category": "face",
        "name": "478 точек + зрачки (MediaPipe Mesh · 4.6 МБ)",
        "short_name": "FaceMesh 478+Iris",
        "description": "Субпиксельный поиск центров зрачков, подбородка, лба и 3D-углов головы для ГОСТ / ICAO",
        "filename": "face_landmarker_Nx3x256x256.onnx",
        "size_mb": 4.64,
        "min_bytes": 4_000_000,
        "url": "https://github.com/yakhyo/mediapipe-face-mesh-onnx/releases/download/weights/face_landmarker_Nx3x256x256.onnx",
        "sha256": "111795f8703cdeb6d0c68a9f3cc966a0f23f8786bb00f4577a11f461fc4276ac",
        "license": "Apache-2.0",
        "attribution": "MediaPipe Face Landmarker ONNX (Apache-2.0)",
        "recommended": True,
        "micro_cache": True,
    },
}

DEFAULT_BG_MODEL = "birefnet_lite"
DEFAULT_SCAN_MODEL = "docaligner_pro"
DEFAULT_UPSCALE_MODEL = "realesrgan_4x"
DEFAULT_FACE_DET_MODEL = "yunet_face"
DEFAULT_FACE_MESH_MODEL = "mediapipe_face_mesh"

_SESSION_LOCK = threading.Lock()
_DOWNLOAD_LOCK = threading.Lock()
_DOWNLOAD_IO_LOCK = threading.Lock()
_ACTIVE_SESSION: Any = None
_ACTIVE_MODEL_ID: Optional[str] = None
_MICRO_SESSIONS: Dict[str, Any] = {}
_LAST_ACTIVE_PROVIDER: str = "CPUExecutionProvider"
_DOWNLOAD_STATE: Dict[str, Any] = {
    "downloading": False,
    "model_id": "",
    "progress_pct": 0,
    "downloaded_bytes": 0,
    "total_bytes": 0,
    "error": "",
}

_HTTP_TIMEOUT_SEC = 45.0
_DOWNLOAD_CHUNK_BYTES = 256 * 1024
_DOWNLOAD_EMIT_INTERVAL_SEC = 0.18
_DOWNLOAD_PROGRESS_CAP_PCT = 99
_MB_BYTES = 1024 * 1024
_CHECKSUM_PREFIX_CHARS = 12


def resolve_model_id(model_id: str) -> str:
    """Resolve legacy aliases to current model IDs."""
    key = (model_id or "").strip()
    key = MODEL_ALIASES.get(key, key)
    if key not in AI_MODELS:
        raise ValueError(f"Неизвестная ИИ-модель: {model_id}")
    return key


def get_model_meta(model_id: str) -> Dict[str, Any]:
    return AI_MODELS[resolve_model_id(model_id)]


def is_onnx_available() -> bool:
    """Fast check without eagerly importing onnxruntime at startup."""
    import importlib.util

    return (
        importlib.util.find_spec("onnxruntime") is not None
        and importlib.util.find_spec("numpy") is not None
    )


def is_trusted_model_url(url: str) -> bool:
    try:
        parsed = urllib.parse.urlparse(url)
    except Exception:
        return False
    if parsed.scheme != "https":
        return False
    host = (parsed.hostname or "").lower()
    return any(host == h or host.endswith(f".{h}") for h in _ALLOWED_MODEL_HOSTS)


def _min_valid_bytes(meta: Dict[str, Any]) -> int:
    return int(meta.get("min_bytes", 500_000))


def _is_valid_model_file(path: Path, meta: Dict[str, Any]) -> bool:
    try:
        return path.is_file() and path.stat().st_size >= _min_valid_bytes(meta)
    except OSError:
        return False


def get_bundled_model_path(model_id: str) -> Optional[Path]:
    """Return path inside preinstalled app/models folder if present and valid."""
    meta = get_model_meta(model_id)
    fname = meta["filename"]
    for base in (BUNDLED_MODELS_DIR, _ALT_BUNDLED_MODELS_DIR):
        cand = base / fname
        if _is_valid_model_file(cand, meta):
            return cand
    return None


def has_all_bundled_models() -> bool:
    """Return True when all current AI_MODELS are already present in the installed bundled models folder."""
    return all(get_bundled_model_path(mid) is not None for mid in AI_MODELS)


def compute_optimal_onnx_threads(perf_mode: Optional[str] = None) -> int:
    """
    Compute optimal ONNX intra-op thread count anchored to physical CPU cores
    (avoids Hyper-Threading L3 cache contention on office CPUs).
    """
    mode = (perf_mode or get_ai_perf_mode()).strip().lower()
    logical = int(psutil.cpu_count(logical=True) or os.cpu_count() or 2)
    physical = int(psutil.cpu_count(logical=False) or max(1, logical // 2))
    physical = max(1, physical)
    logical = max(physical, logical)

    auto_t = min(8, max(2 if logical >= 2 else 1, physical))
    if mode == "eco":
        return max(1, min(auto_t, physical // 2))
    if mode == "max":
        return min(12, max(physical, logical - 1 if logical > 2 else logical))
    # Default "auto": physical cores (capped at 8 to stay responsive for UI/OS)
    return auto_t


def get_onnx_runtime_info() -> Dict[str, Any]:
    """Return runtime provider & thread telemetry without eagerly loading models."""
    mode = get_ai_perf_mode()
    threads = compute_optimal_onnx_threads(mode)
    providers: List[str] = []
    if is_onnx_available():
        try:
            import onnxruntime as ort

            providers = list(ort.get_available_providers())
        except Exception:
            providers = []
    return {
        "perf_mode": mode,
        "threads": threads,
        "physical_cores": int(psutil.cpu_count(logical=False) or 1),
        "logical_cores": int(psutil.cpu_count(logical=True) or 1),
        "available_providers": providers,
        "directml_available": "DmlExecutionProvider" in providers,
        "active_provider": _LAST_ACTIVE_PROVIDER,
    }


def get_user_model_path(model_id: str) -> Path:
    meta = get_model_meta(model_id)
    return AI_MODELS_DIR / meta["filename"]


def resolve_model_path(model_id: str) -> Tuple[Path, bool]:
    """
    Resolve active path for model_id.
    Returns (path, is_bundled): prefers user override in %APPDATA%\\CopyShift\\models,
    then falls back to preinstalled bundled weights in <app>\\models.
    """
    meta = get_model_meta(model_id)
    user_path = AI_MODELS_DIR / meta["filename"]
    if _is_valid_model_file(user_path, meta):
        return user_path, False
    bundled = get_bundled_model_path(model_id)
    if bundled is not None:
        return bundled, True
    return user_path, False


def get_model_path(model_id: str) -> Path:
    path, _is_bundled = resolve_model_path(model_id)
    return path


def is_model_installed(model_id: str) -> bool:
    try:
        meta = get_model_meta(model_id)
        path, _ = resolve_model_path(model_id)
        return _is_valid_model_file(path, meta)
    except Exception:
        return False


def missing_model_message(model_id: str) -> str:
    """
    Build a human-readable Russian explanation for a missing local ONNX model.

    Used instead of raw ONNX Runtime / FileNotFoundError traces when weights are not installed:
    tells which model is missing, where its file is expected and how to install it.
    """
    key = (model_id or "").strip()
    try:
        meta: Optional[Dict[str, Any]] = get_model_meta(key)
    except (ValueError, KeyError):
        meta = None

    if meta is None:
        name = key or str(model_id)
        return (
            f"Модель «{name}» не установлена.\n"
            "Модель с таким идентификатором отсутствует в каталоге CopyShift.\n"
            "Нажмите «Скачать модель» на странице «ИИ-обработка»."
        )

    name = str(meta.get("name") or meta.get("short_name") or key)
    expected_path = get_model_path(key)
    bundled_path = get_bundled_model_path(key)
    lines = [f"Модель «{name}» не установлена."]
    if bundled_path is not None:
        lines.append(f"Ожидаемый файл: {expected_path}")
        lines.append(f"Предустановленная копия: {bundled_path}")
    else:
        lines.append(f"Ожидаемый файл: {expected_path}")
    download_url = str(meta.get("download_url") or meta.get("url") or "").strip()
    if download_url:
        lines.append(f"Скачать: {download_url}")
    lines.append("Нажмите «Скачать модель» на странице «ИИ-обработка».")
    return "\n".join(lines)


def list_ai_models(category: Optional[str] = None) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for mid, meta in AI_MODELS.items():
        if category and meta["category"] != category:
            continue
        path, is_bundled = resolve_model_path(mid)
        installed = _is_valid_model_file(path, meta)
        user_path = AI_MODELS_DIR / meta["filename"]
        user_installed = _is_valid_model_file(user_path, meta)
        bundled_path = get_bundled_model_path(mid)
        local_bytes = path.stat().st_size if installed else 0
        out.append(
            {
                "id": mid,
                "category": meta["category"],
                "name": meta["name"],
                "short_name": meta["short_name"],
                "description": meta["description"],
                "filename": meta["filename"],
                "size_mb": meta["size_mb"],
                "license": meta["license"],
                "attribution": meta.get("attribution", ""),
                "recommended": bool(meta.get("recommended", False)),
                "scale": meta.get("scale"),
                "installed": installed,
                "bundled": bool(bundled_path is not None),
                "user_installed": user_installed,
                "active_source": ("bundled" if (installed and is_bundled) else ("user" if installed else "missing")),
                "local_path": str(path) if installed else "",
                "local_size_bytes": local_bytes,
            }
        )
    return out


def get_ai_models_status(category: Optional[str] = None) -> Dict[str, Any]:
    with _DOWNLOAD_LOCK:
        dl = dict(_DOWNLOAD_STATE)
    models = list_ai_models(category=category)
    installed_count = sum(1 for m in models if m["installed"])
    bundled_count = sum(1 for m in models if m["bundled"])
    total_bytes = sum(int(m["local_size_bytes"]) for m in models if m["installed"])
    return {
        "onnx_available": is_onnx_available(),
        "models_dir": str(AI_MODELS_DIR),
        "bundled_models_dir": str(BUNDLED_MODELS_DIR),
        "installed_count": installed_count,
        "bundled_count": bundled_count,
        "total_count": len(models),
        "total_installed_bytes": total_bytes,
        "models": models,
        **dl,
    }


def verify_file_checksum(path: Path, sha256: Optional[str] = None, md5: Optional[str] = None) -> None:
    if not sha256 and not md5:
        return
    h_sha = hashlib.sha256() if sha256 else None
    h_md5 = hashlib.md5() if md5 else None
    with path.open("rb") as f:
        while True:
            chunk = f.read(_MB_BYTES)
            if not chunk:
                break
            if h_sha is not None:
                h_sha.update(chunk)
            if h_md5 is not None:
                h_md5.update(chunk)
    if h_sha is not None and sha256:
        actual = h_sha.hexdigest().lower()
        if actual != sha256.lower():
            raise ValueError(f"Контрольная сумма SHA-256 не совпала ({actual[:_CHECKSUM_PREFIX_CHARS]} != {sha256[:_CHECKSUM_PREFIX_CHARS]}).")
    if h_md5 is not None and md5:
        actual = h_md5.hexdigest().lower()
        if actual != md5.lower():
            raise ValueError(f"Контрольная сумма MD5 не совпала ({actual[:_CHECKSUM_PREFIX_CHARS]} != {md5[:_CHECKSUM_PREFIX_CHARS]}).")


def download_ai_model(
    model_id: str,
    on_progress: Optional[Callable[[Dict[str, Any]], None]] = None,
    cancel_event: Optional[threading.Event] = None,
    dest_dir: Optional[Path] = None,
    force: bool = False,
) -> Path:
    """Download the requested ONNX model into dest_dir (default %APPDATA%\\CopyShift\\models) with live progress."""
    mid = resolve_model_id(model_id)
    meta = AI_MODELS[mid]

    if not force and dest_dir is None:
        existing, _ = resolve_model_path(mid)
        if _is_valid_model_file(existing, meta):
            return existing

    target_dir = dest_dir if dest_dir is not None else AI_MODELS_DIR
    dest = target_dir / meta["filename"]
    if not force and _is_valid_model_file(dest, meta):
        return dest

    url = str(meta["url"])
    if not is_trusted_model_url(url):
        raise ValueError("Недоверенный адрес загрузки модели.")

    def _emit() -> None:
        if on_progress:
            try:
                on_progress(get_ai_models_status())
            except Exception:
                pass

    with _DOWNLOAD_IO_LOCK:
        if not force and _is_valid_model_file(dest, meta):
            return dest
        if cancel_event is not None and cancel_event.is_set():
            raise InterruptedError("Загрузка модели отменена пользователем.")
        with _DOWNLOAD_LOCK:
            _DOWNLOAD_STATE.update(
                {
                    "downloading": True,
                    "model_id": mid,
                    "progress_pct": 0,
                    "downloaded_bytes": 0,
                    "total_bytes": int(meta["size_mb"] * _MB_BYTES),
                    "error": "",
                }
            )

        _emit()
        target_dir.mkdir(parents=True, exist_ok=True)
        part_path = dest.with_name(f"{dest.name}.{os.getpid()}.{threading.get_ident()}.part")

        try:
            if cancel_event is not None and cancel_event.is_set():
                raise InterruptedError("Загрузка модели отменена пользователем.")
            req = urllib.request.Request(url, headers={"User-Agent": f"{APP_NAME}/{APP_VERSION}"})
            last_emit = 0.0
            with urllib.request.urlopen(req, timeout=_HTTP_TIMEOUT_SEC) as resp:
                if not is_trusted_model_url(resp.geturl()):
                    raise ValueError("Перенаправление загрузки модели на недоверенный адрес заблокировано.")
                total = int(resp.headers.get("Content-Length") or (meta["size_mb"] * _MB_BYTES))
                downloaded = 0
                with part_path.open("wb") as out_f:
                    while True:
                        if cancel_event is not None and cancel_event.is_set():
                            raise InterruptedError("Загрузка модели отменена пользователем.")
                        chunk = resp.read(_DOWNLOAD_CHUNK_BYTES)
                        if not chunk:
                            break
                        out_f.write(chunk)
                        downloaded += len(chunk)
                        now = time.monotonic()
                        if now - last_emit >= _DOWNLOAD_EMIT_INTERVAL_SEC:
                            last_emit = now
                            pct = min(_DOWNLOAD_PROGRESS_CAP_PCT, int((downloaded / max(1, total)) * 100))
                            with _DOWNLOAD_LOCK:
                                _DOWNLOAD_STATE.update(
                                    {
                                        "downloaded_bytes": downloaded,
                                        "total_bytes": total,
                                        "progress_pct": pct,
                                    }
                                )
                            _emit()

            if not _is_valid_model_file(part_path, meta):
                raise ValueError("Файл ИИ-модели скачался не полностью.")

            verify_file_checksum(
                part_path,
                sha256=meta.get("sha256"),
                md5=meta.get("md5"),
            )

            if force:
                # Evict any cached ORT session holding dest open before replacing on Windows
                global _ACTIVE_SESSION, _ACTIVE_MODEL_ID
                with _SESSION_LOCK:
                    if _ACTIVE_MODEL_ID == mid:
                        _ACTIVE_SESSION = None
                        _ACTIVE_MODEL_ID = None
                        gc.collect()
                    if mid in _MICRO_SESSIONS:
                        _MICRO_SESSIONS.pop(mid, None)
                        gc.collect()

            os.replace(part_path, dest)
            with _DOWNLOAD_LOCK:
                _DOWNLOAD_STATE.update(
                    {
                        "downloading": False,
                        "progress_pct": 100,
                        "downloaded_bytes": dest.stat().st_size,
                        "total_bytes": dest.stat().st_size,
                        "error": "",
                    }
                )
            _emit()
            return dest
        except InterruptedError:
            part_path.unlink(missing_ok=True)
            with _DOWNLOAD_LOCK:
                _DOWNLOAD_STATE.update({"downloading": False, "error": "Загрузка отменена"})
            _emit()
            raise
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            part_path.unlink(missing_ok=True)
            err_msg = "Не удалось скачать ИИ-модель — проверьте подключение к интернету."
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


def get_onnx_session(
    model_id: str,
    on_progress: Optional[Callable[[Dict[str, Any]], None]] = None,
    cancel_event: Optional[threading.Event] = None,
) -> Any:
    """Get or load the single active CPU ONNX InferenceSession (evicting any previous model to save RAM).

    Raises RuntimeError with a human-readable diagnostic when the model file is not installed.
    """
    global _ACTIVE_SESSION, _ACTIVE_MODEL_ID
    if not is_onnx_available():
        raise RuntimeError("Движок ONNX Runtime не установлен в этой сборке.")

    mid = resolve_model_id(model_id)
    if not get_model_path(mid).is_file():
        # Friendly diagnostics instead of a raw ONNX Runtime / FileNotFoundError trace.
        raise RuntimeError(missing_model_message(mid))

    if not is_model_installed(mid):
        # Weight file exists but is incomplete/corrupted: let the downloader replace it.
        download_ai_model(mid, on_progress=on_progress, cancel_event=cancel_event)
        if not is_model_installed(mid):
            raise RuntimeError(missing_model_message(mid))

    model_path = get_model_path(mid)

    if cancel_event is not None and cancel_event.is_set():
        raise InterruptedError("Загрузка ИИ-модели отменена пользователем.")

    with _SESSION_LOCK:
        is_micro = bool(AI_MODELS[mid].get("micro_cache"))
        if is_micro:
            cached = _MICRO_SESSIONS.get(mid)
            if cached is not None:
                return cached
        elif _ACTIVE_SESSION is not None and _ACTIVE_MODEL_ID == mid:
            return _ACTIVE_SESSION

        if not is_micro and _ACTIVE_SESSION is not None:
            _ACTIVE_SESSION = None
            _ACTIVE_MODEL_ID = None
            gc.collect()

        import onnxruntime as ort

        global _LAST_ACTIVE_PROVIDER
        threads = compute_optimal_onnx_threads()
        sess_opts = ort.SessionOptions()
        sess_opts.intra_op_num_threads = threads
        sess_opts.inter_op_num_threads = 1
        sess_opts.enable_mem_pattern = True
        sess_opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL

        avail = ort.get_available_providers()
        use_dml = (not is_micro) and ("DmlExecutionProvider" in avail)
        sess = None
        if use_dml:
            try:
                # DirectML requires enable_mem_pattern=False & ORT_SEQUENTIAL or session creation fails
                dml_opts = ort.SessionOptions()
                dml_opts.intra_op_num_threads = threads
                dml_opts.inter_op_num_threads = 1
                dml_opts.enable_mem_pattern = False
                dml_opts.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
                dml_opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
                sess = ort.InferenceSession(
                    str(model_path),
                    sess_options=dml_opts,
                    providers=["DmlExecutionProvider", "CPUExecutionProvider"],
                )
            except Exception as exc:
                _LOG.warning("DirectML init failed for '%s', falling back to CPU: %s", mid, exc)
                sess = None

        if sess is None:
            sess = ort.InferenceSession(
                str(model_path),
                sess_options=sess_opts,
                providers=["CPUExecutionProvider"],
            )

        try:
            active_provs = sess.get_providers()
            _LAST_ACTIVE_PROVIDER = str(active_provs[0]) if active_provs else "CPUExecutionProvider"
        except Exception:
            _LAST_ACTIVE_PROVIDER = "CPUExecutionProvider"

        _LOG.info("Loaded ONNX model '%s' (%s, threads=%d)", mid, _LAST_ACTIVE_PROVIDER, threads)
        if is_micro:
            _MICRO_SESSIONS[mid] = sess
        else:
            _ACTIVE_SESSION = sess
            _ACTIVE_MODEL_ID = mid
        return sess


def release_ai_session() -> None:
    global _ACTIVE_SESSION, _ACTIVE_MODEL_ID
    with _SESSION_LOCK:
        changed = False
        if _ACTIVE_SESSION is not None:
            _ACTIVE_SESSION = None
            _ACTIVE_MODEL_ID = None
            changed = True
        if _MICRO_SESSIONS:
            _MICRO_SESSIONS.clear()
            changed = True
        if changed:
            gc.collect()


def delete_ai_model(model_id: str) -> bool:
    """
    Delete a user-downloaded ONNX model from %APPDATA%\\CopyShift\\models.
    Preinstalled bundled models in <app>\\models are protected and stay available.
    """
    global _ACTIVE_SESSION, _ACTIVE_MODEL_ID
    mid = resolve_model_id(model_id)
    with _SESSION_LOCK:
        evicted = False
        if _ACTIVE_MODEL_ID == mid and _ACTIVE_SESSION is not None:
            _ACTIVE_SESSION = None
            _ACTIVE_MODEL_ID = None
            evicted = True
        if mid in _MICRO_SESSIONS:
            _MICRO_SESSIONS.pop(mid, None)
            evicted = True
        if evicted:
            gc.collect()

    user_path = get_user_model_path(mid)
    if user_path.is_file():
        user_path.unlink(missing_ok=True)
        return True
    return False


def cleanup_obsolete_models(
    models_dir: Optional[Path] = None,
    *,
    part_max_age_seconds: float = 3600.0,
) -> Tuple[int, int]:
    """
    Remove obsolete pre-v2.1 ONNX weights (e.g. u2net_human_seg.onnx, isnet-general-use.onnx)
    and abandoned *.part downloads (> 1h old) from %APPDATA%\\CopyShift\\models.
    Active models in AI_MODELS are never touched.
    Returns (removed_file_count, freed_bytes).
    """
    target_dir = models_dir if models_dir is not None else AI_MODELS_DIR
    if not target_dir.is_dir():
        return 0, 0

    active_names = {str(meta["filename"]).lower() for meta in AI_MODELS.values()}
    obsolete_names = {n.lower() for n in OBSOLETE_MODEL_FILENAMES} - active_names
    now_ts = time.time()
    part_age_sec = max(0.0, float(part_max_age_seconds))

    removed = 0
    freed = 0

    try:
        entries = list(target_dir.iterdir())
    except OSError:
        return 0, 0

    for item in entries:
        if not item.is_file():
            continue
        low_name = item.name.lower()
        try:
            st = item.stat()
        except OSError:
            continue

        should_delete = False
        if low_name in obsolete_names:
            should_delete = True
        elif low_name.endswith(".part") and max(0.0, now_ts - st.st_mtime) >= part_age_sec:
            should_delete = True

        if should_delete:
            try:
                sz = int(st.st_size)
                item.unlink()
                removed += 1
                freed += sz
            except OSError:
                pass

    return removed, freed
