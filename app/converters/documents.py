from __future__ import annotations

import contextlib
import csv
import ctypes
import gc
import html as html_lib
import io
import os
import queue
import shutil
import subprocess
import tempfile
import threading
import time
from concurrent.futures import Future
from concurrent.futures import TimeoutError as FutureTimeoutError
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, Iterator, List, Optional, Set, Tuple, cast

import psutil

from app.config import EXCEL_INPUTS, POWERPOINT_INPUTS, TEXT_INPUTS, WORD_INPUTS
from app.converters._constants import XML_ILLEGAL_RE
from app.converters.capabilities import detect_capabilities
from app.converters.pdf_tools import _get_pymupdf, pdf_to_images, pdf_to_pdf
from app.logging_setup import get_logger
from app.models import ConversionOptions

_LOG = get_logger("documents")
_OFFICE_COM_LOCK = threading.Lock()
_OFFICE_COM_TIMEOUT_SEC = 60.0
_NO_WINDOW_FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0

# Minimal output size (bytes) below which a produced PDF is treated as broken
_MIN_CHROMIUM_PDF_BYTES = 200
_MIN_PYMUPDF_PDF_BYTES = 100
_PYMUPDF_STORY_MAX_PAGES = 300
_PYMUPDF_STORY_MARGIN_PT = 36
_HTML_CHROMIUM_TIMEOUT_SEC = 45
_LO_TIMEOUT_SEC = 90
_CSV_SNIFFER_SAMPLE_CHARS = 4096
# COM host teardown and spawned-PID cleanup timings
_COM_STOP_ACK_TIMEOUT_SEC = 4.0
_COM_JOIN_TIMEOUT_SEC = 1.0
_PID_EXIT_GRACE_SEC = 1.0
_PID_EXIT_POLL_SLEEP_SEC = 0.08
_KILL_WAIT_TIMEOUT_SEC = 3.0
_HRESULT_MASK = 0xFFFFFFFF
# MS Office COM SaveAs/ExportFormat IDs
_WD_FORMAT_PDF = 17  # wdFormatPDF (ExportAsFixedFormat ExportFormat)
_WD_FORMAT_DOCX = 16
_WD_FORMAT_TXT = 7
_WD_FORMAT_HTML = 10
_XL_FORMAT_XLSX = 51
_XL_FORMAT_CSV = 62
_PP_FORMAT_PDF = 32  # ppSaveAsPDF
_PP_ALERTS_NONE = 1
_MSO_AUTOMATION_SECURITY_FORCE_DISABLE = 3


def _clean_xml_str(text: str) -> str:
    return XML_ILLEGAL_RE.sub("", text)


# Office COM failures worth one automatic host restart + retry:
#   0x800706BA RPC_E_DISCONNECTED — the Office server was closed or crashed;
#   0x80010108 RPC_E_DISCONNECTED — the COM dispatcher lost its server;
#   0x800706BE RPC_E_SERVERFAULT  — the server faulted while processing the call.
_RETRYABLE_COM_HRESULTS = frozenset({0x800706BA, 0x80010108, 0x800706BE})


def _hresult_of(exc: BaseException) -> Optional[int]:
    """Best-effort Windows HRESULT carried by a COM/OS exception, else None."""
    hresult = getattr(exc, "hresult", None)
    if isinstance(hresult, int):
        return hresult & _HRESULT_MASK
    winerror = getattr(exc, "winerror", None)
    if isinstance(winerror, int):
        return winerror & _HRESULT_MASK
    args = getattr(exc, "args", ())
    if args and isinstance(args[0], int) and not isinstance(args[0], bool):
        return args[0] & _HRESULT_MASK
    return None


def _is_retryable_office_error(exc: BaseException) -> bool:
    """True for COM disconnects/crashes that a fresh Office instance can recover from."""
    return _hresult_of(exc) in _RETRYABLE_COM_HRESULTS


def _format_hresult(exc: BaseException) -> str:
    hresult = _hresult_of(exc)
    return f"0x{hresult:08X}" if hresult is not None else "неизвестен"

PRINT_CSS = """
@page { size: A4; margin: 14mm; }
* { box-sizing: border-box; }
body {
  font-family: "Segoe UI", Arial, "Liberation Sans", sans-serif;
  font-size: 11pt;
  line-height: 1.48;
  color: #111827;
  margin: 0;
  padding: 0;
}
h1, h2, h3, h4 { color: #0f172a; margin-top: 1.1em; margin-bottom: 0.45em; }
p { margin: 0 0 0.65em 0; }
table {
  width: 100%;
  border-collapse: collapse;
  margin: 0.75em 0;
  font-size: 9.5pt;
}
th, td {
  border: 1px solid #cbd5e1;
  padding: 5px 8px;
  text-align: left;
  vertical-align: top;
  word-break: break-word;
}
th { background: #f1f5f9; font-weight: 600; }
pre, code {
  font-family: Consolas, "Cascadia Mono", monospace;
  background: #f8fafc;
  border-radius: 4px;
}
pre {
  padding: 10px 12px;
  white-space: pre-wrap;
  word-break: break-word;
  border: 1px solid #e2e8f0;
}
img { max-width: 100%; height: auto; }
.sheet-title {
  page-break-before: always;
  font-size: 13pt;
  font-weight: 700;
  margin: 0 0 8px 0;
}
.sheet-title:first-child { page-break-before: auto; }
.slide-card {
  border: 1px solid #cbd5e1;
  border-radius: 8px;
  padding: 20px 24px;
  margin-bottom: 18px;
  page-break-inside: avoid;
  background: #ffffff;
}
.slide-num {
  font-size: 9pt;
  color: #64748b;
  margin-bottom: 8px;
  text-transform: uppercase;
  letter-spacing: 0.05em;
}
"""


def _read_text_smart(path: Path) -> str:
    raw = path.read_bytes()
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        try:
            return raw.decode("utf-16")
        except UnicodeDecodeError:
            pass
    for enc in ("utf-8-sig", "utf-8", "cp1251", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")  # pragma: no cover


def _wrap_html(body: str, title: str = "Document") -> str:
    safe_title = html_lib.escape(title)
    return (
        f'<!DOCTYPE html><html lang="ru"><head><meta charset="utf-8">'
        f"<title>{safe_title}</title><style>{PRINT_CSS}</style></head>"
        f"<body>{body}</body></html>"
    )


def _html_to_pdf_chromium(html_content: str, out_pdf: Path, timeout_sec: int = _HTML_CHROMIUM_TIMEOUT_SEC) -> bool:
    caps = detect_capabilities()
    if not caps.chromium:
        return False

    with tempfile.TemporaryDirectory(prefix="copyshift_chrome_", ignore_cleanup_errors=True) as tmpdir:
        tmp_path = Path(tmpdir)
        html_file = tmp_path / "doc.html"
        profile_dir = tmp_path / "profile"
        html_file.write_text(html_content, encoding="utf-8")

        cmd = [
            caps.chromium,
            "--headless=new",
            "--disable-gpu",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-extensions",
            "--disable-background-networking",
            "--disable-sync",
            "--mute-audio",
            f"--user-data-dir={profile_dir}",
            "--no-pdf-header-footer",
            f"--print-to-pdf={out_pdf.resolve()}",
            html_file.resolve().as_uri(),
        ]
        try:
            proc = subprocess.run(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=timeout_sec,
                check=False,
                creationflags=_NO_WINDOW_FLAGS,
            )
            return proc.returncode == 0 and out_pdf.is_file() and out_pdf.stat().st_size > _MIN_CHROMIUM_PDF_BYTES
        except Exception:
            return False


def _html_to_pdf_pymupdf(html_content: str, out_pdf: Path) -> bool:
    """Zero-dependency pure PyMuPDF Story renderer fallback."""
    writer = None
    try:
        pymupdf = _get_pymupdf()
        story = pymupdf.Story(html=html_content)
        writer = pymupdf.DocumentWriter(str(out_pdf))
        mediabox = pymupdf.paper_rect("a4")
        where = mediabox + (_PYMUPDF_STORY_MARGIN_PT, _PYMUPDF_STORY_MARGIN_PT, -_PYMUPDF_STORY_MARGIN_PT, -_PYMUPDF_STORY_MARGIN_PT)
        more = True
        pages = 0
        while more and pages < _PYMUPDF_STORY_MAX_PAGES:
            dev = writer.begin_page(mediabox)
            more, _ = story.place(where)
            story.draw(dev)
            writer.end_page()
            pages += 1
        writer.close()
        writer = None
        return out_pdf.is_file() and out_pdf.stat().st_size > _MIN_PYMUPDF_PDF_BYTES
    except Exception:
        return False
    finally:
        if writer is not None:
            try:
                writer.close()
            except Exception:
                pass


def _render_html_to_pdf(html_content: str, out_pdf: Path) -> str:
    if _html_to_pdf_chromium(html_content, out_pdf):
        return "Edge/Chrome Headless PDF"
    if _html_to_pdf_pymupdf(html_content, out_pdf):
        return "PyMuPDF Story"
    raise RuntimeError("Не удалось отрендерить HTML в PDF.")


def _libreoffice_convert(src_path: Path, out_path: Path, target_ext: str, timeout_sec: int = _LO_TIMEOUT_SEC) -> bool:
    caps = detect_capabilities()
    if not caps.libreoffice:
        return False

    with tempfile.TemporaryDirectory(prefix="copyshift_lo_", ignore_cleanup_errors=True) as tmpdir:
        tmp_root = Path(tmpdir)
        profile_uri = (tmp_root / "lo_profile").resolve().as_uri()
        lo_out_dir = tmp_root / "out"
        lo_out_dir.mkdir(parents=True, exist_ok=True)
        cmd = [
            caps.libreoffice,
            "--headless",
            "--nologo",
            "--nofirststartwizard",
            f"-env:UserInstallation={profile_uri}",
            "--convert-to",
            target_ext,
            "--outdir",
            str(lo_out_dir.resolve()),
            str(src_path.resolve()),
        ]
        try:
            proc = subprocess.run(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=timeout_sec,
                check=False,
                creationflags=_NO_WINDOW_FLAGS,
            )
            expected = lo_out_dir / f"{src_path.stem}.{target_ext}"
            if proc.returncode == 0 and expected.is_file() and expected.stat().st_size > 0:
                shutil.move(str(expected), str(out_path))
                return True
        except Exception:
            pass
    return False


_OFFICE_EXE_BY_KIND = {
    "word": "winword.exe",
    "excel": "excel.exe",
    "powerpoint": "powerpnt.exe",
}


def _snapshot_pids_by_name(exe_lower: str) -> Set[int]:
    found: Set[int] = set()
    try:
        for proc in psutil.process_iter(attrs=("pid", "name")):
            try:
                name = (proc.info.get("name") or "").lower()
                if name == exe_lower:
                    found.add(int(proc.info["pid"]))
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
    except Exception:
        pass
    return found


def _pid_from_hwnd(hwnd: Any) -> Optional[int]:
    if os.name != "nt" or not hwnd:
        return None
    try:
        pid = ctypes.c_ulong(0)
        ctypes.windll.user32.GetWindowThreadProcessId(ctypes.c_void_p(int(hwnd)), ctypes.byref(pid))
        return int(pid.value) if pid.value > 0 else None
    except Exception:
        return None


def _terminate_pid_safely(pid: Optional[int]) -> bool:
    """Force-kill ONLY a specific hidden Office PID spawned by CopyShift (never touching user apps)."""
    if not pid or pid <= 0 or pid == os.getpid():
        return False
    try:
        proc = psutil.Process(int(pid))
        if not proc.is_running():
            return False
        proc.kill()
        try:
            proc.wait(timeout=_KILL_WAIT_TIMEOUT_SEC)
        except Exception:
            pass
        return True
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        return False
    except Exception:
        return False


class _OfficeComSessionHost:
    """
    Dedicated STA COM thread that reuses hidden Word/Excel/PowerPoint instances across a batch
    (3-5x faster) and enforces watchdog timeouts with safe per-PID cleanup on hung Office files.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._batch_depth = 0
        self._thread: Optional[threading.Thread] = None
        self._queue: Optional[queue.Queue[Any]] = None
        self._active_pids: Dict[str, Optional[int]] = {}

    def _ensure_thread_unlocked(self) -> queue.Queue[Any]:
        if self._thread is not None and self._thread.is_alive() and self._queue is not None:
            return self._queue
        q: queue.Queue[Any] = queue.Queue()
        t = threading.Thread(target=self._sta_loop, args=(q,), name="copyshift-office-com", daemon=True)
        self._queue = q
        self._thread = t
        t.start()
        return q

    def acquire_batch(self) -> None:
        with self._lock:
            self._batch_depth += 1

    def release_batch(self) -> None:
        stop_q: Optional[queue.Queue[Any]] = None
        stop_t: Optional[threading.Thread] = None
        with self._lock:
            self._batch_depth = max(0, self._batch_depth - 1)
            if self._batch_depth == 0 and self._thread is not None:
                stop_q = self._queue
                stop_t = self._thread
                self._queue = None
                self._thread = None
        if stop_q is not None:
            done_evt = threading.Event()
            stop_q.put(("__STOP__", done_evt))
            if stop_t is not None and not stop_t.is_alive():
                done_evt.set()
            if not done_evt.wait(timeout=_COM_STOP_ACK_TIMEOUT_SEC):
                _LOG.debug("Office COM host did not acknowledge stop within 4s; continuing join")
        if stop_t is not None and stop_t.is_alive():
            stop_t.join(timeout=_COM_JOIN_TIMEOUT_SEC)

    def run_task(
        self,
        kind: str,
        src_path: Path,
        out_path: Path,
        target_ext: str,
        *,
        fit_width: bool = True,
        timeout_sec: float = _OFFICE_COM_TIMEOUT_SEC,
    ) -> bool:
        with _OFFICE_COM_LOCK:
            with self._lock:
                in_batch = self._batch_depth > 0
                q = self._ensure_thread_unlocked()

            fut: Future[bool] = Future()
            q.put((kind, src_path, out_path, target_ext, fit_width, fut))
            try:
                ok = fut.result(timeout=max(1.0, float(timeout_sec)))
            except FutureTimeoutError:
                with self._lock:
                    hung_pid = self._active_pids.get(kind)
                    self._active_pids[kind] = None
                    old_q = self._queue
                    # Abandon hung thread so next request starts a fresh STA host
                    self._queue = None
                    self._thread = None
                _LOG.warning(
                    "Office COM (%s) timed out after %.0fs on '%s'; terminating spawned PID=%s",
                    kind,
                    timeout_sec,
                    src_path.name,
                    hung_pid,
                )
                if old_q is not None:
                    # Queue stop so once killing hung_pid unblocks COM, any sibling cached apps close too
                    old_q.put(("__STOP__", threading.Event()))
                _terminate_pid_safely(hung_pid)
                return False
            except Exception as exc:
                _LOG.warning("Office COM (%s) failed on '%s': %s", kind, src_path.name, exc)
                if _is_retryable_office_error(exc):
                    # Let the recovery wrapper restart the host and retry; do not mask
                    # a crashed Office server as a plain "conversion unavailable".
                    raise
                ok = False

            if not in_batch:
                self._teardown_idle()
            return bool(ok)

    def _teardown_idle(self) -> None:
        stop_q: Optional[queue.Queue[Any]] = None
        stop_t: Optional[threading.Thread] = None
        with self._lock:
            if self._batch_depth > 0 or self._thread is None:
                return
            stop_q = self._queue
            stop_t = self._thread
            self._queue = None
            self._thread = None
        if stop_q is not None:
            done_evt = threading.Event()
            stop_q.put(("__STOP__", done_evt))
            if stop_t is not None and not stop_t.is_alive():
                done_evt.set()
            done_evt.wait(timeout=_COM_STOP_ACK_TIMEOUT_SEC)
        if stop_t is not None and stop_t.is_alive():
            stop_t.join(timeout=_COM_JOIN_TIMEOUT_SEC)

    def _sta_loop(self, q: queue.Queue[Any]) -> None:
        import pythoncom
        import win32com.client

        pythoncom.CoInitialize()
        apps: Dict[str, Any] = {}
        pids: Dict[str, Optional[int]] = {}
        owned: Dict[str, bool] = {}

        def _get_or_spawn(kind: str) -> Any:
            existing = apps.get(kind)
            if existing is not None:
                # Quick liveness probe before reusing cached COM server
                try:
                    _ = existing.Version
                    return existing
                except Exception:
                    _close_one(kind)

            exe_name = _OFFICE_EXE_BY_KIND[kind]
            before = _snapshot_pids_by_name(exe_name)
            prog_id = {
                "word": "Word.Application",
                "excel": "Excel.Application",
                "powerpoint": "PowerPoint.Application",
            }[kind]
            app_obj = win32com.client.DispatchEx(prog_id)
            if kind == "word":
                app_obj.Visible = False
                app_obj.DisplayAlerts = 0
            elif kind == "excel":
                app_obj.Visible = False
                app_obj.DisplayAlerts = False
                app_obj.AskToUpdateLinks = False
            elif kind == "powerpoint":
                try:
                    app_obj.DisplayAlerts = _PP_ALERTS_NONE
                except Exception:
                    pass
            try:
                app_obj.AutomationSecurity = _MSO_AUTOMATION_SECURITY_FORCE_DISABLE
            except Exception:
                pass

            pid: Optional[int] = None
            is_owned = False
            try:
                hwnd = getattr(app_obj, "Hwnd", None) or getattr(app_obj, "HWND", None)
                hwnd_pid = _pid_from_hwnd(hwnd)
                if hwnd_pid is not None and hwnd_pid not in before:
                    pid = hwnd_pid
                    is_owned = True
            except Exception:
                pid = None
            if not is_owned:
                after = _snapshot_pids_by_name(exe_name)
                diff = after - before
                if len(diff) == 1:
                    pid = next(iter(diff))
                    is_owned = True
                elif len(diff) > 1:
                    is_owned = True

            apps[kind] = app_obj
            pids[kind] = pid if is_owned else None
            owned[kind] = is_owned
            with self._lock:
                self._active_pids[kind] = pid if is_owned else None
            return app_obj

        def _close_one(kind: str) -> None:
            app_obj = apps.pop(kind, None)
            pid = pids.pop(kind, None)
            is_owned = owned.pop(kind, False)
            with self._lock:
                if self._active_pids.get(kind) == pid:
                    self._active_pids[kind] = None
            if app_obj is not None:
                if is_owned:
                    try:
                        if kind == "word":
                            app_obj.Quit(False)
                        else:
                            app_obj.Quit()
                    except Exception:
                        pass
                app_obj = None
                gc.collect()
            # Ensure ONLY our own spawned hidden Office process does not linger as a zombie
            if is_owned and pid and psutil.pid_exists(pid):
                deadline = time.monotonic() + _PID_EXIT_GRACE_SEC
                while time.monotonic() < deadline and psutil.pid_exists(pid):
                    time.sleep(_PID_EXIT_POLL_SLEEP_SEC)
                if psutil.pid_exists(pid):
                    _terminate_pid_safely(pid)

        try:
            while True:
                item = q.get()
                if item[0] == "__STOP__":
                    evt: threading.Event = item[1]
                    try:
                        for k in list(apps.keys()):
                            try:
                                _close_one(k)
                            except BaseException:
                                apps.pop(k, None)
                    finally:
                        # Always acknowledge: a raising Quit/CoUninitialize must never leave
                        # release_batch() waiting for its full timeout.
                        evt.set()
                    break

                kind, src_path, out_path, target_ext, fit_width, fut = item
                ok = False
                try:
                    app_obj = _get_or_spawn(kind)
                    if kind == "word":
                        ok = _exec_word_doc(app_obj, src_path, out_path, target_ext)
                    elif kind == "excel":
                        ok = _exec_excel_wb(app_obj, src_path, out_path, target_ext, fit_width)
                    elif kind == "powerpoint":
                        ok = _exec_ppt_pres(app_obj, src_path, out_path)
                except Exception as exc:
                    _LOG.warning("Office COM (%s) export error on '%s': %s", kind, src_path.name, exc)
                    # Reset potentially broken COM instance so subsequent files get a clean one
                    _close_one(kind)
                    if _is_retryable_office_error(exc):
                        # Surface the crash so _office_convert_with_recovery() can restart
                        # the host and retry once instead of silently degrading to a fallback.
                        if not fut.done():
                            fut.set_exception(exc)
                        continue
                    ok = False

                if not fut.done():
                    fut.set_result(ok)
        finally:
            for k in list(apps.keys()):
                try:
                    _close_one(k)
                except BaseException:
                    apps.pop(k, None)
            gc.collect()
            try:
                pythoncom.CoUninitialize()
            except BaseException as exc:
                # Word may already be gone by now (RPC_E_DISCONNECTED / 0x800706ba); the
                # STA thread is disposable, so log it instead of crashing the process.
                _LOG.debug("COM uninitialize during Office host teardown failed: %s", exc)


_OFFICE_COM_HOST = _OfficeComSessionHost()


@contextlib.contextmanager
def office_com_batch_session() -> Iterator[None]:
    """Reuse hidden Microsoft Office COM instances across an entire batch, then quit cleanly."""
    _OFFICE_COM_HOST.acquire_batch()
    try:
        yield
    finally:
        _OFFICE_COM_HOST.release_batch()


def _exec_word_doc(word_app: Any, src_path: Path, out_path: Path, target_ext: str) -> bool:
    doc = None
    try:
        doc = word_app.Documents.Open(
            str(src_path.resolve()),
            ConfirmConversions=False,
            ReadOnly=True,
            AddToRecentFiles=False,
            PasswordDocument="",
            Visible=False,
        )
        if target_ext == "pdf":
            doc.ExportAsFixedFormat(
                OutputFileName=str(out_path.resolve()),
                ExportFormat=_WD_FORMAT_PDF,
                OpenAfterExport=False,
                OptimizeFor=0,  # Print quality
            )
        elif target_ext == "docx":
            doc.SaveAs2(str(out_path.resolve()), FileFormat=_WD_FORMAT_DOCX)
        elif target_ext == "txt":
            doc.SaveAs2(str(out_path.resolve()), FileFormat=_WD_FORMAT_TXT)
        elif target_ext == "html":
            doc.SaveAs2(str(out_path.resolve()), FileFormat=_WD_FORMAT_HTML)
        else:
            return False
        return out_path.is_file() and out_path.stat().st_size > 0
    finally:
        if doc is not None:
            try:
                doc.Close(False)
            except Exception:
                pass


def _exec_excel_wb(excel_app: Any, src_path: Path, out_path: Path, target_ext: str, fit_width: bool) -> bool:
    wb = None
    try:
        wb = excel_app.Workbooks.Open(
            str(src_path.resolve()),
            UpdateLinks=0,
            ReadOnly=True,
            Password="",
        )
        if target_ext == "pdf":
            if fit_width:
                for sheet in wb.Worksheets:
                    try:
                        sheet.PageSetup.Zoom = False
                        sheet.PageSetup.FitToPagesWide = 1
                        sheet.PageSetup.FitToPagesTall = False
                    except Exception:
                        pass
            wb.ExportAsFixedFormat(0, str(out_path.resolve()))
        elif target_ext == "xlsx":
            wb.SaveAs(str(out_path.resolve()), FileFormat=_XL_FORMAT_XLSX)
        elif target_ext == "csv":
            wb.SaveAs(str(out_path.resolve()), FileFormat=_XL_FORMAT_CSV)
        else:
            return False
        return out_path.is_file() and out_path.stat().st_size > 0
    finally:
        if wb is not None:
            try:
                wb.Close(False)
            except Exception:
                pass


def _exec_ppt_pres(ppt_app: Any, src_path: Path, out_path: Path) -> bool:
    pres = None
    try:
        pres = ppt_app.Presentations.Open(
            str(src_path.resolve()),
            ReadOnly=True,
            Untitled=False,
            WithWindow=False,
        )
        pres.SaveAs(str(out_path.resolve()), _PP_FORMAT_PDF)
        return out_path.is_file() and out_path.stat().st_size > 0
    finally:
        if pres is not None:
            try:
                pres.Close()
            except Exception:
                pass


def _ms_word_convert(src_path: Path, out_path: Path, target_ext: str, timeout_sec: float = _OFFICE_COM_TIMEOUT_SEC) -> bool:
    caps = detect_capabilities()
    if not (caps.ms_word and caps.pywin32):
        return False
    return _OFFICE_COM_HOST.run_task("word", src_path, out_path, target_ext, timeout_sec=timeout_sec)


def _ms_excel_convert(
    src_path: Path,
    out_path: Path,
    target_ext: str,
    fit_width: bool = True,
    timeout_sec: float = _OFFICE_COM_TIMEOUT_SEC,
) -> bool:
    caps = detect_capabilities()
    if not (caps.ms_excel and caps.pywin32):
        return False
    return _OFFICE_COM_HOST.run_task("excel", src_path, out_path, target_ext, fit_width=fit_width, timeout_sec=timeout_sec)


def _ms_powerpoint_convert(
    src_path: Path,
    out_path: Path,
    target_ext: str = "pdf",
    timeout_sec: float = _OFFICE_COM_TIMEOUT_SEC,
) -> bool:
    caps = detect_capabilities()
    if not (caps.ms_powerpoint and caps.pywin32):
        return False
    if target_ext.lower().lstrip(".") != "pdf":
        # PowerPoint COM export always produces PDF; keep the uniform converter signature.
        return False
    return _OFFICE_COM_HOST.run_task("powerpoint", src_path, out_path, "pdf", timeout_sec=timeout_sec)


class _OfficeRecoveryError(RuntimeError):
    """Office COM kept crashing after a restart and LibreOffice could not save the file."""


def _restart_office_com_host() -> None:
    """Drop the cached STA Office host so the retry talks to a fresh COM server."""
    with _OFFICE_COM_LOCK:
        try:
            _OFFICE_COM_HOST.release_batch()
        except Exception as exc:  # pragma: no cover - defensive: never mask the conversion error
            _LOG.debug("Office COM host restart failed: %s", exc)


def _office_convert_with_recovery(
    converter: Callable[..., bool],
    src_path: Path,
    out_path: Path,
    target_ext: str,
    *args: Any,
    engine_name: str = "Microsoft Office (COM)",
    fallback_engine_name: str = "LibreOffice",
    **kwargs: Any,
) -> Optional[str]:
    """Run one Office COM conversion with automatic crash recovery.

    Returns the successful engine label, or ``None`` when the converter simply
    declined/failed without a retryable COM crash (callers keep their usual
    fallback chain in that case). A retryable COM crash restarts the COM host
    and retries once; a repeated crash falls back to LibreOffice, or raises a
    human-readable RuntimeError when LibreOffice is unavailable.
    """

    def _attempt() -> bool:
        return bool(converter(src_path, out_path, target_ext, *args, **kwargs))

    try:
        if _attempt():
            return engine_name
    except Exception as exc:
        if not _is_retryable_office_error(exc):
            raise
        _LOG.warning(
            "Office COM (%s) crashed on '%s' (%s); restarting the COM host and retrying once",
            engine_name,
            src_path.name,
            _format_hresult(exc),
        )
        _restart_office_com_host()
        retry_exc: Optional[BaseException] = None
        try:
            if _attempt():
                return engine_name
        except Exception as exc2:
            retry_exc = exc2
            if not _is_retryable_office_error(exc2):
                raise
        crash = retry_exc or exc
        _LOG.warning(
            "Office COM (%s) failed again on '%s' after restart (%s); falling back to %s",
            engine_name,
            src_path.name,
            _format_hresult(crash),
            fallback_engine_name,
        )
        if _libreoffice_convert(src_path, out_path, target_ext):
            return fallback_engine_name
        raise _OfficeRecoveryError(
            f"{engine_name} не ответил и был перезапущен, но документ «{src_path.name}» снова "
            f"не обработался. Убедитесь, что документ не открыт в соответствующем приложении "
            f"Office, и повторите попытку. Ошибка: {_format_hresult(crash)}."
        ) from crash
    return None


def _docx_to_html_body(src_path: Path) -> str:
    import mammoth

    with src_path.open("rb") as f:
        result = mammoth.convert_to_html(f)
    return result.value


def _docx_to_txt(src_path: Path) -> str:
    import docx

    d = docx.Document(str(src_path))
    parts = [p.text for p in d.paragraphs]
    for table in d.tables:
        for row in table.rows:
            parts.append("\t".join(cell.text.strip() for cell in row.cells))
    return "\n".join(parts)


def _xlsx_to_html_body(src_path: Path) -> str:
    import openpyxl

    sections: List[str] = []
    with src_path.open("rb") as fh:
        wb = openpyxl.load_workbook(fh, read_only=True, data_only=True)
        try:
            for sheet in wb.worksheets:
                html_rows = []
                for r_idx, row in enumerate(sheet.iter_rows(values_only=True)):
                    tag = "th" if r_idx == 0 else "td"
                    cells = "".join(
                        f"<{tag}>{html_lib.escape('' if val is None else str(val))}</{tag}>"
                        for val in row
                    )
                    html_rows.append(f"<tr>{cells}</tr>")
                if html_rows:
                    sections.append(
                        f'<div class="sheet-title">{html_lib.escape(sheet.title)}</div>'
                        f"<table>{''.join(html_rows)}</table>"
                    )
        finally:
            wb.close()
    return "".join(sections) or "<p>(Пустая таблица)</p>"


def _csv_read_rows(src_path: Path) -> List[List[str]]:
    text = _read_text_smart(src_path)
    if not text.strip():
        return []
    sample = text[:_CSV_SNIFFER_SAMPLE_CHARS]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=";,\t|")
    except Exception:
        dialect = csv.excel
    reader = csv.reader(io.StringIO(text), dialect)
    return list(reader)


def _csv_to_html_body(src_path: Path) -> str:
    rows = _csv_read_rows(src_path)
    if not rows:
        return "<p>(Пустой CSV)</p>"
    html_rows = []
    for r_idx, row in enumerate(rows):
        tag = "th" if r_idx == 0 else "td"
        cells = "".join(f"<{tag}>{html_lib.escape(col)}</{tag}>" for col in row)
        html_rows.append(f"<tr>{cells}</tr>")
    return f"<table>{''.join(html_rows)}</table>"


def _pptx_to_html_body(src_path: Path) -> str:
    import pptx
    from pptx.shapes.autoshape import Shape
    from pptx.shapes.graphfrm import GraphicFrame

    prs = pptx.Presentation(str(src_path))
    slides_html: List[str] = []
    for idx, slide in enumerate(prs.slides, start=1):
        blocks: List[str] = [f'<div class="slide-num">Слайд {idx}</div>']
        for shape in slide.shapes:
            if shape.has_text_frame:
                # text_frame lives on Shape (and subclasses), not on BaseShape;
                # the has_text_frame guard does not narrow the static type.
                for p in cast(Shape, shape).text_frame.paragraphs:
                    text = p.text.strip()
                    if text:
                        blocks.append(f"<p>{html_lib.escape(text)}</p>")
            if shape.has_table:
                tbl_rows = []
                # table lives on GraphicFrame, not on BaseShape; _RowCollection is
                # iterable at runtime but the python-pptx stubs do not mark it so.
                for r_idx, row in enumerate(cast(Iterable, cast(GraphicFrame, shape).table.rows)):
                    tag = "th" if r_idx == 0 else "td"
                    cells = "".join(f"<{tag}>{html_lib.escape(c.text.strip())}</{tag}>" for c in row.cells)
                    tbl_rows.append(f"<tr>{cells}</tr>")
                blocks.append(f"<table>{''.join(tbl_rows)}</table>")
        slides_html.append(f'<section class="slide-card">{"".join(blocks)}</section>')
    return "".join(slides_html) or "<p>(Пустая презентация)</p>"


def _text_or_md_to_html(src_path: Path, ext: str) -> str:
    text = _read_text_smart(src_path)
    if ext in ("html", "htm"):
        return text
    if ext == "md":
        import markdown as md_lib

        body = md_lib.markdown(text, extensions=["tables", "fenced_code", "nl2br"])
        return _wrap_html(body, title=src_path.stem)
    body = f"<pre>{html_lib.escape(text)}</pre>"
    return _wrap_html(body, title=src_path.stem)


def _text_to_docx(src_path: Path, ext: str, out_path: Path) -> None:
    import docx

    text = _clean_xml_str(_read_text_smart(src_path))
    d = docx.Document()
    # BaseStyle.font exists at runtime, but pyright cannot infer it from the
    # unannotated property in the py.typed python-docx package.
    cast(Any, d.styles["Normal"]).font.name = "Calibri"
    if ext == "md":
        for line in text.splitlines():
            stripped = line.strip()
            if stripped.startswith("### "):
                d.add_heading(stripped[4:], level=3)
            elif stripped.startswith("## "):
                d.add_heading(stripped[3:], level=2)
            elif stripped.startswith("# "):
                d.add_heading(stripped[2:], level=1)
            else:
                d.add_paragraph(line)
    else:
        for line in text.splitlines():
            d.add_paragraph(line)
    d.save(str(out_path))


def document_to_pdf(
    src_path: Path,
    out_pdf: Path,
    options: ConversionOptions,
) -> str:
    """Convert any supported Office/Text document into a PDF file. Returns engine name."""
    ext = src_path.suffix.lower().lstrip(".")

    # 1. Word documents
    if ext in WORD_INPUTS:
        lo_tried = False
        try:
            office_engine = _office_convert_with_recovery(
                _ms_word_convert,
                src_path,
                out_pdf,
                "pdf",
                engine_name="Microsoft Word (COM)",
            )
        except _OfficeRecoveryError as exc:
            if ext != "docx":
                raise
            # Word kept crashing and LibreOffice is unavailable: keep the pure-Python path alive.
            _LOG.warning("Word COM recovery failed; using the OOXML fallback: %s", exc)
            office_engine = None
            lo_tried = True
        if office_engine:
            return office_engine
        if not lo_tried and _libreoffice_convert(src_path, out_pdf, "pdf"):
            return "LibreOffice"
        if ext == "docx":
            html_str = _wrap_html(_docx_to_html_body(src_path), title=src_path.stem)
            eng = _render_html_to_pdf(html_str, out_pdf)
            return f"mammoth + {eng}"
        raise RuntimeError(
            f"Для конвертации .{ext} требуется Microsoft Word или LibreOffice."
        )

    # 2. Excel / CSV spreadsheets
    if ext in EXCEL_INPUTS:
        office_engine = None
        lo_tried = False
        if ext in ("xlsx", "xls"):
            try:
                office_engine = _office_convert_with_recovery(
                    _ms_excel_convert,
                    src_path,
                    out_pdf,
                    "pdf",
                    fit_width=options.fit_excel_width,
                    engine_name="Microsoft Excel (COM)",
                    fallback_engine_name="LibreOffice Calc",
                )
            except _OfficeRecoveryError as exc:
                if ext != "xlsx":
                    raise
                _LOG.warning("Excel COM recovery failed; using the OOXML fallback: %s", exc)
                lo_tried = True
        if office_engine:
            return office_engine
        if not lo_tried and ext in ("xlsx", "xls") and _libreoffice_convert(src_path, out_pdf, "pdf"):
            return "LibreOffice Calc"
        if ext == "xlsx":
            html_str = _wrap_html(_xlsx_to_html_body(src_path), title=src_path.stem)
            eng = _render_html_to_pdf(html_str, out_pdf)
            return f"openpyxl + {eng}"
        if ext == "csv":
            html_str = _wrap_html(_csv_to_html_body(src_path), title=src_path.stem)
            eng = _render_html_to_pdf(html_str, out_pdf)
            return f"CSV + {eng}"
        raise RuntimeError("Для старого формата .xls требуется Microsoft Excel или LibreOffice.")

    # 3. PowerPoint presentations
    if ext in POWERPOINT_INPUTS:
        lo_tried = False
        try:
            office_engine = _office_convert_with_recovery(
                _ms_powerpoint_convert,
                src_path,
                out_pdf,
                "pdf",
                engine_name="Microsoft PowerPoint (COM)",
                fallback_engine_name="LibreOffice Impress",
            )
        except _OfficeRecoveryError as exc:
            if ext != "pptx":
                raise
            _LOG.warning("PowerPoint COM recovery failed; using the OOXML fallback: %s", exc)
            office_engine = None
            lo_tried = True
        if office_engine:
            return office_engine
        if not lo_tried and _libreoffice_convert(src_path, out_pdf, "pdf"):
            return "LibreOffice Impress"
        if ext == "pptx":
            html_str = _wrap_html(_pptx_to_html_body(src_path), title=src_path.stem)
            eng = _render_html_to_pdf(html_str, out_pdf)
            return f"python-pptx + {eng}"
        raise RuntimeError("Для старого формата .ppt требуется PowerPoint или LibreOffice.")

    # 4. Text / Markdown / HTML
    if ext in TEXT_INPUTS:
        html_str = _text_or_md_to_html(src_path, ext)
        return _render_html_to_pdf(html_str, out_pdf)

    raise ValueError(f"Неподдерживаемый формат документа: .{ext}")


def convert_document_file(
    src_path: Path,
    out_dir: Path,
    stem: str,
    target_format: str,
    options: ConversionOptions,
    on_page: Optional[Callable[[int, int], None]] = None,
) -> Tuple[List[Path], str]:
    """Convert Word/Excel/PowerPoint/Text/HTML/MD files to target_format."""
    src_ext = src_path.suffix.lower().lstrip(".")
    fmt = target_format.lower().lstrip(".")
    if fmt == "jpeg":
        fmt = "jpg"

    # Direct PDF or PDF-derived image targets
    if fmt == "pdf":
        need_pdf_post = (
            options.color_mode != "original"
            or options.pdf_compress != "none"
            or options.rotation != 0
            or bool(options.page_range.strip())
            or options.split_pdf_pages
            or options.strip_metadata
        )
        if need_pdf_post:
            with tempfile.TemporaryDirectory(prefix="copyshift_docpdf_", ignore_cleanup_errors=True) as tmpdir:
                raw_pdf = Path(tmpdir) / f"{stem}_raw.pdf"
                engine = document_to_pdf(src_path, raw_pdf, options)
                outs, post_eng = pdf_to_pdf(raw_pdf, out_dir, stem, options)
                return outs, f"{engine} → {post_eng}"
        out_pdf = out_dir / f"{stem}.pdf"
        engine = document_to_pdf(src_path, out_pdf, options)
        return [out_pdf], engine

    if fmt in ("jpg", "png", "webp", "tiff"):
        with tempfile.TemporaryDirectory(prefix="copyshift_docimg_", ignore_cleanup_errors=True) as tmpdir:
            raw_pdf = Path(tmpdir) / f"{stem}.pdf"
            engine = document_to_pdf(src_path, raw_pdf, options)
            outs, img_eng = pdf_to_images(raw_pdf, out_dir, stem, fmt, options, on_page=on_page)
            return outs, f"{engine} → {img_eng}"

    # Word conversions
    if src_ext in WORD_INPUTS:
        if fmt == "docx":
            out_path = out_dir / f"{stem}.docx"
            if src_ext == "docx":
                shutil.copy2(src_path, out_path)
                return [out_path], "Direct Copy"
            office_engine = _office_convert_with_recovery(
                _ms_word_convert,
                src_path,
                out_path,
                "docx",
                engine_name="Microsoft Word (COM)",
            )
            if office_engine:
                return [out_path], office_engine
            if _libreoffice_convert(src_path, out_path, "docx"):
                return [out_path], "LibreOffice"
            raise RuntimeError(f"Не удалось перевести .{src_ext} в .docx.")
        if fmt == "html":
            out_path = out_dir / f"{stem}.html"
            if src_ext == "docx":
                out_path.write_text(_wrap_html(_docx_to_html_body(src_path), stem), encoding="utf-8")
                return [out_path], "mammoth"
            office_engine = _office_convert_with_recovery(
                _ms_word_convert,
                src_path,
                out_path,
                "html",
                engine_name="Microsoft Word (COM)",
            )
            if office_engine:
                return [out_path], office_engine
            if _libreoffice_convert(src_path, out_path, "html"):
                return [out_path], "LibreOffice"
            raise RuntimeError(f"Не удалось перевести .{src_ext} в HTML.")
        if fmt == "txt":
            out_path = out_dir / f"{stem}.txt"
            if src_ext == "docx":
                out_path.write_text(_docx_to_txt(src_path), encoding="utf-8")
                return [out_path], "python-docx"
            office_engine = _office_convert_with_recovery(
                _ms_word_convert,
                src_path,
                out_path,
                "txt",
                engine_name="Microsoft Word (COM)",
            )
            if office_engine:
                return [out_path], office_engine
            if _libreoffice_convert(src_path, out_path, "txt"):
                return [out_path], "LibreOffice"
            raise RuntimeError(f"Не удалось перевести .{src_ext} в TXT.")

    # Excel / CSV conversions
    if src_ext in EXCEL_INPUTS:
        if fmt == "csv":
            out_path = out_dir / f"{stem}.csv"
            if src_ext == "csv":
                # Normalize to UTF-8 with BOM so Excel opens Russian characters cleanly!
                out_path.write_text(_read_text_smart(src_path), encoding="utf-8-sig")
                return [out_path], "CSV UTF-8 BOM"
            if src_ext == "xlsx":
                import openpyxl

                with src_path.open("rb") as fh:
                    wb = openpyxl.load_workbook(fh, read_only=True, data_only=True)
                    try:
                        active = wb.active if hasattr(wb.active, "iter_rows") else None
                        sheet = active or (wb.worksheets[0] if wb.worksheets else None)
                        if sheet is None:
                            raise ValueError("В Excel-файле нет ни одного листа.")
                        with out_path.open("w", encoding="utf-8-sig", newline="") as f:
                            writer = csv.writer(f, delimiter=";")
                            for row in sheet.iter_rows(values_only=True):
                                writer.writerow(["" if v is None else v for v in row])
                    finally:
                        wb.close()
                return [out_path], "openpyxl (CSV UTF-8)"
            office_engine = _office_convert_with_recovery(
                _ms_excel_convert,
                src_path,
                out_path,
                "csv",
                engine_name="Microsoft Excel (COM)",
                fallback_engine_name="LibreOffice Calc",
            )
            if office_engine:
                return [out_path], office_engine
            if _libreoffice_convert(src_path, out_path, "csv"):
                return [out_path], "LibreOffice Calc"
            raise RuntimeError("Не удалось экспортировать в CSV.")

        if fmt == "xlsx":
            out_path = out_dir / f"{stem}.xlsx"
            if src_ext == "csv":
                import openpyxl

                wb = openpyxl.Workbook()
                try:
                    ws = wb.active
                    assert ws is not None  # a freshly created workbook always has a sheet
                    ws.title = "Данные"
                    for row in _csv_read_rows(src_path):
                        ws.append([_clean_xml_str(c) for c in row])
                    wb.save(str(out_path))
                finally:
                    wb.close()
                return [out_path], "openpyxl"
            if src_ext == "xlsx":
                shutil.copy2(src_path, out_path)
                return [out_path], "Direct Copy"
            office_engine = _office_convert_with_recovery(
                _ms_excel_convert,
                src_path,
                out_path,
                "xlsx",
                engine_name="Microsoft Excel (COM)",
                fallback_engine_name="LibreOffice Calc",
            )
            if office_engine:
                return [out_path], office_engine
            if _libreoffice_convert(src_path, out_path, "xlsx"):
                return [out_path], "LibreOffice Calc"
            raise RuntimeError("Не удалось конвертировать в XLSX.")

        if fmt == "html":
            out_path = out_dir / f"{stem}.html"
            if src_ext == "csv":
                body = _csv_to_html_body(src_path)
            elif src_ext == "xlsx":
                body = _xlsx_to_html_body(src_path)
            else:
                with tempfile.TemporaryDirectory(prefix="copyshift_xls_html_", ignore_cleanup_errors=True) as tmpdir:
                    tmp_xlsx = Path(tmpdir) / f"{stem}.xlsx"
                    office_engine = _office_convert_with_recovery(
                        _ms_excel_convert,
                        src_path,
                        tmp_xlsx,
                        "xlsx",
                        engine_name="Microsoft Excel (COM)",
                        fallback_engine_name="LibreOffice Calc",
                    )
                    if office_engine or _libreoffice_convert(src_path, tmp_xlsx, "xlsx"):
                        body = _xlsx_to_html_body(tmp_xlsx)
                    else:
                        raise RuntimeError("Для конвертации старого .xls в HTML требуется Microsoft Excel или LibreOffice.")
            out_path.write_text(_wrap_html(body, stem), encoding="utf-8")
            return [out_path], "HTML Table Export"

    # Text / Markdown / HTML conversions
    if src_ext in TEXT_INPUTS:
        if fmt == "html":
            out_path = out_dir / f"{stem}.html"
            out_path.write_text(_text_or_md_to_html(src_path, src_ext), encoding="utf-8")
            return [out_path], "Markdown/HTML"
        if fmt == "txt":
            out_path = out_dir / f"{stem}.txt"
            out_path.write_text(_read_text_smart(src_path), encoding="utf-8")
            return [out_path], "UTF-8 Text"
        if fmt == "docx":
            out_path = out_dir / f"{stem}.docx"
            _text_to_docx(src_path, src_ext, out_path)
            return [out_path], "python-docx"

    raise ValueError(f"Конвертация из .{src_ext} в .{fmt} не поддерживается.")
