"""Pytest configuration for the legacy standalone test suites.

`tests/test_*.py` scripts are executed as isolated subprocesses by
`tests/test_runner_bridge.py`; pytest itself must not import them directly
(importing would only build their fixtures, and it duplicates the run).
"""
from __future__ import annotations

import pytest

collect_ignore = [
    "test_audit_regressions.py",
    "test_ai_studio.py",
    "test_conversions.py",
]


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
