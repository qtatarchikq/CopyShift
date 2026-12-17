"""File-system helpers: temp sweeping, job cleanup, byte formatting, OS shell helpers."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import psutil

from app.config import ALL_INPUTS, WORK_DIR, get_output_dir
from app.converters.ai_models import cleanup_obsolete_models
from app.history import get_history_output_dir
from app.updater import cleanup_old_updates

THUMBS_DIR = WORK_DIR / "thumbs"
NOBG_DIR = WORK_DIR / "nobg_cache"
THUMBS_DIR.mkdir(parents=True, exist_ok=True)
NOBG_DIR.mkdir(parents=True, exist_ok=True)

_COPYSHIFT_JOB_DIR_RE = re.compile(
    r"^(?:(?:idphoto|aibg|aiscan|aiup|auto|deepseek)_)?20\d{6}_\d{6}_[0-9a-f]{4,12}$",
    re.IGNORECASE,
)


def _dir_size_and_latest_mtime(folder: Path) -> Tuple[int, float]:
    """Return (total_bytes, newest_mtime) across a job directory and its files (never following symlinks)."""
    total_bytes = 0
    try:
        latest_mtime = folder.stat().st_mtime
    except OSError:
        latest_mtime = time.time()

    try:
        for root, _dirs, files in os.walk(folder, followlinks=False):
            root_path = Path(root)
            for fname in files:
                fpath = root_path / fname
                try:
                    if fpath.is_symlink():
                        continue
                    st = fpath.stat()
                    total_bytes += int(st.st_size)
                    if st.st_mtime > latest_mtime:
                        latest_mtime = st.st_mtime
                except OSError:
                    continue
    except OSError:
        pass
    return total_bytes, latest_mtime


def cleanup_orphaned_temp_dirs(tmp_root: Optional[Path] = None) -> Tuple[int, int]:
    """
    Delete orphaned CopyShift_tmp_<pid> folders in %TEMP% left behind by crashed/killed processes.
    Never touches the current process or any running PID.
    Returns (removed_dir_count, freed_bytes).
    """
    root = tmp_root if tmp_root is not None else Path(tempfile.gettempdir())
    if not root.is_dir():
        return 0, 0

    cur_pid = os.getpid()
    removed = 0
    freed = 0

    try:
        candidates = list(root.glob("CopyShift_tmp_*"))
    except OSError:
        return 0, 0

    for folder in candidates:
        try:
            if not folder.is_dir() or folder.is_symlink():
                continue
        except OSError:
            continue
        suffix = folder.name.rsplit("_", 1)[-1]
        if not suffix.isdigit():
            continue
        pid = int(suffix)
        if pid == cur_pid:
            continue
        try:
            if psutil.pid_exists(pid):
                continue
        except Exception:
            continue

        sz, _ = _dir_size_and_latest_mtime(folder)
        shutil.rmtree(folder, ignore_errors=True)
        if not folder.exists():
            removed += 1
            freed += sz

    return removed, freed


def sweep_stale_temp() -> None:
    """Remove leftover temp files from crashed previous CopyShift instances."""
    for d in (THUMBS_DIR, NOBG_DIR, WORK_DIR / "watch_staging"):
        if d.is_dir():
            for child in d.iterdir():
                try:
                    if child.is_file():
                        child.unlink()
                except OSError:
                    pass
    cleanup_orphaned_temp_dirs()


def run_startup_housekeeping() -> Dict[str, int]:
    """
    Safe, silent automatic cleanup run on CopyShift startup.
    Never touches customer output orders; cleans only old update installers, obsolete AI weights,
    and orphaned dead-PID temp directories.
    """
    upd_cnt, upd_bytes = 0, 0
    mod_cnt, mod_bytes = 0, 0
    tmp_cnt, tmp_bytes = 0, 0
    try:
        upd_cnt, upd_bytes = cleanup_old_updates()
    except Exception:
        pass
    try:
        mod_cnt, mod_bytes = cleanup_obsolete_models()
    except Exception:
        pass
    try:
        tmp_cnt, tmp_bytes = cleanup_orphaned_temp_dirs()
    except Exception:
        pass
    return {
        "updates_removed": upd_cnt,
        "updates_freed_bytes": upd_bytes,
        "models_removed": mod_cnt,
        "models_freed_bytes": mod_bytes,
        "temp_dirs_removed": tmp_cnt,
        "temp_freed_bytes": tmp_bytes,
        "total_freed_bytes": upd_bytes + mod_bytes + tmp_bytes,
    }


def scan_old_output_jobs(
    output_dir: Optional[Path] = None,
    *,
    older_than_days: int = 7,
) -> Tuple[List[Path], int]:
    """
    Scan CopyShift's output directory for completed job folders strictly older than `older_than_days`.
    Only matches CopyShift-generated job folder names (`YYYYMMDD_HHMMSS_*`, `idphoto_*`, `aibg_*`,
    `aiscan_*`, `aiup_*`, `auto_*`) — arbitrary user folders are NEVER matched or deleted.
    Returns (list_of_old_job_dirs, total_bytes).
    """
    root = output_dir if output_dir is not None else get_output_dir()
    if not root.is_dir():
        return [], 0

    cutoff = time.time() - max(0, int(older_than_days)) * 86400.0
    old_dirs: List[Path] = []
    total_bytes = 0

    try:
        entries = list(root.iterdir())
    except OSError:
        return [], 0

    for entry in entries:
        try:
            if not entry.is_dir() or entry.is_symlink():
                continue
        except OSError:
            continue
        if not _COPYSHIFT_JOB_DIR_RE.match(entry.name):
            continue
        sz, latest_mtime = _dir_size_and_latest_mtime(entry)
        if latest_mtime < cutoff:
            old_dirs.append(entry)
            total_bytes += sz

    old_dirs.sort(key=lambda p: p.name)
    return old_dirs, total_bytes


def cleanup_old_output_jobs(
    output_dir: Optional[Path] = None,
    *,
    older_than_days: int = 7,
) -> Tuple[int, int]:
    """
    Manually triggered cleanup of old CopyShift job folders (> `older_than_days` days old).
    Skips locked folders safely and never touches non-CopyShift user folders.
    Returns (deleted_folder_count, freed_bytes).
    """
    old_dirs, _ = scan_old_output_jobs(output_dir=output_dir, older_than_days=older_than_days)
    deleted = 0
    freed = 0
    for folder in old_dirs:
        sz, _ = _dir_size_and_latest_mtime(folder)
        try:
            shutil.rmtree(folder)
            deleted += 1
            freed += sz
        except OSError:
            # Skip folder if a file inside is currently open/locked by another program
            continue
    return deleted, freed


def format_bytes(num_bytes: int) -> str:
    n = float(max(0, int(num_bytes)))
    if n < 1024:
        return f"{int(n)} Б"
    if n < 1024 * 1024:
        return f"{n / 1024:.1f} КБ"
    if n < 1024 * 1024 * 1024:
        return f"{n / (1024 * 1024):.1f} МБ"
    return f"{n / (1024 * 1024 * 1024):.2f} ГБ"


def open_path_in_os(path: Path | str) -> bool:
    try:
        p = Path(path).resolve()
        if not p.exists():
            return False
        norm = os.path.normpath(str(p))
        if os.name == "nt":
            os.startfile(norm)  # type: ignore[attr-defined]
        else:
            subprocess.Popen(["xdg-open", norm])
        return True
    except OSError:
        return False


def reveal_in_explorer(path: Path | str) -> bool:
    try:
        p = Path(path).resolve()
        if not p.exists():
            return False
        norm = os.path.normpath(str(p))
        if os.name == "nt":
            if p.is_file():
                subprocess.Popen(["explorer", f"/select,{norm}"])
            else:
                os.startfile(norm)  # type: ignore[attr-defined]
        return True
    except OSError:
        return False


def copy_artifact_to_dest(src: Path, dest: Path) -> Path:
    ext = src.suffix.lower()
    final_dest = dest
    if ext and final_dest.suffix.lower() != ext:
        dest_ext_clean = final_dest.suffix.lower().lstrip(".")
        known_exts = ALL_INPUTS | {"zip", "jpeg", "tif", "htm"}
        if dest_ext_clean in known_exts:
            final_dest = final_dest.with_suffix(ext)
        else:
            final_dest = final_dest.with_name(f"{final_dest.name}{ext}")
    if src.resolve() != final_dest.resolve():
        shutil.copy2(src, final_dest)
    return final_dest


def resolve_job_dir(job_id: str, known_dir: Optional[str | Path] = None) -> Optional[Path]:
    if known_dir:
        p = Path(known_dir)
        if p.is_dir():
            return p
    cand = get_output_dir() / job_id
    if cand.is_dir():
        return cand
    return get_history_output_dir(job_id)


def resolve_artifact_path(output_dir: str | Path, rel_path: str) -> Optional[Path]:
    try:
        root = Path(output_dir).resolve()
        cand = (root / rel_path).resolve()
        cand.relative_to(root)
        return cand if cand.is_file() else None
    except (ValueError, OSError):
        return None
