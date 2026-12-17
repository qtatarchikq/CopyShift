"""Pytest configuration shared by all native test modules."""
from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _isolated_user_settings(monkeypatch, tmp_path):
    """Redirect settings persistence to a fresh temp file for every collected test.

    In-process tests (history filters, print layout, disk checks, ...) must not
    write the user's real ``%APPDATA%\\CopyShift\\settings.json``; the settings
    store resolves the path through ``app.config._SETTINGS_FILE`` on every call,
    so patching that module attribute is enough. Each test gets its own file so
    saved settings (API key, flags) never leak from one test to the next.
    """
    import app.config as app_config

    path = tmp_path / "settings.json"
    monkeypatch.setattr(app_config, "_SETTINGS_FILE", path)
    yield path
