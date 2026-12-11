"""Persistent Shift History («Последние заказы») stored in %APPDATA%\\CopyShift\\history.json."""
from __future__ import annotations

import json
import os
import shutil
import threading
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional

from app.config import _SETTINGS_DIR
from app.models import HistoryEntry, JobStatus, OutputArtifact

MAX_HISTORY_ENTRIES = 25
_HISTORY_FILE = _SETTINGS_DIR / "history.json"
_HISTORY_LOCK = threading.Lock()


def _read_raw_unlocked() -> List[Dict[str, Any]]:
    bak_file = _HISTORY_FILE.with_name(f"{_HISTORY_FILE.name}.bak")
    for idx, candidate in enumerate((_HISTORY_FILE, bak_file)):
        try:
            if candidate.is_file():
                raw = json.loads(candidate.read_text(encoding="utf-8"))
                if isinstance(raw, list):
                    cleaned = [item for item in raw if isinstance(item, dict)]
                    if idx == 1:
                        try:
                            shutil.copy2(bak_file, _HISTORY_FILE)
                        except OSError:
                            pass
                    return cleaned
        except Exception:
            continue
    return []


def _write_raw_unlocked(items: List[Dict[str, Any]]) -> None:
    _HISTORY_FILE.parent.mkdir(parents=True, exist_ok=True)
    if _HISTORY_FILE.is_file():
        try:
            if _HISTORY_FILE.stat().st_size > 0:
                bak_file = _HISTORY_FILE.with_name(f"{_HISTORY_FILE.name}.bak")
                shutil.copy2(_HISTORY_FILE, bak_file)
        except OSError:
            pass
    tmp_path = _HISTORY_FILE.with_name(f"{_HISTORY_FILE.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        tmp_path.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp_path, _HISTORY_FILE)
    finally:
        tmp_path.unlink(missing_ok=True)


def _check_entry_files(entry: HistoryEntry) -> HistoryEntry:
    out_dir = Path(entry.output_dir) if entry.output_dir else None
    folder_exists = False
    primary_exists = False

    try:
        if out_dir and out_dir.is_dir():
            folder_exists = True
            if entry.primary_artifact and entry.primary_artifact.rel_path:
                try:
                    root = out_dir.resolve()
                    cand = (root / entry.primary_artifact.rel_path).resolve()
                    cand.relative_to(root)
                    primary_exists = cand.is_file()
                except (ValueError, OSError):
                    primary_exists = False
            elif entry.zip_url:
                zip_8 = out_dir / f"CopyShift_{entry.job_id[:8]}.zip"
                zip_12 = out_dir / f"CopyShift_{entry.job_id[:12]}.zip"
                primary_exists = zip_8.is_file() or zip_12.is_file() or any(out_dir.glob("*.zip"))
    except OSError:
        folder_exists = False
        primary_exists = False

    return entry.model_copy(
        update={
            "folder_exists": folder_exists,
            "primary_exists": primary_exists,
        }
    )


def record_job_history(
    job: JobStatus,
    source: Literal["manual", "watch"] = "manual",
    preset_label: str = "",
) -> Optional[HistoryEntry]:
    """Persist a completed conversion job to the shift history journal."""
    if job.completed_files <= 0:
        return None

    all_outputs: List[OutputArtifact] = [
        out for res in job.results for out in (res.outputs or [])
    ]

    primary: Optional[OutputArtifact] = None
    output_count = 0
    total_output_bytes = 0

    if job.merged_output:
        primary = job.merged_output
        title = primary.name
        output_count = 1
        total_output_bytes = primary.size_bytes
    else:
        output_count = len(all_outputs)
        total_output_bytes = sum(o.size_bytes for o in all_outputs)
        primary = all_outputs[0] if all_outputs else None
        if output_count == 1 and primary:
            title = primary.name
        elif output_count > 1:
            ext_label = primary.ext.upper() if primary else "ZIP"
            title = f"{job.completed_files} файл(ов) → {ext_label}"
        else:
            return None

    entry = HistoryEntry(
        job_id=job.job_id,
        timestamp=datetime.now().isoformat(timespec="seconds"),
        source=source,
        title=title,
        preset_label=preset_label.strip(),
        total_files=job.total_files,
        completed_files=job.completed_files,
        failed_files=job.failed_files,
        output_count=output_count,
        total_output_bytes=total_output_bytes,
        duration_ms=job.total_duration_ms,
        output_dir=job.output_dir,
        primary_artifact=primary,
        zip_url=job.zip_url,
        folder_exists=True,
        primary_exists=True,
    )

    with _HISTORY_LOCK:
        items = _read_raw_unlocked()
        items = [it for it in items if it.get("job_id") != job.job_id]
        items.insert(0, entry.model_dump())
        items = items[:MAX_HISTORY_ENTRIES]
        try:
            _write_raw_unlocked(items)
        except OSError:
            pass

    return _check_entry_files(entry)


def list_history(limit: int = MAX_HISTORY_ENTRIES) -> List[HistoryEntry]:
    """Return recent shift orders enriched with live disk existence flags."""
    with _HISTORY_LOCK:
        raw_items = _read_raw_unlocked()[:limit]

    entries: List[HistoryEntry] = []
    for raw in raw_items:
        try:
            parsed = HistoryEntry.model_validate(raw)
            entries.append(_check_entry_files(parsed))
        except Exception:
            continue
    return entries


def history_entry_format(entry: HistoryEntry) -> str:
    """Normalized output extension of a record (``""`` when it cannot be derived).

    ZIP bundles that have no ``primary_artifact`` are reported as ``"zip"`` so the
    format filter can find them.
    """
    if entry.primary_artifact is not None:
        return entry.primary_artifact.ext.strip().lower().lstrip(".")
    if entry.zip_url:
        return "zip"
    return ""


_SOURCE_SEARCH_ALIASES: Dict[str, str] = {
    # Russian labels shown in the UI, so a Russian query still finds the record.
    "manual": "manual ручной вручную",
    "watch": "watch авто автопапка",
}


def filter_history_entries(
    entries: List[HistoryEntry],
    *,
    query: str = "",
    status: str = "all",
    fmt: str = "all",
    days: int = 0,
    now: Optional[datetime] = None,
) -> List[HistoryEntry]:
    """Return history records matching a free-text query, outcome, format and age.

    Pure in-memory helper behind the «История заказов» filter bar: never touches
    disk and preserves the incoming order.  ``timestamp`` records that cannot be
    parsed (or compared) are kept while a period filter is active — a broken
    record must not silently disappear from the journal.
    """
    query_fold = query.strip().casefold()
    status_key = status.strip().lower()
    fmt_key = fmt.strip().lower().lstrip(".")
    cut_off = (now or datetime.now()) - timedelta(days=days) if days > 0 else None

    result: List[HistoryEntry] = []
    for entry in entries:
        if status_key == "success":
            if not (entry.completed_files > 0 and entry.failed_files == 0):
                continue
        elif status_key == "errors":
            if entry.failed_files <= 0:
                continue

        if fmt_key and fmt_key != "all" and history_entry_format(entry) != fmt_key:
            continue

        if query_fold:
            haystack = " ".join(
                (
                    entry.title,
                    entry.preset_label,
                    _SOURCE_SEARCH_ALIASES.get(entry.source, entry.source),
                )
            ).casefold()
            if query_fold not in haystack:
                continue

        if cut_off is not None:
            try:
                too_old = datetime.fromisoformat(entry.timestamp) < cut_off
            except (TypeError, ValueError):
                too_old = False
            if too_old:
                continue

        result.append(entry)
    return result


def get_history_output_dir(job_id: str) -> Optional[Path]:
    """Resolve an order's recorded output_dir from history.json (works across restarts)."""
    with _HISTORY_LOCK:
        raw_items = _read_raw_unlocked()
    for item in raw_items:
        if item.get("job_id") == job_id:
            raw_dir = item.get("output_dir")
            if raw_dir:
                try:
                    p = Path(str(raw_dir)).resolve()
                    if p.is_dir():
                        return p
                except OSError:
                    return None
    return None


def delete_history_entry(job_id: str) -> bool:
    """Remove a single record from the history journal (never deletes files on disk)."""
    with _HISTORY_LOCK:
        items = _read_raw_unlocked()
        kept = [it for it in items if it.get("job_id") != job_id]
        if len(kept) == len(items):
            return False
        try:
            _write_raw_unlocked(kept)
        except OSError:
            pass
        return True


def clear_history() -> int:
    """Clear all records from the history journal (never deletes files on disk)."""
    with _HISTORY_LOCK:
        items = _read_raw_unlocked()
        count = len(items)
        try:
            _write_raw_unlocked([])
        except OSError:
            pass
        return count
