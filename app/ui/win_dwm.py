"""Windows 11 DWM Mica backdrop, rounded corners, OS theme detection & Segoe UI Variable / Inter loader."""
from __future__ import annotations

import ctypes
import os
import sys
from typing import Optional

from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import QWidget

from app.config import ASSETS_DIR

_FONTS_LOADED = False
_PRIMARY_FONT_FAMILY = "Segoe UI"


class _MARGINS(ctypes.Structure):
    _fields_ = [
        ("cxLeftWidth", ctypes.c_int),
        ("cxRightWidth", ctypes.c_int),
        ("cyTopHeight", ctypes.c_int),
        ("cyBottomHeight", ctypes.c_int),
    ]


def get_windows_build() -> int:
    if os.name != "nt":
        return 0
    try:
        return int(sys.getwindowsversion().build)
    except Exception:
        return 0


def is_windows_11() -> bool:
    return get_windows_build() >= 22000


def is_mica_supported() -> bool:
    """Windows 11 22H2+ (Build 22621) exposes official DWMWA_SYSTEMBACKDROP_TYPE (Mica)."""
    return get_windows_build() >= 22621


def detect_windows_dark_theme() -> bool:
    """Read current Windows Apps light/dark preference cleanly from HKCU registry (zero external deps)."""
    if os.name != "nt":
        return False
    try:
        import winreg

        key_path = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path) as key:
            val, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
            return int(val) == 0
    except Exception:
        return False


def load_bundled_fonts() -> str:
    """
    Prefer native Windows 11 Segoe UI Variable Text for authentic WinUI 3 typography,
    falling back to bundled Inter v4.1 TTF weights on Windows 10 (sharper than legacy Segoe UI).
    """
    global _FONTS_LOADED, _PRIMARY_FONT_FAMILY
    if _FONTS_LOADED:
        return _PRIMARY_FONT_FAMILY

    fonts_dir = ASSETS_DIR / "fonts"
    loaded_families: list[str] = []
    if fonts_dir.is_dir():
        for ttf in sorted(fonts_dir.glob("*.ttf")):
            try:
                fid = QFontDatabase.addApplicationFont(str(ttf))
                if fid >= 0:
                    loaded_families.extend(QFontDatabase.applicationFontFamilies(fid))
            except Exception:
                pass

    if is_windows_11():
        all_fams = set(QFontDatabase.families())
        for cand in ("Segoe UI Variable Text", "Segoe UI Variable"):
            if cand in all_fams:
                _PRIMARY_FONT_FAMILY = cand
                _FONTS_LOADED = True
                return _PRIMARY_FONT_FAMILY

    if loaded_families:
        _PRIMARY_FONT_FAMILY = loaded_families[0]
    _FONTS_LOADED = True
    return _PRIMARY_FONT_FAMILY


def apply_windows_dwm_style(
    window: QWidget,
    dark_mode: bool,
    border_hex: Optional[str] = None,
    mica: bool = False,
) -> bool:
    """
    Apply native Windows 10/11 DWM polish:
    - Immersive Dark Mode title/tooltip/backdrop hint (Win10 1903+ & Win11)
    - Hardware rounded corners & hairline border color (Win11 21H2+)
    - Optional hardware Mica backdrop (Win11 22H2+ Build 22621+)
    Returns True if hardware Mica backdrop was successfully activated.
    """
    if os.name != "nt":
        return False
    try:
        build = get_windows_build()
        if build < 18362:
            return False
        hwnd = int(window.winId())
        if not hwnd:
            return False

        dwmapi = ctypes.windll.dwmapi

        # 1. Sync immersive dark mode attribute for system menus/tooltips & Mica tint
        DWMWA_USE_IMMERSIVE_DARK_MODE = 20
        dark_val = ctypes.c_int(1 if dark_mode else 0)
        dwmapi.DwmSetWindowAttribute(
            ctypes.c_void_p(hwnd),
            ctypes.c_uint(DWMWA_USE_IMMERSIVE_DARK_MODE),
            ctypes.byref(dark_val),
            ctypes.sizeof(dark_val),
        )

        if build < 22000:
            return False

        # 2. Native Windows 11 hardware rounded corners + OS drop shadow
        DWMWA_WINDOW_CORNER_PREFERENCE = 33
        DWMWCP_ROUND = ctypes.c_int(2)
        dwmapi.DwmSetWindowAttribute(
            ctypes.c_void_p(hwnd),
            ctypes.c_uint(DWMWA_WINDOW_CORNER_PREFERENCE),
            ctypes.byref(DWMWCP_ROUND),
            ctypes.sizeof(DWMWCP_ROUND),
        )

        # 3. Subtle Win11 DWM border color matching Fluent surface stroke (COLORREF = 0x00BBGGRR)
        if border_hex and len(border_hex.lstrip("#")) == 6:
            h = border_hex.lstrip("#")
            r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
            colorref = ctypes.c_uint((b << 16) | (g << 8) | r)
            DWMWA_BORDER_COLOR = 34
            dwmapi.DwmSetWindowAttribute(
                ctypes.c_void_p(hwnd),
                ctypes.c_uint(DWMWA_BORDER_COLOR),
                ctypes.byref(colorref),
                ctypes.sizeof(colorref),
            )

        # 4. Official Windows 11 22H2+ Mica System Backdrop (DWMSBT_MAINWINDOW = 2)
        if build >= 22621:
            DWMWA_SYSTEMBACKDROP_TYPE = 38
            backdrop_val = ctypes.c_int(2 if mica else 1)  # 2 = Mica, 1 = None
            margins = _MARGINS(-1, -1, -1, -1) if mica else _MARGINS(0, 0, 0, 0)
            dwmapi.DwmExtendFrameIntoClientArea(ctypes.c_void_p(hwnd), ctypes.byref(margins))
            hr = dwmapi.DwmSetWindowAttribute(
                ctypes.c_void_p(hwnd),
                ctypes.c_uint(DWMWA_SYSTEMBACKDROP_TYPE),
                ctypes.byref(backdrop_val),
                ctypes.sizeof(backdrop_val),
            )
            return bool(mica and hr == 0)
        return False
    except Exception:
        return False
