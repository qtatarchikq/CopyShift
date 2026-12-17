"""Structured rotating file logging, crash hooks (faulthandler/sys/threading/Qt), and diagnostics for CopyShift."""
from __future__ import annotations

import faulthandler
import logging
import platform
import re
import sys
import threading
import traceback
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import IO, Any, Optional

import psutil

from app.config import _SETTINGS_DIR
from app.meta import APP_NAME, APP_VERSION

LOGS_DIR = _SETTINGS_DIR / "logs"
LOG_FILE = LOGS_DIR / "copyshift.log"
CRASH_FILE = LOGS_DIR / "crash_trace.log"

DEFAULT_DIAGNOSTICS_LOG_LINES = 50

_MAX_LOG_BYTES = 1_048_576  # 1 MB per file x 2 files = strict 2 MB ceiling
_LOG_BACKUP_COUNT = 1
_MAX_CRASH_BYTES = 262_144  # 256 KB cap on startup

_INIT_LOCK = threading.Lock()
_INITIALIZED = False
_FAULT_HANDLE: Optional[IO[str]] = None
_ACTIVE_LOG_FILE: Path = LOG_FILE
_QT_HANDLER_INSTALLED = False
_HOOKS_INSTALLED = False
_ORIG_SYS_EXCEPTHOOK = sys.excepthook

# Attach NullHandler by default (PEP 282) so library/test usage never leaks via logging.lastResort
logging.getLogger("copyshift").addHandler(logging.NullHandler())


def get_logger(name: str = "copyshift") -> logging.Logger:
    if not name or name == "copyshift":
        return logging.getLogger("copyshift")
    if name.startswith("copyshift."):
        return logging.getLogger(name)
    return logging.getLogger(f"copyshift.{name}")


def get_active_log_file() -> Path:
    return _ACTIVE_LOG_FILE


_API_KEY_REDACT_RE = re.compile(r"\bsk-[A-Za-z0-9_-]{12,}\b")


class _StatsLogHandler(logging.Handler):
    """Feeds warning/error counts into the lightweight usage statistics."""

    def emit(self, record: logging.LogRecord) -> None:  # noqa: A003
        try:
            from app.usage_stats import track_log_record

            track_log_record(record.levelname, record.levelno)
        except Exception:
            pass


def _redact_user_home(text: str) -> str:
    try:
        home = str(Path.home())
        if home and len(home) > 3:
            text = text.replace(home, "%USERPROFILE%").replace(home.replace("\\", "/"), "%USERPROFILE%")
    except Exception:
        pass
    return _API_KEY_REDACT_RE.sub("sk-***REDACTED***", text)


def init_logging(
    logs_dir: Optional[Path] = None,
    *,
    enable_faulthandler: bool = True,
    install_hooks: bool = True,
) -> logging.Logger:
    """
    Initialize rotating UTF-8 file logging (%APPDATA%\\CopyShift\\logs\\copyshift.log)
    and install crash handlers (faulthandler, sys.excepthook, threading.excepthook).
    Safe to call multiple times; idempotent unless a custom logs_dir is provided for tests.
    """
    global _INITIALIZED, _FAULT_HANDLE, _ACTIVE_LOG_FILE

    target_dir = logs_dir if logs_dir is not None else LOGS_DIR
    log_path = target_dir / LOG_FILE.name
    crash_path = target_dir / CRASH_FILE.name

    with _INIT_LOCK:
        if _INITIALIZED and logs_dir is None:
            return logging.getLogger("copyshift")

        logger = logging.getLogger("copyshift")
        logger.setLevel(logging.INFO)
        logger.propagate = False

        # Close and detach previous file handlers when re-initializing (e.g. isolated tests)
        for h in list(logger.handlers):
            logger.removeHandler(h)
            try:
                h.close()
            except Exception:
                pass

        try:
            target_dir.mkdir(parents=True, exist_ok=True)
            handler = RotatingFileHandler(
                filename=str(log_path),
                maxBytes=_MAX_LOG_BYTES,
                backupCount=_LOG_BACKUP_COUNT,
                encoding="utf-8",
                delay=True,
            )
            fmt = logging.Formatter(
                fmt="%(asctime)s [%(levelname)s] %(name)s (%(threadName)s): %(message)s",
                datefmt="%Y-%m-%d %H:%M:%S",
            )
            handler.setFormatter(fmt)
            logger.addHandler(handler)
            _ACTIVE_LOG_FILE = log_path
        except OSError:
            logger.addHandler(logging.NullHandler())

        logger.addHandler(_StatsLogHandler())

        if enable_faulthandler:
            try:
                if _FAULT_HANDLE is not None:
                    try:
                        faulthandler.disable()
                    except Exception:
                        pass
                    try:
                        _FAULT_HANDLE.close()
                    except Exception:
                        pass
                    _FAULT_HANDLE = None
                if crash_path.is_file() and crash_path.stat().st_size > _MAX_CRASH_BYTES:
                    crash_path.write_text("", encoding="utf-8")
                fh = crash_path.open("a", encoding="utf-8")
                try:
                    faulthandler.enable(file=fh, all_threads=True)
                    _FAULT_HANDLE = fh
                except Exception:
                    try:
                        fh.close()
                    except Exception:
                        pass
                    _FAULT_HANDLE = None
            except Exception:
                _FAULT_HANDLE = None

        if install_hooks:
            _install_exception_hooks()

        if logs_dir is None:
            _INITIALIZED = True

        logger.info(
            "=== %s v%s started (Python %s, Windows %s, CPU %s phys / %s log) ===",
            APP_NAME,
            APP_VERSION,
            platform.python_version(),
            platform.version(),
            psutil.cpu_count(logical=False) or "?",
            psutil.cpu_count(logical=True) or "?",
        )
        return logger


def _install_exception_hooks() -> None:
    global _HOOKS_INSTALLED
    if _HOOKS_INSTALLED:
        return
    prev_sys_hook = _ORIG_SYS_EXCEPTHOOK

    def _sys_hook(exc_type: Any, exc_val: BaseException, exc_tb: Any) -> None:
        if issubclass(exc_type, KeyboardInterrupt):
            prev_sys_hook(exc_type, exc_val, exc_tb)
            return
        log = get_logger("crash")
        tb_str = "".join(traceback.format_exception(exc_type, exc_val, exc_tb))
        log.critical("Unhandled main-thread exception:\n%s", tb_str.rstrip())
        try:
            err_file = _SETTINGS_DIR / "last_error.log"
            err_file.parent.mkdir(parents=True, exist_ok=True)
            err_file.write_text(tb_str, encoding="utf-8")
        except Exception:
            pass
        try:
            prev_sys_hook(exc_type, exc_val, exc_tb)
        except Exception:
            pass

    sys.excepthook = _sys_hook

    def _thread_hook(args: threading.ExceptHookArgs) -> None:
        if args.exc_type is SystemExit:
            return
        log = get_logger("crash.thread")
        tb_str = "".join(traceback.format_exception(args.exc_type, args.exc_value, args.exc_traceback))
        tname = getattr(args.thread, "name", "unknown")
        log.error("Unhandled exception in thread '%s':\n%s", tname, tb_str.rstrip())

    threading.excepthook = _thread_hook
    _HOOKS_INSTALLED = True


def install_qt_message_handler() -> None:
    """Route Qt warnings and criticals into copyshift.qt rotating log."""
    global _QT_HANDLER_INSTALLED
    if _QT_HANDLER_INSTALLED:
        return
    try:
        from PySide6.QtCore import QtMsgType, qInstallMessageHandler

        qt_log = get_logger("qt")

        def _qt_msg_handler(mode: QtMsgType, _context: Any, message: str) -> None:
            msg = (message or "").strip()
            if not msg:
                return
            if mode == QtMsgType.QtWarningMsg:
                qt_log.warning("%s", msg)
            elif mode in (QtMsgType.QtCriticalMsg, QtMsgType.QtFatalMsg):
                qt_log.error("%s", msg)
            else:
                qt_log.debug("%s", msg)

        qInstallMessageHandler(_qt_msg_handler)
        _QT_HANDLER_INSTALLED = True
    except Exception:
        pass


def shutdown_logging() -> None:
    """Flush and close log & faulthandler file handles cleanly on exit."""
    global _FAULT_HANDLE, _INITIALIZED, _QT_HANDLER_INSTALLED
    with _INIT_LOCK:
        if _QT_HANDLER_INSTALLED:
            try:
                from PySide6.QtCore import qInstallMessageHandler

                qInstallMessageHandler(None)
            except Exception:
                pass
            _QT_HANDLER_INSTALLED = False
        logger = logging.getLogger("copyshift")
        for h in list(logger.handlers):
            try:
                h.flush()
                h.close()
            except Exception:
                pass
            logger.removeHandler(h)
        logger.addHandler(logging.NullHandler())
        if _FAULT_HANDLE is not None:
            try:
                faulthandler.disable()
            except Exception:
                pass
            try:
                _FAULT_HANDLE.flush()
                _FAULT_HANDLE.close()
            except Exception:
                pass
            _FAULT_HANDLE = None
        _INITIALIZED = False


def build_diagnostics_report(log_file: Optional[Path] = None, max_log_lines: int = DEFAULT_DIAGNOSTICS_LOG_LINES) -> str:
    """Build a privacy-safe diagnostic summary (system, engines, AI runtime, and recent log tail)."""
    from app.converters.ai_models import get_ai_models_status, get_onnx_runtime_info
    from app.converters.capabilities import detect_capabilities

    caps = detect_capabilities()
    ai_st = get_ai_models_status()
    ort_info = get_onnx_runtime_info()

    try:
        import PySide6

        qt_ver = getattr(PySide6, "__version__", "unknown")
    except Exception:
        qt_ver = "unavailable"

    mem = psutil.virtual_memory()
    lines = [
        f"=== {APP_NAME} v{APP_VERSION} Diagnostics ===",
        f"OS: {platform.system()} {platform.release()} ({platform.version()}) · {platform.machine()}",
        f"Python: {platform.python_version()} · PySide6: {qt_ver}",
        f"CPU: {psutil.cpu_count(logical=False) or '?'} physical / {psutil.cpu_count(logical=True) or '?'} logical cores",
        f"RAM: {mem.available / (1024 ** 3):.1f} GB free / {mem.total / (1024 ** 3):.1f} GB total",
        f"Engines: HEIF={caps.heif}, AVIF={caps.avif_save}, PyMuPDF={caps.pymupdf}, "
        f"Word={bool(caps.ms_word)}, Excel={bool(caps.ms_excel)}, PPT={bool(caps.ms_powerpoint)}, "
        f"LibreOffice={bool(caps.libreoffice)}, Chromium={bool(caps.chromium)}",
        f"ONNX: available={ai_st['onnx_available']}, models={ai_st['installed_count']}/{ai_st['total_count']}, "
        f"threads={ort_info['threads']} (mode={ort_info['perf_mode']}), "
        f"providers={ort_info['available_providers']}, active={ort_info['active_provider']}",
    ]

    try:
        from app.usage_stats import snapshot_usage_stats

        st = snapshot_usage_stats()
        conv = st.get("conversions", {})
        top_fmt = sorted(conv.get("by_format", {}).items(), key=lambda kv: -kv[1])[:6]
        top_preset = sorted(conv.get("by_preset", {}).items(), key=lambda kv: -kv[1])[:6]
        features = sorted(st.get("features", {}).items(), key=lambda kv: -kv[1])[:6]
        pages = sorted(st.get("pages", {}).items(), key=lambda kv: -kv[1])[:6]
        log_cnt = st.get("log", {})
        lines.append(
            f"Usage: sessions={st.get('sessions', 0)}, conversions={conv.get('total', 0)} "
            f"(files={conv.get('files', 0)}, failed={conv.get('failed', 0)}), "
            f"by_format={top_fmt}, by_preset={top_preset}, features={features}, pages={pages}, "
            f"log_errors={log_cnt.get('errors', 0)} / warnings={log_cnt.get('warnings', 0)}"
        )
    except Exception:
        pass

    src_log = log_file if log_file is not None else _ACTIVE_LOG_FILE
    if src_log.is_file():
        try:
            raw_lines = src_log.read_text(encoding="utf-8", errors="replace").splitlines()
            tail = raw_lines[-max_log_lines:] if max_log_lines > 0 else []
            lines.append("")
            lines.append(f"--- Last {len(tail)} log lines ({src_log.name}) ---")
            lines.extend(_redact_user_home(ln) for ln in tail)
        except OSError:
            pass
    else:
        lines.append("")
        lines.append("--- Log file not yet created ---")

    return "\n".join(lines)
