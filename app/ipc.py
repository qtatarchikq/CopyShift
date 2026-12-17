"""Single-Instance IPC for CopyShift (Windows Named Mutex + authenticated localhost JSON socket)."""
from __future__ import annotations

import ctypes
import hmac
import json
import os
import secrets
import socket
import socketserver
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

import psutil

MUTEX_NAME = "Local\\CopyShift_SingleInstance_v1"
ERROR_ALREADY_EXISTS = 183

_INSTANCE_DIR = Path(os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()) / "CopyShift"
INSTANCE_STATE_FILE = _INSTANCE_DIR / "instance.json"

_REQUEST_READ_TIMEOUT_SECONDS = 3.0
_MAX_REQUEST_LINE_BYTES = 2 * 1024 * 1024
_MAX_FORWARDED_PATHS = 500

DEFAULT_FORWARD_TIMEOUT_SECONDS = 4.5
_CONNECT_TIMEOUT_SECONDS = 1.8
_RESPONSE_TIMEOUT_SECONDS = 2.0
_MAX_RESPONSE_BYTES = 4096
_RECV_CHUNK_BYTES = 1024
_RETRY_DELAY_SECONDS = 0.12


def generate_ipc_token() -> str:
    return secrets.token_hex(16)


class SingleInstanceGuard:
    """Acquires a per-user Windows Named Mutex and publishes local IPC connection metadata."""

    def __init__(
        self,
        mutex_name: str = MUTEX_NAME,
        state_file: Path = INSTANCE_STATE_FILE,
    ) -> None:
        self._mutex_name = mutex_name
        self._state_file = state_file
        self._handle: Optional[int] = None
        self._is_primary = False

    @property
    def is_primary(self) -> bool:
        return self._is_primary

    def acquire(self) -> bool:
        """Return True if this process is the primary CopyShift instance, False if another is running."""
        if os.name != "nt":
            self._is_primary = True
            return True

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
        kernel32.CreateMutexW.restype = ctypes.c_void_p
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        kernel32.CloseHandle.restype = ctypes.c_bool

        handle = kernel32.CreateMutexW(None, False, self._mutex_name)
        last_err = ctypes.get_last_error()
        if not handle:
            self._is_primary = True
            return True

        if last_err == ERROR_ALREADY_EXISTS:
            kernel32.CloseHandle(ctypes.c_void_p(handle))
            self._handle = None
            self._is_primary = False
            return False

        self._handle = int(handle)
        self._is_primary = True
        return True

    def publish(self, port: int, token: str) -> None:
        """Atomically record the running primary instance's localhost IPC port and auth token."""
        if not self._is_primary:
            return
        payload = {
            "pid": os.getpid(),
            "port": int(port),
            "token": token,
            "protocol": "json-tcp-v2",
            "started_at": time.time(),
        }
        try:
            self._state_file.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._state_file.with_name(f"{self._state_file.name}.{os.getpid()}.{threading.get_ident()}.tmp")
            try:
                tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
                os.replace(tmp, self._state_file)
            finally:
                tmp.unlink(missing_ok=True)
        except OSError:
            pass

    def release(self) -> None:
        """Remove instance metadata (if owned by this PID) and release the Named Mutex."""
        if self._is_primary:
            try:
                if self._state_file.is_file():
                    data = json.loads(self._state_file.read_text(encoding="utf-8"))
                    if isinstance(data, dict) and data.get("pid") == os.getpid():
                        self._state_file.unlink(missing_ok=True)
            except Exception:
                pass

        if self._handle and os.name == "nt":
            try:
                k32 = ctypes.WinDLL("kernel32", use_last_error=True)
                k32.CloseHandle.argtypes = [ctypes.c_void_p]
                k32.CloseHandle.restype = ctypes.c_bool
                k32.CloseHandle(ctypes.c_void_p(self._handle))
            except Exception:
                pass
            self._handle = None
        self._is_primary = False


def read_instance_state(state_file: Path = INSTANCE_STATE_FILE) -> Optional[Dict[str, Any]]:
    """Read and validate the active primary instance state (verifying the PID is still alive)."""
    try:
        if not state_file.is_file():
            return None
        data = json.loads(state_file.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return None
        pid = int(data.get("pid") or 0)
        port = int(data.get("port") or 0)
        token = str(data.get("token") or "")
        if pid <= 0 or port <= 0 or not token:
            return None
        if not psutil.pid_exists(pid):
            return None
        return {
            "pid": pid,
            "port": port,
            "token": token,
            "protocol": str(data.get("protocol") or "json-tcp-v2"),
        }
    except Exception:
        return None


class _LocalIPCServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(
        self,
        token: str,
        on_ingest: Callable[[List[Path], bool], None],
        max_concurrent: int = 8,
    ) -> None:
        self._ipc_token = token
        self._on_ingest = on_ingest
        self._conn_sem = threading.BoundedSemaphore(max(1, int(max_concurrent)))
        super().__init__(("127.0.0.1", 0), _LocalIPCHandler)


class _LocalIPCHandler(socketserver.StreamRequestHandler):
    def handle(self) -> None:
        srv: _LocalIPCServer = self.server  # type: ignore[assignment]
        if not srv._conn_sem.acquire(blocking=False):
            try:
                self._reply({"ok": False, "error": "busy"})
            except Exception:
                pass
            return
        try:
            self.request.settimeout(_REQUEST_READ_TIMEOUT_SECONDS)
            raw = self.rfile.readline(_MAX_REQUEST_LINE_BYTES)
            if not raw:
                return
            payload = json.loads(raw.decode("utf-8"))
            if not isinstance(payload, dict):
                self._reply({"ok": False, "error": "invalid"})
                return
            token = str(payload.get("token") or "")
            if not token or not hmac.compare_digest(token, srv._ipc_token):
                self._reply({"ok": False, "error": "forbidden"})
                return
            raw_paths = payload.get("paths")
            paths: List[Path] = []
            if isinstance(raw_paths, list):
                for item in raw_paths[:_MAX_FORWARDED_PATHS]:
                    try:
                        p = Path(str(item))
                        if p.exists():
                            paths.append(p)
                    except (OSError, ValueError):
                        continue
            focus = bool(payload.get("focus", True))
            try:
                srv._on_ingest(paths, focus)
            except Exception:
                pass
            self._reply({"ok": True, "count": len(paths)})
        except Exception:
            try:
                self._reply({"ok": False, "error": "bad_request"})
            except Exception:
                pass
        finally:
            srv._conn_sem.release()

    def _reply(self, obj: Dict[str, Any]) -> None:
        self.wfile.write((json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8"))
        self.wfile.flush()


class LocalIPCListener:
    """Zero-HTTP authenticated loopback IPC listener for single-instance file handoff."""

    def __init__(
        self,
        token: str,
        on_ingest: Callable[[List[Path], bool], None],
    ) -> None:
        self._server = _LocalIPCServer(token=token, on_ingest=on_ingest)
        self._thread: Optional[threading.Thread] = None

    @property
    def port(self) -> int:
        return int(self._server.server_address[1])

    def start(self) -> int:
        self._thread = threading.Thread(
            target=self._server.serve_forever,
            kwargs={"poll_interval": 0.25},
            name="copyshift-ipc",
            daemon=True,
        )
        self._thread.start()
        return self.port

    def stop(self) -> None:
        t = self._thread
        self._thread = None
        try:
            if t is not None:
                self._server.shutdown()
        except Exception:
            pass
        finally:
            try:
                self._server.server_close()
            except Exception:
                pass
        if t is not None and t.is_alive():
            t.join(timeout=1.5)


def forward_to_running_instance(
    paths: List[Path],
    focus: bool = True,
    timeout: float = DEFAULT_FORWARD_TIMEOUT_SECONDS,
    state_file: Path = INSTANCE_STATE_FILE,
) -> bool:
    """
    Forward CLI file/folder paths (and window-focus request) to the already-running
    CopyShift instance via authenticated loopback JSON TCP (zero HTTP overhead).
    """
    resolved_paths = [str(Path(p).resolve()) for p in paths]
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        info = read_instance_state(state_file=state_file)
        if info:
            packet = (
                json.dumps(
                    {
                        "token": info["token"],
                        "paths": resolved_paths,
                        "focus": bool(focus),
                    },
                    ensure_ascii=False,
                )
                + "\n"
            ).encode("utf-8")
            try:
                with socket.create_connection(("127.0.0.1", int(info["port"])), timeout=_CONNECT_TIMEOUT_SECONDS) as sock:
                    sock.settimeout(_RESPONSE_TIMEOUT_SECONDS)
                    sock.sendall(packet)
                    resp_raw = b""
                    while not resp_raw.endswith(b"\n") and len(resp_raw) < _MAX_RESPONSE_BYTES:
                        chunk = sock.recv(_RECV_CHUNK_BYTES)
                        if not chunk:
                            break
                        resp_raw += chunk
                    if resp_raw:
                        resp = json.loads(resp_raw.decode("utf-8", errors="ignore"))
                        if isinstance(resp, dict) and resp.get("ok"):
                            return True
            except OSError:
                pass
            except Exception:
                pass
        time.sleep(_RETRY_DELAY_SECONDS)
    return False
