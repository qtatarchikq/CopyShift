"""Public configuration façade.

Historically this module merged five unrelated concerns; they now live in focused
modules and are re-exported here so existing `from app.config import ...` imports
keep working unchanged:

* `app.paths` — filesystem locations (frozen bundle vs source checkout)
* `app.formats` — input extension sets, target-format matrix, labels
* `app.settings_store` — `settings.json` I/O and typed preference accessors
* `app.presets` — «Быстрые сценарии» catalog (built-in + custom)

Only the output-directory state stays here, because it is mutable module-level
state that tests isolate by monkeypatching `app.config._CURRENT_OUTPUT_DIR` /
`app.config.OUTPUT_DIR` / `app.config._SETTINGS_FILE` (the settings store resolves
its file through `app.config` on every call for the same reason).
"""
from __future__ import annotations

import os
import tempfile
from pathlib import Path
from typing import Any, Dict, List

from app.formats import (
    ALL_INPUTS,
    DOC_INPUTS,
    EXCEL_INPUTS,
    FORMAT_LABELS,
    IMAGE_INPUTS,
    OUTPUT_MATRIX,
    PDF_INPUTS,
    POWERPOINT_INPUTS,
    TEXT_INPUTS,
    WORD_INPUTS,
    get_allowed_targets,
    get_category,
    get_extension,
)
from app.paths import _SETTINGS_DIR, APP_DIR, ASSETS_DIR, BUNDLE_DIR, IS_FROZEN, WORK_DIR
from app.presets import (
    COPY_CENTER_PRESETS,
    add_custom_preset,
    delete_custom_preset,
    find_preset_by_id,
    get_all_presets,
    get_custom_presets,
)
from app.settings_store import (
    _SETTINGS_LOCK,
    DEFAULT_DEEPSEEK_CONFIG,
    DEFAULT_ID_PRINT_CONFIG,
    DEFAULT_WATCH_CONFIG,
    MAX_CUSTOM_PRESETS,
    _read_settings_unlocked,
    _write_settings_unlocked,
    get_ai_perf_mode,
    get_deepseek_api_key,
    get_deepseek_config,
    get_id_print_config,
    get_mica_enabled,
    get_theme,
    get_update_prefs,
    get_watch_config,
    get_window_state,
    has_deepseek_api_key,
    load_settings,
    save_deepseek_config,
    save_id_print_config,
    save_update_prefs,
    save_watch_config,
    save_window_state,
    set_ai_perf_mode,
    set_deepseek_api_key,
    set_mica_enabled,
    set_theme,
    update_settings,
)

_SETTINGS_FILE = _SETTINGS_DIR / "settings.json"


def _default_output_dir() -> Path:
    if IS_FROZEN:
        app_str = str(APP_DIR).lower()
        # Installed under AppData\Local\Programs or Program Files -> visible Documents\CopyShift folder
        if "appdata" in app_str or "program files" in app_str:
            docs = Path.home() / "Documents" / "CopyShift"
            try:
                docs.mkdir(parents=True, exist_ok=True)
                return docs
            except OSError:
                pass
    preferred = APP_DIR / ("CopyShift_Output" if IS_FROZEN else "output")
    try:
        preferred.mkdir(parents=True, exist_ok=True)
        probe = preferred / ".write_test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
        return preferred
    except OSError:
        fallback = Path.home() / "Documents" / "CopyShift"
        try:
            fallback.mkdir(parents=True, exist_ok=True)
            return fallback
        except OSError:
            tmp_fallback = Path(tempfile.gettempdir()) / "CopyShift_Output"
            try:
                tmp_fallback.mkdir(parents=True, exist_ok=True)
            except OSError:
                pass
            return tmp_fallback


def _load_saved_output_dir() -> Path:
    try:
        data = load_settings()
        raw = data.get("output_dir")
        if raw:
            p = Path(raw)
            p.mkdir(parents=True, exist_ok=True)
            return p
    except Exception:
        pass
    return _default_output_dir()


_CURRENT_OUTPUT_DIR: Path = _load_saved_output_dir()
OUTPUT_DIR = _CURRENT_OUTPUT_DIR


def get_output_dir() -> Path:
    global _CURRENT_OUTPUT_DIR, OUTPUT_DIR
    try:
        _CURRENT_OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        return _CURRENT_OUTPUT_DIR
    except OSError:
        fallback = _default_output_dir()
        _CURRENT_OUTPUT_DIR = fallback
        OUTPUT_DIR = fallback
        return fallback


def set_output_dir(new_path: str | Path) -> Path:
    global _CURRENT_OUTPUT_DIR, OUTPUT_DIR
    resolved = Path(new_path).expanduser().resolve()
    resolved.mkdir(parents=True, exist_ok=True)
    probe = resolved / f".copyshift_write_probe_{os.getpid()}.tmp"
    try:
        probe.write_text("ok", encoding="utf-8")
    finally:
        probe.unlink(missing_ok=True)
    _CURRENT_OUTPUT_DIR = resolved
    OUTPUT_DIR = resolved
    update_settings({"output_dir": str(resolved)})
    return resolved


def get_last_seen_version() -> str:
    """Version whose «Что нового» dialog the user has already acknowledged ('' if never)."""
    data = load_settings()
    return str(data.get("last_seen_version") or "")


def set_last_seen_version(value: str) -> None:
    """Remember the version whose «Что нового» dialog was acknowledged."""
    update_settings({"last_seen_version": str(value or "").strip()})


def get_fat_warning_dismissed() -> bool:
    """Whether the user asked not to warn again about FAT32/exFAT output folders."""
    return bool(load_settings().get("fat_warning_dismissed", False))


def set_fat_warning_dismissed(value: bool) -> None:
    """Persist the «don't warn again» choice for the FAT32/exFAT warning."""
    update_settings({"fat_warning_dismissed": bool(value)})


for _d in (WORK_DIR, _CURRENT_OUTPUT_DIR):
    try:
        _d.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
