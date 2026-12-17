"""Shared service-layer data types (queue descriptors and AI batch results)."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.converters.id_photo import IdSheetLayout
from app.models import HistoryEntry, OutputArtifact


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
