"""CopyShift Native Windows Desktop Application (.exe entry point)."""
from __future__ import annotations

import ctypes
import multiprocessing
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path
from typing import Any, Dict, List, Optional

# Guard against None stdio in PyInstaller --noconsole / --windowed builds
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w", encoding="utf-8")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w", encoding="utf-8")
os.environ.setdefault("NO_PROXY", "127.0.0.1,localhost")

import uvicorn

from app.config import ASSETS_DIR, IS_FROZEN, WORK_DIR, get_output_dir, set_output_dir
from app.converters.capabilities import detect_capabilities
from app.ipc import SingleInstanceGuard, forward_to_running_instance, generate_ipc_token
from app.main import app, configure_ipc, ingest_local_paths, ingest_local_paths_with_stats, update_service, watch_service
from app.meta import APP_TITLE, APP_USER_MODEL_ID
from app.watcher import validate_watch_directory


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _wait_for_server(host: str, port: int, timeout: float = 12.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with socket.create_connection((host, port), timeout=0.25):
                return True
        except OSError:
            time.sleep(0.05)
    return False


class DesktopBridge:
    """Native Windows dialogs & shell bridge exposed to JS via window.pywebview.api."""

    def __init__(self) -> None:
        self._window: Any = None

    def attach_window(self, window: Any) -> None:
        self._window = window

    def _resolve_job_file(self, job_id: str, rel_path: str) -> Optional[Path]:
        from app.main import _resolve_job_dir

        job_dir = _resolve_job_dir(job_id).resolve()
        try:
            candidate = (job_dir / rel_path).resolve()
            candidate.relative_to(job_dir)
        except ValueError:
            return None
        return candidate if candidate.is_file() else None

    def save_file_as(self, job_id: str, rel_path: str, suggested_name: str = "") -> Dict[str, Any]:
        """Open native Windows Save As dialog and copy the converted file directly there (e.g. USB drive)."""
        import webview

        if self._window is None:
            return {"ok": False, "error": "Окно приложения ещё не готово."}

        src = self._resolve_job_file(job_id, rel_path)
        if not src:
            return {"ok": False, "error": "Файл не найден."}

        filename = suggested_name or src.name
        ext = src.suffix.lower().lstrip(".")
        file_types = (
            f"Файл .{ext.upper()} (*.{ext})",
            "Все файлы (*.*)",
        ) if ext else ("Все файлы (*.*)",)

        dialog_type = getattr(webview, "FileDialog", None)
        save_mode = dialog_type.SAVE if dialog_type else webview.SAVE_DIALOG

        chosen = self._window.create_file_dialog(
            save_mode,
            directory=str(get_output_dir()),
            save_filename=filename,
            file_types=file_types,
        )
        if not chosen:
            return {"ok": False, "cancelled": True}

        dest_raw = chosen[0] if isinstance(chosen, (list, tuple)) else chosen
        dest = Path(str(dest_raw))
        if ext and dest.suffix.lower().lstrip(".") != ext:
            dest = dest.with_suffix(f".{ext}")

        try:
            if src.resolve() != dest.resolve():
                shutil.copy2(src, dest)
        except OSError:
            return {
                "ok": False,
                "error": "Не удалось сохранить файл — проверьте права доступа или место на диске/флешке.",
            }
        return {"ok": True, "path": str(dest), "name": dest.name}

    def choose_output_folder(self) -> Dict[str, Any]:
        """Open native Windows folder picker to change permanent output directory."""
        import webview

        if self._window is None:
            return {"ok": False, "error": "Окно приложения ещё не готово."}

        dialog_type = getattr(webview, "FileDialog", None)
        folder_mode = dialog_type.FOLDER if dialog_type else webview.FOLDER_DIALOG

        chosen = self._window.create_file_dialog(
            folder_mode,
            directory=str(get_output_dir()),
        )
        if not chosen:
            return {"ok": False, "cancelled": True}

        selected = chosen[0] if isinstance(chosen, (list, tuple)) else chosen
        try:
            new_dir = set_output_dir(selected)
        except OSError:
            return {"ok": False, "error": "Нет прав на запись в выбранную папку."}
        watch_paused = watch_service.check_output_dir_conflict(new_dir)
        return {"ok": True, "path": str(new_dir), "watch_paused": watch_paused}

    def choose_input_folder(self) -> Dict[str, Any]:
        """Open native Windows folder picker and ingest all supported files locally (no HTTP upload)."""
        import webview

        if self._window is None:
            return {"ok": False, "error": "Окно приложения ещё не готово."}

        dialog_type = getattr(webview, "FileDialog", None)
        folder_mode = dialog_type.FOLDER if dialog_type else webview.FOLDER_DIALOG

        chosen = self._window.create_file_dialog(folder_mode)
        if not chosen:
            return {"ok": False, "cancelled": True}

        selected = chosen[0] if isinstance(chosen, (list, tuple)) else chosen
        uploaded, skipped = ingest_local_paths_with_stats([Path(selected)])
        return {
            "ok": True,
            "folder": str(selected),
            "uploaded": [u.model_dump() for u in uploaded],
            "skipped": skipped,
        }

    def choose_watch_folder(self) -> Dict[str, Any]:
        """Open native Windows folder picker to select an input Watch Folder."""
        import webview

        if self._window is None:
            return {"ok": False, "error": "Окно приложения ещё не готово."}

        dialog_type = getattr(webview, "FileDialog", None)
        folder_mode = dialog_type.FOLDER if dialog_type else webview.FOLDER_DIALOG

        chosen = self._window.create_file_dialog(folder_mode)
        if not chosen:
            return {"ok": False, "cancelled": True}

        selected = chosen[0] if isinstance(chosen, (list, tuple)) else chosen
        resolved, err = validate_watch_directory(str(selected))
        if err or resolved is None:
            return {"ok": False, "error": err or "Некорректная папка."}
        return {"ok": True, "path": str(resolved)}

    def focus_window(self) -> None:
        """Restore and raise the CopyShift window to foreground when a 2nd launch forwards files."""
        win = self._window
        if win is None:
            return
        try:
            win.restore()
        except Exception:
            pass
        if os.name == "nt":
            try:
                user32 = ctypes.windll.user32
                hwnd = user32.FindWindowW(None, APP_TITLE)
                if hwnd:
                    user32.ShowWindow(hwnd, 9)  # SW_RESTORE
                    user32.SetForegroundWindow(hwnd)
            except Exception:
                pass
        try:
            win.on_top = True
            time.sleep(0.18)
            win.on_top = False
        except Exception:
            pass

    def request_exit(self) -> None:
        """Gracefully close the WebView2 window so the Inno Setup updater can replace binaries cleanly."""
        win = self._window
        if win is None:
            return
        try:
            win.destroy()
        except Exception:
            pass

    def open_file(self, job_id: str, rel_path: str) -> Dict[str, Any]:
        """Open converted file in Windows default viewer (ready for Ctrl+P printing)."""
        src = self._resolve_job_file(job_id, rel_path)
        if not src:
            return {"ok": False, "error": "Файл не найден."}
        if os.name == "nt":
            os.startfile(str(src))  # type: ignore[attr-defined]
        return {"ok": True, "path": str(src)}


def _launch_app_mode_fallback(url: str) -> None:
    """Fallback borderless desktop app window via installed Edge/Chrome if WebView2 fails."""
    caps = detect_capabilities()
    if not caps.chromium:
        import webbrowser
        webbrowser.open(url)
        while True:
            time.sleep(1.0)
    profile_dir = WORK_DIR / "app_window_profile"
    profile_dir.mkdir(parents=True, exist_ok=True)
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    proc = subprocess.Popen(
        [
            caps.chromium,
            f"--app={url}",
            "--window-size=1280,840",
            f"--user-data-dir={profile_dir}",
            "--no-first-run",
            "--no-default-browser-check",
        ],
        creationflags=creationflags,
    )
    proc.wait()


def _cleanup_temp() -> None:
    if IS_FROZEN and WORK_DIR.is_dir():
        shutil.rmtree(WORK_DIR, ignore_errors=True)


def _warm_engines_async() -> None:
    """Quietly preload PDF and HEIC engines after the window is already starting."""
    try:
        from app.converters.capabilities import detect_capabilities, ensure_heif_registered
        from app.converters.pdf_tools import _get_pymupdf

        detect_capabilities()
        ensure_heif_registered()
        _get_pymupdf()
    except Exception:
        pass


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
        p = Path(arg)
        if p.is_file() or p.is_dir():
            found.append(p)
    return found


def main() -> None:
    multiprocessing.freeze_support()

    # Give CopyShift its own Windows Taskbar identity & pinned icon
    if os.name == "nt":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_USER_MODEL_ID)
        except Exception:
            pass

    smoke_mode = "--smoke-test" in sys.argv
    if smoke_mode:
        os.environ["COPYSHIFT_DISABLE_AUTO_UPDATE"] = "1"
    allow_multi = "--new-instance" in sys.argv
    cli_paths = [] if smoke_mode else _collect_cli_paths()

    instance_guard: Optional[SingleInstanceGuard] = None
    if not smoke_mode and not allow_multi:
        instance_guard = SingleInstanceGuard()
        if not instance_guard.acquire():
            if forward_to_running_instance(cli_paths, focus=True):
                return
            # Primary appears stale/unresponsive — fall through and start cleanly
            instance_guard = None

    host = "127.0.0.1"
    port = _find_free_port()
    url = f"http://{host}:{port}/"
    ipc_token = generate_ipc_token()

    config = uvicorn.Config(
        app,
        host=host,
        port=port,
        log_config=None,
        access_log=False,
    )
    server = uvicorn.Server(config)
    server_thread = threading.Thread(target=server.run, name="copyshift-api", daemon=True)
    server_thread.start()

    if smoke_mode:
        if not _wait_for_server(host, port):
            raise RuntimeError("Не удалось запустить локальный движок CopyShift.")
        import urllib.request
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(f"http://{host}:{port}/api/capabilities", timeout=5) as resp:
            body = resp.read().decode("utf-8")
        server.should_exit = True
        server_thread.join(timeout=3.0)
        _cleanup_temp()
        Path(os.environ.get("COPYSHIFT_SMOKE_OUT") or (get_output_dir() / ".smoke_ok.json")).write_text(
            body, encoding="utf-8"
        )
        return

    icon_path = ASSETS_DIR / "copyshift.ico"
    storage_dir = Path(os.environ.get("LOCALAPPDATA") or WORK_DIR) / "CopyShift" / "webview"
    storage_dir.mkdir(parents=True, exist_ok=True)

    try:
        # Import webview/.NET CLR in parallel while Uvicorn is finishing startup!
        import webview

        webview.settings["ALLOW_DOWNLOADS"] = True
        bridge = DesktopBridge()

        if not _wait_for_server(host, port):
            raise RuntimeError("Не удалось запустить локальный движок CopyShift.")

        configure_ipc(ipc_token, on_focus=bridge.focus_window)
        update_service.set_callbacks(on_request_exit=bridge.request_exit)
        if instance_guard is not None:
            instance_guard.publish(port, ipc_token)

        if cli_paths:
            # Lifespan startup sweep is complete; safely ingest CLI files/folders before UI fetches /api/files
            ingest_local_paths(cli_paths)

        window = webview.create_window(
            title=APP_TITLE,
            url=url,
            width=1280,
            height=840,
            min_size=(960, 680),
            resizable=True,
            text_select=True,
            zoomable=True,
            js_api=bridge,
        )
        bridge.attach_window(window)

        threading.Thread(target=_warm_engines_async, name="copyshift-warmup", daemon=True).start()

        webview.start(
            gui="edgechromium",
            private_mode=False,
            storage_path=str(storage_dir),
            icon=str(icon_path) if icon_path.is_file() else None,
        )
    except Exception:
        if _wait_for_server(host, port):
            configure_ipc(ipc_token, on_focus=None)
            if instance_guard is not None:
                instance_guard.publish(port, ipc_token)
            _launch_app_mode_fallback(url)
    finally:
        if instance_guard is not None:
            instance_guard.release()
        server.should_exit = True
        server_thread.join(timeout=2.5)
        _cleanup_temp()


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        _log_crash(exc)
        raise
