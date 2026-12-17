"""Local file queue: expansion, probing (thumbnails / page counts) and dynamic target matrix."""
from __future__ import annotations

import os
import uuid
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from app.config import (
    ALL_INPUTS,
    IMAGE_INPUTS,
    OUTPUT_MATRIX,
    PDF_INPUTS,
    get_category,
    get_extension,
)
from app.converters.capabilities import is_avif_save_available
from app.converters.images import create_image_thumbnail, probe_image
from app.converters.pdf_tools import create_pdf_thumbnail, probe_pdf
from app.services.filesystem import THUMBS_DIR
from app.services.types import QueuedFile

MAX_INGEST_FILES = 500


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
