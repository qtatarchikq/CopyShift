"""GitHub Releases auto-updater for CopyShift (zero extra dependencies, offline-safe)."""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple

from app.config import IS_FROZEN, get_update_prefs, save_update_prefs
from app.meta import APP_NAME, APP_VERSION, GITHUB_RELEASES_API, GITHUB_REPO_URL
from app.models import UpdateStatus

_ALLOWED_DOWNLOAD_HOSTS = (
    "github.com",
    "objects.githubusercontent.com",
    "release-assets.githubusercontent.com",
    "github-releases.githubusercontent.com",
)


def parse_semver(raw: str) -> Tuple[int, int, int]:
    """Parse version strings like 'v1.2.0', '1.1.3-rc1', '1.2' into a 3-tuple of ints."""
    cleaned = (raw or "").strip().lstrip("vV")
    nums = re.findall(r"\d+", cleaned)
    parts = [int(x) for x in nums[:3]]
    while len(parts) < 3:
        parts.append(0)
    return (parts[0], parts[1], parts[2])


def is_newer_version(latest: str, current: str = APP_VERSION) -> bool:
    return parse_semver(latest) > parse_semver(current)


def is_trusted_github_url(url: str) -> bool:
    try:
        parsed = urllib.parse.urlparse(url)
    except Exception:
        return False
    if parsed.scheme != "https":
        return False
    host = (parsed.hostname or "").lower()
    return any(host == h or host.endswith(f".{h}") for h in _ALLOWED_DOWNLOAD_HOSTS)


def _select_installer_asset(assets: list[Dict[str, Any]]) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
    """Pick the Windows Setup installer asset and optional SHA256SUMS.txt asset."""
    setup_asset: Optional[Dict[str, Any]] = None
    exe_fallback: Optional[Dict[str, Any]] = None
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
        elif low.endswith(".exe") and ("setup" in low or "installer" in low):
            setup_asset = a
        elif low.endswith(".exe") and exe_fallback is None:
            exe_fallback = a

    return (setup_asset or exe_fallback), checksum_asset


def parse_sha256_for_file(text: str, filename: str) -> Optional[str]:
    target = filename.lower()
    for line in (text or "").splitlines():
        line = line.strip()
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
            chunk = f.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest().lower()


class GitHubUpdaterService:
    """Checks GitHub Releases, streams installer downloads with progress, and launches silent in-place upgrades."""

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
        self._on_request_exit: Optional[Callable[[], None]] = None

        self._lock = threading.Lock()
        self._download_url: str = ""
        self._checksum_url: str = ""
        self._asset_is_setup: bool = False
        self._downloading = False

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
    ) -> None:
        if on_status_change is not None:
            self._on_status_change = on_status_change
        if on_request_exit is not None:
            self._on_request_exit = on_request_exit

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
            time.sleep(delay_sec)
            self.check_for_updates(silent=True)

        threading.Thread(target=_worker, name="copyshift-update-check", daemon=True).start()

    def check_for_updates(self, silent: bool = False) -> UpdateStatus:
        with self._lock:
            if self._downloading:
                return self._state.model_copy(deep=True)
            if not silent:
                self._state.status = "checking"
                self._state.message = "Проверяем обновления на GitHub…"
                snap = self._state.model_copy(deep=True)
                self._emit(snap)

        req = urllib.request.Request(
            self._api_url,
            headers={
                "Accept": "application/vnd.github+json",
                "User-Agent": f"{APP_NAME}/{self._current_version}",
            },
        )
        now_str = datetime.now().strftime("%H:%M")

        try:
            with urllib.request.urlopen(req, timeout=6.0) as resp:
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
                    message="GitHub временно ограничил запросы — попробуйте проверить чуть позже.",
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

        tag = str(data.get("tag_name") or "").strip()
        latest_ver = tag.lstrip("vV") or self._current_version
        html_url = str(data.get("html_url") or f"{self._repo_url}/releases")
        if not is_trusted_github_url(html_url):
            html_url = f"{self._repo_url}/releases"

        release_name = str(data.get("name") or tag or f"v{latest_ver}").strip()
        release_notes = str(data.get("body") or "").strip()[:1500]
        published_at = str(data.get("published_at") or "")[:10]
        assets = data.get("assets") if isinstance(data.get("assets"), list) else []
        installer_asset, checksum_asset = _select_installer_asset(assets)

        has_update = is_newer_version(latest_ver, self._current_version)
        asset_name = str(installer_asset.get("name") or "") if installer_asset else ""
        asset_size = int(installer_asset.get("size") or 0) if installer_asset else 0
        dl_url = str(installer_asset.get("browser_download_url") or "") if installer_asset else ""
        chk_url = str(checksum_asset.get("browser_download_url") or "") if checksum_asset else ""
        is_setup = "setup" in asset_name.lower() or "installer" in asset_name.lower()

        with self._lock:
            self._download_url = dl_url
            self._checksum_url = chk_url
            self._asset_is_setup = is_setup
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
            if has_update:
                self._state.status = "available"
                self._state.message = f"Доступна новая версия v{latest_ver}!"
            else:
                self._state.status = "up_to_date"
                self._state.message = f"У вас установлена последняя версия (v{self._current_version})."
            snap = self._state.model_copy(deep=True)

        if not silent or has_update:
            self._emit(snap)
        return snap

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
                # Don't disturb an offline copy center on silent background startup check
                return self._state.model_copy(deep=True)
            self._state.status = status  # type: ignore[assignment]
            self._state.update_available = update_available
            self._state.message = message
            self._state.checked_at = checked_at
            snap = self._state.model_copy(deep=True)
        self._emit(snap)
        return snap

    def start_download_and_install(self) -> UpdateStatus:
        with self._lock:
            if self._downloading:
                return self._state.model_copy(deep=True)
            if not self._state.update_available or not self._download_url:
                raise ValueError("Нет доступного файла установщика для загрузки.")
            if not is_trusted_github_url(self._download_url):
                raise ValueError("Недоверенный URL загрузки обновления.")

            self._downloading = True
            self._state.status = "downloading"
            self._state.downloaded_bytes = 0
            self._state.total_bytes = self._state.asset_size
            self._state.progress_pct = 0
            self._state.message = f"Скачиваем {self._state.asset_name}…"
            dl_url = self._download_url
            chk_url = self._checksum_url
            asset_name = self._state.asset_name or f"CopyShift_Setup_{self._state.latest_version}.exe"
            is_setup = self._asset_is_setup
            snap = self._state.model_copy(deep=True)

        self._emit(snap)
        threading.Thread(
            target=self._download_worker,
            args=(dl_url, chk_url, asset_name, is_setup),
            name="copyshift-update-download",
            daemon=True,
        ).start()
        return snap

    def _download_worker(self, dl_url: str, chk_url: str, asset_name: str, is_setup: bool) -> None:
        update_dir = Path(tempfile.gettempdir()) / "CopyShift_Updates"
        update_dir.mkdir(parents=True, exist_ok=True)
        safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(asset_name).name)
        if not safe_name.lower().endswith(".exe"):
            safe_name += ".exe"
        part_path = update_dir / f"{safe_name}.part"
        final_path = update_dir / safe_name

        try:
            # Optional SHA-256 lookup from SHA256SUMS.txt if attached to the GitHub Release
            expected_sha256: Optional[str] = None
            if chk_url and is_trusted_github_url(chk_url):
                try:
                    chk_req = urllib.request.Request(chk_url, headers={"User-Agent": f"{APP_NAME}/{self._current_version}"})
                    with urllib.request.urlopen(chk_req, timeout=8.0) as resp:
                        expected_sha256 = parse_sha256_for_file(resp.read().decode("utf-8", errors="ignore"), asset_name)
                except Exception:
                    expected_sha256 = None

            req = urllib.request.Request(dl_url, headers={"User-Agent": f"{APP_NAME}/{self._current_version}"})
            last_emit = 0.0
            with urllib.request.urlopen(req, timeout=30.0) as resp:
                # Re-validate final redirected host as well
                if not is_trusted_github_url(resp.geturl()):
                    raise ValueError("Перенаправление на недоверенный адрес заблокировано.")
                total = int(resp.headers.get("Content-Length") or self._state.asset_size or 0)
                downloaded = 0
                with part_path.open("wb") as out_f:
                    while True:
                        chunk = resp.read(128 * 1024)
                        if not chunk:
                            break
                        out_f.write(chunk)
                        downloaded += len(chunk)
                        now = time.monotonic()
                        if now - last_emit >= 0.2:
                            last_emit = now
                            pct = min(99, int((downloaded / total) * 100)) if total > 0 else 0
                            with self._lock:
                                self._state.downloaded_bytes = downloaded
                                self._state.total_bytes = total
                                self._state.progress_pct = pct
                                snap = self._state.model_copy(deep=True)
                            self._emit(snap)

            # Validate Windows PE header ('MZ') and non-trivial file size
            if not part_path.is_file() or part_path.stat().st_size < 1024 * 1024:
                raise ValueError("Файл обновления скачался не полностью.")
            with part_path.open("rb") as f:
                if f.read(2) != b"MZ":
                    raise ValueError("Скачанный файл не является корректным установщиком Windows.")

            if expected_sha256:
                actual_sha256 = _compute_sha256(part_path)
                if actual_sha256 != expected_sha256:
                    raise ValueError("Ошибка проверки контрольной суммы SHA-256 — загрузка повреждена.")

            os.replace(part_path, final_path)

            with self._lock:
                self._state.status = "installing"
                self._state.progress_pct = 100
                self._state.message = "Обновление скачано! Запускаем установщик…"
                snap = self._state.model_copy(deep=True)
            self._emit(snap)

            # Launch Windows installer detached; Inno Setup closes & restarts CopyShift cleanly
            args = [str(final_path)]
            if is_setup:
                args += ["/SILENT", "/CLOSEAPPLICATIONS", "/RESTARTAPPLICATIONS"]

            flags = 0
            if os.name == "nt":
                flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            subprocess.Popen(args, close_fds=True, creationflags=flags)

            if IS_FROZEN and self._on_request_exit:
                time.sleep(0.5)
                self._on_request_exit()
        except Exception as exc:
            part_path.unlink(missing_ok=True)
            with self._lock:
                self._state.status = "error"
                self._state.message = f"Не удалось загрузить обновление: {exc}"
                snap = self._state.model_copy(deep=True)
            self._emit(snap)
        finally:
            with self._lock:
                self._downloading = False
