"""User settings persisted in `%APPDATA%\\CopyShift\\settings.json` plus typed accessors.

The live settings path is resolved through `app.config._SETTINGS_FILE` on every
call: tests (and the settings page) repoint that module attribute to isolate the
store, and monkeypatching here must stay effective. That is why the path is not
cached in this module.
"""
from __future__ import annotations

import json
import os
import shutil
import threading
from pathlib import Path
from typing import Any, Dict

MAX_CUSTOM_PRESETS = 20

DEFAULT_WATCH_CONFIG: Dict[str, Any] = {
    "enabled": False,
    "watch_dir": "",
    "preset_id": "photos_to_a4_pdf",
    "preset_name": "Фото → A4 PDF",
    "options": {},
    "auto_start": False,
    "recursive": False,
}

DEFAULT_ID_PRINT_CONFIG: Dict[str, Any] = {
    "sheet_size": "4x6",
    "scale_x": 1.0,
    "scale_y": 1.0,
    "control_ruler": False,
    "auto_fit_on_load": True,
}

DEFAULT_DEEPSEEK_CONFIG: Dict[str, Any] = {
    "model": "deepseek-flash",
    "mask_pii": True,
    "thinking": False,
    "ocr_rich_layout": True,
    "api_key_enc": "",
}

_SETTINGS_LOCK = threading.Lock()


def _settings_file() -> Path:
    """Current settings.json path, honoring test isolation through app.config."""
    import app.config as app_config

    return app_config._SETTINGS_FILE


def _read_settings_unlocked() -> Dict[str, Any]:
    settings_file = _settings_file()
    bak_file = settings_file.with_name(f"{settings_file.name}.bak")
    for idx, candidate in enumerate((settings_file, bak_file)):
        try:
            if candidate.is_file():
                raw = json.loads(candidate.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    if idx == 1:
                        # Primary settings.json was corrupted — restore from .bak silently
                        try:
                            shutil.copy2(bak_file, settings_file)
                        except OSError:
                            pass
                    return raw
        except Exception:
            continue
    return {}


def _write_settings_unlocked(data: Dict[str, Any]) -> None:
    settings_file = _settings_file()
    settings_file.parent.mkdir(parents=True, exist_ok=True)
    if settings_file.is_file():
        try:
            if settings_file.stat().st_size > 0:
                bak_file = settings_file.with_name(f"{settings_file.name}.bak")
                shutil.copy2(settings_file, bak_file)
        except OSError:
            pass
    tmp_path = settings_file.with_name(f"{settings_file.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        tmp_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp_path, settings_file)
    finally:
        tmp_path.unlink(missing_ok=True)


def load_settings() -> Dict[str, Any]:
    with _SETTINGS_LOCK:
        return dict(_read_settings_unlocked())


def update_settings(patch: Dict[str, Any]) -> Dict[str, Any]:
    with _SETTINGS_LOCK:
        data = _read_settings_unlocked()
        data.update(patch)
        try:
            _write_settings_unlocked(data)
        except OSError:
            pass
        return dict(data)


def get_watch_config() -> Dict[str, Any]:
    data = load_settings()
    raw = data.get("watch_folder")
    merged = dict(DEFAULT_WATCH_CONFIG)
    if isinstance(raw, dict):
        for key in DEFAULT_WATCH_CONFIG:
            if key in raw:
                merged[key] = raw[key]
    return merged


def save_watch_config(cfg: Dict[str, Any]) -> Dict[str, Any]:
    merged = dict(DEFAULT_WATCH_CONFIG)
    for key in DEFAULT_WATCH_CONFIG:
        if key in cfg:
            merged[key] = cfg[key]
    update_settings({"watch_folder": merged})
    return merged


def get_update_prefs() -> Dict[str, Any]:
    data = load_settings()
    raw = data.get("updates")
    prefs = {"check_on_start": True}
    if isinstance(raw, dict) and "check_on_start" in raw:
        prefs["check_on_start"] = bool(raw["check_on_start"])
    return prefs


def save_update_prefs(check_on_start: bool) -> Dict[str, Any]:
    prefs = {"check_on_start": bool(check_on_start)}
    update_settings({"updates": prefs})
    return prefs


def get_theme() -> str:
    data = load_settings()
    raw = str(data.get("theme") or "light").strip().lower()
    return raw if raw in ("system", "light", "dark") else "light"


def set_theme(theme: str) -> str:
    raw = str(theme).strip().lower()
    cleaned = raw if raw in ("system", "light", "dark") else "light"
    update_settings({"theme": cleaned})
    return cleaned


def get_mica_enabled() -> bool:
    data = load_settings()
    if "mica_enabled" in data:
        return bool(data["mica_enabled"])
    return True


def set_mica_enabled(enabled: bool) -> bool:
    val = bool(enabled)
    update_settings({"mica_enabled": val})
    return val


def get_id_print_config() -> Dict[str, Any]:
    data = load_settings()
    raw = data.get("id_print_calibration")
    merged = dict(DEFAULT_ID_PRINT_CONFIG)
    if isinstance(raw, dict):
        sh = str(raw.get("sheet_size") or "").strip().lower()
        if sh in ("4x6", "10x15", "13x18", "a4"):
            merged["sheet_size"] = sh
        for axis in ("scale_x", "scale_y"):
            if axis in raw:
                try:
                    v = float(raw[axis])
                    merged[axis] = max(0.88, min(1.12, round(v, 5)))
                except (TypeError, ValueError):
                    pass
        if "control_ruler" in raw:
            merged["control_ruler"] = bool(raw["control_ruler"])
        if "auto_fit_on_load" in raw:
            merged["auto_fit_on_load"] = bool(raw["auto_fit_on_load"])
    return merged


def save_id_print_config(patch: Dict[str, Any]) -> Dict[str, Any]:
    cur = get_id_print_config()
    if "sheet_size" in patch:
        sh = str(patch["sheet_size"] or "").strip().lower()
        if sh in ("4x6", "10x15", "13x18", "a4"):
            cur["sheet_size"] = sh
    for axis in ("scale_x", "scale_y"):
        if axis in patch:
            try:
                v = float(patch[axis])
                cur[axis] = max(0.88, min(1.12, round(v, 5)))
            except (TypeError, ValueError):
                pass
    if "control_ruler" in patch:
        cur["control_ruler"] = bool(patch["control_ruler"])
    if "auto_fit_on_load" in patch:
        cur["auto_fit_on_load"] = bool(patch["auto_fit_on_load"])
    update_settings({"id_print_calibration": cur})
    return cur


def get_ai_perf_mode() -> str:
    data = load_settings()
    raw = str(data.get("ai_perf_mode") or "auto").strip().lower()
    return raw if raw in ("eco", "auto", "max") else "auto"


def set_ai_perf_mode(mode: str) -> str:
    raw = str(mode or "auto").strip().lower()
    cleaned = raw if raw in ("eco", "auto", "max") else "auto"
    update_settings({"ai_perf_mode": cleaned})
    return cleaned


def get_window_state() -> Dict[str, Any]:
    data = load_settings()
    raw = data.get("window_state")
    if not isinstance(raw, dict):
        return {}
    out: Dict[str, Any] = {}
    for k in ("x", "y", "width", "height"):
        if k in raw:
            try:
                out[k] = int(raw[k])
            except (TypeError, ValueError):
                pass
    if "maximized" in raw:
        out["maximized"] = bool(raw["maximized"])
    if "sidebar_compact" in raw and raw["sidebar_compact"] is not None:
        out["sidebar_compact"] = bool(raw["sidebar_compact"])
    return out


def save_window_state(state: Dict[str, Any]) -> Dict[str, Any]:
    clean: Dict[str, Any] = {}
    for k in ("x", "y", "width", "height"):
        if k in state and state[k] is not None:
            try:
                clean[k] = int(state[k])
            except (TypeError, ValueError):
                pass
    if "maximized" in state:
        clean["maximized"] = bool(state["maximized"])
    if "sidebar_compact" in state and state["sidebar_compact"] is not None:
        clean["sidebar_compact"] = bool(state["sidebar_compact"])
    update_settings({"window_state": clean})
    return clean


def get_deepseek_config() -> Dict[str, Any]:
    """Return persisted DeepSeek cloud AI preferences (without decrypting the API key)."""
    data = load_settings()
    raw = data.get("deepseek")
    merged = dict(DEFAULT_DEEPSEEK_CONFIG)
    if isinstance(raw, dict):
        model = str(raw.get("model") or "").strip().lower()
        if model in ("deepseek-flash", "deepseek-v4-pro"):
            merged["model"] = model
        if "mask_pii" in raw:
            merged["mask_pii"] = bool(raw["mask_pii"])
        if "thinking" in raw:
            merged["thinking"] = bool(raw["thinking"])
        if "ocr_rich_layout" in raw:
            merged["ocr_rich_layout"] = bool(raw["ocr_rich_layout"])
        if isinstance(raw.get("api_key_enc"), str):
            merged["api_key_enc"] = raw["api_key_enc"].strip()
    return merged


def save_deepseek_config(patch: Dict[str, Any]) -> Dict[str, Any]:
    """Persist DeepSeek cloud AI preferences (model, mask_pii, thinking, ocr_rich_layout)."""
    cur = get_deepseek_config()
    if "model" in patch:
        model = str(patch["model"] or "").strip().lower()
        if model in ("deepseek-flash", "deepseek-v4-pro"):
            cur["model"] = model
    if "mask_pii" in patch:
        cur["mask_pii"] = bool(patch["mask_pii"])
    if "thinking" in patch:
        cur["thinking"] = bool(patch["thinking"])
    if "ocr_rich_layout" in patch:
        cur["ocr_rich_layout"] = bool(patch["ocr_rich_layout"])
    if "api_key_enc" in patch and isinstance(patch["api_key_enc"], str):
        cur["api_key_enc"] = patch["api_key_enc"].strip()
    update_settings({"deepseek": cur})
    return cur


def get_deepseek_api_key() -> str:
    """Decrypt and return the saved DeepSeek API key (empty string if not configured)."""
    enc = str(get_deepseek_config().get("api_key_enc") or "")
    if not enc:
        return ""
    from app.ai_deepseek import unprotect_secret

    return unprotect_secret(enc)


def set_deepseek_api_key(plaintext_key: str) -> bool:
    """Encrypt and store (or clear when empty) the DeepSeek API key via Windows DPAPI."""
    cleaned = (plaintext_key or "").strip()
    if not cleaned:
        save_deepseek_config({"api_key_enc": ""})
        return False
    from app.ai_deepseek import protect_secret

    save_deepseek_config({"api_key_enc": protect_secret(cleaned)})
    return True


def has_deepseek_api_key() -> bool:
    """Fast check whether a DeepSeek API key is saved (without invoking DPAPI decryption)."""
    return bool(str(get_deepseek_config().get("api_key_enc") or "").strip())
