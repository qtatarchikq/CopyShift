"""Background Watch Folder («Папка-автомат») service for CopyShift."""
from __future__ import annotations

import os
import shutil
import threading
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from app.config import (
    ALL_INPUTS,
    WORK_DIR,
    find_preset_by_id,
    get_extension,
    get_output_dir,
    get_watch_config,
    save_watch_config,
)
from app.converters.pdf_tools import release_pdf_memory
from app.converters.router import humanize_error, run_batch_job, sanitize_filename
from app.history import record_job_history
from app.models import ConversionOptions, HistoryEntry, JobStatus, WatchFolderStatus

_IGNORED_TEMP_EXTS = {
    "tmp", "temp", "part", "crdownload", "opdownload", "download", "partial", "bak",
}

DEFAULT_POLL_INTERVAL_SECONDS = 0.85
MIN_POLL_INTERVAL_SECONDS = 0.05
_MAX_FILES_PER_SCAN = 1000
_STOP_JOIN_TIMEOUT_SECONDS = 2.5


def _is_relative_to(child: Path, parent: Path) -> bool:
    try:
        child.relative_to(parent)
        return True
    except ValueError:
        return False


def validate_watch_directory(watch_dir_raw: str, output_dir: Optional[Path] = None) -> Tuple[Optional[Path], Optional[str]]:
    """
    Validate that the chosen watch directory exists and does not overlap output_dir
    (preventing infinite auto-conversion loops).
    """
    cleaned = (watch_dir_raw or "").strip()
    if not cleaned:
        return None, "Укажите папку для автоматического отслеживания."

    try:
        w = Path(cleaned).expanduser().resolve()
    except OSError:
        return None, "Некорректный путь к папке."

    if not w.exists() or not w.is_dir():
        return None, "Указанная папка не существует или недоступна."

    out = (output_dir or get_output_dir()).resolve()
    if w == out or _is_relative_to(w, out) or _is_relative_to(out, w):
        return (
            None,
            "Нельзя отслеживать папку выдачи (или вложенную/родительскую для неё) — выберите отдельную папку для входящих файлов.",
        )

    return w, None


def _is_watchable_file(p: Path) -> bool:
    name = p.name
    if not name or name.startswith(".") or name.startswith("~$"):
        return False
    ext = get_extension(name)
    if not ext or ext in _IGNORED_TEMP_EXTS:
        return False
    return ext in ALL_INPUTS


def _can_read_exclusively_unlocked(p: Path) -> bool:
    """Confirm the OS/browser/Telegram has finished writing and closed the file."""
    try:
        with p.open("rb") as f:
            f.read(1)
        return True
    except OSError:
        return False


class WatchFolderService:
    """
    Zero-dependency background folder watcher:
    - Snapshots pre-existing files on start so old files are never touched.
    - Waits for (size, mtime_ns) stability across 2 consecutive ticks + read-open check.
    - Never deletes or modifies customer originals.
    - Records every auto-converted job in Shift History and emits SSE callbacks.
    """

    def __init__(
        self,
        poll_interval: float = DEFAULT_POLL_INTERVAL_SECONDS,
        on_status_change: Optional[Callable[[WatchFolderStatus, Optional[HistoryEntry]], None]] = None,
    ) -> None:
        self._poll_interval = max(MIN_POLL_INTERVAL_SECONDS, float(poll_interval))
        self._on_status_change = on_status_change
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None

        self._running = False
        self._watch_dir: Optional[Path] = None
        self._preset_id: str = "photos_to_a4_pdf"
        self._preset_name: str = "Фото → A4 PDF"
        self._options_dict: Dict[str, Any] = {}
        self._auto_start: bool = False
        self._recursive: bool = False

        self._processed_count: int = 0
        self._error_count: int = 0
        self._last_file: str = ""
        self._last_time: str = ""
        self._last_error: str = ""

        self._seen: Dict[Path, Tuple[int, int]] = {}
        self._pending: Dict[Path, Tuple[int, int]] = {}

        self._load_config_into_memory()

    def set_callback(
        self,
        on_status_change: Optional[Callable[[WatchFolderStatus, Optional[HistoryEntry]], None]],
    ) -> None:
        self._on_status_change = on_status_change

    def _load_config_into_memory(self) -> None:
        cfg = get_watch_config()
        with self._lock:
            raw_dir = str(cfg.get("watch_dir") or "").strip()
            self._watch_dir = Path(raw_dir) if raw_dir else None
            self._preset_id = str(cfg.get("preset_id") or "photos_to_a4_pdf")
            self._preset_name = str(cfg.get("preset_name") or self._resolve_preset_label(self._preset_id))
            self._options_dict = dict(cfg.get("options") or {}) if isinstance(cfg.get("options"), dict) else {}
            self._auto_start = bool(cfg.get("auto_start", False))
            self._recursive = bool(cfg.get("recursive", False))

    def _resolve_preset_label(self, preset_id: str) -> str:
        if preset_id == "current":
            return "Текущие настройки"
        p = find_preset_by_id(preset_id)
        return p["name"] if p else "Фото → A4 PDF"

    def _build_effective_options(self, src_path: Path) -> Tuple[ConversionOptions, str]:
        with self._lock:
            preset_id = self._preset_id
            saved_opts = dict(self._options_dict)
            preset_name = self._preset_name

        base_dict: Dict[str, Any] = {}
        if preset_id != "current":
            preset = find_preset_by_id(preset_id)
            if preset and isinstance(preset.get("settings"), dict):
                base_dict = dict(preset["settings"])
                preset_name = preset["name"]
        if not base_dict and saved_opts:
            base_dict = saved_opts

        opts = ConversionOptions.model_validate(base_dict) if base_dict else ConversionOptions()
        stem = sanitize_filename(src_path.stem, "Файл")

        # For single-file arrival in Watch Folder:
        # - Keep multi-up A4 imposition (e.g. 4 photos on A4 repeat_single) with unique filename
        # - For normal single-page layout, avoid merging overhead and name output after original file
        if opts.sheet_layout != "single" and opts.target_format.lower() == "pdf":
            opts = opts.model_copy(
                update={
                    "merge_to_single_pdf": True,
                    "merged_filename": stem,
                }
            )
        else:
            opts = opts.model_copy(update={"merge_to_single_pdf": False})

        return opts, preset_name

    def get_status(self) -> WatchFolderStatus:
        with self._lock:
            return WatchFolderStatus(
                enabled=self._running,
                running=self._running,
                watch_dir=str(self._watch_dir) if self._watch_dir else "",
                preset_id=self._preset_id,
                preset_name=self._preset_name or self._resolve_preset_label(self._preset_id),
                auto_start=self._auto_start,
                recursive=self._recursive,
                processed_count=self._processed_count,
                error_count=self._error_count,
                last_file=self._last_file,
                last_time=self._last_time,
                last_error=self._last_error,
            )

    def _emit(self, history_entry: Optional[HistoryEntry] = None) -> None:
        cb = self._on_status_change
        if cb:
            try:
                cb(self.get_status(), history_entry)
            except Exception:
                pass

    def _scan_files(self, root: Path, recursive: bool) -> Tuple[List[Path], bool]:
        found: List[Path] = []
        truncated = False
        visited = 0
        max_visit = 25_000
        skip_dirs = ("$recycle.bin", "system volume information", "__pycache__", "node_modules")
        try:
            if recursive:
                for dirpath, dirnames, filenames in os.walk(root, followlinks=False, onerror=lambda _e: None):
                    dirnames[:] = [
                        d for d in dirnames
                        if not d.startswith(".") and d.lower() not in skip_dirs
                    ]
                    base = Path(dirpath)
                    for fname in filenames:
                        visited += 1
                        if len(found) >= _MAX_FILES_PER_SCAN or visited >= max_visit:
                            truncated = True
                            break
                        item = base / fname
                        try:
                            if item.is_file() and _is_watchable_file(item):
                                found.append(item.resolve())
                        except OSError:
                            continue
                    if truncated:
                        break
            else:
                for item in root.iterdir():
                    visited += 1
                    if len(found) >= _MAX_FILES_PER_SCAN or visited >= max_visit:
                        truncated = True
                        break
                    try:
                        if item.is_file() and _is_watchable_file(item):
                            found.append(item.resolve())
                    except OSError:
                        continue
        except OSError:
            pass
        return found, truncated

    def _snapshot_existing(self, root: Path, recursive: bool) -> Dict[Path, Tuple[int, int]]:
        snap: Dict[Path, Tuple[int, int]] = {}
        files, _ = self._scan_files(root, recursive)
        for p in files:
            try:
                st = p.stat()
                snap[p] = (st.st_size, st.st_mtime_ns)
            except OSError:
                continue
        return snap

    def configure(
        self,
        *,
        enabled: bool,
        watch_dir: str,
        preset_id: str = "photos_to_a4_pdf",
        preset_name: str = "",
        options: Optional[ConversionOptions] = None,
        auto_start: bool = False,
        recursive: bool = False,
    ) -> WatchFolderStatus:
        """Validate, persist, and start/stop the background watcher."""
        cleaned_dir = (watch_dir or "").strip()
        resolved_dir: Optional[Path] = None

        if enabled:
            resolved_dir, err = validate_watch_directory(cleaned_dir)
            if err:
                raise ValueError(err)
        elif cleaned_dir:
            try:
                resolved_dir = Path(cleaned_dir).expanduser().resolve()
            except OSError:
                resolved_dir = Path(cleaned_dir)

        # Stop previous thread cleanly before updating configuration
        self.stop(persist=False)

        resolved_label = (preset_name or "").strip() or self._resolve_preset_label(preset_id)
        opts_dict = options.model_dump() if options is not None else self._options_dict

        with self._lock:
            self._watch_dir = resolved_dir
            self._preset_id = preset_id or "photos_to_a4_pdf"
            self._preset_name = resolved_label
            self._options_dict = dict(opts_dict)
            self._auto_start = bool(auto_start)
            self._recursive = bool(recursive)
            self._last_error = ""
            self._pending.clear()

        save_watch_config(
            {
                "enabled": bool(enabled),
                "watch_dir": str(resolved_dir) if resolved_dir else "",
                "preset_id": self._preset_id,
                "preset_name": self._preset_name,
                "options": opts_dict,
                "auto_start": bool(auto_start),
                "recursive": bool(recursive),
            }
        )

        if enabled and resolved_dir is not None:
            self._start_thread(resolved_dir)
        else:
            self._emit(None)

        return self.get_status()

    def start_if_auto_enabled(self) -> None:
        """Start watching automatically at app startup ONLY if user explicitly checked auto_start."""
        self._load_config_into_memory()
        with self._lock:
            should_auto = self._auto_start
            wdir = str(self._watch_dir) if self._watch_dir else ""
        if not should_auto or not wdir:
            return
        resolved, err = validate_watch_directory(wdir)
        if err or resolved is None:
            with self._lock:
                self._last_error = err or "Папка-автомат недоступна при запуске."
            return
        self._start_thread(resolved)

    def check_output_dir_conflict(self, new_output_dir: Path) -> bool:
        """Pause watcher safely if user changed output_dir so it overlaps watch_dir."""
        with self._lock:
            if not self._running or not self._watch_dir:
                return False
            wdir = str(self._watch_dir)
        _, err = validate_watch_directory(wdir, output_dir=new_output_dir)
        if err:
            self.stop(persist=False)
            with self._lock:
                self._last_error = "Папка-автомат приостановлена: папка выдачи пересекается с отслеживаемой папкой."
            self._emit(None)
            return True
        return False

    def _start_thread(self, watch_dir: Path) -> None:
        with self._lock:
            recursive = self._recursive
            self._seen = self._snapshot_existing(watch_dir, recursive)
            self._pending.clear()
            stop_event = threading.Event()
            self._stop_event = stop_event
            self._running = True
            self._last_error = ""
            t = threading.Thread(
                target=self._run_loop,
                args=(stop_event,),
                name="copyshift-watch-folder",
                daemon=True,
            )
            self._thread = t
        t.start()
        self._emit(None)

    def stop(self, persist: bool = False) -> None:
        t: Optional[threading.Thread] = None
        with self._lock:
            stop_event = self._stop_event
            stop_event.set()
            t = self._thread
            self._thread = None
            self._running = False
        if t and t.is_alive() and t is not threading.current_thread():
            t.join(timeout=_STOP_JOIN_TIMEOUT_SECONDS)
        if persist:
            cfg = get_watch_config()
            cfg["enabled"] = False
            save_watch_config(cfg)

    def _run_loop(self, stop_event: threading.Event) -> None:
        while not stop_event.is_set():
            with self._lock:
                watch_dir = self._watch_dir
                recursive = self._recursive
            if watch_dir is None:
                break

            # Safety re-check against current output_dir
            _, overlap_err = validate_watch_directory(str(watch_dir))
            if overlap_err:
                with self._lock:
                    self._running = False
                    self._last_error = overlap_err
                self._emit(None)
                break

            files, truncated = self._scan_files(watch_dir, recursive)
            current_set = set(files)
            ready_to_process: List[Tuple[Path, Tuple[int, int]]] = []

            for p in files:
                if stop_event.is_set():
                    break
                try:
                    st = p.stat()
                except OSError:
                    continue
                if st.st_size <= 0:
                    continue
                sig = (st.st_size, st.st_mtime_ns)
                if self._seen.get(p) == sig:
                    continue

                prev_sig = self._pending.get(p)
                if prev_sig != sig:
                    # Wait at least one full poll tick to ensure copy/download finished
                    self._pending[p] = sig
                    continue

                if not _can_read_exclusively_unlocked(p):
                    continue

                self._pending.pop(p, None)
                self._seen[p] = sig
                ready_to_process.append((p, sig))

            # Clean stale entries from _pending and _seen if files disappeared (only when scan wasn't capped)
            if not truncated:
                for stale in [k for k in list(self._pending.keys()) if k not in current_set]:
                    self._pending.pop(stale, None)
                for stale in [k for k in list(self._seen.keys()) if k not in current_set]:
                    self._seen.pop(stale, None)

            for src_path, _ in ready_to_process:
                if stop_event.is_set():
                    break
                self._process_single_file(src_path, stop_event)

            stop_event.wait(self._poll_interval)

    def _process_single_file(self, src_path: Path, stop_event: threading.Event) -> None:
        staging_dir = WORK_DIR / "watch_staging"
        staging_dir.mkdir(parents=True, exist_ok=True)
        stage_id = uuid.uuid4().hex[:10]
        ext = get_extension(src_path.name) or "bin"
        safe_stem = sanitize_filename(src_path.stem, "file")[:80]
        staged_path = staging_dir / f"{stage_id}_{safe_stem}.{ext}"

        try:
            shutil.copy2(src_path, staged_path)
            opts, preset_name = self._build_effective_options(src_path)

            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            job_id = f"auto_{stamp}_{uuid.uuid4().hex[:5]}"
            job = JobStatus(
                job_id=job_id,
                status="queued",
                total_files=1,
                merged_mode=bool(
                    (opts.merge_to_single_pdf or opts.sheet_layout != "single")
                    and opts.target_format.lower() == "pdf"
                ),
            )
            run_batch_job(
                job=job,
                files_map=[(stage_id, staged_path, src_path.name)],
                options=opts,
                overrides={},
                on_update=None,
                cancel_event=stop_event,
            )

            entry: Optional[HistoryEntry] = None
            now_str = datetime.now().strftime("%H:%M:%S")
            if job.completed_files > 0:
                entry = record_job_history(job, source="watch", preset_label=preset_name)
                with self._lock:
                    self._processed_count += 1
                    self._last_file = src_path.name
                    self._last_time = now_str
                    self._last_error = ""
            elif job.status == "cancelled" or stop_event.is_set():
                pass
            else:
                err_msg = (
                    (job.results[0].error if job.results else None)
                    or job.error
                    or "Не удалось сконвертировать файл."
                )
                with self._lock:
                    self._error_count += 1
                    self._last_file = src_path.name
                    self._last_time = now_str
                    self._last_error = f"{src_path.name}: {err_msg}"

            self._emit(entry)
        except Exception as exc:
            with self._lock:
                self._error_count += 1
                self._last_file = src_path.name
                self._last_time = datetime.now().strftime("%H:%M:%S")
                self._last_error = f"{src_path.name}: {humanize_error(exc)}"
            self._emit(None)
        finally:
            try:
                staged_path.unlink(missing_ok=True)
            except OSError:
                pass
            release_pdf_memory()
