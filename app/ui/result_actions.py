"""Shared result-card file actions (save-as, save-all-into-folder).

Conversion, history, AI studio and ID-photo cards all used to hand-roll the same
QFileDialog + copy sequence; these helpers keep one implementation so dialogs,
error handling and copy semantics cannot drift between pages.
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional, Sequence, Tuple

from PySide6.QtWidgets import QFileDialog, QWidget

from app.config import get_output_dir
from app.services import copy_artifact_to_dest
from app.ui.ui_constants import ALL_FILES_FILTER


def file_filter_for(path: Path) -> str:
    ext = path.suffix.lstrip(".")
    return f"Файл .{ext.upper()} (*.{ext});;{ALL_FILES_FILTER}" if ext else ALL_FILES_FILTER


def save_file_via_dialog(
    parent: QWidget,
    source: Path,
    *,
    title: str,
    suggested: Optional[Path] = None,
    file_filter: Optional[str] = None,
) -> Tuple[Optional[Path], str]:
    """Ask for a destination and copy `source` there.

    Returns `(saved_path, error_message)`: `(None, "")` means the dialog was
    cancelled, `(None, message)` means the copy failed.
    """
    dest, _ = QFileDialog.getSaveFileName(
        parent,
        title,
        str(suggested or (get_output_dir() / source.name)),
        file_filter or file_filter_for(source),
    )
    if not dest:
        return None, ""
    try:
        return copy_artifact_to_dest(source, Path(dest)), ""
    except OSError as exc:
        return None, str(exc)


def save_files_into_folder(
    parent: QWidget,
    files: Sequence[Path],
    *,
    title: str = "",
    start_dir: Optional[Path] = None,
) -> Tuple[int, int, bool]:
    """Copy every file into a user-chosen folder; returns `(saved, failed, cancelled)`."""
    dest = QFileDialog.getExistingDirectory(
        parent,
        title or f"Сохранить все {len(files)} файлов в папку",
        str(start_dir or get_output_dir()),
    )
    if not dest:
        return 0, 0, True
    target = Path(dest)
    saved = failed = 0
    for p in files:
        try:
            copy_artifact_to_dest(p, target / p.name)
            saved += 1
        except OSError:
            failed += 1
    return saved, failed, False
