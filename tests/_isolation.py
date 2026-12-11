"""Per-run isolation of the real user settings file for the standalone suites.

The legacy scripts exercise real code paths that persist settings (for example
``set_output_dir`` writes ``output_dir`` into the store).  A test run must never
overwrite the user's ``%APPDATA%\\CopyShift\\settings.json``, so every script
repoints ``app.config._SETTINGS_FILE`` at a throwaway temp file first: the
settings store resolves the path through ``app.config`` on every call, which
keeps the redirection effective.
"""
from __future__ import annotations

import tempfile
from pathlib import Path


def isolate_settings() -> Path:
    """Point the settings store at a fresh temp file and return its path."""
    import app.config as app_config

    path = Path(tempfile.mkdtemp(prefix="copyshift_test_settings_")) / "settings.json"
    app_config._SETTINGS_FILE = path
    return path
