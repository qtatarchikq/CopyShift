"""Unit tests for the lightweight usage statistics (app/usage_stats.py)."""
from __future__ import annotations

import json
from pathlib import Path

import app.usage_stats as us


def test_track_and_snapshot(tmp_path: Path) -> None:
    stats_file = tmp_path / "usage_stats.json"
    us.init_usage_stats(stats_file)
    us.reset_usage_stats()

    us.track("pages", name="convert")
    us.track("pages", name="convert")
    us.track("pages", name="id_photo")
    us.track("updates", name="checks")
    us.track_feature("id_photo", files=2)
    us.track_conversion("jpg", "Тест-пресет", 3, failed=0)
    us.track_conversion("jpg", "Тест-пресет", 1, failed=1)

    snap = us.snapshot_usage_stats()
    assert snap["sessions"] >= 1
    assert snap["pages"]["convert"] == 2
    assert snap["pages"]["id_photo"] == 1
    assert snap["updates"]["checks"] == 1
    assert snap["features"]["id_photo"] == 1
    assert snap["features_files"]["id_photo"] == 2
    conv = snap["conversions"]
    assert conv["total"] == 2
    assert conv["files"] == 4
    assert conv["failed"] == 1
    assert conv["by_format"]["jpg"] == 2
    assert conv["by_preset"]["Тест-пресет"] == 2


def test_flush_and_reload(tmp_path: Path) -> None:
    stats_file = tmp_path / "usage_stats.json"
    us.init_usage_stats(stats_file)
    us.reset_usage_stats()
    us.track_feature("ai_bg", files=5)
    us.flush_usage_stats(force=True)

    data = json.loads(stats_file.read_text(encoding="utf-8"))
    assert data["features"]["ai_bg"] == 1
    assert data["features_files"]["ai_bg"] == 5
    assert data["schema"] == 1

    # Re-init merges the persisted counters (no data loss).
    us.init_usage_stats(stats_file)
    snap = us.snapshot_usage_stats()
    assert snap["features"]["ai_bg"] == 1
    assert snap["features_files"]["ai_bg"] == 5


def test_throttled_inline_flush(tmp_path: Path, monkeypatch) -> None:
    stats_file = tmp_path / "usage_stats.json"
    monkeypatch.setattr(us, "FLUSH_INTERVAL_SECONDS", 0.0)
    us.init_usage_stats(stats_file)
    us.reset_usage_stats()

    us.track("pages", name="help")
    data = json.loads(stats_file.read_text(encoding="utf-8"))
    assert data["pages"]["help"] == 1


def test_log_observer_counts_errors(tmp_path: Path) -> None:
    import logging

    us.init_usage_stats(tmp_path / "usage_stats.json")
    us.reset_usage_stats()

    from app.logging_setup import _StatsLogHandler

    logger = logging.getLogger("copyshift.teststats")
    logger.setLevel(logging.INFO)
    logger.propagate = False
    handler = _StatsLogHandler()
    logger.addHandler(handler)
    try:
        logger.warning("warn")
        logger.error("boom")
        logger.info("ignored")
        logger.removeHandler(handler)
        us.flush_usage_stats(force=True)
        snap = us.snapshot_usage_stats()
        assert snap["log"]["warnings"] == 1
        assert snap["log"]["errors"] == 1
    finally:
        logger.removeHandler(handler)
