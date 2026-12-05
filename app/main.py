from __future__ import annotations

import asyncio
import hmac
import io
import json
import mimetypes
import os
import shutil
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import quote

from fastapi import FastAPI, File, Header, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

from app.config import (
    ALL_INPUTS,
    FORMAT_LABELS,
    IMAGE_INPUTS,
    OUTPUT_MATRIX,
    PDF_INPUTS,
    STATIC_DIR,
    UPLOAD_DIR,
    add_custom_preset,
    delete_custom_preset,
    get_all_presets,
    get_allowed_targets,
    get_category,
    get_extension,
    get_output_dir,
    set_output_dir,
)
from app.converters.ai_bg import (
    download_bg_model,
    get_ai_bg_status,
    release_ai_session,
    remove_background_to_rgba,
)
from app.converters.capabilities import detect_capabilities, is_avif_save_available
from app.converters.id_photo import (
    ID_PHOTO_PRESETS,
    generate_id_photo_bundle,
    get_id_photo_preset,
)
from app.converters.images import create_image_thumbnail, flatten_to_rgb, load_image, probe_image
from app.converters.pdf_tools import _get_pymupdf, create_pdf_thumbnail, probe_pdf
from app.converters.router import run_batch_job, sanitize_filename
from app.history import (
    clear_history,
    delete_history_entry,
    get_history_output_dir,
    list_history,
    record_job_history,
)
from app.meta import APP_AUTHOR, APP_COPYRIGHT, APP_DESCRIPTION, APP_NAME, APP_VERSION, GITHUB_REPO_URL
from PIL import Image
from app.models import (
    AiBgRemoveRequest,
    AiModelDownloadRequest,
    ConversionOptions,
    ConvertBatchRequest,
    CustomPresetCreate,
    FileConversionResult,
    HistoryEntry,
    IdPhotoGenerateRequest,
    IdPhotoGenerateResponse,
    InternalIngestRequest,
    JobStatus,
    UpdatePrefsRequest,
    UpdateStatus,
    UploadedFileInfo,
    WatchFolderStatus,
    WatchFolderUpdateRequest,
)
from app.updater import GitHubUpdaterService
from app.watcher import WatchFolderService


def _sweep_stale_uploads() -> None:
    if UPLOAD_DIR.is_dir():
        for child in UPLOAD_DIR.iterdir():
            try:
                if child.is_file():
                    child.unlink()
            except OSError:
                pass
    # Also clean orphaned CopyShift_tmp_<dead_pid> folders from previous crashed runs
    import tempfile
    import psutil

    tmp_root = Path(tempfile.gettempdir())
    cur_pid = os.getpid()
    for folder in tmp_root.glob("CopyShift_tmp_*"):
        if not folder.is_dir():
            continue
        suffix = folder.name.rsplit("_", 1)[-1]
        if suffix.isdigit():
            pid = int(suffix)
            if pid != cur_pid and not psutil.pid_exists(pid):
                shutil.rmtree(folder, ignore_errors=True)


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    global _MAIN_LOOP
    _MAIN_LOOP = asyncio.get_running_loop()
    _sweep_stale_uploads()
    detect_capabilities()
    watch_service.set_callback(_on_watch_service_event)
    watch_service.start_if_auto_enabled()
    update_service.set_callbacks(on_status_change=_on_update_status_change)
    if not os.environ.get("COPYSHIFT_DISABLE_AUTO_UPDATE"):
        update_service.check_in_background_if_enabled(delay_sec=4.0)
    yield
    watch_service.stop(persist=False)
    release_ai_session()
    _THUMB_POOL.shutdown(wait=False, cancel_futures=True)


app = FastAPI(title=APP_NAME, version=APP_VERSION, lifespan=_lifespan)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

_THUMB_POOL = ThreadPoolExecutor(max_workers=4)
MAX_JOBS_HISTORY = 30


@dataclass
class StoredUpload:
    info: UploadedFileInfo
    path: Path
    thumb_path: Optional[Path]
    nobg_path: Optional[Path] = None
    nobg_model_id: str = ""
    editor_path: Optional[Path] = None
    active_jobs: int = 0
    pending_delete: bool = False


def _unlink_stored_files(stored: StoredUpload) -> None:
    for p in (stored.path, stored.thumb_path, stored.nobg_path, stored.editor_path):
        if p and p.is_file():
            try:
                p.unlink()
            except OSError:
                pass


_UPLOADS: Dict[str, StoredUpload] = {}
_JOBS: Dict[str, JobStatus] = {}
_JOB_EVENTS: Dict[str, List[asyncio.Queue]] = {}
_APP_EVENTS: List[asyncio.Queue] = []
_STORE_LOCK = threading.Lock()
_MAIN_LOOP: Optional[asyncio.AbstractEventLoop] = None
_IPC_TOKEN: Optional[str] = None
_FOCUS_WINDOW_CB: Optional[Callable[[], None]] = None
watch_service = WatchFolderService()
update_service = GitHubUpdaterService()


def _on_update_status_change(status: UpdateStatus) -> None:
    broadcast_app_event("update_event", status.model_dump())


def configure_ipc(token: str, on_focus: Optional[Callable[[], None]] = None) -> None:
    global _IPC_TOKEN, _FOCUS_WINDOW_CB
    _IPC_TOKEN = token
    _FOCUS_WINDOW_CB = on_focus


def broadcast_app_event(event_type: str, data: Dict[str, Any]) -> None:
    payload = json.dumps({"type": event_type, "data": data}, ensure_ascii=False)
    with _STORE_LOCK:
        queues = list(_APP_EVENTS)
    if not queues or _MAIN_LOOP is None or _MAIN_LOOP.is_closed():
        return
    for q in queues:
        try:
            _MAIN_LOOP.call_soon_threadsafe(_put_bounded, q, payload)
        except RuntimeError:
            pass


def _on_watch_service_event(status: WatchFolderStatus, entry: Optional[HistoryEntry]) -> None:
    broadcast_app_event(
        "watch_event",
        {
            "status": status.model_dump(),
            "entry": entry.model_dump() if entry else None,
        },
    )
    if entry is not None:
        broadcast_app_event("history_updated", {"entry": entry.model_dump()})


def _dynamic_output_matrix() -> Dict[str, List[str]]:
    matrix = {k: list(v) for k, v in OUTPUT_MATRIX.items()}
    if not is_avif_save_available() and "avif" in matrix["image"]:
        matrix["image"].remove("avif")
    return matrix


def _allowed_targets_for(ext: str) -> List[str]:
    cat = get_category(ext)
    return _dynamic_output_matrix().get(cat, [])


def _put_bounded(q: asyncio.Queue, item: str) -> None:
    try:
        q.put_nowait(item)
    except asyncio.QueueFull:
        try:
            q.get_nowait()
        except asyncio.QueueEmpty:
            pass
        try:
            q.put_nowait(item)
        except asyncio.QueueFull:
            pass


def _notify_job_subscribers(job: JobStatus) -> None:
    payload = job.model_dump_json()
    with _STORE_LOCK:
        queues = list(_JOB_EVENTS.get(job.job_id, []))
        if job.status in ("done", "error") and not queues:
            _JOB_EVENTS.pop(job.job_id, None)
    if not queues or _MAIN_LOOP is None:
        return
    for q in queues:
        _MAIN_LOOP.call_soon_threadsafe(_put_bounded, q, payload)


def _safe_subpath(root: Path, rel_path: str) -> Path:
    root_resolved = root.resolve()
    candidate = (root_resolved / rel_path).resolve()
    try:
        candidate.relative_to(root_resolved)
    except ValueError as exc:
        raise HTTPException(status_code=403, detail="Недопустимый путь к файлу.") from exc
    if not candidate.is_file():
        raise HTTPException(status_code=404, detail="Файл не найден.")
    return candidate


def _content_disposition(filename: str, inline: bool = False) -> str:
    mode = "inline" if inline else "attachment"
    ascii_fallback = sanitize_filename(filename, "file").encode("ascii", "ignore").decode("ascii") or "file"
    utf8_encoded = quote(filename, safe="")
    return f'{mode}; filename="{ascii_fallback}"; filename*=UTF-8\'\'{utf8_encoded}'


def _process_single_upload(file_id: str, dest: Path, original_name: str) -> StoredUpload:
    ext = get_extension(original_name)
    cat = get_category(ext)
    size_bytes = dest.stat().st_size

    width: Optional[int] = None
    height: Optional[int] = None
    page_count: Optional[int] = None
    thumb_path: Optional[Path] = None
    has_thumb = False

    candidate_thumb = UPLOAD_DIR / f"{file_id}_thumb.jpg"
    if ext in IMAGE_INPUTS:
        width, height = probe_image(dest)
        if create_image_thumbnail(dest, candidate_thumb):
            thumb_path = candidate_thumb
            has_thumb = True
    elif ext in PDF_INPUTS:
        page_count, width, height = probe_pdf(dest)
        if create_pdf_thumbnail(dest, candidate_thumb):
            thumb_path = candidate_thumb
            has_thumb = True

    info = UploadedFileInfo(
        id=file_id,
        original_name=original_name,
        ext=ext,
        category=cat,
        size_bytes=size_bytes,
        allowed_targets=_allowed_targets_for(ext),
        width=width,
        height=height,
        page_count=page_count,
        has_thumbnail=has_thumb,
        thumbnail_url=f"/api/files/{file_id}/thumbnail" if has_thumb else None,
    )
    return StoredUpload(info=info, path=dest, thumb_path=thumb_path)


@app.get("/", response_class=HTMLResponse)
async def index() -> HTMLResponse:
    index_path = STATIC_DIR / "index.html"
    return HTMLResponse(index_path.read_text(encoding="utf-8"))


@app.get("/api/capabilities")
async def get_capabilities() -> JSONResponse:
    caps = detect_capabilities().to_public_dict()
    return JSONResponse(
        {
            "app": {
                "name": APP_NAME,
                "version": APP_VERSION,
                "author": APP_AUTHOR,
                "copyright": APP_COPYRIGHT,
                "description": APP_DESCRIPTION,
                "github_url": GITHUB_REPO_URL,
            },
            "engines": caps,
            "supported_inputs": sorted(ALL_INPUTS),
            "output_matrix": _dynamic_output_matrix(),
            "format_labels": FORMAT_LABELS,
            "presets": get_all_presets(),
            "id_photo_presets": ID_PHOTO_PRESETS,
            "ai_bg": get_ai_bg_status(),
            "output_root": str(get_output_dir().resolve()),
            "watch": watch_service.get_status().model_dump(),
            "history_count": len(list_history()),
            "update": update_service.get_status().model_dump(),
        }
    )


@app.get("/api/events")
async def stream_app_events() -> StreamingResponse:
    q: asyncio.Queue = asyncio.Queue(maxsize=64)
    with _STORE_LOCK:
        _APP_EVENTS.append(q)

    async def _gen():
        try:
            hello = json.dumps(
                {"type": "connected", "data": {"watch": watch_service.get_status().model_dump()}},
                ensure_ascii=False,
            )
            yield f"data: {hello}\n\n"
            while True:
                try:
                    data = await asyncio.wait_for(q.get(), timeout=25.0)
                    yield f"data: {data}\n\n"
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
        finally:
            with _STORE_LOCK:
                if q in _APP_EVENTS:
                    _APP_EVENTS.remove(q)

    return StreamingResponse(
        _gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


def _expand_local_paths(paths: List[Path], max_files: int = 500, max_depth: int = 6) -> Tuple[List[Path], int]:
    """Expand files and directories recursively (skipping unsupported/empty files safely)."""
    files: List[Path] = []
    skipped = 0
    seen_files: set[Path] = set()
    seen_dirs: set[Path] = set()

    def _walk(target: Path, depth: int) -> None:
        nonlocal skipped
        if len(files) >= max_files:
            return
        try:
            resolved = target.resolve()
        except OSError:
            return
        if resolved.is_file():
            if resolved in seen_files:
                return
            seen_files.add(resolved)
            ext = get_extension(resolved.name)
            try:
                size = resolved.stat().st_size
            except OSError:
                skipped += 1
                return
            if ext in ALL_INPUTS and size > 0:
                files.append(resolved)
            else:
                skipped += 1
            return
        if resolved.is_dir():
            if depth > max_depth or resolved in seen_dirs:
                return
            seen_dirs.add(resolved)
            try:
                children = sorted(resolved.iterdir(), key=lambda c: (c.is_dir(), c.name.lower()))
            except OSError:
                return
            for child in children:
                if len(files) >= max_files:
                    break
                if child.name.startswith(".") or child.name.startswith("~$"):
                    continue
                _walk(child, depth + 1)

    for raw in paths:
        _walk(Path(raw), 0)
    return files, skipped


def ingest_local_paths_with_stats(paths: List[Path], max_files: int = 500) -> Tuple[List[UploadedFileInfo], int]:
    """Ingest local files or folders passed via CLI, IPC, or native folder picker."""
    expanded, skipped = _expand_local_paths(paths, max_files=max_files)
    staged: List[tuple[str, Path, str]] = []
    for p in expanded:
        orig_name = p.name
        ext = get_extension(orig_name)
        file_id = uuid.uuid4().hex[:12]
        safe_name = sanitize_filename(orig_name, f"file.{ext}")
        dest = UPLOAD_DIR / f"{file_id}_{safe_name}"
        try:
            shutil.copy2(p, dest)
            staged.append((file_id, dest, orig_name))
        except OSError:
            skipped += 1

    results: List[UploadedFileInfo] = []
    for fid, dest, orig_name in staged:
        stored = _process_single_upload(fid, dest, orig_name)
        with _STORE_LOCK:
            _UPLOADS[stored.info.id] = stored
        results.append(stored.info)
    return results, skipped


def ingest_local_paths(paths: List[Path]) -> List[UploadedFileInfo]:
    """Ingest local files/folders passed via CLI args / drag-onto-exe / right-click context menu."""
    results, _ = ingest_local_paths_with_stats(paths)
    return results


@app.post("/api/internal/ingest")
async def internal_ipc_ingest(
    req: InternalIngestRequest,
    x_copyshift_token: Optional[str] = Header(default=None, alias="X-CopyShift-Token"),
) -> JSONResponse:
    """Authenticated localhost endpoint used by secondary CopyShift launches (Single-Instance IPC)."""
    if not _IPC_TOKEN or not x_copyshift_token or not hmac.compare_digest(x_copyshift_token, _IPC_TOKEN):
        raise HTTPException(status_code=403, detail="Недействительный IPC-токен.")

    added: List[UploadedFileInfo] = []
    skipped = 0
    if req.paths:
        loop = asyncio.get_running_loop()
        added, skipped = await loop.run_in_executor(
            _THUMB_POOL,
            ingest_local_paths_with_stats,
            [Path(p) for p in req.paths],
        )
        if added:
            broadcast_app_event(
                "files_added",
                {
                    "files": [f.model_dump() for f in added],
                    "skipped": skipped,
                },
            )

    if req.focus and _FOCUS_WINDOW_CB:
        threading.Thread(target=_FOCUS_WINDOW_CB, name="copyshift-focus", daemon=True).start()

    return JSONResponse({"ok": True, "added": len(added), "skipped": skipped})


def _describe_options_summary(opts: ConversionOptions) -> str:
    parts = [opts.target_format.upper()]
    if opts.sheet_layout == "passport_a4":
        parts.append("Паспорт A4")
    elif opts.sheet_layout == "grid_2x2_a4":
        parts.append("4 на A4")
    elif opts.sheet_layout == "grid_2x3_a4":
        parts.append("6 на A4")
    elif opts.merge_to_single_pdf and opts.target_format.lower() == "pdf":
        parts.append("Общий PDF")
    parts.append(f"{opts.dpi} DPI")
    if opts.color_mode == "bw_scan":
        parts.append("Ч/Б скан")
    elif opts.color_mode == "grayscale":
        parts.append("Оттенки серого")
    if opts.pdf_compress != "none" and opts.target_format.lower() == "pdf":
        comp_map = {"light": "Сжатие лёгкое", "medium": "Сжатие среднее", "strong": "Сжатие сильное"}
        parts.append(comp_map.get(opts.pdf_compress, opts.pdf_compress))
    return " · ".join(parts)


@app.post("/api/presets")
async def create_custom_preset(req: CustomPresetCreate) -> JSONResponse:
    name = req.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="Введите название сценария.")
    desc = req.description.strip() or _describe_options_summary(req.settings)
    preset_id = f"custom_{uuid.uuid4().hex[:8]}"
    try:
        created = add_custom_preset(
            {
                "id": preset_id,
                "name": name,
                "description": desc,
                "icon": req.icon or "custom",
                "settings": req.settings.model_dump(),
            }
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return JSONResponse({"ok": True, "preset": created, "presets": get_all_presets()})


@app.delete("/api/presets/{preset_id}")
async def remove_custom_preset(preset_id: str) -> JSONResponse:
    if not preset_id.startswith("custom_"):
        raise HTTPException(status_code=400, detail="Встроенные сценарии нельзя удалить.")
    removed = delete_custom_preset(preset_id)
    if not removed:
        raise HTTPException(status_code=404, detail="Сценарий не найден.")
    return JSONResponse({"ok": True, "presets": get_all_presets()})


@app.get("/api/history", response_model=List[HistoryEntry])
async def get_shift_history() -> List[HistoryEntry]:
    return list_history()


@app.delete("/api/history/{job_id}")
async def remove_shift_history_item(job_id: str) -> JSONResponse:
    removed = delete_history_entry(job_id)
    broadcast_app_event("history_updated", {"deleted": job_id})
    return JSONResponse({"ok": True, "deleted": removed})


@app.delete("/api/history")
async def clear_shift_history() -> JSONResponse:
    cleared = clear_history()
    broadcast_app_event("history_updated", {"cleared": cleared})
    return JSONResponse({"ok": True, "cleared": cleared})


@app.get("/api/watch", response_model=WatchFolderStatus)
async def get_watch_status() -> WatchFolderStatus:
    return watch_service.get_status()


@app.post("/api/watch", response_model=WatchFolderStatus)
async def update_watch_folder(req: WatchFolderUpdateRequest) -> WatchFolderStatus:
    try:
        return watch_service.configure(
            enabled=req.enabled,
            watch_dir=req.watch_dir,
            preset_id=req.preset_id,
            preset_name=req.preset_name,
            options=req.options,
            auto_start=req.auto_start,
            recursive=req.recursive,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/watch/open-folder")
async def open_watch_folder() -> JSONResponse:
    status = watch_service.get_status()
    if not status.watch_dir:
        raise HTTPException(status_code=404, detail="Папка-автомат не выбрана.")
    p = Path(status.watch_dir)
    if not p.is_dir():
        raise HTTPException(status_code=404, detail="Выбранная папка не найдена.")
    if os.name == "nt":
        os.startfile(str(p))  # type: ignore[attr-defined]
    return JSONResponse({"ok": True, "path": str(p)})


@app.get("/api/updates/status", response_model=UpdateStatus)
async def get_update_status() -> UpdateStatus:
    return update_service.get_status()


@app.post("/api/updates/check", response_model=UpdateStatus)
async def check_for_updates() -> UpdateStatus:
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(_THUMB_POOL, update_service.check_for_updates, False)


@app.post("/api/updates/prefs", response_model=UpdateStatus)
async def set_update_preferences(req: UpdatePrefsRequest) -> UpdateStatus:
    return update_service.set_check_on_start(req.check_on_start)


@app.post("/api/updates/install", response_model=UpdateStatus)
async def install_update() -> UpdateStatus:
    try:
        return update_service.start_download_and_install()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# ---------- ID Photo Studio & Local ONNX AI Background Removal ----------


def _broadcast_ai_progress(status_dict: Dict[str, Any]) -> None:
    broadcast_app_event("ai_model_event", status_dict)


@app.get("/api/ai/bg/status")
async def ai_bg_status() -> JSONResponse:
    return JSONResponse(get_ai_bg_status())


@app.post("/api/ai/bg/download")
async def ai_bg_download(req: AiModelDownloadRequest) -> JSONResponse:
    loop = asyncio.get_running_loop()
    try:
        await loop.run_in_executor(_THUMB_POOL, download_bg_model, req.model_id, _broadcast_ai_progress)
        return JSONResponse(get_ai_bg_status())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


def _build_editor_image_jpeg(src_path: Path, dest_path: Path, max_side: int = 1600) -> Path:
    img = load_image(src_path, dpi=200)
    rgb = flatten_to_rgb(img)
    try:
        rgb.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
        rgb.save(dest_path, format="JPEG", quality=90, optimize=True)
        return dest_path
    finally:
        if rgb is not img:
            rgb.close()
        img.close()


@app.get("/api/files/{file_id}/editor-image")
async def get_editor_image(file_id: str) -> FileResponse:
    """High-res browser-displayable image for ID Photo Studio canvas (handles HEIC/TIFF/EXIF cleanly)."""
    with _STORE_LOCK:
        stored = _UPLOADS.get(file_id)
        if not stored or not stored.path.is_file():
            raise HTTPException(status_code=404, detail="Изображение не найдено.")
        if stored.info.category != "image":
            raise HTTPException(status_code=400, detail="Для фото на документы выберите изображение.")
        existing_editor = stored.editor_path
        src_path = stored.path
        ext = stored.info.ext
        orig_name = stored.info.original_name

    if ext in {"jpg", "jpeg", "png", "webp", "gif", "bmp"}:
        media_type, _ = mimetypes.guess_type(orig_name)
        return FileResponse(src_path, media_type=media_type or "image/jpeg")

    if existing_editor and existing_editor.is_file():
        return FileResponse(existing_editor, media_type="image/jpeg")

    dest = UPLOAD_DIR / f"{file_id}_editor.jpg"
    loop = asyncio.get_running_loop()
    await loop.run_in_executor(_THUMB_POOL, _build_editor_image_jpeg, src_path, dest)
    with _STORE_LOCK:
        if file_id in _UPLOADS:
            _UPLOADS[file_id].editor_path = dest
    return FileResponse(dest, media_type="image/jpeg")


@app.get("/api/files/{file_id}/nobg-preview")
async def get_nobg_preview(file_id: str) -> FileResponse:
    with _STORE_LOCK:
        stored = _UPLOADS.get(file_id)
        nobg = stored.nobg_path if stored else None
    if not nobg or not nobg.is_file():
        raise HTTPException(status_code=404, detail="Вырезанный портрет не найден.")
    return FileResponse(
        nobg,
        media_type="image/png",
        headers={"Cache-Control": "no-store"},
    )


def _run_nobg_for_file(src_path: Path, out_png: Path, model_id: str) -> int:
    t0 = time.perf_counter()
    img = load_image(src_path, dpi=300)
    try:
        rgba = remove_background_to_rgba(img, model_id=model_id, on_progress=_broadcast_ai_progress)
        try:
            rgba.save(out_png, format="PNG", optimize=True, compress_level=4)
        finally:
            rgba.close()
    finally:
        img.close()
    return int((time.perf_counter() - t0) * 1000)


@app.post("/api/id-photo/remove-bg")
async def id_photo_remove_bg(req: AiBgRemoveRequest) -> JSONResponse:
    with _STORE_LOCK:
        stored = _UPLOADS.get(req.file_id)
        if not stored or not stored.path.is_file():
            raise HTTPException(status_code=404, detail="Файл не найден в очереди.")
        if stored.info.category != "image":
            raise HTTPException(status_code=400, detail="Удаление фона работает только для изображений.")
        if stored.nobg_path and stored.nobg_path.is_file() and stored.nobg_model_id == req.model_id:
            return JSONResponse(
                {
                    "ok": True,
                    "file_id": req.file_id,
                    "model_id": req.model_id,
                    "cached": True,
                    "duration_ms": 0,
                    "preview_url": f"/api/files/{quote(req.file_id, safe='')}/nobg-preview?m={req.model_id}&t={int(time.time() * 1000)}",
                    "ai_bg": get_ai_bg_status(),
                }
            )
        stored.active_jobs += 1
        src_path = stored.path
        old_nobg = stored.nobg_path

    out_png = UPLOAD_DIR / f"{req.file_id}_nobg_{req.model_id}.png"
    loop = asyncio.get_running_loop()
    try:
        ms = await loop.run_in_executor(_THUMB_POOL, _run_nobg_for_file, src_path, out_png, req.model_id)
        with _STORE_LOCK:
            stored.nobg_path = out_png
            stored.nobg_model_id = req.model_id
        if old_nobg and old_nobg != out_png and old_nobg.is_file():
            try:
                old_nobg.unlink()
            except OSError:
                pass
        return JSONResponse(
            {
                "ok": True,
                "file_id": req.file_id,
                "model_id": req.model_id,
                "cached": False,
                "duration_ms": ms,
                "preview_url": f"/api/files/{quote(req.file_id, safe='')}/nobg-preview?m={req.model_id}&t={int(time.time() * 1000)}",
                "ai_bg": get_ai_bg_status(),
            }
        )
    except ValueError as exc:
        out_png.unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        out_png.unlink(missing_ok=True)
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    finally:
        should_unlink = False
        with _STORE_LOCK:
            stored.active_jobs = max(0, stored.active_jobs - 1)
            if stored.pending_delete and stored.active_jobs == 0:
                should_unlink = True
        if should_unlink:
            _unlink_stored_files(stored)


@app.post("/api/id-photo/generate", response_model=IdPhotoGenerateResponse)
async def generate_id_photo(req: IdPhotoGenerateRequest) -> IdPhotoGenerateResponse:
    with _STORE_LOCK:
        stored = _UPLOADS.get(req.file_id)
        if not stored or not stored.path.is_file():
            raise HTTPException(status_code=404, detail="Фото не найдено в очереди.")
        if stored.info.category != "image":
            raise HTTPException(status_code=400, detail="Для фото на документы выберите изображение.")
        stored.active_jobs += 1
        src_path = stored.path
        orig_name = stored.info.original_name
        orig_size = stored.info.size_bytes
        nobg_cache = (
            stored.nobg_path
            if (req.bg_replace and stored.nobg_path and stored.nobg_path.is_file() and stored.nobg_model_id == req.bg_model_id)
            else None
        )

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    job_id = f"idphoto_{stamp}_{uuid.uuid4().hex[:5]}"
    job_out_dir = get_output_dir() / job_id
    t0 = time.perf_counter()

    loop = asyncio.get_running_loop()
    try:
        artifacts, zip_url, layout = await loop.run_in_executor(
            _THUMB_POOL,
            generate_id_photo_bundle,
            src_path,
            orig_name,
            job_out_dir,
            job_id,
            req,
            nobg_cache,
        )
    except ValueError as exc:
        shutil.rmtree(job_out_dir, ignore_errors=True)
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        shutil.rmtree(job_out_dir, ignore_errors=True)
        raise HTTPException(status_code=500, detail=f"Ошибка сборки листа: {exc}") from exc
    finally:
        should_unlink = False
        with _STORE_LOCK:
            stored.active_jobs = max(0, stored.active_jobs - 1)
            if stored.pending_delete and stored.active_jobs == 0:
                should_unlink = True
        if should_unlink:
            _unlink_stored_files(stored)

    duration_ms = int((time.perf_counter() - t0) * 1000)
    preset = get_id_photo_preset(req.preset_id)
    sheet_label = "10×15 см" if req.sheet_size == "10x15" else "A4"
    bg_tag = " · ИИ-фон" if req.bg_replace else ""
    preset_label = f"Фото {preset['name']} · {req.count} шт. ({sheet_label}){bg_tag}"
    sheet_summary = (
        f"Лист {int(layout.sheet_w_mm)}×{int(layout.sheet_h_mm)} мм · сетка {layout.cols}×{layout.rows} · "
        f"{req.dpi} DPI"
    )
    primary = artifacts[0]
    total_out_bytes = sum(a.size_bytes for a in artifacts)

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
                file_id=req.file_id,
                original_name=orig_name,
                status="done",
                target_format=primary.ext,
                original_size=orig_size,
                output_size=total_out_bytes,
                duration_ms=duration_ms,
                engine="ID Photo Studio" + (" + ONNX" if req.bg_replace else ""),
                outputs=artifacts,
            )
        ],
    )

    with _STORE_LOCK:
        _JOBS[job_id] = job
        if len(_JOBS) > MAX_JOBS_HISTORY:
            for old_id in list(_JOBS.keys())[:-MAX_JOBS_HISTORY]:
                if _JOBS[old_id].status in ("done", "error"):
                    _JOBS.pop(old_id, None)
                    _JOB_EVENTS.pop(old_id, None)

    entry = record_job_history(job, source="manual", preset_label=preset_label)
    if entry is not None:
        broadcast_app_event("history_updated", {"entry": entry.model_dump()})

    return IdPhotoGenerateResponse(
        job_id=job_id,
        title=primary.name,
        preset_label=preset_label,
        sheet_summary=sheet_summary,
        duration_ms=duration_ms,
        output_dir=str(job_out_dir),
        primary=primary,
        outputs=artifacts,
        zip_url=zip_url,
    )


@app.get("/api/files", response_model=List[UploadedFileInfo])
async def list_uploaded_files() -> List[UploadedFileInfo]:
    with _STORE_LOCK:
        return [item.info for item in _UPLOADS.values() if item.path.is_file()]


@app.post("/api/upload")
async def upload_files(files: List[UploadFile] = File(...)) -> JSONResponse:
    if not files:
        raise HTTPException(status_code=400, detail="Файлы не выбраны.")

    staged: List[tuple[str, Path, str]] = []
    skipped: List[str] = []
    try:
        for up in files:
            orig_name = Path(up.filename or "file").name
            ext = get_extension(orig_name)
            try:
                if ext not in ALL_INPUTS:
                    skipped.append(orig_name)
                    continue
                file_id = uuid.uuid4().hex[:12]
                safe_name = sanitize_filename(orig_name, f"upload.{ext}")
                dest = UPLOAD_DIR / f"{file_id}_{safe_name}"
                with dest.open("wb") as out_f:
                    while True:
                        chunk = await up.read(1024 * 1024)
                        if not chunk:
                            break
                        out_f.write(chunk)
                if dest.stat().st_size == 0:
                    dest.unlink(missing_ok=True)
                    skipped.append(f"{orig_name} (пустой файл)")
                    continue
                staged.append((file_id, dest, orig_name))
            finally:
                await up.close()
    except Exception:
        for _, p, _ in staged:
            p.unlink(missing_ok=True)
        raise

    if not staged:
        bad_list = ", ".join(skipped[:3])
        raise HTTPException(
            status_code=400,
            detail=f"Неподдерживаемый или пустой файл: {bad_list or 'неизвестный формат'}.",
        )

    loop = asyncio.get_running_loop()
    tasks = [
        loop.run_in_executor(_THUMB_POOL, _process_single_upload, fid, dest, orig)
        for fid, dest, orig in staged
    ]
    processed: List[StoredUpload] = await asyncio.gather(*tasks)

    with _STORE_LOCK:
        for item in processed:
            _UPLOADS[item.info.id] = item

    return JSONResponse(
        {
            "uploaded": [item.info.model_dump() for item in processed],
            "skipped": skipped,
        }
    )


@app.get("/api/files/{file_id}/thumbnail")
async def get_thumbnail(file_id: str) -> FileResponse:
    with _STORE_LOCK:
        stored = _UPLOADS.get(file_id)
    if not stored or not stored.thumb_path or not stored.thumb_path.is_file():
        raise HTTPException(status_code=404, detail="Миниатюра не найдена.")
    return FileResponse(stored.thumb_path, media_type="image/jpeg")


@app.get("/api/files/{file_id}/preview")
async def get_upload_preview(file_id: str) -> FileResponse:
    with _STORE_LOCK:
        stored = _UPLOADS.get(file_id)
    if not stored or not stored.path.is_file():
        raise HTTPException(status_code=404, detail="Файл не найден.")
    # For HEIC/TIFF/SVG that browsers may not display natively, return a high-res JPEG preview if thumbnail exists
    if stored.info.ext in {"heic", "heif", "tif", "tiff"} and stored.thumb_path and stored.thumb_path.is_file():
        return FileResponse(stored.thumb_path, media_type="image/jpeg")
    media_type, _ = mimetypes.guess_type(stored.info.original_name)
    return FileResponse(
        stored.path,
        media_type=media_type or "application/octet-stream",
        headers={"Content-Disposition": _content_disposition(stored.info.original_name, inline=True)},
    )


@app.delete("/api/files/{file_id}")
async def delete_uploaded_file(file_id: str) -> JSONResponse:
    to_unlink: Optional[StoredUpload] = None
    with _STORE_LOCK:
        stored = _UPLOADS.pop(file_id, None)
        if stored:
            if stored.active_jobs > 0:
                stored.pending_delete = True
            else:
                to_unlink = stored
    if to_unlink:
        _unlink_stored_files(to_unlink)
    return JSONResponse({"ok": True})


@app.delete("/api/files")
async def clear_uploads() -> JSONResponse:
    to_unlink: List[StoredUpload] = []
    with _STORE_LOCK:
        items = list(_UPLOADS.values())
        _UPLOADS.clear()
        for stored in items:
            if stored.active_jobs > 0:
                stored.pending_delete = True
            else:
                to_unlink.append(stored)
    for stored in to_unlink:
        _unlink_stored_files(stored)
    return JSONResponse({"ok": True})


@app.post("/api/convert", response_model=JobStatus)
async def start_conversion(req: ConvertBatchRequest) -> JobStatus:
    if not req.file_ids:
        raise HTTPException(status_code=400, detail="Добавьте хотя бы один файл для конвертации.")

    files_map: List[tuple[str, Path, str]] = []
    pinned_uploads: List[StoredUpload] = []
    with _STORE_LOCK:
        for fid in req.file_ids:
            stored = _UPLOADS.get(fid)
            if not stored or not stored.path.is_file():
                raise HTTPException(status_code=404, detail=f"Файл {fid} не найден в очереди.")
            files_map.append((fid, stored.path, stored.info.original_name))
            pinned_uploads.append(stored)
        # Pin all referenced files so clearing the UI queue mid-job cannot delete files in use
        for stored in pinned_uploads:
            stored.active_jobs += 1

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    job_id = f"{stamp}_{uuid.uuid4().hex[:6]}"
    job = JobStatus(
        job_id=job_id,
        status="queued",
        total_files=len(files_map),
        merged_mode=bool(
            (req.options.merge_to_single_pdf or req.options.sheet_layout != "single")
            and req.options.target_format.lower() == "pdf"
        ),
    )

    with _STORE_LOCK:
        _JOBS[job_id] = job
        _JOB_EVENTS[job_id] = []
        # Bound in-memory job history so RAM stays flat over an all-day copy-center shift
        if len(_JOBS) > MAX_JOBS_HISTORY:
            for old_id in list(_JOBS.keys())[:-MAX_JOBS_HISTORY]:
                if _JOBS[old_id].status in ("done", "error"):
                    _JOBS.pop(old_id, None)
                    _JOB_EVENTS.pop(old_id, None)

    def _worker() -> None:
        released = False

        def _release_pinned() -> None:
            nonlocal released
            if released:
                return
            released = True
            deferred_clean: List[StoredUpload] = []
            with _STORE_LOCK:
                for stored in pinned_uploads:
                    stored.active_jobs = max(0, stored.active_jobs - 1)
                    if stored.pending_delete and stored.active_jobs == 0:
                        deferred_clean.append(stored)
            for stored in deferred_clean:
                _unlink_stored_files(stored)

        def _before_finish(done_job: JobStatus) -> None:
            # Release pinned upload refs & persist shift history BEFORE status flips to "done"
            _release_pinned()
            if done_job.completed_files > 0:
                label = req.preset_label.strip() or _describe_options_summary(req.options)
                entry = record_job_history(done_job, source="manual", preset_label=label)
                if entry is not None:
                    broadcast_app_event("history_updated", {"entry": entry.model_dump()})

        try:
            run_batch_job(
                job=job,
                files_map=files_map,
                options=req.options,
                overrides=req.overrides,
                on_update=_notify_job_subscribers,
                on_before_finish=_before_finish,
            )
        except Exception as exc:
            _release_pinned()
            job.status = "error"
            job.error = str(exc)
            _notify_job_subscribers(job)
        finally:
            _release_pinned()

    t = threading.Thread(target=_worker, name=f"job-{job_id}", daemon=True)
    t.start()
    return job


@app.get("/api/jobs/{job_id}", response_model=JobStatus)
async def get_job_status(job_id: str) -> JobStatus:
    with _STORE_LOCK:
        job = _JOBS.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Задача не найдена.")
    return job


@app.get("/api/jobs/{job_id}/events")
async def stream_job_events(job_id: str) -> StreamingResponse:
    with _STORE_LOCK:
        job = _JOBS.get(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Задача не найдена.")
        q: asyncio.Queue = asyncio.Queue(maxsize=64)
        _JOB_EVENTS.setdefault(job_id, []).append(q)
        initial_payload = job.model_dump_json()
        already_done = job.status in ("done", "error")

    async def _gen():
        try:
            yield f"data: {initial_payload}\n\n"
            if already_done:
                return
            while True:
                try:
                    data = await asyncio.wait_for(q.get(), timeout=20.0)
                    yield f"data: {data}\n\n"
                    parsed = json.loads(data)
                    if parsed.get("status") in ("done", "error"):
                        break
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
        finally:
            with _STORE_LOCK:
                if job_id in _JOB_EVENTS:
                    if q in _JOB_EVENTS[job_id]:
                        _JOB_EVENTS[job_id].remove(q)
                    cur_job = _JOBS.get(job_id)
                    if not _JOB_EVENTS[job_id] and (cur_job is None or cur_job.status in ("done", "error")):
                        _JOB_EVENTS.pop(job_id, None)

    return StreamingResponse(
        _gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


def _resolve_job_dir(job_id: str) -> Path:
    """Resolve a job's actual output directory across restarts and output_dir changes."""
    with _STORE_LOCK:
        job = _JOBS.get(job_id)
        recorded = job.output_dir if (job and job.output_dir) else ""
    if recorded:
        rec_path = Path(recorded).resolve()
        if rec_path.is_dir():
            return rec_path
    hist_path = get_history_output_dir(job_id)
    if hist_path is not None and hist_path.is_dir():
        return hist_path
    out_root = get_output_dir().resolve()
    job_dir = (out_root / sanitize_filename(job_id, "invalid")).resolve()
    try:
        job_dir.relative_to(out_root)
    except ValueError as exc:
        raise HTTPException(status_code=403, detail="Недопустимая папка.") from exc
    return job_dir


@app.get("/api/jobs/{job_id}/download/{rel_path:path}")
async def download_output(job_id: str, rel_path: str) -> FileResponse:
    job_dir = _resolve_job_dir(job_id)
    file_path = _safe_subpath(job_dir, rel_path)
    media_type, _ = mimetypes.guess_type(file_path.name)
    return FileResponse(
        file_path,
        media_type=media_type or "application/octet-stream",
        headers={"Content-Disposition": _content_disposition(file_path.name, inline=False)},
    )


def _render_pdf_page_jpeg(pdf_path: Path, page_idx: int, dpi: int = 140) -> bytes:
    pymupdf = _get_pymupdf()
    doc = pymupdf.open(str(pdf_path))
    try:
        if page_idx < 0 or page_idx >= len(doc):
            raise HTTPException(status_code=404, detail="Страница PDF не найдена.")
        page = doc[page_idx]
        scale = dpi / 72.0
        pix = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False)
        img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
        del pix
        buf = io.BytesIO()
        try:
            img.save(buf, format="JPEG", quality=86, optimize=True)
            return buf.getvalue()
        finally:
            buf.close()
            img.close()
    finally:
        doc.close()


@app.get("/api/files/{file_id}/pdf-page/{page_idx}")
async def preview_uploaded_pdf_page(file_id: str, page_idx: int) -> Response:
    with _STORE_LOCK:
        stored = _UPLOADS.get(file_id)
    if not stored or not stored.path.is_file() or stored.info.ext != "pdf":
        raise HTTPException(status_code=404, detail="PDF-файл не найден.")
    loop = asyncio.get_running_loop()
    jpg = await loop.run_in_executor(_THUMB_POOL, _render_pdf_page_jpeg, stored.path, page_idx)
    return Response(content=jpg, media_type="image/jpeg")


@app.get("/api/jobs/{job_id}/pdf-info/{rel_path:path}")
async def job_pdf_info(job_id: str, rel_path: str) -> JSONResponse:
    job_dir = _resolve_job_dir(job_id)
    file_path = _safe_subpath(job_dir, rel_path)
    loop = asyncio.get_running_loop()
    pages, _, _ = await loop.run_in_executor(_THUMB_POOL, probe_pdf, file_path)
    return JSONResponse({"pages": pages or 0})


@app.get("/api/jobs/{job_id}/pdf-page/{page_idx}/{rel_path:path}")
async def preview_job_pdf_page(job_id: str, page_idx: int, rel_path: str) -> Response:
    job_dir = _resolve_job_dir(job_id)
    file_path = _safe_subpath(job_dir, rel_path)
    loop = asyncio.get_running_loop()
    jpg = await loop.run_in_executor(_THUMB_POOL, _render_pdf_page_jpeg, file_path, page_idx)
    return Response(content=jpg, media_type="image/jpeg")


@app.get("/api/jobs/{job_id}/preview/{rel_path:path}")
async def preview_output(job_id: str, rel_path: str) -> FileResponse:
    job_dir = _resolve_job_dir(job_id)
    file_path = _safe_subpath(job_dir, rel_path)
    media_type, _ = mimetypes.guess_type(file_path.name)
    return FileResponse(
        file_path,
        media_type=media_type or "application/octet-stream",
        headers={"Content-Disposition": _content_disposition(file_path.name, inline=True)},
    )


@app.post("/api/jobs/{job_id}/open-file/{rel_path:path}")
async def open_output_file(job_id: str, rel_path: str) -> JSONResponse:
    job_dir = _resolve_job_dir(job_id)
    file_path = _safe_subpath(job_dir, rel_path)
    if os.name == "nt":
        os.startfile(str(file_path))  # type: ignore[attr-defined]
    return JSONResponse({"ok": True, "path": str(file_path)})


@app.post("/api/jobs/{job_id}/open-folder")
async def open_job_folder(job_id: str) -> JSONResponse:
    job_dir = _resolve_job_dir(job_id)
    if not job_dir.is_dir():
        raise HTTPException(status_code=404, detail="Папка результатов не найдена.")
    if os.name == "nt":
        os.startfile(str(job_dir))  # type: ignore[attr-defined]
    return JSONResponse({"ok": True, "path": str(job_dir)})


@app.post("/api/open-output-root")
async def open_output_root() -> JSONResponse:
    out_root = get_output_dir().resolve()
    if os.name == "nt":
        os.startfile(str(out_root))  # type: ignore[attr-defined]
    return JSONResponse({"ok": True, "path": str(out_root)})


@app.post("/api/cleanup")
async def cleanup_workspace() -> JSONResponse:
    """Remove old output folders (keeps current uploaded queue intact)."""
    removed = 0
    for child in get_output_dir().iterdir():
        try:
            if child.is_dir():
                shutil.rmtree(child)
                removed += 1
            elif child.is_file():
                child.unlink()
                removed += 1
        except OSError:
            pass
    broadcast_app_event("history_updated", {"cleaned": removed})
    return JSONResponse({"ok": True, "removed": removed})
