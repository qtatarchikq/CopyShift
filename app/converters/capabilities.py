from __future__ import annotations

import importlib.util
import shutil
import threading
from dataclasses import asdict, dataclass
from functools import lru_cache
from pathlib import Path
from typing import Dict, Optional

_HEIF_LOCK = threading.Lock()
_HEIF_REGISTERED = False
_HEIF_AVAILABLE: Optional[bool] = None
_AVIF_SAVE_AVAILABLE: Optional[bool] = None


def ensure_heif_registered() -> bool:
    """Lazily register pillow-heif opener once on first image use (thread-safe)."""
    global _HEIF_REGISTERED, _HEIF_AVAILABLE
    if _HEIF_REGISTERED:
        return bool(_HEIF_AVAILABLE)
    with _HEIF_LOCK:
        if _HEIF_REGISTERED:
            return bool(_HEIF_AVAILABLE)
        try:
            import pillow_heif

            pillow_heif.register_heif_opener()
            _HEIF_AVAILABLE = True
        except Exception:
            _HEIF_AVAILABLE = False
        _HEIF_REGISTERED = True
        return bool(_HEIF_AVAILABLE)


def is_heif_available() -> bool:
    if _HEIF_AVAILABLE is not None:
        return _HEIF_AVAILABLE
    return importlib.util.find_spec("pillow_heif") is not None


def is_avif_save_available() -> bool:
    global _AVIF_SAVE_AVAILABLE
    if _AVIF_SAVE_AVAILABLE is not None:
        return _AVIF_SAVE_AVAILABLE
    try:
        from PIL import Image
        Image.init()
        _AVIF_SAVE_AVAILABLE = "AVIF" in Image.SAVE
    except Exception:
        _AVIF_SAVE_AVAILABLE = False
    return _AVIF_SAVE_AVAILABLE


@dataclass(frozen=True)
class EngineCapabilities:
    pillow: bool
    heif: bool
    avif_save: bool
    pymupdf: bool
    ms_word: Optional[str]
    ms_excel: Optional[str]
    ms_powerpoint: Optional[str]
    libreoffice: Optional[str]
    chromium: Optional[str]
    pywin32: bool

    def to_public_dict(self) -> Dict[str, object]:
        data = asdict(self)
        if self.ms_word and self.pywin32:
            office_engine = "Microsoft Office (COM)"
        elif self.libreoffice:
            office_engine = "LibreOffice"
        elif self.chromium:
            office_engine = "Встроенный рендер (Edge/Chrome)"
        else:
            office_engine = "Встроенный Python-рендер"
        data["office_engine"] = office_engine
        return data


def _find_first_path(candidates: list[str]) -> Optional[str]:
    for c in candidates:
        p = Path(c)
        if p.is_file():
            return str(p)
    return None


def _find_office_exe(exe_name: str) -> Optional[str]:
    # Direct O(1) path probes only — never slow rglob across Program Files at startup
    roots = (
        Path(r"C:\Program Files\Microsoft Office"),
        Path(r"C:\Program Files (x86)\Microsoft Office"),
    )
    subdirs = (
        Path("root") / "Office16",
        Path("Office16"),
        Path("root") / "Office15",
        Path("Office15"),
        Path("Office14"),
    )
    for root in roots:
        if not root.exists():
            continue
        for sub in subdirs:
            cand = root / sub / exe_name
            if cand.is_file():
                return str(cand)
    return shutil.which(exe_name)


@lru_cache(maxsize=1)
def detect_capabilities() -> EngineCapabilities:
    pymupdf_ok = importlib.util.find_spec("pymupdf") is not None
    pywin32_ok = (
        importlib.util.find_spec("pythoncom") is not None
        and importlib.util.find_spec("win32com") is not None
    )

    libreoffice = shutil.which("soffice") or _find_first_path([
        r"C:\Program Files\LibreOffice\program\soffice.exe",
        r"C:\Program Files (x86)\LibreOffice\program\soffice.exe",
    ])

    chromium = _find_first_path([
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    ]) or shutil.which("chrome") or shutil.which("msedge")

    return EngineCapabilities(
        pillow=True,
        heif=is_heif_available(),
        avif_save=is_avif_save_available(),
        pymupdf=pymupdf_ok,
        ms_word=_find_office_exe("WINWORD.EXE"),
        ms_excel=_find_office_exe("EXCEL.EXE"),
        ms_powerpoint=_find_office_exe("POWERPNT.EXE"),
        libreoffice=libreoffice,
        chromium=chromium,
        pywin32=pywin32_ok,
    )
