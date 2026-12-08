"""Microsoft Fluent 2 (WinUI 3 · Fluent Blue) Light & Dark design system for CopyShift."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict

from app.config import ASSETS_DIR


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
    check_url = (ASSETS_DIR / ("check_black.svg" if p.is_dark else "check_white.svg")).as_posix()
    chevron_url = (ASSETS_DIR / ("chevron_down_light.svg" if p.is_dark else "chevron_down.svg")).as_posix()
    chevron_up_url = (ASSETS_DIR / ("chevron_up_light.svg" if p.is_dark else "chevron_up.svg")).as_posix()

    root_bg = "transparent" if mica_active else p.shell_bg
    sheet_fill = p.sheet_bg_mica if mica_active else p.sheet_bg
    # Signature WinUI 3 elevation bevel: darker bottom border in Light, lighter top highlight in Dark
    if p.is_dark:
        ctrl_bevel = f"border: 1px solid {p.border_strong}; border-top: 1px solid {p.control_edge_hi};"
        input_bevel = f"border: 1px solid {p.border_strong}; border-bottom: 1.5px solid rgba(255, 255, 255, 0.38);"
        primary_bevel = f"border: 1px solid {p.accent_edge}; border-top: 1px solid rgba(255, 255, 255, 0.35);"
        toast_bg = "#2C2C2E"
        toast_border = "rgba(255, 255, 255, 0.12)"
        tooltip_bg = "#2C2C2E"
        tooltip_fg = "#FFFFFF"
        tooltip_border = "rgba(255, 255, 255, 0.12)"
        success_hover_bg = "#59B84D"
        success_hover_fg = "#000000"
    else:
        ctrl_bevel = f"border: 1px solid {p.border_strong}; border-bottom: 1px solid {p.control_edge_hi};"
        input_bevel = f"border: 1px solid {p.border_strong}; border-bottom: 1.5px solid rgba(0, 0, 0, 0.36);"
        primary_bevel = f"border: 1px solid {p.accent_edge}; border-bottom: 1px solid rgba(0, 0, 0, 0.35);"
        toast_bg = "#FFFFFF"
        toast_border = "rgba(0, 0, 0, 0.12)"
        tooltip_bg = "#FFFFFF"
        tooltip_fg = "#1A1A1A"
        tooltip_border = "rgba(0, 0, 0, 0.12)"
        success_hover_bg = "#0D6B0D"
        success_hover_fg = "#FFFFFF"

    return f"""
/* ==== Base Typography (Windows 11 Fluent 2) ==== */
QWidget {{
    font-family: "{font_family}", "Inter", "Segoe UI", sans-serif;
    font-size: 13px;
    color: {p.text};
}}

QMainWindow, #AppRootFrame {{
    background-color: {root_bg};
}}

#AppRootFrame {{
    border: 1px solid {p.window_border};
    border-radius: 10px;
}}

#AppRootFrame[maximized="true"] {{
    border: none;
    border-radius: 0px;
}}

/* ==== Fluent 2 Frameless Titlebar ==== */
#CustomTitleBar {{
    background-color: transparent;
    border: none;
}}

#BrandNameLabel {{
    font-size: 13.5px;
    font-weight: 700;
    color: {p.text};
    letter-spacing: -0.2px;
}}

#VersionChip {{
    background-color: {p.accent_soft};
    color: {p.accent_text};
    border-radius: 5px;
    padding: 2px 6px;
    font-size: 10.5px;
    font-weight: 700;
}}

#TitleBreadcrumb {{
    color: {p.text_muted};
    font-size: 12.5px;
    font-weight: 500;
}}

#TitleStatusChip {{
    background-color: {p.success_soft};
    color: {p.success};
    border: none;
    border-radius: 6px;
    padding: 3px 10px;
    font-size: 11px;
    font-weight: 600;
}}

#TitleUpdateChip {{
    background-color: {p.accent_soft};
    color: {p.accent_text};
    border: 1px solid {p.accent};
    border-radius: 6px;
    padding: 3px 10px;
    font-size: 11px;
    font-weight: 600;
}}

#TitleUpdateChip:hover {{
    background-color: {p.accent};
    color: {p.text_on_accent};
}}

QPushButton#TitleIconBtn {{
    background: transparent;
    border: none;
    border-radius: 6px;
    min-width: 34px;
    max-width: 34px;
    min-height: 30px;
    max-height: 30px;
}}

QPushButton#TitleIconBtn:hover {{
    background-color: {p.surface_hover};
}}

QPushButton#TitleCaptionBtn {{
    background: transparent;
    border: none;
    border-radius: 0px;
    min-width: 44px;
    max-width: 44px;
    min-height: 36px;
    max-height: 36px;
}}

QPushButton#TitleCaptionBtn:hover {{
    background-color: {p.surface_hover};
}}

QPushButton#TitleCloseBtn {{
    background: transparent;
    border: none;
    border-radius: 6px;
    min-width: 42px;
    max-width: 42px;
    min-height: 32px;
    max-height: 32px;
}}

QPushButton#TitleCloseBtn:hover {{
    background-color: #C42B1C;
    color: #FFFFFF;
}}

/* ==== WinUI 3 NavigationView Sidebar ==== */
#NavSidebar {{
    background-color: transparent;
    border: none;
}}

#NavSectionHeader {{
    color: {p.text_muted};
    font-size: 10.5px;
    font-weight: 600;
    letter-spacing: 0.4px;
    padding: 10px 12px 4px 12px;
}}

QPushButton#NavToggleBtn {{
    background: transparent;
    border: none;
    border-radius: 6px;
    min-width: 36px;
    max-width: 36px;
    min-height: 34px;
    max-height: 34px;
}}

QPushButton#NavToggleBtn:hover {{
    background-color: {p.surface_hover};
}}

QPushButton#NavItemBtn {{
    background: transparent;
    border: none;
    border-radius: 6px;
    padding: 7px 10px;
    text-align: left;
    color: {p.text_secondary};
    font-size: 13px;
    font-weight: 500;
}}

QPushButton#NavItemBtn:hover {{
    background-color: {p.surface_hover};
    color: {p.text};
}}

QPushButton#NavItemBtn[active="true"] {{
    background-color: {p.surface_hover};
    border: none;
    color: {p.text};
}}

QPushButton#NavItemBtn[upcoming="true"] {{
    color: {p.text_muted};
}}

QPushButton#NavItemBtn[upcoming="true"][active="true"] {{
    background-color: {p.surface_hover};
    border: none;
    color: {p.text};
}}

#NavBadge {{
    background-color: {p.accent_soft};
    color: {p.accent_text};
    border-radius: 5px;
    padding: 1px 6px;
    font-size: 10px;
    font-weight: 700;
}}

#NavBadgeGreen {{
    background-color: {p.success_soft};
    color: {p.success};
    border-radius: 5px;
    padding: 1px 6px;
    font-size: 10px;
    font-weight: 700;
}}

#NavSoonBadge {{
    background-color: {p.slate_soft};
    color: {p.text_muted};
    border-radius: 5px;
    padding: 1px 6px;
    font-size: 9.5px;
    font-weight: 600;
}}

#SidebarFooter {{
    color: {p.text_muted};
    font-size: 11px;
    padding: 4px 12px;
}}

/* ==== WinUI 3 Layered Content Sheet (LayerFillColorDefault) ==== */
#WorkspaceSheet {{
    background-color: {sheet_fill};
    border: 1px solid {p.sheet_border};
    border-radius: 10px;
}}

#SubNavBar {{
    background-color: transparent;
    border-bottom: 1px solid {p.hairline};
    border-top-left-radius: 10px;
    border-top-right-radius: 10px;
}}

#InspectorPane {{
    background-color: {p.inspector_bg};
    border: none;
    border-left: 1px solid {p.hairline};
    border-top-right-radius: 9px;
    border-bottom-right-radius: 9px;
}}

/* ==== WinUI 3 Cards & Surfaces (8px Radius) ==== */
#Card, #HistoryCard, #RoadmapCard, #ResultCard {{
    background-color: {p.card_bg};
    border: 1px solid {p.card_border};
    border-radius: 8px;
}}

#TonalCard {{
    background-color: {p.tile_bg};
    border: 1px solid {p.hairline};
    border-radius: 8px;
}}

#QueueItemCard {{
    background-color: {p.card_bg};
    border: 1px solid {p.card_border};
    border-radius: 7px;
}}

#QueueItemCard:hover {{
    background-color: {p.tile_hover};
    border-color: {p.border_strong};
}}

#PageTitle {{
    font-size: 21px;
    font-weight: 600;
    color: {p.text};
    letter-spacing: -0.3px;
}}

#PageSubtitle {{
    font-size: 12.5px;
    color: {p.text_muted};
}}

#SectionTitle {{
    font-size: 14px;
    font-weight: 600;
    color: {p.text};
    letter-spacing: -0.1px;
}}

#MicroHeader {{
    font-size: 11px;
    font-weight: 600;
    letter-spacing: 0.35px;
    color: {p.text_muted};
}}

#FieldLabel {{
    font-size: 12px;
    font-weight: 600;
    color: {p.text_secondary};
}}

#MutedLabel {{
    font-size: 12px;
    color: {p.text_muted};
}}

#ActiveModeBar {{
    background-color: {p.accent_soft};
    border: 1px solid {p.hairline};
    border-radius: 6px;
}}

#ActiveModeLabel {{
    color: {p.accent_text};
    font-size: 12px;
    font-weight: 600;
}}

/* ==== WinUI 3 Preset Action Tiles ==== */
QPushButton#PresetBtn {{
    background-color: {p.card_bg};
    {ctrl_bevel}
    border-radius: 8px;
    padding: 8px 9px;
    text-align: left;
    color: {p.text};
}}

QPushButton#PresetBtn:hover {{
    background-color: {p.surface_alt};
    border-color: {p.border_strong};
}}

QPushButton#PresetBtn[selected="true"] {{
    background-color: {p.accent_soft};
    border: 1.5px solid {p.accent};
}}

/* ==== Step Pills ==== */
#StepPill {{
    background-color: {p.card_bg};
    border: 1px solid {p.card_border};
    border-radius: 7px;
    padding: 5px 10px;
}}

#StepNum {{
    background-color: {p.accent_soft};
    color: {p.accent_text};
    border-radius: 9px;
    font-size: 10.5px;
    font-weight: 700;
    min-width: 18px;
    max-width: 18px;
    min-height: 18px;
    max-height: 18px;
}}

/* ==== WinUI 3 Accent & Standard Buttons (6px Radius + Elevation Bevel) ==== */
QPushButton#PrimaryBtn {{
    background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {p.accent_top}, stop:1 {p.accent_bottom});
    color: {p.text_on_accent};
    {primary_bevel}
    border-radius: 6px;
    padding: 8px 16px;
    font-size: 13px;
    font-weight: 600;
}}

QPushButton#PrimaryBtn:hover {{
    background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {p.accent_hover_top}, stop:1 {p.accent_hover_bottom});
}}

QPushButton#PrimaryBtn:pressed {{
    background-color: {p.accent_pressed};
}}

QPushButton#PrimaryBtn:disabled {{
    background-color: {p.tile_bg};
    border: 1px solid {p.hairline};
    color: {p.text_muted};
}}

QPushButton#SecondaryBtn {{
    background-color: {p.surface};
    color: {p.text};
    {ctrl_bevel}
    border-radius: 6px;
    padding: 6px 12px;
    font-size: 12.5px;
    font-weight: 500;
}}

QPushButton#SecondaryBtn:hover {{
    background-color: {p.tile_hover};
}}

QPushButton#SecondaryBtn:pressed {{
    background-color: {p.tile_bg};
    border-color: {p.hairline};
}}

QPushButton#SecondaryBtn:disabled {{
    color: {p.text_muted};
    border-color: {p.hairline};
}}

QPushButton#GhostBtn {{
    background: transparent;
    color: {p.text_secondary};
    border: none;
    border-radius: 6px;
    padding: 5px 9px;
    font-size: 12px;
    font-weight: 500;
}}

QPushButton#GhostBtn:hover {{
    background-color: {p.surface_hover};
    color: {p.text};
}}

QPushButton#GhostBtn:disabled {{
    background: transparent;
    color: {p.text_muted};
}}

QPushButton#DangerBtn {{
    background-color: {p.danger_soft};
    color: {p.danger};
    border: 1px solid transparent;
    border-radius: 6px;
    padding: 6px 12px;
    font-size: 12px;
    font-weight: 600;
}}

QPushButton#DangerBtn:hover {{
    background-color: {p.danger};
    color: {p.text_on_accent};
}}

QPushButton#DangerBtn:disabled {{
    background-color: {p.tile_bg};
    color: {p.text_muted};
    border: 1px solid {p.hairline};
}}

QPushButton#SuccessBtn {{
    background-color: {p.success};
    color: {p.text_on_accent};
    border: none;
    border-radius: 6px;
    padding: 7px 14px;
    font-size: 12.5px;
    font-weight: 600;
}}

QPushButton#SuccessBtn:hover {{
    background-color: {success_hover_bg};
    color: {success_hover_fg};
}}

QPushButton#SuccessBtn:disabled {{
    background-color: {p.tile_bg};
    color: {p.text_muted};
    border: 1px solid {p.hairline};
}}

/* ==== Format Pill Tiles ==== */
QPushButton#FormatCardBtn {{
    background-color: {p.surface};
    {ctrl_bevel}
    border-radius: 6px;
    padding: 7px 8px;
    text-align: center;
    color: {p.text_secondary};
    font-weight: 600;
    font-size: 12px;
}}

QPushButton#FormatCardBtn:hover {{
    background-color: {p.tile_hover};
    color: {p.text};
}}

QPushButton#FormatCardBtn:checked {{
    background-color: {p.accent_soft};
    border: 1.5px solid {p.accent};
    color: {p.accent_text};
}}

QPushButton#FormatCardBtn:disabled {{
    background-color: {p.tile_bg};
    border: 1px solid {p.hairline};
    color: {p.text_muted};
}}

/* ==== Seamless WinUI 3 Expander Disclosures ==== */
#InspectorSection {{
    background: transparent;
    border: none;
    border-top: 1px solid {p.hairline};
    border-radius: 0px;
}}

QPushButton#InspectorHeader {{
    background: transparent;
    border: none;
    border-radius: 6px;
    padding: 6px 4px;
    text-align: left;
    color: {p.text};
    font-weight: 600;
    font-size: 12.5px;
}}

QPushButton#InspectorHeader:hover {{
    background-color: {p.surface_hover};
}}

#CollapsibleSummary {{
    color: {p.text_muted};
    font-size: 11px;
    font-weight: 500;
}}

/* ==== Swatch Buttons ==== */
QPushButton#SwatchBtn {{
    background-color: {p.surface};
    {ctrl_bevel}
    border-radius: 6px;
    padding: 5px 4px;
    color: {p.text_secondary};
    font-size: 11.5px;
    font-weight: 600;
}}

QPushButton#SwatchBtn:hover {{
    background-color: {p.tile_hover};
}}

QPushButton#SwatchBtn:checked {{
    background-color: {p.accent_soft};
    border: 1.5px solid {p.accent};
    color: {p.accent_text};
}}

/* ==== Signature WinUI 3 Inputs (Bottom Fluent Blue Focus Bar!) ==== */
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox {{
    background-color: {p.input_bg};
    color: {p.text};
    {input_bevel}
    border-radius: 6px;
    padding: 6px 9px;
    min-height: 18px;
    selection-background-color: {p.accent};
    selection-color: {p.text_on_accent};
}}

QLineEdit:hover, QComboBox:hover, QSpinBox:hover, QDoubleSpinBox:hover {{
    background-color: {p.surface_alt};
}}

QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus {{
    background-color: {p.input_bg};
    border: 1px solid {p.border_strong};
    border-bottom: 2px solid {p.accent};
}}

QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled {{
    background-color: {p.tile_bg};
    color: {p.text_muted};
    border: 1px solid {p.hairline};
}}

QSpinBox, QDoubleSpinBox {{
    padding-right: 22px;
}}

QSpinBox::up-button, QDoubleSpinBox::up-button {{
    subcontrol-origin: border;
    subcontrol-position: top right;
    width: 20px;
    border: none;
    border-top-right-radius: 5px;
    background: transparent;
}}

QSpinBox::down-button, QDoubleSpinBox::down-button {{
    subcontrol-origin: border;
    subcontrol-position: bottom right;
    width: 20px;
    border: none;
    border-bottom-right-radius: 5px;
    background: transparent;
}}

QSpinBox::up-button:hover, QSpinBox::down-button:hover,
QDoubleSpinBox::up-button:hover, QDoubleSpinBox::down-button:hover {{
    background-color: {p.surface_hover};
}}

QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {{
    image: url("{chevron_up_url}");
    width: 11px;
    height: 11px;
}}

QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {{
    image: url("{chevron_url}");
    width: 11px;
    height: 11px;
}}

QComboBox::drop-down {{
    border: none;
    width: 24px;
}}

QComboBox::down-arrow {{
    image: url("{chevron_url}");
    width: 14px;
    height: 14px;
}}

QComboBox QAbstractItemView {{
    background-color: {p.card_bg};
    color: {p.text};
    border: 1px solid {p.border_strong};
    border-radius: 8px;
    padding: 4px;
    selection-background-color: {p.accent_soft};
    selection-color: {p.accent_text};
}}

QCheckBox {{
    spacing: 8px;
    color: {p.text_secondary};
    font-size: 12.5px;
}}

QCheckBox::indicator {{
    width: 18px;
    height: 18px;
    border-radius: 4px;
    border: 1.5px solid {p.border_strong};
    background-color: {p.input_bg};
}}

QCheckBox::indicator:checked {{
    background-color: {p.accent};
    border-color: {p.accent};
    image: url("{check_url}");
}}

/* ==== WinUI 3 Thin Progress Bar ==== */
QProgressBar {{
    background-color: {p.slate_soft};
    border: none;
    border-radius: 3px;
    text-align: center;
    color: transparent;
    min-height: 5px;
    max-height: 5px;
}}

QProgressBar::chunk {{
    background-color: {p.accent};
    border-radius: 3px;
}}

/* ==== Scrollbars & Lists ==== */
QScrollArea {{
    border: none;
    background: transparent;
}}

QScrollArea > QWidget > QWidget {{
    background: transparent;
}}

QListWidget {{
    background: transparent;
    border: none;
    outline: none;
}}

QListWidget::item {{
    background: transparent;
    border: none;
    padding: 0px;
}}

QScrollBar:vertical {{
    background: transparent;
    width: 7px;
    margin: 2px 1px;
}}

QScrollBar::handle:vertical {{
    background-color: {p.scrollbar_handle};
    border-radius: 3.5px;
    min-height: 28px;
}}

QScrollBar::handle:vertical:hover {{
    background-color: {p.scrollbar_hover};
}}

QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
    background: none;
    height: 0px;
}}

QScrollBar:horizontal {{
    background: transparent;
    height: 7px;
    margin: 1px 2px;
}}

QScrollBar::handle:horizontal {{
    background-color: {p.scrollbar_handle};
    border-radius: 3.5px;
    min-width: 28px;
}}

QScrollBar::handle:horizontal:hover {{
    background-color: {p.scrollbar_hover};
}}

QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal,
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{
    background: none;
    width: 0px;
}}

/* ==== WinUI 3 Semantic Badges ==== */
#PillInfo {{
    background-color: {p.accent_soft};
    color: {p.accent_text};
    border-radius: 5px;
    padding: 2px 8px;
    font-size: 11px;
    font-weight: 600;
}}

#PillSuccess {{
    background-color: {p.success_soft};
    color: {p.success};
    border-radius: 5px;
    padding: 2px 8px;
    font-size: 11px;
    font-weight: 600;
}}

#PillWarning {{
    background-color: {p.warning_soft};
    color: {p.warning};
    border-radius: 5px;
    padding: 2px 8px;
    font-size: 11px;
    font-weight: 600;
}}

#PillDanger {{
    background-color: {p.danger_soft};
    color: {p.danger};
    border-radius: 5px;
    padding: 2px 8px;
    font-size: 11px;
    font-weight: 600;
}}

#PillNeutral {{
    background-color: {p.slate_soft};
    color: {p.slate_ink};
    border-radius: 5px;
    padding: 2px 8px;
    font-size: 11px;
    font-weight: 600;
}}

/* ==== WinUI 3 InfoBar Toast ==== */
#ToastWidget {{
    background-color: {toast_bg};
    border: 1px solid {toast_border};
    border-radius: 8px;
}}

QDialog {{
    background-color: {p.shell_bg};
    color: {p.text};
}}

QMessageBox QPushButton, QDialogButtonBox QPushButton {{
    background-color: {p.surface};
    color: {p.text};
    {ctrl_bevel}
    border-radius: 6px;
    padding: 6px 14px;
    min-width: 72px;
    font-weight: 600;
}}

QMessageBox QPushButton:hover, QDialogButtonBox QPushButton:hover {{
    background-color: {p.tile_hover};
}}

QMessageBox QPushButton:pressed, QDialogButtonBox QPushButton:pressed {{
    background-color: {p.tile_bg};
}}

QMenu {{
    background-color: {p.card_bg};
    color: {p.text};
    border: 1px solid {p.border_strong};
    border-radius: 8px;
    padding: 4px;
}}

QMenu::item {{
    padding: 6px 18px;
    border-radius: 4px;
}}

QMenu::item:selected {{
    background-color: {p.accent_soft};
    color: {p.accent_text};
}}

QMenu::item:disabled {{
    color: {p.text_muted};
}}

QMenu::separator {{
    height: 1px;
    background: {p.hairline};
    margin: 4px 6px;
}}

QToolTip {{
    background-color: {tooltip_bg};
    color: {tooltip_fg};
    border: 1px solid {tooltip_border};
    border-radius: 6px;
    padding: 5px 9px;
    font-size: 12px;
}}
"""
