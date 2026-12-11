"""Tests for app.disk_checks (FAT/exFAT output-volume detection)."""
from __future__ import annotations

from pathlib import Path

import pytest

from app import disk_checks

WORKSPACE = Path(r"E:\VibeCode\CopyShift")


@pytest.mark.parametrize("fs_name", ["FAT", "FAT12", "FAT16", "FAT32", "exFAT", "FATX", "fat32", "exfat"])
def test_is_risky_filesystem_true_for_fat_family(monkeypatch: pytest.MonkeyPatch, fs_name: str) -> None:
    monkeypatch.setattr(disk_checks, "volume_filesystem", lambda path: fs_name)
    assert disk_checks.is_risky_filesystem(WORKSPACE) is True


@pytest.mark.parametrize("fs_name", ["NTFS", "ntfs", "exFAT2", "FAT33", None, "", "  "])
def test_is_risky_filesystem_false_for_safe_or_unknown(monkeypatch: pytest.MonkeyPatch, fs_name: str | None) -> None:
    monkeypatch.setattr(disk_checks, "volume_filesystem", lambda path: fs_name)
    assert disk_checks.is_risky_filesystem(WORKSPACE) is False


def test_risky_filesystems_is_frozenset() -> None:
    assert isinstance(disk_checks.RISKY_FILESYSTEMS, frozenset)
    assert "FAT32" in disk_checks.RISKY_FILESYSTEMS
    assert "EXFAT" in disk_checks.RISKY_FILESYSTEMS


def test_volume_filesystem_real_workspace_does_not_raise() -> None:
    """Soft smoke test: a real folder yields a filesystem name or None."""
    fs = disk_checks.volume_filesystem(WORKSPACE)
    assert isinstance(fs, (str, type(None)))
    assert disk_checks.is_risky_filesystem(WORKSPACE) is (bool(fs) and fs.upper() in disk_checks.RISKY_FILESYSTEMS)
