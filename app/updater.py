"""GitHub Releases auto-updater for CopyShift (installed Setup + portable single-exe, auto-restart)."""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from app.config import APP_DIR, IS_FROZEN, get_update_prefs, save_update_prefs
from app.converters.ai_models import has_all_bundled_models
from app.logging_setup import get_logger
from app.meta import APP_NAME, APP_VERSION, GITHUB_RELEASES_API, GITHUB_REPO_URL
from app.models import UpdateStatus
from app.usage_stats import track

_LOG = get_logger("updater")

_ALLOWED_DOWNLOAD_HOSTS = (
    "github.com",
    "objects.githubusercontent.com",
    "release-assets.githubusercontent.com",
    "github-releases.githubusercontent.com",
)

_PYINSTALLER_ENV_KEYS = (
    "_MEIPASS",
    "_MEIPASS2",
    "PYTHONHOME",
    "PYTHONPATH",
    "QT_PLUGIN_PATH",
    "QT_QPA_PLATFORM_PLUGIN_PATH",
    "TCL_LIBRARY",
    "TK_LIBRARY",
)

_API_TIMEOUT_SECONDS = 10.0
_DOWNLOAD_SOCKET_TIMEOUT_SECONDS = 30.0
_DOWNLOAD_CHUNK_SIZE = 128 * 1024
_SHA256_CHUNK_SIZE = 1024 * 1024
_MIN_INSTALLER_FILE_BYTES = 1024 * 1024
_SECONDS_PER_HOUR = 3600.0
_STALE_PART_MAX_AGE_SECONDS = 3600.0

_SETUP_SILENT_FLAGS = (
    "/VERYSILENT",
    "/SP-",
    "/SUPPRESSMSGBOXES",
    "/NORESTART",
    "/CLOSEAPPLICATIONS",
    "/AUTORESTART=1",
)


def parse_semver(raw: str) -> Tuple[int, int, int]:
    """Parse version strings like 'v2.0.1', '2.0.1-rc1', '2.0' into a 3-tuple of ints."""
    cleaned = (raw or "").strip().lstrip("vV")
    cleaned = re.split(r"[-+]", cleaned, maxsplit=1)[0]
    nums = re.findall(r"\d+", cleaned)
    parts = [int(x) for x in nums[:3]]
    while len(parts) < 3:
        parts.append(0)
    return (parts[0], parts[1], parts[2])


def is_newer_version(latest: str, current: str = APP_VERSION) -> bool:
    return parse_semver(latest) > parse_semver(current)


_UPDATE_EXE_VER_RE = re.compile(r"(?:^|[_-])v?(\d+\.\d+\.\d+)(?:[_.-]|$)", re.IGNORECASE)


def get_updates_dir() -> Path:
    return Path(tempfile.gettempdir()) / "CopyShift_Updates"


def cleanup_old_updates(
    current_version: str = APP_VERSION,
    *,
    updates_dir: Optional[Path] = None,
    max_age_hours: float = 24.0,
    part_max_age_seconds: float = _STALE_PART_MAX_AGE_SECONDS,
) -> Tuple[int, int]:
    """
    Safely remove leftover updater installers, partial downloads, and swap scripts from %TEMP%\\CopyShift_Updates.
    - Deletes stale *.part, *.cmd, *.ps1 files older than `part_max_age_seconds` (default 1h).
    - Deletes CopyShift *.exe installers whose embedded version <= current_version OR older than `max_age_hours` (24h).
    - Keeps freshly downloaded installers for a strictly newer version (< 24h old) untouched.
    Returns (removed_file_count, freed_bytes).
    """
    target_dir = updates_dir if updates_dir is not None else get_updates_dir()
    if not target_dir.is_dir():
        return 0, 0

    now_ts = time.time()
    max_age_sec = max(0.0, float(max_age_hours)) * _SECONDS_PER_HOUR
    part_age_sec = max(0.0, float(part_max_age_seconds))
    cur_ver = parse_semver(current_version)

    removed = 0
    freed = 0

    try:
        entries = list(target_dir.iterdir())
    except OSError:
        return 0, 0

    for item in entries:
        if not item.is_file():
            continue
        try:
            st = item.stat()
        except OSError:
            continue

        age = max(0.0, now_ts - st.st_mtime)
        low_name = item.name.lower()
        should_delete = False

        if low_name.endswith((".part", ".cmd", ".ps1")):
            if age >= part_age_sec:
                should_delete = True
        elif low_name.endswith(".exe"):
            m = _UPDATE_EXE_VER_RE.search(item.stem)
            if m:
                file_ver = parse_semver(m.group(1))
                if file_ver <= cur_ver or age >= max_age_sec:
                    should_delete = True
            elif age >= max_age_sec:
                should_delete = True

        if should_delete:
            try:
                sz = int(st.st_size)
                item.unlink()
                removed += 1
                freed += sz
            except OSError:
                pass

    try:
        if target_dir.is_dir() and not any(target_dir.iterdir()):
            target_dir.rmdir()
    except OSError:
        pass

    return removed, freed


def is_trusted_github_url(url: str) -> bool:
    try:
        parsed = urllib.parse.urlparse(url)
    except Exception:
        return False
    if parsed.scheme != "https":
        return False
    host = (parsed.hostname or "").lower()
    return any(host == h or host.endswith(f".{h}") for h in _ALLOWED_DOWNLOAD_HOSTS)


def is_installed_app(app_dir: Optional[Path] = None, frozen: Optional[bool] = None) -> bool:
    """Return True when running from an Inno Setup installed directory (vs portable single-file .exe)."""
    is_frz = IS_FROZEN if frozen is None else bool(frozen)
    if not is_frz:
        return False
    base = app_dir or APP_DIR
    return (base / "unins000.exe").is_file() or (base / "_internal").is_dir()


def is_portable_single_exe(app_dir: Optional[Path] = None, frozen: Optional[bool] = None) -> bool:
    """Return True when running as a standalone PyInstaller one-file portable executable."""
    is_frz = IS_FROZEN if frozen is None else bool(frozen)
    if not is_frz:
        return False
    return not is_installed_app(app_dir=app_dir, frozen=is_frz)


def should_prefer_delta_update(
    current_version: str,
    latest_version: str,
    *,
    installed: bool,
    models_complete: bool,
) -> bool:
    """
    Use the lightweight model-less delta updater when moving to a newer release of the
    same major line (e.g. 2.3.6 -> 2.4.0) inside an installed copy with a complete model
    set: the delta installer in `installer/CopyShift.iss` never touches bundled models,
    so only program files are replaced.
    Cross-major upgrades always download the full Setup installer.
    """
    if not (installed and models_complete):
        return False
    cur = parse_semver(current_version)
    lat = parse_semver(latest_version)
    return cur[0] == lat[0] and lat > cur


def _select_release_assets(
    assets: list[Dict[str, Any]],
    prefer_portable: bool = False,
    prefer_delta_update: bool = False,
) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]], str]:
    """
    Pick the optimal Windows update asset (`update` fast delta, `setup` full, or `portable` single-exe)
    and optional SHA256SUMS.txt asset.
    Returns (chosen_asset, checksum_asset, mode) where mode is 'setup' or 'portable'.
    """
    update_asset: Optional[Dict[str, Any]] = None
    setup_asset: Optional[Dict[str, Any]] = None
    portable_asset: Optional[Dict[str, Any]] = None
    checksum_asset: Optional[Dict[str, Any]] = None

    for a in assets:
        if not isinstance(a, dict):
            continue
        name = str(a.get("name") or "")
        low = name.lower()
        dl = str(a.get("browser_download_url") or "")
        if not dl or not is_trusted_github_url(dl):
            continue
        if low in ("sha256sums.txt", "checksums.txt", "sha256.txt"):
            checksum_asset = a
        elif low.endswith(".exe") and "update" in low:
            update_asset = a
        elif low.endswith(".exe") and ("setup" in low or "installer" in low):
            setup_asset = a
        elif low.endswith(".exe") and portable_asset is None:
            portable_asset = a

    if prefer_portable and portable_asset is not None:
        return portable_asset, checksum_asset, "portable"
    if prefer_delta_update and update_asset is not None:
        return update_asset, checksum_asset, "setup"
    if setup_asset is not None:
        return setup_asset, checksum_asset, "setup"
    if update_asset is not None:
        return update_asset, checksum_asset, "setup"
    if portable_asset is not None:
        return portable_asset, checksum_asset, "portable"
    return None, checksum_asset, "setup"


def _select_installer_asset(assets: list[Dict[str, Any]]) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
    """Backwards-compatible helper returning (setup_or_exe_asset, checksum_asset)."""
    chosen, chk, _ = _select_release_assets(assets, prefer_portable=False)
    return chosen, chk


def parse_sha256_for_file(text: str, filename: str) -> Optional[str]:
    target = filename.lower()
    for line in (text or "").splitlines():
        line = line.lstrip("\ufeff").strip()
        if not line or line.startswith("#"):
            continue
        m = re.match(r"^([0-9a-fA-F]{64})\s+\*?(.+)$", line)
        if not m:
            continue
        digest, fname = m.group(1).lower(), Path(m.group(2).strip()).name.lower()
        if fname == target:
            return digest
    return None


def _compute_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            chunk = f.read(_SHA256_CHUNK_SIZE)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest().lower()


def is_dir_writable(directory: Path) -> bool:
    """Return True when a probe file can be created inside *directory* (silent update preflight)."""
    try:
        probe = Path(directory) / f".copyshift-write-probe-{os.getpid()}"
        probe.write_bytes(b"x")
        probe.unlink(missing_ok=True)
        return True
    except OSError:
        return False


def build_clean_child_env(base_env: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    """
    Strip PyInstaller / Qt runtime environment variables before launching an updater or
    restarted CopyShift process so the new version boots in a pristine Windows environment.
    """
    env = dict(os.environ if base_env is None else base_env)
    for key in _PYINSTALLER_ENV_KEYS:
        env.pop(key, None)

    meipass = getattr(sys, "_MEIPASS", None)
    internal_dir = str((APP_DIR / "_internal").resolve()).lower()
    meipass_low = str(Path(meipass).resolve()).lower() if meipass else ""
    if "PATH" in env:
        parts = env["PATH"].split(os.pathsep)
        cleaned: List[str] = []
        for seg in parts:
            norm = seg.strip().rstrip("\\/").lower()
            if not norm:
                continue
            if meipass_low and norm == meipass_low.rstrip("\\/"):
                continue
            if IS_FROZEN and norm == internal_dir.rstrip("\\/"):
                continue
            cleaned.append(seg)
        env["PATH"] = os.pathsep.join(cleaned)
    return env


def build_setup_install_args(
    installer_path: Path,
    install_dir: Optional[Path] = None,
) -> List[str]:
    """Build deterministic fully-silent Inno Setup upgrade flags including explicit auto-restart.

    `/VERYSILENT` (unlike `/SILENT`) hides even the installation progress window, so the
    updater closes CopyShift quietly, installs in the background, and relaunches it.
    """
    args = [str(installer_path), *_SETUP_SILENT_FLAGS]
    if install_dir is not None:
        args.append(f"/DIR={install_dir}")
    return args


def _build_portable_swap_script(
    old_pid: int,
    new_exe: Path,
    target_exe: Path,
) -> str:
    """
    Generate a Unicode-safe PowerShell helper script that waits for the old portable CopyShift.exe
    to exit, replaces it atomically with the verified download, and relaunches it cleanly.
    """
    def _ps_quote(val: str) -> str:
        return "'" + val.replace("'", "''") + "'"

    return (
        "$ErrorActionPreference = 'SilentlyContinue'\n"
        f"$oldPid = {int(old_pid)}\n"
        f"$src = {_ps_quote(str(new_exe))}\n"
        f"$dst = {_ps_quote(str(target_exe))}\n"
        "$deadline = (Get-Date).AddSeconds(20)\n"
        "while ((Get-Date) -lt $deadline) {\n"
        "  if (-not (Get-Process -Id $oldPid -ErrorAction SilentlyContinue)) { break }\n"
        "  Start-Sleep -Milliseconds 200\n"
        "}\n"
        "$copied = $false\n"
        "for ($i = 0; $i -lt 30; $i++) {\n"
        "  try {\n"
        "    Copy-Item -LiteralPath $src -Destination $dst -Force -ErrorAction Stop\n"
        "    $copied = $true\n"
        "    break\n"
        "  } catch {\n"
        "    Start-Sleep -Milliseconds 300\n"
        "  }\n"
        "}\n"
        "if ($copied) {\n"
        "  Remove-Item -LiteralPath $src -Force -ErrorAction SilentlyContinue\n"
        "  Start-Process -FilePath $dst -ArgumentList '--after-update'\n"
        "} else {\n"
        "  Start-Process -FilePath $src -ArgumentList '--after-update'\n"
        "}\n"
        "Remove-Item -LiteralPath $MyInvocation.MyCommand.Path -Force -ErrorAction SilentlyContinue\n"
    )


class GitHubUpdaterService:
    """Checks GitHub Releases, streams verified downloads, and runs clean auto-restarting upgrades."""

    def __init__(
        self,
        api_url: str = GITHUB_RELEASES_API,
        repo_url: str = GITHUB_REPO_URL,
        current_version: str = APP_VERSION,
        on_status_change: Optional[Callable[[UpdateStatus], None]] = None,
    ) -> None:
        self._api_url = api_url
        self._repo_url = repo_url
        self._current_version = current_version
        self._on_status_change = on_status_change
        self._on_prepare_exit: Optional[Callable[[], None]] = None
        self._on_request_exit: Optional[Callable[[], None]] = None

        self._lock = threading.Lock()
        self._shutdown_event = threading.Event()
        self._download_url: str = ""
        self._checksum_url: str = ""
        self._install_mode: str = "setup"  # "setup" | "portable"
        self._checking = False
        self._downloading = False
        self._cancel_download = threading.Event()

        prefs = get_update_prefs()
        self._state = UpdateStatus(
            status="idle",
            current_version=current_version,
            check_on_start=bool(prefs.get("check_on_start", True)),
            html_url=f"{repo_url}/releases",
        )

    def set_callbacks(
        self,
        on_status_change: Optional[Callable[[UpdateStatus], None]] = None,
        on_request_exit: Optional[Callable[[], None]] = None,
        on_prepare_exit: Optional[Callable[[], None]] = None,
    ) -> None:
        if on_status_change is not None:
            self._on_status_change = on_status_change
        if on_request_exit is not None:
            self._on_request_exit = on_request_exit
        if on_prepare_exit is not None:
            self._on_prepare_exit = on_prepare_exit

    def get_status(self) -> UpdateStatus:
        with self._lock:
            return self._state.model_copy(deep=True)

    def set_check_on_start(self, enabled: bool) -> UpdateStatus:
        save_update_prefs(enabled)
        with self._lock:
            self._state.check_on_start = bool(enabled)
            snap = self._state.model_copy(deep=True)
        self._emit(snap)
        return snap

    def _emit(self, snap: UpdateStatus) -> None:
        cb = self._on_status_change
        if cb:
            try:
                cb(snap)
            except Exception:
                pass

    def check_in_background_if_enabled(self, delay_sec: float = 4.0) -> None:
        """Silently check GitHub Releases shortly after startup without blocking boot or nagging offline users."""
        prefs = get_update_prefs()
        if not prefs.get("check_on_start", True):
            return

        def _worker() -> None:
            if self._shutdown_event.wait(delay_sec):
                return
            self.check_for_updates(silent=True)

        threading.Thread(target=_worker, name="copyshift-update-check", daemon=True).start()

    def shutdown(self) -> None:
        """Cancel pending startup check delay and detach UI callbacks cleanly on app exit."""
        self._shutdown_event.set()
        self._cancel_download.set()
        self._on_status_change = None
        self._on_request_exit = None
        self._on_prepare_exit = None

    def check_for_updates(self, silent: bool = False) -> UpdateStatus:
        track("updates", name="checks")
        emit_checking: Optional[UpdateStatus] = None
        with self._lock:
            if self._downloading or self._checking:
                snap = self._state.model_copy(deep=True)
                busy = True
            else:
                busy = False
                self._checking = True
                if not silent:
                    self._state.status = "checking"
                    self._state.message = "Проверяем обновления на GitHub…"
                    emit_checking = self._state.model_copy(deep=True)

        if busy:
            if not silent:
                self._emit(snap)
            return snap
        if emit_checking is not None:
            self._emit(emit_checking)

        try:
            req = urllib.request.Request(
                self._api_url,
                headers={
                    "Accept": "application/vnd.github+json",
                    "User-Agent": f"{APP_NAME}/{self._current_version}",
                    "Cache-Control": "no-cache",
                    "Pragma": "no-cache",
                },
            )
            now_str = datetime.now().strftime("%H:%M")

            try:
                with urllib.request.urlopen(req, timeout=_API_TIMEOUT_SECONDS) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as exc:
                if exc.code == 404:
                    return self._finish_check(
                        status="up_to_date",
                        update_available=False,
                        message="Вы используете актуальную версию (релизов на GitHub пока нет).",
                        checked_at=now_str,
                        silent=silent,
                    )
                if exc.code == 403:
                    return self._finish_check(
                        status="error",
                        update_available=False,
                        message="GitHub временно ограничил запросы — попробуйте проверить через пару минут.",
                        checked_at=now_str,
                        silent=silent,
                    )
                return self._finish_check(
                    status="error",
                    update_available=False,
                    message=f"GitHub вернул ошибку HTTP {exc.code}.",
                    checked_at=now_str,
                    silent=silent,
                )
            except (urllib.error.URLError, OSError, TimeoutError):
                return self._finish_check(
                    status="offline",
                    update_available=False,
                    message="Нет подключения к интернету — CopyShift работает полностью локально.",
                    checked_at=now_str,
                    silent=silent,
                )
            except Exception:
                return self._finish_check(
                    status="error",
                    update_available=False,
                    message="Не удалось разобрать ответ от GitHub.",
                    checked_at=now_str,
                    silent=silent,
                )

            if not isinstance(data, dict):
                return self._finish_check(
                    status="error",
                    update_available=False,
                    message="Не удалось разобрать ответ от GitHub.",
                    checked_at=now_str,
                    silent=silent,
                )

            tag = str(data.get("tag_name") or "").strip()
            latest_ver = tag.lstrip("vV") or self._current_version
            html_url = str(data.get("html_url") or f"{self._repo_url}/releases")
            if not is_trusted_github_url(html_url):
                html_url = f"{self._repo_url}/releases"

            release_name = str(data.get("name") or tag or f"v{latest_ver}").strip()
            release_notes = str(data.get("body") or "").strip()[:1500]
            published_at = str(data.get("published_at") or "")[:10]
            raw_assets = data.get("assets")
            assets: List[Dict[str, Any]] = raw_assets if isinstance(raw_assets, list) else []

            installed = is_installed_app()
            prefer_portable = is_portable_single_exe()
            prefer_delta = should_prefer_delta_update(
                self._current_version,
                latest_ver,
                installed=installed,
                models_complete=has_all_bundled_models(),
            )
            installer_asset, checksum_asset, mode = _select_release_assets(
                assets,
                prefer_portable=prefer_portable,
                prefer_delta_update=prefer_delta,
            )
            if installed and mode == "portable":
                # Never launch portable CopyShift.exe with Inno Setup flags on an installed app
                installer_asset = None

            has_update = is_newer_version(latest_ver, self._current_version)
            asset_name = str(installer_asset.get("name") or "") if installer_asset else ""
            try:
                asset_size = int(installer_asset.get("size") or 0) if installer_asset else 0
            except (TypeError, ValueError):
                asset_size = 0
            dl_url = str(installer_asset.get("browser_download_url") or "") if installer_asset else ""
            chk_url = str(checksum_asset.get("browser_download_url") or "") if checksum_asset else ""

            with self._lock:
                self._download_url = dl_url
                self._checksum_url = chk_url
                self._install_mode = mode
                self._state.latest_version = latest_ver
                self._state.update_available = has_update
                self._state.release_name = release_name
                self._state.release_notes = release_notes
                self._state.published_at = published_at
                self._state.html_url = html_url
                self._state.asset_name = asset_name
                self._state.asset_size = asset_size
                self._state.can_auto_install = bool(has_update and dl_url and os.name == "nt")
                self._state.checked_at = now_str
                if has_update and dl_url:
                    self._state.status = "available"
                    self._state.message = f"Доступна новая версия v{latest_ver}!"
                elif has_update and not dl_url:
                    self._state.status = "available"
                    self._state.message = (
                        f"Вышла версия v{latest_ver}, но установщик ещё собирается на GitHub — "
                        "проверьте через пару минут или откройте страницу релизов."
                    )
                else:
                    self._state.status = "up_to_date"
                    self._state.message = f"У вас установлена последняя версия (v{self._current_version})."
                snap = self._state.model_copy(deep=True)

            if not silent or has_update:
                self._emit(snap)
            return snap
        finally:
            with self._lock:
                self._checking = False

    def _finish_check(
        self,
        *,
        status: str,
        update_available: bool,
        message: str,
        checked_at: str,
        silent: bool,
    ) -> UpdateStatus:
        with self._lock:
            if silent and status in ("offline", "error"):
                return self._state.model_copy(deep=True)
            self._state.status = status  # type: ignore[assignment]
            self._state.update_available = update_available
            self._state.message = message
            self._state.checked_at = checked_at
            snap = self._state.model_copy(deep=True)
        self._emit(snap)
        return snap

    def cancel_download(self) -> UpdateStatus:
        """Abort an in-flight download; the worker restores the "available" state for retry."""
        with self._lock:
            if self._downloading:
                self._cancel_download.set()
                self._state.message = "Отменяем загрузку обновления…"
            snap = self._state.model_copy(deep=True)
        self._emit(snap)
        return snap

    def start_download_and_install(self) -> UpdateStatus:
        track("updates", name="installs")
        with self._lock:
            if self._downloading:
                return self._state.model_copy(deep=True)
            if not self._state.update_available or not self._download_url:
                raise ValueError("Нет доступного файла обновления для загрузки.")
            if not is_trusted_github_url(self._download_url):
                raise ValueError("Недоверенный URL загрузки обновления.")
            if self._install_mode != "portable" and is_installed_app() and not is_dir_writable(APP_DIR):
                raise ValueError(
                    "Нет прав на запись в папку установки — скачайте установщик со страницы релизов вручную."
                )

            self._downloading = True
            self._cancel_download.clear()
            self._state.status = "downloading"
            self._state.downloaded_bytes = 0
            self._state.total_bytes = self._state.asset_size
            self._state.progress_pct = 0
            self._state.message = f"Скачиваем {self._state.asset_name}…"
            dl_url = self._download_url
            chk_url = self._checksum_url
            asset_name = self._state.asset_name or f"CopyShift_Setup_{self._state.latest_version}.exe"
            asset_size = int(self._state.asset_size or 0)
            mode = self._install_mode
            snap = self._state.model_copy(deep=True)

        self._emit(snap)
        threading.Thread(
            target=self._download_worker,
            args=(dl_url, chk_url, asset_name, mode, asset_size),
            name="copyshift-update-download",
            daemon=True,
        ).start()
        return snap

    def _download_worker(
        self,
        dl_url: str,
        chk_url: str,
        asset_name: str,
        mode: str,
        expected_asset_size: int = 0,
    ) -> None:
        part_path: Optional[Path] = None
        try:
            update_dir = get_updates_dir()
            update_dir.mkdir(parents=True, exist_ok=True)
            # Clean stale aborted .part downloads older than 1 hour
            now_ts = time.time()
            for old_part in update_dir.glob("*.part"):
                try:
                    if now_ts - old_part.stat().st_mtime > _STALE_PART_MAX_AGE_SECONDS:
                        old_part.unlink(missing_ok=True)
                except OSError:
                    pass
            safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(asset_name).name)
            if not safe_name.lower().endswith(".exe"):
                safe_name += ".exe"
            nonce = int(time.time())
            part_path = update_dir / f"{safe_name}.{nonce}.part"
            final_path = update_dir / safe_name

            # Strict SHA-256 verification whenever SHA256SUMS.txt is published with the GitHub Release
            expected_sha256: Optional[str] = None
            if chk_url:
                if not is_trusted_github_url(chk_url):
                    raise ValueError("Недоверенный адрес файла контрольных сумм SHA-256.")
                try:
                    chk_req = urllib.request.Request(
                        chk_url,
                        headers={
                            "User-Agent": f"{APP_NAME}/{self._current_version}",
                            "Cache-Control": "no-cache",
                        },
                    )
                    with urllib.request.urlopen(chk_req, timeout=_API_TIMEOUT_SECONDS) as resp:
                        if not is_trusted_github_url(resp.geturl()):
                            raise ValueError("Перенаправление SHA256SUMS.txt на недоверенный адрес.")
                        expected_sha256 = parse_sha256_for_file(
                            resp.read().decode("utf-8-sig", errors="ignore"),
                            asset_name,
                        )
                except Exception as exc:
                    _LOG.warning("Failed to fetch SHA256SUMS.txt for %s: %s", asset_name, exc)
                    raise ValueError(
                        "Не удалось проверить контрольную сумму SHA-256 релиза — установка отменена ради безопасности."
                    ) from exc
                if not expected_sha256:
                    _LOG.warning("SHA256SUMS.txt has no matching entry for %s", asset_name)
                    raise ValueError(
                        f"В SHA256SUMS.txt отсутствует контрольная сумма для {asset_name} — установка отменена."
                    )

            req = urllib.request.Request(dl_url, headers={"User-Agent": f"{APP_NAME}/{self._current_version}"})
            last_emit = 0.0
            with urllib.request.urlopen(req, timeout=_DOWNLOAD_SOCKET_TIMEOUT_SECONDS) as resp:
                if not is_trusted_github_url(resp.geturl()):
                    raise ValueError("Перенаправление на недоверенный адрес заблокировано.")
                try:
                    total = int(resp.headers.get("Content-Length") or expected_asset_size or 0)
                except (TypeError, ValueError):
                    total = int(expected_asset_size or 0)
                downloaded = 0
                with part_path.open("wb") as out_f:
                    while True:
                        if self._cancel_download.is_set():
                            raise InterruptedError("Загрузка обновления отменена.")
                        if self._shutdown_event.is_set():
                            raise InterruptedError("Загрузка обновления прервана при закрытии программы.")
                        chunk = resp.read(_DOWNLOAD_CHUNK_SIZE)
                        if not chunk:
                            break
                        out_f.write(chunk)
                        downloaded += len(chunk)
                        now = time.monotonic()
                        if now - last_emit >= 0.18:
                            last_emit = now
                            pct = min(99, int((downloaded / total) * 100)) if total > 0 else 0
                            with self._lock:
                                self._state.downloaded_bytes = downloaded
                                self._state.total_bytes = total
                                self._state.progress_pct = pct
                                snap = self._state.model_copy(deep=True)
                            self._emit(snap)

            if self._shutdown_event.is_set():
                part_path.unlink(missing_ok=True)
                return

            # Validate Windows PE header ('MZ') and non-trivial file size
            if not part_path.is_file() or part_path.stat().st_size < _MIN_INSTALLER_FILE_BYTES:
                raise ValueError("Файл обновления скачался не полностью.")
            with part_path.open("rb") as f:
                if f.read(2) != b"MZ":
                    raise ValueError("Скачанный файл не является корректным исполняемым файлом Windows.")

            if expected_sha256:
                actual_sha256 = _compute_sha256(part_path)
                if actual_sha256 != expected_sha256:
                    raise ValueError("Ошибка проверки контрольной суммы SHA-256 — загрузка повреждена.")

            try:
                os.replace(part_path, final_path)
            except OSError:
                # If a previous installer with the same filename is somehow locked, use unique name
                final_path = update_dir / f"{Path(safe_name).stem}_{nonce}.exe"
                os.replace(part_path, final_path)

            with self._lock:
                self._state.status = "installing"
                self._state.downloaded_bytes = final_path.stat().st_size
                self._state.total_bytes = final_path.stat().st_size
                self._state.progress_pct = 100
                self._state.message = "Обновление скачано! Устанавливаем и перезапускаем CopyShift…"
                snap = self._state.model_copy(deep=True)
                prepare_cb = self._on_prepare_exit
                exit_cb = self._on_request_exit
            self._emit(snap)

            # 1. Spawn detached installer (or portable swap helper) with clean Windows env FIRST
            #    so a blocked Popen (e.g. AV) never leaves single-instance IPC/Mutex permanently dead
            clean_env = build_clean_child_env()
            flags = 0
            if os.name == "nt":
                flags = (
                    getattr(subprocess, "DETACHED_PROCESS", 0)
                    | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                    | getattr(subprocess, "CREATE_NO_WINDOW", 0)
                )

            if mode == "portable" and is_portable_single_exe():
                ps_script = update_dir / f"apply_portable_update_{nonce}.ps1"
                ps_script.write_text(
                    _build_portable_swap_script(
                        old_pid=os.getpid(),
                        new_exe=final_path,
                        target_exe=Path(sys.executable).resolve(),
                    ),
                    encoding="utf-8-sig",
                )
                subprocess.Popen(
                    [
                        "powershell.exe",
                        "-NoProfile",
                        "-ExecutionPolicy",
                        "Bypass",
                        "-WindowStyle",
                        "Hidden",
                        "-File",
                        str(ps_script),
                    ],
                    close_fds=True,
                    creationflags=flags,
                    env=clean_env,
                )
            else:
                install_dir = APP_DIR if is_installed_app() else None
                if install_dir is not None and not is_dir_writable(install_dir):
                    raise ValueError(
                        "Нет прав на запись в папку установки — скачайте установщик со страницы релизов вручную."
                    )
                args = build_setup_install_args(final_path, install_dir=install_dir)
                setup_flags = 0
                if os.name == "nt":
                    setup_flags = (
                        getattr(subprocess, "DETACHED_PROCESS", 0)
                        | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                    )
                subprocess.Popen(args, close_fds=True, creationflags=setup_flags, env=clean_env)

            # 2. Release Named Mutex & IPC socket right after installer launches cleanly
            if IS_FROZEN and prepare_cb is not None:
                try:
                    prepare_cb()
                except Exception:
                    pass

            # 3. Exit old frozen process promptly so Inno Setup / portable swap can overwrite cleanly
            if IS_FROZEN and exit_cb is not None:
                time.sleep(0.25)
                try:
                    exit_cb()
                except Exception:
                    pass
                # Watchdog fallback in case a modal dialog prevents normal exit
                def _force_exit_watchdog() -> None:
                    time.sleep(4.0)
                    os._exit(0)

                threading.Thread(target=_force_exit_watchdog, daemon=True).start()
            elif not IS_FROZEN:
                with self._lock:
                    self._state.message = "Установщик запущен! После завершения он автоматически откроет CopyShift."
                    snap_dev = self._state.model_copy(deep=True)
                self._emit(snap_dev)
        except InterruptedError as exc:
            if part_path is not None:
                part_path.unlink(missing_ok=True)
            # Never leave the settings card stuck in "downloading": restore a retryable state.
            with self._lock:
                if self._download_url:
                    self._state.status = "available"
                    self._state.downloaded_bytes = 0
                    self._state.progress_pct = 0
                    self._state.message = str(exc) or "Загрузка обновления отменена."
                snap = self._state.model_copy(deep=True)
            self._emit(snap)
        except Exception as exc:
            if part_path is not None:
                part_path.unlink(missing_ok=True)
            with self._lock:
                self._state.status = "error"
                self._state.message = f"Не удалось загрузить обновление: {exc}"
                snap = self._state.model_copy(deep=True)
            self._emit(snap)
        finally:
            with self._lock:
                self._downloading = False
