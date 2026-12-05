"""Single-Instance IPC for CopyShift (Windows Named Mutex + authenticated localhost push)."""
from __future__ import annotations

import ctypes
import json
import os
import secrets
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional

import psutil

MUTEX_NAME = "Local\\CopyShift_SingleInstance_v1"
ERROR_ALREADY_EXISTS = 183

_INSTANCE_DIR = Path(os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()) / "CopyShift"
INSTANCE_STATE_FILE = _INSTANCE_DIR / "instance.json"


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

        handle = kernel32.CreateMutexW(None, False, self._mutex_name)
        last_err = ctypes.get_last_error()
        if not handle:
            # Cannot create mutex — fall back to running standalone so the user isn't blocked
            self._is_primary = True
            return True

        if last_err == ERROR_ALREADY_EXISTS:
            kernel32.CloseHandle(handle)
            self._handle = None
            self._is_primary = False
            return False

        self._handle = int(handle)
        self._is_primary = True
        return True

    def publish(self, port: int, token: str) -> None:
        """Atomically record the running primary instance's port and auth token."""
        if not self._is_primary:
            return
        payload = {
            "pid": os.getpid(),
            "port": int(port),
            "token": token,
            "started_at": time.time(),
        }
        try:
            self._state_file.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._state_file.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, self._state_file)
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
                ctypes.windll.kernel32.CloseHandle(ctypes.c_void_p(self._handle))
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
        return {"pid": pid, "port": port, "token": token}
    except Exception:
        return None


def forward_to_running_instance(
    paths: List[Path],
    focus: bool = True,
    timeout: float = 4.5,
    state_file: Path = INSTANCE_STATE_FILE,
) -> bool:
    """
    Forward CLI file/folder paths (and window-focus request) to the already-running
    CopyShift instance via authenticated localhost HTTP, bypassing any Windows system proxy.
    Retries briefly to coalesce simultaneous multi-file launches from Explorer context menu.
    """
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    body_bytes = json.dumps(
        {
            "paths": [str(Path(p).resolve()) for p in paths],
            "focus": bool(focus),
        },
        ensure_ascii=False,
    ).encode("utf-8")

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        info = read_instance_state(state_file=state_file)
        if info:
            url = f"http://127.0.0.1:{info['port']}/api/internal/ingest"
            req = urllib.request.Request(
                url,
                data=body_bytes,
                method="POST",
                headers={
                    "Content-Type": "application/json",
                    "X-CopyShift-Token": info["token"],
                },
            )
            try:
                with opener.open(req, timeout=1.8) as resp:
                    if 200 <= resp.status < 300:
                        return True
            except (urllib.error.URLError, OSError, TimeoutError):
                pass
        time.sleep(0.12)
    return False
