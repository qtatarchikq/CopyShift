"""Native pure-Python application service layer for CopyShift v2.0 (zero HTTP / zero WebView)."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
import zipfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import psutil

from app.config import (
    ALL_INPUTS,
    IMAGE_INPUTS,
    OUTPUT_MATRIX,
    PDF_INPUTS,
    WORK_DIR,
    get_category,
    get_extension,
    get_output_dir,
)
from app.converters.ai_bg import (
    DEFAULT_BG_MODEL,
    release_ai_session,
    remove_background_to_file,
    remove_background_to_rgba,
)
from app.converters.ai_models import cleanup_obsolete_models
from app.converters.ai_scan import (
    PointNorm,
    process_scan_image,
    save_scan_image_file,
)
from app.converters.ai_upscale import upscale_file_ai
from app.converters.capabilities import is_avif_save_available
from app.converters.id_photo import (
    IdSheetLayout,
    generate_id_photo_bundle,
    get_id_photo_preset,
)
from app.converters.images import create_image_thumbnail, load_image, probe_image
from app.converters.pdf_tools import create_pdf_thumbnail, probe_pdf, release_pdf_memory
from app.converters.router import run_batch_job, sanitize_filename
from app.history import (
    get_history_output_dir,
    record_job_history,
)
from app.models import (
    AiBgBatchOptions,
    AiScanOptions,
    AiUpscaleOptions,
    ConversionOptions,
    FileConversionResult,
    FileOverride,
    HistoryEntry,
    IdPhotoGenerateRequest,
    JobStatus,
    OutputArtifact,
)
from app.updater import GitHubUpdaterService, cleanup_old_updates
from app.usage_stats import track_conversion, track_feature
from app.watcher import WatchFolderService

THUMBS_DIR = WORK_DIR / "thumbs"
NOBG_DIR = WORK_DIR / "nobg_cache"
THUMBS_DIR.mkdir(parents=True, exist_ok=True)
NOBG_DIR.mkdir(parents=True, exist_ok=True)

MAX_INGEST_FILES = 500


@dataclass
class QueuedFile:
    """In-memory descriptor for a local file in the CopyShift conversion queue (zero-copy!)."""

    id: str
    path: Path
    original_name: str
    ext: str
    category: str
    size_bytes: int
    allowed_targets: List[str]
    width: Optional[int] = None
    height: Optional[int] = None
    page_count: Optional[int] = None
    thumb_path: Optional[Path] = None
    rotation: int = 0
    target_override: Optional[str] = None
    page_range: str = ""


@dataclass
class IdPhotoBundleResult:
    job_id: str
    title: str
    preset_label: str
    sheet_summary: str
    duration_ms: int
    output_dir: Path
    primary: OutputArtifact
    outputs: List[OutputArtifact]
    zip_path: Optional[Path]
    layout: IdSheetLayout
    history_entry: Optional[HistoryEntry]


@dataclass
class AiBatchResult:
    job_id: str
    tool_name: str
    title: str
    summary: str
    duration_ms: int
    output_dir: Path
    primary: OutputArtifact
    outputs: List[OutputArtifact]
    zip_path: Optional[Path]
    history_entry: Optional[HistoryEntry]
    extra: Dict[str, Any] = field(default_factory=dict)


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


def ingest_probe_workers(count: int) -> int:
    """Threads used to probe incoming files: stat + thumbnail/decoder + PDF page count are I/O bound."""
    if count <= 1:
        return 1
    return max(2, min(8, min(count, os.cpu_count() or 4)))


def get_dynamic_output_matrix() -> Dict[str, List[str]]:
    matrix = {k: list(v) for k, v in OUTPUT_MATRIX.items()}
    if not is_avif_save_available() and "avif" in matrix["image"]:
        matrix["image"].remove("avif")
    return matrix


def get_allowed_targets_dynamic(ext: str) -> List[str]:
    cat = get_category(ext)
    return get_dynamic_output_matrix().get(cat, [])


def format_bytes(num_bytes: int) -> str:
    n = float(max(0, int(num_bytes)))
    if n < 1024:
        return f"{int(n)} Б"
    if n < 1024 * 1024:
        return f"{n / 1024:.1f} КБ"
    if n < 1024 * 1024 * 1024:
        return f"{n / (1024 * 1024):.1f} МБ"
    return f"{n / (1024 * 1024 * 1024):.2f} ГБ"


def expand_local_paths(paths: Sequence[Path | str], limit: int = MAX_INGEST_FILES) -> Tuple[List[Path], int]:
    """Expand mixed files and folders recursively into supported local file paths (bounded os.walk)."""
    collected: List[Path] = []
    skipped = 0
    seen: set[Path] = set()
    visited_entries = 0
    max_visit = max(limit * 40, 20_000)

    def _consider(p: Path) -> None:
        nonlocal skipped
        if len(collected) >= limit:
            return
        try:
            if not p.is_file() or p.stat().st_size <= 0:
                skipped += 1
                return
            name = p.name
            if name.startswith("~$") or name.startswith("."):
                return
            ext = get_extension(name)
            if ext not in ALL_INPUTS:
                skipped += 1
                return
            rp = p.resolve()
            if rp not in seen:
                seen.add(rp)
                collected.append(rp)
        except OSError:
            skipped += 1

    for raw in paths:
        if len(collected) >= limit or visited_entries >= max_visit:
            break
        p = Path(raw)
        try:
            if p.is_file():
                _consider(p)
            elif p.is_dir():
                for dirpath, dirnames, filenames in os.walk(p, onerror=lambda _e: None):
                    dirnames[:] = sorted(
                        d for d in dirnames
                        if not d.startswith(".") and d.lower() not in ("$recycle.bin", "system volume information", "__pycache__", "node_modules")
                    )
                    filenames.sort()
                    base = Path(dirpath)
                    for fname in filenames:
                        visited_entries += 1
                        if len(collected) >= limit or visited_entries >= max_visit:
                            break
                        _consider(base / fname)
                    if len(collected) >= limit or visited_entries >= max_visit:
                        break
            else:
                skipped += 1
        except OSError:
            skipped += 1

    return collected, skipped


def probe_local_file(path: Path) -> QueuedFile:
    """Create a zero-copy QueuedFile descriptor with dimensions/pages and cached thumbnail."""
    file_id = uuid.uuid4().hex[:12]
    original_name = path.name
    ext = get_extension(original_name)
    cat = get_category(ext)
    size_bytes = path.stat().st_size if path.is_file() else 0

    width: Optional[int] = None
    height: Optional[int] = None
    page_count: Optional[int] = None
    thumb_path: Optional[Path] = None

    THUMBS_DIR.mkdir(parents=True, exist_ok=True)
    candidate_thumb = THUMBS_DIR / f"{file_id}_thumb.jpg"

    if ext in IMAGE_INPUTS:
        width, height = probe_image(path)
        if create_image_thumbnail(path, candidate_thumb):
            thumb_path = candidate_thumb
    elif ext in PDF_INPUTS:
        page_count, width, height = probe_pdf(path)
        if create_pdf_thumbnail(path, candidate_thumb):
            thumb_path = candidate_thumb

    return QueuedFile(
        id=file_id,
        path=path,
        original_name=original_name,
        ext=ext,
        category=cat,
        size_bytes=size_bytes,
        allowed_targets=get_allowed_targets_dynamic(ext),
        width=width,
        height=height,
        page_count=page_count,
        thumb_path=thumb_path,
    )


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


def _new_conversion_job(files: Sequence[QueuedFile]) -> JobStatus:
    """Build the queued job descriptor for a manual conversion batch (no side effects)."""
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    job_id = f"{stamp}_{uuid.uuid4().hex[:6]}"
    return JobStatus(job_id=job_id, status="queued", total_files=len(files))


def _build_batch_inputs(
    files: Sequence[QueuedFile],
) -> Tuple[List[Tuple[str, Path, str]], Dict[str, FileOverride]]:
    """Flatten queued files into router inputs plus per-file format/rotation/page-range overrides."""
    files_map: List[Tuple[str, Path, str]] = []
    overrides: Dict[str, FileOverride] = {}
    for qf in files:
        files_map.append((qf.id, qf.path, qf.original_name))
        if qf.rotation or qf.target_override or qf.page_range.strip():
            overrides[qf.id] = FileOverride(
                file_id=qf.id,
                target_format=qf.target_override,
                rotation=qf.rotation if qf.rotation in (0, 90, 180, 270) else 0,  # type: ignore[arg-type]
                page_range=qf.page_range.strip() or None,
            )
    return files_map, overrides


def _make_history_recorder(
    preset_label: str,
) -> Tuple[Callable[[JobStatus], None], List[Optional[HistoryEntry]]]:
    """Return the on_before_finish hook plus its one-slot holder for the written history entry."""
    recorded: List[Optional[HistoryEntry]] = [None]

    def _before_finish(j: JobStatus) -> None:
        if j.completed_files > 0:
            recorded[0] = record_job_history(
                j,
                source="manual",
                preset_label=preset_label,
            )

    return _before_finish, recorded


class CopyShiftCore:
    """Central pure-Python controller shared by the native PySide6 UI and automated tests."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.queue: List[QueuedFile] = []
        self.watch_service = WatchFolderService()
        self.update_service = GitHubUpdaterService()
        self._id_photo_nobg_cache: Dict[Tuple[str, str], Path] = {}

    def ingest_paths(self, paths: Sequence[Path | str]) -> Tuple[List[QueuedFile], int]:
        """Probe and append local files/folders to the conversion queue.

        Previews (thumbnails, PDF page counts) are the expensive part of adding a large batch,
        so they are probed in parallel while the queue order stays exactly the drop/pick order.
        """
        found_paths, skipped = expand_local_paths(paths)
        added: List[QueuedFile] = []
        if found_paths:
            workers = ingest_probe_workers(len(found_paths))
            if workers <= 1:
                for p in found_paths:
                    try:
                        added.append(probe_local_file(p))
                    except Exception:
                        skipped += 1
            else:
                with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="copyshift-ingest") as pool:
                    futures = [pool.submit(probe_local_file, p) for p in found_paths]
                    for fut in futures:
                        try:
                            added.append(fut.result())
                        except Exception:
                            skipped += 1
        with self._lock:
            self.queue.extend(added)
        return added, skipped

    def get_queue(self) -> List[QueuedFile]:
        with self._lock:
            return list(self.queue)

    def get_file(self, file_id: str) -> Optional[QueuedFile]:
        with self._lock:
            for item in self.queue:
                if item.id == file_id:
                    return item
        return None

    def remove_file(self, file_id: str) -> bool:
        removed: Optional[QueuedFile] = None
        with self._lock:
            for idx, item in enumerate(self.queue):
                if item.id == file_id:
                    removed = self.queue.pop(idx)
                    break
        if removed:
            self._cleanup_queued_cache(removed)
            return True
        return False

    def clear_queue(self) -> None:
        with self._lock:
            old = list(self.queue)
            self.queue.clear()
        for item in old:
            self._cleanup_queued_cache(item)

    def reorder_queue(self, ordered_ids: List[str]) -> None:
        with self._lock:
            by_id = {f.id: f for f in self.queue}
            reordered = [by_id[fid] for fid in ordered_ids if fid in by_id]
            seen = set(ordered_ids)
            reordered.extend(f for f in self.queue if f.id not in seen)
            self.queue = reordered

    def _cleanup_queued_cache(self, item: QueuedFile) -> None:
        if item.thumb_path and item.thumb_path.is_file():
            try:
                item.thumb_path.unlink()
            except OSError:
                pass

    def run_conversion(
        self,
        files: List[QueuedFile],
        options: ConversionOptions,
        preset_label: str = "",
        on_update: Optional[Callable[[JobStatus], None]] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> Tuple[JobStatus, Optional[HistoryEntry]]:
        """Run a batch conversion synchronously (call from QThread worker in UI)."""
        job = _new_conversion_job(files)
        files_map, overrides = _build_batch_inputs(files)
        on_before_finish, recorded = _make_history_recorder(preset_label)

        result_job = run_batch_job(
            job=job,
            files_map=files_map,
            options=options,
            overrides=overrides,
            on_update=on_update,
            on_before_finish=on_before_finish,
            cancel_event=cancel_event,
        )
        track_conversion(
            options.target_format,
            preset_label or "manual",
            len(files),
            failed=result_job.failed_files,
        )
        if getattr(options, "use_deepseek_ocr", False):
            track_feature("deepseek_ocr", files=len(files))
        return result_job, recorded[0]

    def get_or_create_ai_cutout(
        self,
        src_path: Path,
        model_id: str = DEFAULT_BG_MODEL,
        on_progress: Optional[Callable[[Dict[str, Any]], None]] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> Path:
        """Compute (or retrieve cached) high-resolution RGBA portrait cutout via local ONNX."""
        resolved = src_path.resolve()
        try:
            st = resolved.stat()
            cache_key = (f"{resolved}:{st.st_size}:{st.st_mtime_ns}", model_id)
        except OSError:
            cache_key = (str(resolved), model_id)

        with self._lock:
            existing = self._id_photo_nobg_cache.get(cache_key)
        if existing and existing.is_file():
            return existing

        NOBG_DIR.mkdir(parents=True, exist_ok=True)
        out_rgba_path = NOBG_DIR / f"cutout_{uuid.uuid4().hex[:10]}_{model_id}.png"

        raw = load_image(resolved, dpi=300)
        try:
            rgba = remove_background_to_rgba(
                raw,
                model_id=model_id,
                on_progress=on_progress,
                cancel_event=cancel_event,
            )
            try:
                rgba.save(out_rgba_path, format="PNG", compress_level=3)
            finally:
                rgba.close()
        except Exception:
            out_rgba_path.unlink(missing_ok=True)
            raise
        finally:
            raw.close()

        evicted_paths: List[Path] = []
        with self._lock:
            prev = self._id_photo_nobg_cache.get(cache_key)
            if prev is not None and prev != out_rgba_path:
                evicted_paths.append(prev)
            self._id_photo_nobg_cache[cache_key] = out_rgba_path
            while len(self._id_photo_nobg_cache) > 12:
                oldest_key = next(iter(self._id_photo_nobg_cache))
                if oldest_key == cache_key:
                    break
                evicted = self._id_photo_nobg_cache.pop(oldest_key, None)
                if evicted is not None:
                    evicted_paths.append(evicted)
        for p in evicted_paths:
            try:
                p.unlink(missing_ok=True)
            except OSError:
                pass
        return out_rgba_path

    def get_cached_ai_cutout(self, src_path: Path, model_id: str) -> Optional[Path]:
        try:
            resolved = src_path.resolve()
            st = resolved.stat()
            cache_key = (f"{resolved}:{st.st_size}:{st.st_mtime_ns}", model_id)
        except OSError:
            return None
        with self._lock:
            p = self._id_photo_nobg_cache.get(cache_key)
        return p if (p and p.is_file()) else None

    def generate_id_photo(
        self,
        src_path: Path,
        req: IdPhotoGenerateRequest,
        nobg_cache_path: Optional[Path] = None,
    ) -> IdPhotoBundleResult:
        """Generate a millimeter-exact ID photo sheet bundle and record it in Shift History."""
        t0 = time.perf_counter()
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        job_id = f"idphoto_{stamp}_{uuid.uuid4().hex[:5]}"
        job_out_dir = get_output_dir() / job_id

        if req.bg_replace and nobg_cache_path is None:
            nobg_cache_path = self.get_cached_ai_cutout(src_path, req.bg_model_id)

        try:
            artifacts, zip_url, layout = generate_id_photo_bundle(
                src_path=src_path,
                original_name=src_path.name,
                job_out_dir=job_out_dir,
                job_id=job_id,
                req=req,
                nobg_cache_path=nobg_cache_path,
            )
        except Exception:
            shutil.rmtree(job_out_dir, ignore_errors=True)
            raise
        duration_ms = int((time.perf_counter() - t0) * 1000)

        preset = get_id_photo_preset(req.preset_id)
        from app.converters.id_photo import get_sheet_spec
        sheet_label = get_sheet_spec(req.sheet_size)["short_label"]
        preset_label = f"Фото {preset['name']} ({req.count} шт · {sheet_label})"
        track_feature("id_photo", files=len(artifacts))
        cal_note = f" · калибр. {layout.scale_x * 100:.1f}%×{layout.scale_y * 100:.1f}%" if layout.is_calibrated else ""
        sheet_summary = (
            f"{layout.cols}×{layout.rows} на листе {layout.sheet_w_mm:g}×{layout.sheet_h_mm:g} мм"
            f" ({req.dpi} DPI{cal_note})"
        )
        primary = artifacts[0]
        zip_path: Optional[Path] = None
        if zip_url:
            cand_zip = job_out_dir / f"CopyShift_{job_id[:8]}.zip"
            if cand_zip.is_file():
                zip_path = cand_zip

        job = JobStatus(
            job_id=job_id,
            status="done",
            total_files=1,
            completed_files=1,
            failed_files=0,
            merged_mode=False,
            output_dir=str(job_out_dir),
            zip_url=zip_url,
            total_duration_ms=duration_ms,
            results=[
                FileConversionResult(
                    file_id="idphoto",
                    original_name=src_path.name,
                    status="done",
                    target_format=primary.ext,
                    original_size=src_path.stat().st_size if src_path.is_file() else 0,
                    output_size=sum(a.size_bytes for a in artifacts),
                    duration_ms=duration_ms,
                    engine="ID Photo Studio" + (" + ONNX AI" if req.bg_replace else ""),
                    outputs=artifacts,
                )
            ],
            merged_output=primary if len(artifacts) == 1 else None,
        )
        entry = record_job_history(job, source="manual", preset_label=preset_label)

        return IdPhotoBundleResult(
            job_id=job_id,
            title=primary.name,
            preset_label=preset_label,
            sheet_summary=sheet_summary,
            duration_ms=duration_ms,
            output_dir=job_out_dir,
            primary=primary,
            outputs=artifacts,
            zip_path=zip_path,
            layout=layout,
            history_entry=entry,
        )

    @staticmethod
    def _unique_stem(raw_name: str, used: set[str]) -> str:
        base = sanitize_filename(Path(raw_name).stem) or "image"
        cand = base
        idx = 2
        while cand.lower() in used:
            cand = f"{base}_{idx}"
            idx += 1
        used.add(cand.lower())
        return cand

    @staticmethod
    def _build_ai_zip(job_out_dir: Path, job_id: str, output_paths: Sequence[Path]) -> Tuple[Optional[Path], Optional[str]]:
        if len(output_paths) < 2:
            return None, None
        zip_name = f"CopyShift_{job_id[:8]}.zip"
        zip_path = job_out_dir / zip_name
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
            for p in output_paths:
                if p.is_file():
                    zf.write(p, arcname=p.name)
        return zip_path, zip_path.name

    def _record_ai_batch(
        self,
        job_id: str,
        tool_name: str,
        preset_label: str,
        engine_label: str,
        job_out_dir: Path,
        src_paths: Sequence[Path],
        out_paths: Sequence[Path],
        duration_ms: int,
        summary: str,
        extra: Optional[Dict[str, Any]] = None,
    ) -> AiBatchResult:
        artifacts: List[OutputArtifact] = []
        for p in out_paths:
            rel = p.relative_to(job_out_dir).as_posix()
            artifacts.append(
                OutputArtifact(
                    name=p.name,
                    rel_path=rel,
                    size_bytes=p.stat().st_size if p.is_file() else 0,
                    ext=p.suffix.lower().lstrip("."),
                    download_url=rel,
                )
            )

        zip_path, zip_url = self._build_ai_zip(job_out_dir, job_id, out_paths)
        primary = artifacts[0]
        is_merged = len(src_paths) > 1 and len(artifacts) == 1

        job = JobStatus(
            job_id=job_id,
            status="done",
            total_files=len(src_paths),
            completed_files=len(src_paths),
            failed_files=0,
            merged_mode=is_merged,
            output_dir=str(job_out_dir),
            zip_url=zip_url,
            total_duration_ms=duration_ms,
            results=[
                FileConversionResult(
                    file_id=f"ai_{idx}",
                    original_name=src.name,
                    status="done",
                    target_format=primary.ext,
                    original_size=src.stat().st_size if src.is_file() else 0,
                    output_size=artifacts[idx].size_bytes if idx < len(artifacts) else 0,
                    duration_ms=duration_ms,
                    engine=engine_label,
                    outputs=[artifacts[idx]] if idx < len(artifacts) else [],
                )
                for idx, src in enumerate(src_paths)
            ],
            merged_output=primary if len(artifacts) == 1 else None,
        )
        entry = record_job_history(job, source="manual", preset_label=preset_label)
        return AiBatchResult(
            job_id=job_id,
            tool_name=tool_name,
            title=primary.name if len(artifacts) == 1 else f"{len(artifacts)} файлов ({primary.ext.upper()})",
            summary=summary,
            duration_ms=duration_ms,
            output_dir=job_out_dir,
            primary=primary,
            outputs=artifacts,
            zip_path=zip_path,
            history_entry=entry,
            extra=dict(extra or {}),
        )

    def run_ai_bg_batch(
        self,
        paths: Sequence[Path],
        options: AiBgBatchOptions,
        on_progress: Optional[Callable[[Dict[str, Any]], None]] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> AiBatchResult:
        """Batch or single ONNX AI background removal with Shift History recording."""
        if not paths:
            raise ValueError("Выберите хотя бы одно изображение.")
        t0 = time.perf_counter()
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        job_id = f"aibg_{stamp}_{uuid.uuid4().hex[:5]}"
        job_out_dir = get_output_dir() / job_id
        job_out_dir.mkdir(parents=True, exist_ok=True)

        used_stems: set[str] = set()
        out_paths: List[Path] = []
        total = len(paths)

        try:
            for idx, src in enumerate(paths):
                if cancel_event is not None and cancel_event.is_set():
                    raise InterruptedError("Обработка отменена пользователем.")
                if on_progress:
                    on_progress(
                        {
                            "file_index": idx + 1,
                            "total_files": total,
                            "filename": src.name,
                            "progress_pct": int((idx / max(1, total)) * 100),
                            "detail": f"Вырезаем фон ({idx + 1}/{total}): {src.name}",
                        }
                    )
                stem = self._unique_stem(src.name, used_stems)
                saved, _sz = remove_background_to_file(
                    src_path=src,
                    out_dir=job_out_dir,
                    stem=stem,
                    model_id=options.model_id,
                    bg_mode=options.bg_mode,
                    bg_color=options.bg_color,
                    output_format=options.output_format,
                    auto_trim=options.auto_trim,
                    padding_pct=options.padding_pct,
                    edge_softness=options.edge_softness,
                    quality=options.quality,
                    on_progress=on_progress,
                    cancel_event=cancel_event,
                )
                out_paths.append(saved)
        except Exception:
            shutil.rmtree(job_out_dir, ignore_errors=True)
            raise

        if on_progress:
            on_progress({"file_index": total, "total_files": total, "filename": "", "progress_pct": 100, "detail": "Готово"})

        duration_ms = int((time.perf_counter() - t0) * 1000)
        mode_lbl = "Прозрачный" if options.bg_mode == "transparent" and options.output_format != "jpg" else f"Фон {options.bg_color}"
        preset_label = f"ИИ-фон ({mode_lbl} · {options.output_format.upper()})"
        summary = f"Обработано: {total} · {mode_lbl} · {options.output_format.upper()}"
        track_feature("ai_bg", files=total)
        return self._record_ai_batch(
            job_id=job_id,
            tool_name="bg",
            preset_label=preset_label,
            engine_label=f"ONNX AI ({options.model_id})",
            job_out_dir=job_out_dir,
            src_paths=paths,
            out_paths=out_paths,
            duration_ms=duration_ms,
            summary=summary,
        )

    def run_ai_scan_batch(
        self,
        paths: Sequence[Path],
        options: AiScanOptions,
        corners_map: Optional[Dict[str, List[PointNorm]]] = None,
        on_progress: Optional[Callable[[Dict[str, Any]], None]] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> AiBatchResult:
        """Clean one or more phone photos / document scans (DocAligner perspective + shadow removal + A4 PDF)."""
        if not paths:
            raise ValueError("Выберите хотя бы одно фото документа или скан.")
        t0 = time.perf_counter()
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        job_id = f"aiscan_{stamp}_{uuid.uuid4().hex[:5]}"
        job_out_dir = get_output_dir() / job_id

        used_stems: set[str] = set()
        out_paths: List[Path] = []
        detected_corners: Dict[str, List[PointNorm]] = {}
        total = len(paths)
        merge_into_pdf = options.output_format == "pdf" and options.merge_pdf and total > 1

        merged_pdf_doc = None
        merged_pdf_opts = None

        try:
            job_out_dir.mkdir(parents=True, exist_ok=True)
            if merge_into_pdf:
                from app.converters.images import append_image_page_to_pdf
                from app.converters.pdf_tools import _get_pymupdf

                merged_pdf_doc = _get_pymupdf().open()
                merged_pdf_opts = ConversionOptions(
                    target_format="pdf",
                    dpi=300,
                    quality=options.quality,
                    page_size="a4_auto",
                    fit_mode="contain",
                    page_margin_mm=5,
                )

            for idx, src in enumerate(paths):
                if cancel_event is not None and cancel_event.is_set():
                    raise InterruptedError("Обработка отменена пользователем.")
                if on_progress:
                    on_progress(
                        {
                            "file_index": idx + 1,
                            "total_files": total,
                            "filename": src.name,
                            "progress_pct": int((idx / max(1, total)) * 100),
                            "detail": f"Очистка скана ({idx + 1}/{total}): {src.name}",
                        }
                    )
                key = str(src.resolve())
                manual_quad = (corners_map or {}).get(key)
                raw = load_image(src, dpi=300)
                try:
                    cleaned, used_quad, _conf = process_scan_image(
                        raw,
                        corners_norm=manual_quad,
                        auto_perspective=options.auto_perspective,
                        model_id=options.model_id,
                        lock_a4=options.lock_a4,
                        clean_mode=options.clean_mode,
                        strength=options.strength,
                        sharpen=options.sharpen,
                        on_progress=on_progress,
                        cancel_event=cancel_event,
                    )
                finally:
                    raw.close()

                detected_corners[key] = used_quad
                try:
                    if merge_into_pdf and merged_pdf_doc is not None and merged_pdf_opts is not None:
                        # Stream each cleaned page straight into the PDF and release PIL memory immediately
                        append_image_page_to_pdf(merged_pdf_doc, cleaned, merged_pdf_opts)
                    else:
                        stem = self._unique_stem(src.name, used_stems)
                        saved = save_scan_image_file(
                            cleaned,
                            out_dir=job_out_dir,
                            stem=stem,
                            output_format=options.output_format,
                            quality=options.quality,
                        )
                        out_paths.append(saved)
                finally:
                    cleaned.close()

            if merge_into_pdf and merged_pdf_doc is not None:
                first_stem = self._unique_stem(paths[0].name, used_stems)
                merged_path = job_out_dir / f"{first_stem}_scans_A4.pdf"
                merged_pdf_doc.save(str(merged_path), garbage=4, deflate=True)
                out_paths.append(merged_path)
        except Exception:
            if merged_pdf_doc is not None:
                try:
                    merged_pdf_doc.close()
                except Exception:
                    pass
                merged_pdf_doc = None
            shutil.rmtree(job_out_dir, ignore_errors=True)
            raise
        finally:
            if merged_pdf_doc is not None:
                try:
                    merged_pdf_doc.close()
                except Exception:
                    pass
            if merge_into_pdf:
                release_pdf_memory()

        if on_progress:
            on_progress({"file_index": total, "total_files": total, "filename": "", "progress_pct": 100, "detail": "Готово"})

        duration_ms = int((time.perf_counter() - t0) * 1000)
        mode_names = {
            "color_clean": "Чистый цвет",
            "bw_scanner": "Ч/Б сканер",
            "soft_shadow": "Мягкий свет",
            "warp_only": "Перспектива",
        }
        mlbl = mode_names.get(options.clean_mode, options.clean_mode)
        fmt_lbl = "A4 PDF" if options.output_format == "pdf" else options.output_format.upper()
        preset_label = f"ИИ-скан ({mlbl} → {fmt_lbl})"
        summary = f"{total} стр. · {mlbl} · {fmt_lbl}"
        track_feature("ai_scan", files=total)
        return self._record_ai_batch(
            job_id=job_id,
            tool_name="scan",
            preset_label=preset_label,
            engine_label=f"DocAligner + ScanClean ({options.model_id})",
            job_out_dir=job_out_dir,
            src_paths=paths,
            out_paths=out_paths,
            duration_ms=duration_ms,
            summary=summary,
            extra={"corners": detected_corners},
        )

    def run_ai_upscale_batch(
        self,
        paths: Sequence[Path],
        options: AiUpscaleOptions,
        on_progress: Optional[Callable[[Dict[str, Any]], None]] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> AiBatchResult:
        """Batch or single tiled ONNX photo super-resolution (Real-ESRGAN 4× / SPAN 2×)."""
        if not paths:
            raise ValueError("Выберите хотя бы одно изображение для апскейла.")
        t0 = time.perf_counter()
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        job_id = f"aiup_{stamp}_{uuid.uuid4().hex[:5]}"
        job_out_dir = get_output_dir() / job_id
        job_out_dir.mkdir(parents=True, exist_ok=True)

        used_stems: set[str] = set()
        out_paths: List[Path] = []
        infos: List[Dict[str, Any]] = []
        total = len(paths)

        try:
            for idx, src in enumerate(paths):
                if cancel_event is not None and cancel_event.is_set():
                    raise InterruptedError("Апскейл отменён пользователем.")

                def _tile_prog(st: Dict[str, Any], _i: int = idx, _name: str = src.name) -> None:
                    if not on_progress:
                        return
                    if st.get("downloading"):
                        on_progress(st)
                        return
                    tile_pct = float(st.get("progress_pct", 0))
                    overall = int(round(((_i + tile_pct / 100.0) / max(1, total)) * 100))
                    done_t = st.get("done_tiles", 0)
                    tot_t = st.get("total_tiles", 1)
                    on_progress(
                        {
                            "file_index": _i + 1,
                            "total_files": total,
                            "filename": _name,
                            "progress_pct": min(99, overall),
                            "detail": f"Апскейл ({_i + 1}/{total}): {_name} · тайл {done_t}/{tot_t}",
                        }
                    )

                if on_progress:
                    on_progress(
                        {
                            "file_index": idx + 1,
                            "total_files": total,
                            "filename": src.name,
                            "progress_pct": int((idx / max(1, total)) * 100),
                            "detail": f"Апскейл ({idx + 1}/{total}): {src.name}…",
                        }
                    )
                stem = self._unique_stem(src.name, used_stems)
                saved, info = upscale_file_ai(
                    src_path=src,
                    out_dir=job_out_dir,
                    stem=stem,
                    model_id=options.model_id,
                    output_format=options.output_format,
                    quality=options.quality,
                    sharpen_pct=options.sharpen_pct,
                    tile_size=options.tile_size,
                    on_progress=_tile_prog,
                    cancel_event=cancel_event,
                )
                out_paths.append(saved)
                infos.append(info)
        except Exception:
            shutil.rmtree(job_out_dir, ignore_errors=True)
            raise

        if on_progress:
            on_progress({"file_index": total, "total_files": total, "filename": "", "progress_pct": 100, "detail": "Готово"})

        duration_ms = int((time.perf_counter() - t0) * 1000)
        scale = infos[0]["scale"] if infos else 4
        if total == 1 and infos:
            iw, ih = infos[0]["input_size"]
            ow, oh = infos[0]["output_size"]
            summary = f"{iw}×{ih} → {ow}×{oh} ({scale}× · {options.output_format.upper()})"
        else:
            summary = f"{total} фото · {scale}× · {options.output_format.upper()}"
        preset_label = f"ИИ-апскейл {scale}× ({options.output_format.upper()})"
        track_feature("ai_upscale", files=total)
        return self._record_ai_batch(
            job_id=job_id,
            tool_name="upscale",
            preset_label=preset_label,
            engine_label=f"ONNX SuperRes ({options.model_id})",
            job_out_dir=job_out_dir,
            src_paths=paths,
            out_paths=out_paths,
            duration_ms=duration_ms,
            summary=summary,
            extra={"infos": infos},
        )

    def shutdown(self) -> None:
        self.watch_service.set_callback(None)
        self.watch_service.stop(persist=False)
        self.update_service.shutdown()
        release_ai_session()
        release_pdf_memory()
        self.clear_queue()
        with self._lock:
            cached = list(self._id_photo_nobg_cache.values())
            self._id_photo_nobg_cache.clear()
        for p in cached:
            if p and p.is_file():
                try:
                    p.unlink()
                except OSError:
                    pass
