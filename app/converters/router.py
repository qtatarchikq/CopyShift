from __future__ import annotations

import os
import re
import tempfile
import threading
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from app.config import DOC_INPUTS, IMAGE_INPUTS, PDF_INPUTS, get_extension, get_output_dir
from app.converters.documents import convert_document_file, document_to_pdf, office_com_batch_session
from app.converters.images import (
    append_image_page_to_pdf,
    apply_image_transforms,
    convert_image_file,
    load_image,
)
from app.converters.pdf_tools import _get_pymupdf, convert_pdf_file, merge_pdf_files, pdf_to_pdf, release_pdf_memory
from app.models import (
    ConversionOptions,
    FileConversionResult,
    FileOverride,
    JobStatus,
    OutputArtifact,
)

MAX_WORKERS = min(4, max(2, os.cpu_count() or 2))

PREVIEWABLE_EXTS = {"jpg", "jpeg", "png", "webp", "gif", "bmp", "svg", "pdf"}

# Formats that are already compressed: store them in the batch ZIP instead of deflating.
_ALREADY_COMPRESSED_EXTENSIONS = {
    ".jpg", ".jpeg", ".png", ".webp", ".gif", ".heic", ".heif", ".avif",
    ".zip", ".7z", ".rar", ".gz", ".mp4", ".mov", ".avi", ".mkv", ".mp3", ".m4a",
}


_WIN_RESERVED_NAMES = {
    "con", "prn", "aux", "nul",
    *(f"com{i}" for i in range(1, 10)),
    *(f"lpt{i}" for i in range(1, 10)),
}

_MAX_FILENAME_CHARS = 140
_UNIQUE_SUFFIX_START = 2
_ZIP_COMPRESS_LEVEL = 6
_ZIP_NAME_ID_CHARS = 8
_PAGE_EMIT_MIN_INTERVAL_SEC = 0.25


def sanitize_filename(name: str, fallback: str = "file") -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", name).strip(" .")
    if not cleaned:
        return fallback
    base_token = cleaned.split(".", 1)[0].strip().lower()
    if base_token in _WIN_RESERVED_NAMES:
        cleaned = f"_{cleaned}"
    cleaned = cleaned[:_MAX_FILENAME_CHARS].strip(" .")
    if not cleaned:
        return fallback
    if cleaned.split(".", 1)[0].strip().lower() in _WIN_RESERVED_NAMES:
        cleaned = f"_{cleaned}"[:_MAX_FILENAME_CHARS].strip(" .")
    return cleaned or fallback


def _unique_stem(base_stem: str, used: set[str]) -> str:
    stem = sanitize_filename(base_stem)
    if stem.lower() not in used:
        used.add(stem.lower())
        return stem
    idx = _UNIQUE_SUFFIX_START
    while f"{stem}_{idx}".lower() in used:
        idx += 1
    candidate = f"{stem}_{idx}"
    used.add(candidate.lower())
    return candidate


def _artifact_from_path(path: Path, job_id: str, job_out_dir: Path) -> OutputArtifact:
    rel = path.relative_to(job_out_dir).as_posix()
    ext = path.suffix.lower().lstrip(".")
    return OutputArtifact(
        name=path.name,
        rel_path=rel,
        size_bytes=path.stat().st_size if path.is_file() else 0,
        ext=ext,
        download_url=rel,
        preview_url=rel if ext in PREVIEWABLE_EXTS else None,
    )


def _merge_options(base: ConversionOptions, ov: Optional[FileOverride]) -> ConversionOptions:
    if not ov:
        return base
    updates = {}
    if ov.target_format:
        updates["target_format"] = ov.target_format
    if ov.rotation is not None:
        updates["rotation"] = ov.rotation
    if ov.page_range is not None:
        updates["page_range"] = ov.page_range
    return base.model_copy(update=updates) if updates else base


def humanize_error(exc: Exception) -> str:
    """Convert raw low-level Pillow/MuPDF/ZIP exceptions into clear Russian copy-center messages."""
    msg = str(exc) or exc.__class__.__name__
    low = msg.lower()
    cls = exc.__class__.__name__.lower()

    if "decompressionbomb" in cls or "decompression bomb" in low or "exceeds limit of" in low:
        return "Изображение слишком огромное (>178 МП) — уменьшите его размер перед загрузкой."
    if "unidentifiedimageerror" in cls or "cannot identify image file" in low:
        return "Файл повреждён или не является поддерживаемым изображением."
    if "truncated" in low:
        return "Изображение повреждено или скачалось не полностью."
    if "failed to open file" in low or "cannot open broken document" in low or "no objects found" in low:
        return "PDF-файл повреждён или имеет неверный формат."
    if "not a zip file" in low or "badzipfile" in cls or "package not found" in low:
        return "Документ повреждён или не является корректным файлом Office (DOCX/XLSX/PPTX)."
    if "permission denied" in low:
        return "Нет доступа к файлу — возможно, он открыт в другой программе."
    return msg


def convert_single_file(
    src_path: Path,
    original_name: str,
    out_dir: Path,
    stem: str,
    options: ConversionOptions,
    on_page: Optional[Callable[[int, int], None]] = None,
) -> Tuple[List[Path], str]:
    ext = get_extension(original_name)
    target = options.target_format.lower().lstrip(".")

    if ext in IMAGE_INPUTS:
        return convert_image_file(src_path, out_dir, stem, target, options)
    if ext in PDF_INPUTS:
        return convert_pdf_file(src_path, out_dir, stem, target, options, on_page=on_page)
    if ext in DOC_INPUTS:
        return convert_document_file(src_path, out_dir, stem, target, options, on_page=on_page)

    raise ValueError(f"Неизвестный или неподдерживаемый тип файла: .{ext}")


def _convert_any_to_temp_pdf(
    src_path: Path,
    original_name: str,
    tmp_dir: Path,
    idx: int,
    options: ConversionOptions,
) -> Tuple[Path, str]:
    """Convert any input file (image, PDF, or Office/text doc) into a normalized PDF for merging."""
    ext = get_extension(original_name)
    out_pdf = tmp_dir / f"part_{idx:04d}.pdf"

    if ext in IMAGE_INPUTS:
        pymupdf = _get_pymupdf()
        raw_img = load_image(src_path, dpi=options.dpi)
        try:
            img = apply_image_transforms(raw_img, options)
        except Exception:
            raw_img.close()
            raise
        if img is not raw_img:
            raw_img.close()
        img_pdf_opts = (
            options.model_copy(update={"page_size": "original", "page_margin_mm": 0, "pdf_compress": "none"})
            if options.sheet_layout != "single"
            else options.model_copy(update={"pdf_compress": "none"})
        )
        pdf_doc = pymupdf.open()
        try:
            append_image_page_to_pdf(pdf_doc, img, img_pdf_opts)
            pdf_doc.save(str(out_pdf), garbage=4, deflate=True)
        finally:
            pdf_doc.close()
            img.close()
        return out_pdf, "Pillow + PyMuPDF"

    if ext in PDF_INPUTS:
        part_opts = options.model_copy(update={"split_pdf_pages": False, "pdf_compress": "none"})
        outs, eng = pdf_to_pdf(src_path, tmp_dir, f"part_{idx:04d}", part_opts)
        return outs[0], eng

    if ext in DOC_INPUTS:
        raw_pdf = tmp_dir / f"part_{idx:04d}_raw.pdf"
        eng = document_to_pdf(src_path, raw_pdf, options)
        if options.color_mode != "original" or options.rotation != 0 or options.page_range.strip():
            part_opts = options.model_copy(update={"split_pdf_pages": False, "pdf_compress": "none"})
            outs, post_eng = pdf_to_pdf(raw_pdf, tmp_dir, f"part_{idx:04d}", part_opts)
            return outs[0], f"{eng} → {post_eng}"
        raw_pdf.replace(out_pdf)
        return out_pdf, eng

    raise ValueError(f"Файл .{ext} нельзя добавить в объединённый PDF.")


def _remove_empty_output_dir(job_out_dir: Path) -> None:
    try:
        if job_out_dir.is_dir() and not any(job_out_dir.iterdir()):
            job_out_dir.rmdir()
    except OSError:
        pass


def _zip_results(job: JobStatus, job_out_dir: Path, job_lock, all_output_paths: List[Path]) -> None:
    zip_path = job_out_dir / f"CopyShift_{job.job_id[:_ZIP_NAME_ID_CHARS]}.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        for p in all_output_paths:
            # JPEG/PNG pages are already compressed: deflating them again costs seconds
            # on 30-page jobs and saves nothing.
            if p.suffix.lower() in _ALREADY_COMPRESSED_EXTENSIONS:
                zf.write(p, arcname=p.name, compress_type=zipfile.ZIP_STORED)
            else:
                zf.write(p, arcname=p.name, compress_type=zipfile.ZIP_DEFLATED, compresslevel=_ZIP_COMPRESS_LEVEL)
    with job_lock:
        job.zip_url = zip_path.name


class _BatchContext:
    """Mutable state and helpers for a single `run_batch_job` invocation (no global state)."""

    def __init__(
        self,
        job: JobStatus,
        files_map: List[Tuple[str, Path, str]],
        options: ConversionOptions,
        overrides: Dict[str, FileOverride],
        on_update: Optional[Callable[[JobStatus], None]],
        cancel_event: Optional[threading.Event],
    ) -> None:
        self.job = job
        self.files_map = files_map
        self.options = options
        self.overrides = overrides
        self.on_update = on_update
        self.cancel_event = cancel_event
        self.started = time.perf_counter()
        self.lock = threading.Lock()
        self.job_out_dir = get_output_dir() / job.job_id
        self._used_output_names: set[str] = set()
        self._last_page_emit = 0.0

    def _is_cancelled(self) -> bool:
        return bool(self.cancel_event is not None and self.cancel_event.is_set())

    def _emit(self) -> None:
        if self.on_update:
            with self.lock:
                snapshot = self.job.model_copy(deep=True)
            self.on_update(snapshot)

    def start(self) -> None:
        self.job_out_dir.mkdir(parents=True, exist_ok=True)
        with self.lock:
            self.job.status = "running"
            self.job.output_dir = str(self.job_out_dir)
            self.job.total_files = len(self.files_map)
            self.job.merged_mode = bool(
                (self.options.merge_to_single_pdf or self.options.sheet_layout != "single")
                and self.options.target_format.lower() == "pdf"
            )
            self.job.results = [
                FileConversionResult(
                    file_id=fid,
                    original_name=orig_name,
                    status="pending",
                    target_format=_merge_options(self.options, self.overrides.get(fid)).target_format.lower(),
                    original_size=src_path.stat().st_size if src_path.is_file() else 0,
                )
                for fid, src_path, orig_name in self.files_map
            ]
        self._emit()

    def finish(self, on_before_finish: Optional[Callable[[JobStatus], None]]) -> None:
        with self.lock:
            self.job.total_duration_ms = int((time.perf_counter() - self.started) * 1000)
            if self.job.merged_mode:
                final_status = self.job.status if self.job.status in ("error", "cancelled") else "done"
            elif self._is_cancelled():
                final_status = "cancelled"
                self.job.error = "Конвертация отменена пользователем."
            else:
                final_status = "done" if self.job.completed_files > 0 else "error"
        if on_before_finish and final_status != "cancelled":
            if self.job.merged_mode or self.job.completed_files > 0:
                on_before_finish(self.job)
        with self.lock:
            self.job.status = final_status
        self._emit()

    def _prep_part(
        self,
        tmp_path: Path,
        idx: int,
        fid: str,
        src_path: Path,
        orig_name: str,
    ) -> Tuple[int, Optional[Path], str, Optional[str], int, bool]:
        if self._is_cancelled():
            return idx, None, "", None, 0, True
        t0 = time.perf_counter()
        item_opts = _merge_options(self.options, self.overrides.get(fid))
        with self.lock:
            self.job.results[idx].status = "processing"
        self._emit()
        try:
            part_pdf, eng = _convert_any_to_temp_pdf(src_path, orig_name, tmp_path, idx, item_opts)
            ms = int((time.perf_counter() - t0) * 1000)
            return idx, part_pdf, eng, None, ms, False
        except Exception as exc:
            ms = int((time.perf_counter() - t0) * 1000)
            return idx, None, "", humanize_error(exc), ms, False

    def _run_mode_a(self) -> None:
        # Mode A: Merge everything (images, PDFs, Office docs!) into one ordered PDF
        with office_com_batch_session(), tempfile.TemporaryDirectory(prefix="copyshift_merge_", ignore_cleanup_errors=True) as tmpdir:
            tmp_path = Path(tmpdir)
            ordered_parts: Dict[int, Path] = {}

            with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
                futs = [
                    pool.submit(self._prep_part, tmp_path, idx, fid, src_path, orig_name)
                    for idx, (fid, src_path, orig_name) in enumerate(self.files_map)
                ]
                for fut in as_completed(futs):
                    if self._is_cancelled():
                        for rem in futs:
                            rem.cancel()
                    if fut.cancelled():
                        continue
                    idx, part_pdf, eng, err, ms, was_cancelled = fut.result()
                    if was_cancelled:
                        continue
                    with self.lock:
                        res = self.job.results[idx]
                        res.duration_ms = ms
                        res.engine = eng
                        if err or part_pdf is None:
                            res.status = "error"
                            res.error = err or "Ошибка подготовки страницы"
                            self.job.failed_files += 1
                        else:
                            res.status = "done"
                            res.output_size = part_pdf.stat().st_size
                            ordered_parts[idx] = part_pdf
                            self.job.completed_files += 1
                    self._emit()

            if self._is_cancelled():
                with self.lock:
                    self.job.error = "Конвертация отменена пользователем."
                    self.job.status = "cancelled"
            else:
                parts_in_order = [ordered_parts[i] for i in sorted(ordered_parts.keys())]
                if parts_in_order:
                    merged_stem = sanitize_filename(self.options.merged_filename or "CopyShift_Merged", "CopyShift_Merged")
                    if merged_stem.lower().endswith(".pdf"):
                        merged_stem = merged_stem[:-4]
                    merged_path = self.job_out_dir / f"{merged_stem}.pdf"
                    try:
                        merge_pdf_files(parts_in_order, merged_path, self.options)
                        artifact = _artifact_from_path(merged_path, self.job.job_id, self.job_out_dir)
                        with self.lock:
                            self.job.merged_output = artifact
                    except Exception as exc:
                        with self.lock:
                            self.job.error = f"Ошибка склейки PDF: {humanize_error(exc)}"
                            self.job.status = "error"
                else:
                    with self.lock:
                        self.job.error = "Ни один файл не удалось подготовить для объединения в PDF."
                        self.job.status = "error"

        release_pdf_memory()
        if self.job.status in ("error", "cancelled") and not self.job.merged_output:
            _remove_empty_output_dir(self.job_out_dir)

    def _claim_unique_out_path(self, src_file: Path) -> Path:
        base_name = src_file.name
        if base_name.lower() not in self._used_output_names:
            self._used_output_names.add(base_name.lower())
            return self.job_out_dir / base_name
        p_stem = src_file.stem
        p_suf = src_file.suffix
        n = _UNIQUE_SUFFIX_START
        while f"{p_stem}_{n}{p_suf}".lower() in self._used_output_names:
            n += 1
        cand = f"{p_stem}_{n}{p_suf}"
        self._used_output_names.add(cand.lower())
        return self.job_out_dir / cand

    def _on_page_progress(self, orig_name: str, done: int, total: int) -> None:
        """Page-level progress from converters (called from worker threads)."""
        now = time.perf_counter()
        with self.lock:
            self.job.current_file = orig_name
            self.job.page_done = done
            self.job.page_total = total
        if done >= total or now - self._last_page_emit >= _PAGE_EMIT_MIN_INTERVAL_SEC:
            self._last_page_emit = now
            self._emit()

    def _run_item(
        self,
        idx: int,
        fid: str,
        src_path: Path,
        orig_name: str,
        stem: str,
        isolate_items: bool,
    ) -> Tuple[int, List[Path], str, Optional[str], int, bool]:
        if self._is_cancelled():
            return idx, [], "", None, 0, True
        t0 = time.perf_counter()
        item_opts = _merge_options(self.options, self.overrides.get(fid))
        with self.lock:
            self.job.results[idx].status = "processing"
            self.job.current_file = orig_name
            self.job.page_done = 0
            self.job.page_total = 0
        self._emit()
        stage_dir: Optional[Path] = None
        try:
            target_dir = self.job_out_dir
            if isolate_items:
                stage_dir = self.job_out_dir / f".stage_{idx:04d}"
                stage_dir.mkdir(parents=True, exist_ok=True)
                target_dir = stage_dir
            outs, eng = convert_single_file(
                src_path,
                orig_name,
                target_dir,
                stem,
                item_opts,
                on_page=lambda done, total: self._on_page_progress(orig_name, done, total),
            )
            if stage_dir is not None and outs:
                final_outs: List[Path] = []
                with self.lock:
                    for produced in outs:
                        dest = self._claim_unique_out_path(produced)
                        os.replace(produced, dest)
                        final_outs.append(dest)
                outs = final_outs
            ms = int((time.perf_counter() - t0) * 1000)
            return idx, outs, eng, None, ms, False
        except Exception as exc:
            ms = int((time.perf_counter() - t0) * 1000)
            return idx, [], "", humanize_error(exc), ms, False
        finally:
            if stage_dir is not None:
                try:
                    for rem in stage_dir.iterdir():
                        rem.unlink(missing_ok=True)
                    stage_dir.rmdir()
                except OSError:
                    pass

    def _run_mode_b(self) -> None:
        # Mode B: Convert each file independently in parallel
        used_stems: set[str] = set()
        stems = [_unique_stem(Path(orig_name).stem, used_stems) for _, _, orig_name in self.files_map]
        isolate_items = len(self.files_map) > 1
        all_output_paths: List[Path] = []

        with office_com_batch_session(), ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
            futs = [
                pool.submit(self._run_item, idx, fid, src_path, orig_name, stems[idx], isolate_items)
                for idx, (fid, src_path, orig_name) in enumerate(self.files_map)
            ]
            for fut in as_completed(futs):
                if self._is_cancelled():
                    for rem in futs:
                        rem.cancel()
                if fut.cancelled():
                    continue
                idx, out_paths, eng, err, ms, was_cancelled = fut.result()
                if was_cancelled:
                    continue
                with self.lock:
                    res = self.job.results[idx]
                    res.duration_ms = ms
                    res.engine = eng
                    if err or not out_paths:
                        res.status = "error"
                        res.error = err or "Пустой результат конвертации"
                        self.job.failed_files += 1
                    else:
                        res.status = "done"
                        artifacts = [_artifact_from_path(p, self.job.job_id, self.job_out_dir) for p in out_paths]
                        res.outputs = artifacts
                        res.output_size = sum(a.size_bytes for a in artifacts)
                        all_output_paths.extend(out_paths)
                        self.job.completed_files += 1
                self._emit()

        # Create ZIP bundle when there are 2+ output files and batch was not cancelled
        if not self._is_cancelled() and len(all_output_paths) >= 2:
            _zip_results(self.job, self.job_out_dir, self.lock, all_output_paths)

        release_pdf_memory()
        if self.job.completed_files == 0 and not all_output_paths:
            _remove_empty_output_dir(self.job_out_dir)


def run_batch_job(
    job: JobStatus,
    files_map: List[Tuple[str, Path, str]],
    options: ConversionOptions,
    overrides: Dict[str, FileOverride],
    on_update: Optional[Callable[[JobStatus], None]] = None,
    on_before_finish: Optional[Callable[[JobStatus], None]] = None,
    cancel_event: Optional[threading.Event] = None,
) -> JobStatus:
    """
    Execute a conversion batch in parallel (or unified PDF merge mode) with Office COM reuse
    and cooperative cancellation via `cancel_event`.
    Updates `job` in-place and invokes `on_update` after state transitions.
    """
    run = _BatchContext(job, files_map, options, overrides, on_update, cancel_event)
    run.start()
    if job.merged_mode:
        run._run_mode_a()
    else:
        run._run_mode_b()
    run.finish(on_before_finish)
    return job
