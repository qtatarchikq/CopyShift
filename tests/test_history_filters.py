"""Pure-function tests for the «История заказов» filters (plan 2.4.0, P1.1).

Entries are built in memory, so the suite never reads or writes
``%APPDATA%\\CopyShift\\history.json``.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Literal, Optional

from app.history import filter_history_entries, history_entry_format
from app.models import HistoryEntry, OutputArtifact

NOW = datetime(2026, 5, 20, 12, 0, 0)


def make_entry(
    *,
    job_id: str = "job-1",
    title: str = "Документ.pdf",
    preset_label: str = "",
    source: Literal["manual", "watch"] = "manual",
    timestamp: Optional[str] = None,
    completed_files: int = 1,
    failed_files: int = 0,
    ext: Optional[str] = "pdf",
    zip_url: Optional[str] = None,
) -> HistoryEntry:
    """Build a valid in-memory history record (no disk access)."""
    primary = None
    if ext is not None:
        primary = OutputArtifact(
            name=f"{job_id}.{ext}",
            rel_path=f"{job_id}.{ext}",
            size_bytes=1024,
            ext=ext,
            download_url=f"{job_id}.{ext}",
        )
    return HistoryEntry(
        job_id=job_id,
        timestamp=timestamp or datetime.now().isoformat(timespec="seconds"),
        source=source,
        title=title,
        preset_label=preset_label,
        total_files=completed_files + failed_files,
        completed_files=completed_files,
        failed_files=failed_files,
        output_count=1 if primary is not None else 0,
        total_output_bytes=1024 if primary is not None else 0,
        primary_artifact=primary,
        zip_url=zip_url,
    )


def test_status_filters() -> None:
    success = make_entry(job_id="ok", completed_files=3, failed_files=0)
    partial = make_entry(job_id="partial", completed_files=2, failed_files=1)
    empty = make_entry(job_id="empty", completed_files=0, failed_files=0)

    assert filter_history_entries([success, partial, empty], status="all") == [success, partial, empty]
    assert filter_history_entries([success, partial, empty], status="success") == [success]
    assert filter_history_entries([success, partial, empty], status="errors") == [partial]
    assert filter_history_entries([success, partial, empty], status="unknown") == [success, partial, empty]


def test_query_case_insensitive_and_cyrillic() -> None:
    report = make_entry(job_id="report", title="Отчёт за март.pdf", preset_label="Паспорт A4")
    scan = make_entry(job_id="scan", title="Скан паспорта.jpg", preset_label="Фото 3×4")

    assert filter_history_entries([report, scan], query="ОТЧЁТ") == [report]
    assert filter_history_entries([report, scan], query="паспорт") == [report, scan]
    assert filter_history_entries([report, scan], query="3×4") == [scan]
    assert filter_history_entries([report, scan], query="   ") == [report, scan]
    assert filter_history_entries([report, scan], query="нет такого") == []


def test_query_matches_source_aliases() -> None:
    manual = make_entry(job_id="manual", title="Ручной заказ", source="manual")
    watch = make_entry(job_id="watch", title="Заказ из папки", source="watch")

    assert filter_history_entries([manual, watch], query="ВРУЧНУЮ") == [manual]
    assert filter_history_entries([manual, watch], query="автопапка") == [watch]


def test_format_filter() -> None:
    pdf = make_entry(job_id="pdf", ext="pdf")
    jpg = make_entry(job_id="jpg", ext="JPG")
    zip_only = make_entry(job_id="zip", ext=None, zip_url="CopyShift_abcd.zip")

    entries = [pdf, jpg, zip_only]
    assert filter_history_entries(entries, fmt="pdf") == [pdf]
    assert filter_history_entries(entries, fmt="PDF") == [pdf]
    assert filter_history_entries(entries, fmt=".jpg") == [jpg]
    assert filter_history_entries(entries, fmt="zip") == [zip_only]
    assert filter_history_entries(entries, fmt="all") == entries
    assert filter_history_entries(entries, fmt="docx") == []


def test_history_entry_format_helper() -> None:
    assert history_entry_format(make_entry(ext="PDF")) == "pdf"
    assert history_entry_format(make_entry(ext=None, zip_url="bundle.zip")) == "zip"
    assert history_entry_format(make_entry(ext=None)) == ""


def test_days_boundary() -> None:
    six_days = make_entry(job_id="six", timestamp=(NOW - timedelta(days=6)).isoformat(timespec="seconds"))
    seven_days = make_entry(job_id="seven", timestamp=(NOW - timedelta(days=7)).isoformat(timespec="seconds"))
    barely_old = make_entry(
        job_id="barely-old",
        timestamp=(NOW - timedelta(days=7, seconds=1)).isoformat(timespec="seconds"),
    )
    forty_days = make_entry(job_id="forty", timestamp=(NOW - timedelta(days=40)).isoformat(timespec="seconds"))
    broken = make_entry(job_id="broken", timestamp="не-дата")
    future = make_entry(job_id="future", timestamp=(NOW + timedelta(days=1)).isoformat(timespec="seconds"))
    entries = [six_days, seven_days, barely_old, forty_days, broken, future]

    assert filter_history_entries(entries, days=0, now=NOW) == entries
    assert filter_history_entries(entries, days=7, now=NOW) == [six_days, seven_days, broken, future]
    assert filter_history_entries(entries, days=30, now=NOW) == [six_days, seven_days, barely_old, broken, future]


def test_timezone_aware_timestamp_does_not_crash() -> None:
    aware = make_entry(job_id="aware", timestamp="2026-05-19T23:00:00+03:00")
    assert filter_history_entries([aware], days=7, now=NOW) == [aware]


def test_empty_result_and_empty_input() -> None:
    assert filter_history_entries([]) == []
    entries = [make_entry(job_id="a"), make_entry(job_id="b", ext="docx")]
    assert filter_history_entries(entries, query="совсем не то") == []


def test_combined_filters() -> None:
    recent_pdf = make_entry(
        job_id="recent-pdf",
        title="Отчёт.pdf",
        preset_label="Документы",
        completed_files=2,
        timestamp=(NOW - timedelta(days=2)).isoformat(timespec="seconds"),
        ext="pdf",
    )
    recent_jpg_error = make_entry(
        job_id="recent-jpg-error",
        title="Отчёт.jpg",
        preset_label="Документы",
        completed_files=1,
        failed_files=1,
        timestamp=(NOW - timedelta(days=2)).isoformat(timespec="seconds"),
        ext="jpg",
    )
    old_pdf = make_entry(
        job_id="old-pdf",
        title="Старый отчёт.pdf",
        preset_label="Документы",
        completed_files=1,
        timestamp=(NOW - timedelta(days=40)).isoformat(timespec="seconds"),
        ext="pdf",
    )
    entries = [recent_pdf, recent_jpg_error, old_pdf]

    assert filter_history_entries(entries, query="отчёт", status="success", fmt="pdf", days=7, now=NOW) == [
        recent_pdf
    ]
    assert filter_history_entries(entries, query="отчёт", status="errors", fmt="jpg", days=7, now=NOW) == [
        recent_jpg_error
    ]
    assert filter_history_entries(entries, query="старый", status="success", fmt="pdf", days=7, now=NOW) == []
