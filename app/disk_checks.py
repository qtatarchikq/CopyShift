"""Filesystem checks for the output folder (FAT/exFAT warning, plan 2.4.0 P2.3).

Why FAT/exFAT volumes are risky as a conversion output target:

* FAT32 caps a single file at 4 GiB and 32 GiB per volume, so large PDF/ZIP
  results fail mid-write with a cryptic OS error;
* FAT32/FAT16 have no atomic rename, so an interrupted conversion can leave
  half-written artifacts (and history entries pointing at them);
* FAT/exFAT are noticeably slower than NTFS for many small files, which is
  exactly the workload of a batch conversion;
* exFAT fixes the size limit but is still not transactional: a crash or
  unplugged drive can corrupt already written files, and Microsoft Word is
  known to misbehave when saving to such paths.

The helpers below are intentionally tiny and side-effect free so the UI layer
can call ``is_risky_filesystem(output_dir)`` and show a warning.
"""
from __future__ import annotations

import ctypes
import sys
from pathlib import Path
from typing import Optional

#: Filesystem names (upper-cased for comparison) that trigger the warning.
RISKY_FILESYSTEMS = frozenset({"FAT", "FAT12", "FAT16", "FAT32", "EXFAT", "FATX"})

#: Win32 maximum for a filesystem name buffer (MAX_PATH + 1).
_FS_NAME_MAX = 261


def _volume_root(path: Path) -> Optional[str]:
    """Return the root of the volume containing *path* (e.g. ``E:\\``), or None."""
    try:
        resolved = Path(path).resolve()
    except OSError:
        return None
    anchor = resolved.anchor
    if not anchor:
        return None
    if not anchor.endswith(("\\", "/")):
        anchor += "\\"
    return anchor


def volume_filesystem(path: Path) -> Optional[str]:
    """Return the filesystem name of the volume holding *path* (e.g. ``"NTFS"``).

    Uses ``GetVolumeInformationW`` on Windows for the volume root of *path*.
    Returns ``None`` on non-Windows platforms, for paths without a volume
    anchor, or whenever the Win32 call fails (missing drive, permission, ...).
    """
    if sys.platform != "win32":
        return None
    root = _volume_root(path)
    if root is None:
        return None
    try:
        kernel32 = ctypes.windll.kernel32
        fs_name = ctypes.create_unicode_buffer(_FS_NAME_MAX)
        volume_name = ctypes.create_unicode_buffer(_FS_NAME_MAX)
        serial_number = ctypes.c_ulong()
        max_component_length = ctypes.c_ulong()
        filesystem_flags = ctypes.c_ulong()
        ok = kernel32.GetVolumeInformationW(
            ctypes.c_wchar_p(root),
            volume_name,
            len(volume_name),
            ctypes.byref(serial_number),
            ctypes.byref(max_component_length),
            ctypes.byref(filesystem_flags),
            fs_name,
            len(fs_name),
        )
        if not ok:
            return None
        name = fs_name.value.strip()
        return name or None
    except (AttributeError, OSError, TypeError, ValueError):
        return None


def is_risky_filesystem(path: Path) -> bool:
    """True when the volume holding *path* is FAT/exFAT (case-insensitive)."""
    fs = volume_filesystem(path)
    return bool(fs) and fs.upper() in RISKY_FILESYSTEMS
