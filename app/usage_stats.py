"""Lightweight anonymous usage statistics for CopyShift.

Design goals:
- Near-zero overhead: counters live in memory (dict increments, ~100 ns each);
  the JSON file is written at most once per 30 seconds and on shutdown.
- Privacy-safe: only aggregated counters are stored — no file names, no paths,
  no contents, no API keys. Users can inspect the file at any time.
- Failure-proof: every file operation is guarded; statistics never break the app.

Counters:
- sessions                 — number of app launches
- conversions              — total/files/failed + by target format + by preset
- features                 — feature usage (id_photo, ai_bg, ai_scan, ai_upscale, ...)
- pages                    — UI tab views
- updates                  — update checks / installs / errors
- log                      — errors & warnings seen by the logging pipeline
"""
from __future__ import annotations

import copy
import json
import logging
import os
import threading
import time
from pathlib import Path
from typing import Any, Dict, Optional

from app.config import _SETTINGS_DIR
from app.meta import APP_VERSION

STATS_FILE: Path = _SETTINGS_DIR / "usage_stats.json"

#: Flush cadence for the in-memory counters (inline flush, no background thread).
FLUSH_INTERVAL_SECONDS = 30.0

_SCHEMA_VERSION = 1

_lock = threading.Lock()
_state: Dict[str, Any] = {}
_dirty = False
_last_flush = 0.0
_active_file: Path = STATS_FILE
_enabled = False
_session_counted = False


def _default_state() -> Dict[str, Any]:
    return {
        "schema": _SCHEMA_VERSION,
        "app_version": APP_VERSION,
        "first_seen": time.strftime("%Y-%m-%d"),
        "sessions": 0,
        "conversions": {
            "total": 0,
            "files": 0,
            "failed": 0,
            "by_format": {},
            "by_preset": {},
        },
        "features": {},
        "features_files": {},
        "pages": {},
        "updates": {"checks": 0, "installs": 0, "errors": 0},
        "log": {"errors": 0, "warnings": 0},
    }


def _ensure_keys(dst: Dict[str, Any], src: Dict[str, Any]) -> None:
    """Recursively fill default keys into dst (dst wins where present)."""
    for key, value in src.items():
        if key not in dst:
            dst[key] = copy.deepcopy(value)
        elif isinstance(value, dict) and isinstance(dst.get(key), dict):
            _ensure_keys(dst[key], value)


def init_usage_stats(stats_file: Optional[Path] = None) -> None:
    """Load (or create) the statistics file. Safe to call multiple times."""
    global _state, _active_file, _enabled, _session_counted
    with _lock:
        _active_file = stats_file if stats_file is not None else STATS_FILE
        state = _default_state()
        try:
            if _active_file.is_file():
                raw = _active_file.read_text(encoding="utf-8")
                loaded = json.loads(raw) if raw.strip() else {}
                if isinstance(loaded, dict):
                    _ensure_keys(state, loaded)
                    state.update({k: v for k, v in loaded.items() if k != "schema" or v == state.get("schema")})
        except Exception:
            pass
        state["schema"] = _SCHEMA_VERSION
        state["app_version"] = APP_VERSION
        _state = state
        _enabled = True
        if not _session_counted:
            _state["sessions"] = int(_state.get("sessions", 0)) + 1
            _session_counted = True
            _dirty = True


def reset_usage_stats() -> None:
    """Drop all counters (used by tests and a potential 'reset statistics' action)."""
    global _state, _dirty, _last_flush
    with _lock:
        sessions = int(_state.get("sessions", 0))
        _state = _default_state()
        _state["sessions"] = sessions
        _dirty = True
        _last_flush = 0.0
        _enabled = True


def track(event: str, amount: int = 1, **dims: str) -> None:
    """Increment a counter bucket. Each `dims` value becomes the bucket key.

    Examples: track("pages", name="convert") → pages["convert"] += 1
              track("updates", name="checks") → updates["checks"] += 1
    """
    global _dirty
    if not _enabled:
        return
    with _lock:
        bucket = _state.setdefault(event, {})
        for _key, value in dims.items():
            bucket[str(value)] = int(bucket.get(str(value), 0)) + amount
        _dirty = True
        _maybe_flush_locked()


def track_conversion(target_format: str, preset_label: str, files: int, failed: int = 0) -> None:
    global _dirty
    if not _enabled:
        return
    with _lock:
        conv = _state.setdefault("conversions", _default_state()["conversions"])
        conv["total"] = int(conv.get("total", 0)) + 1
        conv["files"] = int(conv.get("files", 0)) + int(files)
        conv["failed"] = int(conv.get("failed", 0)) + int(failed)
        fmt = str(target_format or "?").lower()
        conv["by_format"][fmt] = int(conv["by_format"].get(fmt, 0)) + 1
        preset = str(preset_label or "manual").strip() or "manual"
        conv["by_preset"][preset] = int(conv["by_preset"].get(preset, 0)) + 1
        _dirty = True
        _maybe_flush_locked()


def track_feature(name: str, amount: int = 1, files: int = 0) -> None:
    """Increment a named feature counter (and optionally the processed-file count)."""
    global _dirty
    if not _enabled:
        return
    with _lock:
        features = _state.setdefault("features", {})
        features[str(name)] = int(features.get(str(name), 0)) + amount
        if files:
            ff = _state.setdefault("features_files", {})
            ff[str(name)] = int(ff.get(str(name), 0)) + int(files)
        _dirty = True
        _maybe_flush_locked()


def track_log_record(levelname: str, levelno: int) -> None:
    """Count errors/warnings observed by the logging pipeline."""
    global _dirty
    if not _enabled:
        return
    if levelno < logging.WARNING:
        return
    key = "errors" if levelno >= logging.ERROR else "warnings"
    with _lock:
        log = _state.setdefault("log", {"errors": 0, "warnings": 0})
        log[key] = int(log.get(key, 0)) + 1
        _dirty = True
        _maybe_flush_locked()


def _maybe_flush_locked() -> None:
    """Inline flush when the interval elapsed (callers hold _lock)."""
    global _last_flush
    now = time.monotonic()
    if now - _last_flush >= FLUSH_INTERVAL_SECONDS:
        _write_locked()
        _last_flush = now


def _write_locked() -> None:
    global _dirty
    try:
        _active_file.parent.mkdir(parents=True, exist_ok=True)
        tmp = _active_file.with_suffix(".tmp")
        with tmp.open("w", encoding="utf-8") as fh:
            json.dump(_state, fh, ensure_ascii=False, sort_keys=True)
        os.replace(str(tmp), str(_active_file))
        _dirty = False
    except Exception:
        pass


def flush_usage_stats(force: bool = True) -> None:
    """Persist counters now. Called on shutdown and by the inline throttle."""
    global _dirty
    if not _enabled:
        return
    with _lock:
        if force or _dirty:
            _write_locked()


def snapshot_usage_stats() -> Dict[str, Any]:
    """Deep copy of the current counters (for diagnostics reports)."""
    with _lock:
        return copy.deepcopy(_state)
