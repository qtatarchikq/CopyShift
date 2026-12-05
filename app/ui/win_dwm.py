"""Windows 11 DWM native corner rounding, shadow, backdrop & bundled Inter font loader."""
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


def load_bundled_fonts() -> str:
    """Register bundled Inter v4.1 static TTF weights into Qt and return active family name."""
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

    if loaded_families:
        _PRIMARY_FONT_FAMILY = loaded_families[0]
    _FONTS_LOADED = True
    return _PRIMARY_FONT_FAMILY


def apply_windows_dwm_style(window: QWidget, dark_mode: bool, border_hex: Optional[str] = None) -> None:
    """
    Apply native Windows 11 DWM visual polish (hardware rounded corners, subtle DWM border color,
    immersive dark flag). Gracefully no-ops on Windows 10 or offscreen test sessions.
    """
    if os.name != "nt":
        return
    try:
        build = sys.getwindowsversion().build
        if build < 22000:
            return
        hwnd = int(window.winId())
        if not hwnd:
            return

        dwmapi = ctypes.windll.dwmapi

        # 1. Native Windows 11 hardware rounded corners + crisp OS drop shadow
        DWMWA_WINDOW_CORNER_PREFERENCE = 33
        DWMWCP_ROUND = ctypes.c_int(2)
        dwmapi.DwmSetWindowAttribute(
            ctypes.c_void_p(hwnd),
            ctypes.c_uint(DWMWA_WINDOW_CORNER_PREFERENCE),
            ctypes.byref(DWMWCP_ROUND),
            ctypes.sizeof(DWMWCP_ROUND),
        )

        # 2. Sync immersive dark mode attribute for system tooltips/snap menus
        DWMWA_USE_IMMERSIVE_DARK_MODE = 20
        dark_val = ctypes.c_int(1 if dark_mode else 0)
        dwmapi.DwmSetWindowAttribute(
            ctypes.c_void_p(hwnd),
            ctypes.c_uint(DWMWA_USE_IMMERSIVE_DARK_MODE),
            ctypes.byref(dark_val),
            ctypes.sizeof(dark_val),
        )

        # 3. Subtle DWM border color matching the Light/Dark Pro hairline (COLORREF = 0x00BBGGRR)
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
    except Exception:
        pass
