"""Filesystem locations used across CopyShift (frozen bundle vs source checkout).

Kept separate from `app.config` so path math can be imported without pulling in
settings-file I/O; `app.config` re-exports these names for backwards compatibility.
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

IS_FROZEN = bool(getattr(sys, "frozen", False))
BUNDLE_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
APP_DIR = Path(sys.executable).resolve().parent if IS_FROZEN else Path(__file__).resolve().parent.parent

ASSETS_DIR = (BUNDLE_DIR / "assets") if IS_FROZEN else (APP_DIR / "assets")

if IS_FROZEN:
    # Isolate temp workspace per process PID so simultaneous instances never clash
    WORK_DIR = Path(tempfile.gettempdir()) / f"CopyShift_tmp_{os.getpid()}"
else:
    WORK_DIR = APP_DIR / "workspace_tmp"

_SETTINGS_DIR = Path(os.environ.get("APPDATA") or Path.home()) / "CopyShift"
