"""CopyShiftCore: the central controller shared by the native PySide6 UI and automated tests."""
from __future__ import annotations

import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from app.converters.ai_bg import release_ai_session
from app.converters.pdf_tools import release_pdf_memory
from app.converters.router import run_batch_job
from app.history import record_job_history
from app.models import (
    ConversionOptions,
    FileOverride,
    HistoryEntry,
    JobStatus,
)
from app.services.ai_ops import _AiOperationsMixin
from app.services.queue import expand_local_paths, ingest_probe_workers, probe_local_file
from app.services.types import QueuedFile
from app.updater import GitHubUpdaterService
from app.usage_stats import track_conversion, track_feature
from app.watcher import WatchFolderService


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


class CopyShiftCore(_AiOperationsMixin):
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
