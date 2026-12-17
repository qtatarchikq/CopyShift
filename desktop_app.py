"""CopyShift v2.0 Native Windows Desktop Application (Pure PySide6 / Qt 6, zero HTML/WebView)."""
from __future__ import annotations

import ctypes
import json
import multiprocessing
import os
import shutil
import sys
import threading
import traceback
from pathlib import Path
from typing import List, Optional

# Guard against None stdio in PyInstaller --noconsole / --windowed builds
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w", encoding="utf-8")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w", encoding="utf-8")
os.environ.setdefault("NO_PROXY", "127.0.0.1,localhost")

_STARTUP_UPDATE_CHECK_DELAY_SECONDS = 4.0
_POST_UPDATE_INSTANCE_WAIT_SECONDS = 5.0
_POST_UPDATE_INSTANCE_POLL_SECONDS = 0.15

from app.config import IS_FROZEN, WORK_DIR, get_output_dir
from app.converters.ai_models import get_ai_models_status, is_onnx_available
from app.converters.capabilities import detect_capabilities
from app.converters.id_photo import ID_PHOTO_PRESETS
from app.ipc import (
    LocalIPCListener,
    SingleInstanceGuard,
    forward_to_running_instance,
    generate_ipc_token,
)
from app.logging_setup import get_logger, init_logging, install_qt_message_handler, shutdown_logging
from app.meta import (
    APP_AUTHOR,
    APP_COPYRIGHT,
    APP_NAME,
    APP_USER_MODEL_ID,
    APP_VERSION,
)
from app.services import CopyShiftCore, run_startup_housekeeping, sweep_stale_temp
from app.usage_stats import flush_usage_stats, init_usage_stats


def _cleanup_temp() -> None:
    if IS_FROZEN and WORK_DIR.is_dir():
        shutil.rmtree(WORK_DIR, ignore_errors=True)


def _warm_engines_async() -> None:
    """Quietly clean runtime leftovers and preload PDF/HEIC engines after the native UI is shown."""
    log = get_logger("startup")
    try:
        hk = run_startup_housekeeping()
        if hk.get("total_freed_bytes", 0) > 0:
            log.info(
                "Startup housekeeping freed %d bytes (updates=%d, models=%d, temp_dirs=%d)",
                hk["total_freed_bytes"],
                hk["updates_removed"],
                hk["models_removed"],
                hk["temp_dirs_removed"],
            )
    except Exception as exc:
        log.warning("Startup housekeeping failed: %s", exc)
    try:
        from app.converters.capabilities import detect_capabilities, ensure_heif_registered
        from app.converters.pdf_tools import _get_pymupdf

        detect_capabilities()
        ensure_heif_registered()
        _get_pymupdf()
    except Exception as exc:
        log.warning("Engine warmup failed: %s", exc)


def _log_crash(exc: BaseException) -> None:
    try:
        log_dir = Path(os.environ.get("APPDATA") or Path.home()) / "CopyShift"
        log_dir.mkdir(parents=True, exist_ok=True)
        (log_dir / "last_error.log").write_text(
            "".join(traceback.format_exception(type(exc), exc, exc.__traceback__)),
            encoding="utf-8",
        )
    except Exception:
        pass


def _collect_cli_paths() -> List[Path]:
    found: List[Path] = []
    for arg in sys.argv[1:]:
        if arg.startswith("-"):
            continue
        try:
            p = Path(arg).expanduser().resolve()
            if p.is_file() or p.is_dir():
                found.append(p)
        except OSError:
            continue
    return found


def _run_smoke_test() -> None:
    """Verify native PySide6 window creation, converters, ONNX runtime & metadata without showing a window."""
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    os.environ["COPYSHIFT_DISABLE_AUTO_UPDATE"] = "1"

    from PySide6.QtWidgets import QApplication

    from app.ui.main_window import CopyShiftMainWindow

    sweep_stale_temp()
    caps = detect_capabilities()
    core = CopyShiftCore()
    qt_app = QApplication.instance() or QApplication(["CopyShift", "--smoke-test"])
    win = CopyShiftMainWindow(core)
    for page_id in ("convert", "id_photo", "watch", "history", "ai_tools", "print_layouts", "help", "settings"):
        win.navigate_to(page_id)
    qt_app.processEvents()
    win.close()
    core.shutdown()

    ai_st = get_ai_models_status()
    payload = {
        "app": {
            "name": APP_NAME,
            "version": APP_VERSION,
            "author": APP_AUTHOR,
            "copyright": APP_COPYRIGHT,
            "ui": "PySide6",
        },
        "capabilities": {
            "heif": caps.heif,
            "ms_word": bool(caps.ms_word),
            "ms_excel": bool(caps.ms_excel),
            "libreoffice": bool(caps.libreoffice),
            "onnx_available": is_onnx_available(),
            "ai_models_installed": int(ai_st["installed_count"]),
            "ai_models_total": int(ai_st["total_count"]),
            "id_presets": len(ID_PHOTO_PRESETS),
        },
    }
    smoke_out = Path(os.environ.get("COPYSHIFT_SMOKE_OUT") or (get_output_dir() / ".smoke_ok.json"))
    smoke_out.parent.mkdir(parents=True, exist_ok=True)
    smoke_out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    _cleanup_temp()


def main() -> None:
    multiprocessing.freeze_support()

    # Give CopyShift its own Windows Taskbar identity & register with Windows Restart Manager
    if os.name == "nt":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_USER_MODEL_ID)
        except Exception:
            pass
        if "--smoke-test" not in sys.argv:
            try:
                ctypes.windll.kernel32.RegisterApplicationRestart("--after-update", 0)
            except Exception:
                pass

    if "--smoke-test" in sys.argv:
        _run_smoke_test()
        return

    allow_multi = "--new-instance" in sys.argv
    after_update = "--after-update" in sys.argv
    cli_paths = _collect_cli_paths()

    instance_guard: Optional[SingleInstanceGuard] = None
    if not allow_multi:
        instance_guard = SingleInstanceGuard()
        acquired = instance_guard.acquire()
        if not acquired and after_update:
            # Wait briefly for the previous CopyShift instance to finish exiting after self-update
            import time as _time
            deadline = _time.monotonic() + _POST_UPDATE_INSTANCE_WAIT_SECONDS
            while _time.monotonic() < deadline:
                _time.sleep(_POST_UPDATE_INSTANCE_POLL_SECONDS)
                if instance_guard.acquire():
                    acquired = True
                    break
        if not acquired:
            if forward_to_running_instance(cli_paths, focus=True):
                return
            instance_guard = None

    ipc_listener: Optional[LocalIPCListener] = None
    core: Optional[CopyShiftCore] = None
    release_lock = threading.Lock()
    released_state = {"done": False}

    def _release_single_instance_now() -> None:
        nonlocal ipc_listener, instance_guard
        with release_lock:
            if released_state["done"]:
                return
            released_state["done"] = True
            listener_ref = ipc_listener
            guard_ref = instance_guard
        if listener_ref is not None:
            listener_ref.stop()
        if guard_ref is not None:
            guard_ref.release()

    try:
        sweep_stale_temp()
        init_logging(enable_faulthandler=True, install_hooks=True)
        init_usage_stats()

        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QApplication

        from app.ui.main_window import CopyShiftMainWindow

        install_qt_message_handler()

        QApplication.setHighDpiScaleFactorRoundingPolicy(
            Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
        )
        qt_app = QApplication(sys.argv)
        qt_app.setApplicationName(APP_NAME)
        qt_app.setApplicationVersion(APP_VERSION)
        qt_app.setOrganizationName(APP_AUTHOR)

        core = CopyShiftCore()
        window = CopyShiftMainWindow(core)

        def _safe_emit_ipc(paths: List[Path], focus: bool) -> None:
            try:
                window.ipc_ingest_received.emit(paths, focus)
            except RuntimeError:
                pass

        def _safe_emit_watch(st, ent) -> None:
            try:
                window.watch_event_received.emit(st, ent)
            except RuntimeError:
                pass

        def _safe_emit_update(st) -> None:
            try:
                window.update_event_received.emit(st)
            except RuntimeError:
                pass

        def _safe_emit_exit() -> None:
            try:
                window.exit_requested.emit()
            except RuntimeError:
                pass

        # Wire background services cleanly into Qt main thread via thread-safe Signals
        core.watch_service.set_callback(_safe_emit_watch)
        core.update_service.set_callbacks(
            on_status_change=_safe_emit_update,
            on_prepare_exit=_release_single_instance_now,
            on_request_exit=_safe_emit_exit,
        )

        if instance_guard is not None:
            ipc_token = generate_ipc_token()
            ipc_listener = LocalIPCListener(
                token=ipc_token,
                on_ingest=_safe_emit_ipc,
            )
            ipc_port = ipc_listener.start()
            instance_guard.publish(ipc_port, ipc_token)

        core.watch_service.start_if_auto_enabled()
        if not os.environ.get("COPYSHIFT_DISABLE_AUTO_UPDATE"):
            core.update_service.check_in_background_if_enabled(delay_sec=_STARTUP_UPDATE_CHECK_DELAY_SECONDS)

        threading.Thread(target=_warm_engines_async, name="copyshift-warmup", daemon=True).start()

        window.show()
        if after_update:
            window.show_toast(f"CopyShift успешно обновлён до v{APP_VERSION}!", "success")
        if cli_paths:
            window.ipc_ingest_received.emit(cli_paths, True)

        qt_app.exec()
    finally:
        _release_single_instance_now()
        if core is not None:
            core.shutdown()
        _cleanup_temp()
        flush_usage_stats(force=True)
        shutdown_logging()


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        _log_crash(exc)
        raise
