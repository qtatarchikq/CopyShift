"""Run the legacy CopyShift test scripts as isolated pytest suites.

The three scripts under `tests/` remain the source of truth and can still be
launched directly. This bridge gives them pytest discovery, markers and a
per-suite selection:

    pytest                      # everything (minutes)
    pytest -m "not slow"        # fast audit suite only
    pytest -m "word_com"        # suites that may exercise Office/Word
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]

SUITES: dict[str, dict[str, object]] = {
    "audit": {
        "script": "tests/test_audit_regressions.py",
        "success_marker": "ALL AUDIT REGRESSION TESTS PASSED",
        "marks": (),
        "timeout": 900,
    },
    "conversions": {
        "script": "tests/test_conversions.py",
        "success_marker": "ALL CONVERSION TESTS PASSED",
        "marks": (pytest.mark.slow,),
        "timeout": 1800,
    },
    "ai_studio": {
        "script": "tests/test_ai_studio.py",
        "success_marker": "ALL AI STUDIO TESTS PASSED",
        "marks": (pytest.mark.slow,),
        "timeout": 1800,
    },
}


def _child_env() -> dict[str, str]:
    env = dict(os.environ)
    env.setdefault("PYTHONPATH", str(REPO_ROOT))
    env.setdefault("QT_QPA_PLATFORM", "offscreen")
    env.setdefault("PYTHONUTF8", "1")
    env.setdefault("PYTHONIOENCODING", "utf-8")
    env.setdefault("COPYSHIFT_DISABLE_AUTO_UPDATE", "1")
    return env


def _suite_command(script: Path) -> list[str]:
    """Command that runs one legacy script, optionally under coverage."""
    if os.environ.get("COPYSHIFT_COVERAGE") == "1":
        return [sys.executable, "-m", "coverage", "run", "--parallel-mode", str(script)]
    return [sys.executable, str(script)]


@pytest.mark.parametrize(
    "suite_name",
    [pytest.param(name, id=name, marks=spec["marks"]) for name, spec in SUITES.items()],
)
def test_legacy_suite(suite_name: str) -> None:
    spec = SUITES[suite_name]
    script = REPO_ROOT / str(spec["script"])
    assert script.is_file(), f"suite script is missing: {script}"

    proc = subprocess.run(
        _suite_command(script),
        cwd=REPO_ROOT,
        env=_child_env(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=int(spec["timeout"]),
    )
    output = (proc.stdout or "") + (proc.stderr or "")
    tail = "\n".join(output.strip().splitlines()[-25:])
    assert proc.returncode == 0, f"{script.name} failed (exit {proc.returncode}):\n{tail}"
    assert str(spec["success_marker"]) in output, (
        f"{script.name} finished without the success marker:\n{tail}"
    )
