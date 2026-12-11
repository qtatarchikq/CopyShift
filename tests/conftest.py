"""Pytest configuration for the legacy standalone test suites.

`tests/test_*.py` scripts are executed as isolated subprocesses by
`tests/test_runner_bridge.py`; pytest itself must not import them directly
(importing would only build their fixtures, and it duplicates the run).
"""
from __future__ import annotations

collect_ignore = [
    "test_audit_regressions.py",
    "test_ai_studio.py",
    "test_conversions.py",
]
