"""Microsoft Fluent 2 (WinUI 3 · Fluent Blue) Light & Dark design system for CopyShift."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict

from app.ui.theme_qss import assemble_stylesheet


@dataclass(frozen=True)
class ThemePalette:
    name: str
    is_dark: bool
    shell_bg: str             # SolidBackgroundFillColorBase (#F3F3F3 / #202020)
    window_border: str        # SurfaceStrokeColorDefault
    sheet_bg: str             # LayerFillColorDefault solid / translucent over Mica
    sheet_bg_mica: str        # Translucent LayerFillColorDefault when Win11 Mica is active
    sheet_border: str         # CardStrokeColorDefault
    inspector_bg: str         # Secondary tonal layer inside workspace
    tile_bg: str              # CardBackgroundFillColorSecondary / ControlFill
    tile_hover: str
    surface: str              # ControlFillColorDefault
    surface_alt: str          # ControlFillColorSecondary
    surface_hover: str        # SubtleFillColorSecondary
    card_bg: str              # CardBackgroundFillColorDefault
    card_border: str          # CardStrokeColorDefault
    hairline: str             # DividerStrokeColorDefault
    border_strong: str        # ControlStrokeColorDefault
    control_edge_hi: str      # WinUI 3 elevation bevel (bottom in Light, top specular in Dark)
    text: str                 # TextFillColorPrimary
    text_secondary: str       # TextFillColorSecondary
    text_muted: str           # TextFillColorTertiary
    text_on_accent: str       # TextOnAccentFillColorPrimary (#FFFFFF Light / #000000 Dark!)
    accent: str               # Fluent Blue Rest (#0067C0 Light / #60CDFF Dark)
    accent_top: str
    accent_bottom: str
    accent_hover_top: str
    accent_hover_bottom: str
    accent_pressed: str
    accent_edge: str
    accent_soft: str
    accent_text: str
    success: str
    success_soft: str
    warning: str
    warning_soft: str
    danger: str
    danger_soft: str
    amber_soft: str
    amber_ink: str
    emerald_soft: str
    emerald_ink: str
    purple_soft: str
    purple_ink: str
    slate_soft: str
    slate_ink: str
    canvas_bg: str
    input_bg: str
    scrollbar_handle: str
    scrollbar_hover: str


# Official Microsoft WinUI 3 Light + Fluent Blue tokens (Common_themeresources_any.xaml)
FLUENT_LIGHT_BLUE = ThemePalette(
    name="light",
    is_dark=False,
    shell_bg="#F3F3F3",
    window_border="#D4D7DD",
    sheet_bg="#FAFBFD",
    sheet_bg_mica="rgba(255, 255, 255, 0.78)",
    sheet_border="rgba(0, 0, 0, 0.07)",
    inspector_bg="#F5F7FA",
    tile_bg="#F3F5F8",
    tile_hover="#EAEFF5",
    surface="#FFFFFF",
    surface_alt="#F9F9F9",
    surface_hover="rgba(0, 0, 0, 0.04)",
    card_bg="#FFFFFF",
    card_border="rgba(0, 0, 0, 0.068)",
    hairline="rgba(0, 0, 0, 0.062)",
    border_strong="rgba(0, 0, 0, 0.115)",
    control_edge_hi="rgba(0, 0, 0, 0.21)",
    text="#1A1A1A",
    text_secondary="#525866",
    text_muted="#717680",
    text_on_accent="#FFFFFF",
    accent="#0067C0",
    accent_top="#0072D0",
    accent_bottom="#0067C0",
    accent_hover_top="#1975C5",
    accent_hover_bottom="#126BBA",
    accent_pressed="#00549E",
    accent_edge="#00549E",
    accent_soft="#E8F3FC",
    accent_text="#004E8C",
    success="#0F7B0F",
    success_soft="#DFF6DD",
    warning="#9D5D00",
    warning_soft="#FFF4CE",
    danger="#C42B1C",
    danger_soft="#FDE7E9",
    amber_soft="#FFF4CE",
    amber_ink="#9D5D00",
    emerald_soft="#DFF6DD",
    emerald_ink="#0F7B0F",
    purple_soft="#EEF1FF",
    purple_ink="#005FB8",
    slate_soft="rgba(0, 0, 0, 0.055)",
    slate_ink="#525866",
    canvas_bg="#EAEEF3",
    input_bg="#FFFFFF",
    scrollbar_handle="rgba(0, 0, 0, 0.18)",
    scrollbar_hover="rgba(0, 0, 0, 0.34)",
)

# Official Microsoft WinUI 3 Dark + Fluent Blue tokens (Common_themeresources_any.xaml)
FLUENT_DARK_BLUE = ThemePalette(
    name="dark",
    is_dark=True,
    shell_bg="#202020",
    window_border="#363636",
    sheet_bg="#272727",
    sheet_bg_mica="rgba(42, 42, 42, 0.72)",
    sheet_border="rgba(255, 255, 255, 0.075)",
    inspector_bg="#232528",
    tile_bg="#2F3033",
    tile_hover="#383A3E",
    surface="#323336",
    surface_alt="#2B2C2F",
    surface_hover="rgba(255, 255, 255, 0.065)",
    card_bg="#2C2C2E",
    card_border="rgba(255, 255, 255, 0.075)",
    hairline="rgba(255, 255, 255, 0.075)",
    border_strong="rgba(255, 255, 255, 0.13)",
    control_edge_hi="rgba(255, 255, 255, 0.16)",
    text="#FFFFFF",
    text_secondary="#CFCFCF",
    text_muted="#9A9A9A",
    text_on_accent="#000000",
    accent="#60CDFF",
    accent_top="#6AD1FF",
    accent_bottom="#4CC2FF",
    accent_hover_top="#56BCEB",
    accent_hover_bottom="#43B0E4",
    accent_pressed="#3697C7",
    accent_edge="#4CC2FF",
    accent_soft="rgba(96, 205, 255, 0.15)",
    accent_text="#99EBFF",
    success="#6CCB5F",
    success_soft="rgba(108, 203, 95, 0.16)",
    warning="#FCE100",
    warning_soft="rgba(252, 225, 0, 0.15)",
    danger="#FF99A4",
    danger_soft="rgba(255, 153, 164, 0.16)",
    amber_soft="rgba(252, 225, 0, 0.14)",
    amber_ink="#FCE100",
    emerald_soft="rgba(108, 203, 95, 0.16)",
    emerald_ink="#6CCB5F",
    purple_soft="rgba(96, 205, 255, 0.16)",
    purple_ink="#99EBFF",
    slate_soft="rgba(255, 255, 255, 0.08)",
    slate_ink="#CFCFCF",
    canvas_bg="#1A1A1C",
    input_bg="#2B2B2D",
    scrollbar_handle="rgba(255, 255, 255, 0.18)",
    scrollbar_hover="rgba(255, 255, 255, 0.34)",
)

# Backwards-compatible aliases
LIGHT_PRO_PALETTE = FLUENT_LIGHT_BLUE
DARK_PRO_PALETTE = FLUENT_DARK_BLUE

PALETTES: Dict[str, ThemePalette] = {
    "light": FLUENT_LIGHT_BLUE,
    "dark": FLUENT_DARK_BLUE,
}


def get_palette(theme_name: str) -> ThemePalette:
    return PALETTES.get(theme_name, FLUENT_LIGHT_BLUE)


def build_stylesheet(p: ThemePalette, font_family: str = "Segoe UI Variable Text", mica_active: bool = False) -> str:
    """Assemble the QSS for palette *p* from the ordered template parts in :mod:`app.ui.theme_qss`."""
    return assemble_stylesheet(p, font_family=font_family, mica_active=mica_active)
