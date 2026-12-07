"""Light Pro & Obsidian Dark Pro design system for CopyShift v2.0 (Inter + tonal layering)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict

from app.config import ASSETS_DIR


@dataclass(frozen=True)
class ThemePalette:
    name: str
    is_dark: bool
    shell_bg: str          # Unified outer frame + sidebar + titlebar
    window_border: str
    sheet_bg: str          # Floating elevated workspace canvas
    sheet_border: str
    inspector_bg: str      # Seamless right dock inside sheet
    tile_bg: str           # Soft tonal tile (no heavy border!)
    tile_hover: str
    surface: str
    surface_alt: str
    surface_hover: str
    card_bg: str
    card_border: str
    hairline: str
    border_strong: str
    text: str
    text_secondary: str
    text_muted: str
    accent: str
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


LIGHT_PRO_PALETTE = ThemePalette(
    name="light",
    is_dark=False,
    shell_bg="#EFF1F5",
    window_border="#D5D9E2",
    sheet_bg="#FFFFFF",
    sheet_border="rgba(15, 23, 42, 0.085)",
    inspector_bg="#F9FAFC",
    tile_bg="#F4F5F9",
    tile_hover="#ECEEF5",
    surface="#FFFFFF",
    surface_alt="#F6F7FA",
    surface_hover="#ECEEF4",
    card_bg="#FFFFFF",
    card_border="rgba(15, 23, 42, 0.08)",
    hairline="rgba(15, 23, 42, 0.075)",
    border_strong="rgba(15, 23, 42, 0.14)",
    text="#111318",
    text_secondary="#454C59",
    text_muted="#7A8291",
    accent="#4F46E5",
    accent_top="#5B54EE",
    accent_bottom="#4338CA",
    accent_hover_top="#4F46E5",
    accent_hover_bottom="#3730A3",
    accent_pressed="#312E81",
    accent_edge="#3730A3",
    accent_soft="#EEF0FF",
    accent_text="#4338CA",
    success="#059669",
    success_soft="#E6F8F0",
    warning="#D97706",
    warning_soft="#FEF5E6",
    danger="#DC2626",
    danger_soft="#FEECEC",
    amber_soft="#FEF3D9",
    amber_ink="#B45309",
    emerald_soft="#DFF7EC",
    emerald_ink="#047857",
    purple_soft="#EFEAFE",
    purple_ink="#6D28D9",
    slate_soft="#E9ECF2",
    slate_ink="#475569",
    canvas_bg="#EAECEF",
    input_bg="#FFFFFF",
    scrollbar_handle="rgba(15, 23, 42, 0.16)",
    scrollbar_hover="rgba(15, 23, 42, 0.30)",
)

DARK_PRO_PALETTE = ThemePalette(
    name="dark",
    is_dark=True,
    shell_bg="#0D0F14",
    window_border="#242834",
    sheet_bg="#14171F",
    sheet_border="rgba(255, 255, 255, 0.075)",
    inspector_bg="#11141B",
    tile_bg="#1B1F2A",
    tile_hover="#232836",
    surface="#1A1E28",
    surface_alt="#161A23",
    surface_hover="#222735",
    card_bg="#181C25",
    card_border="rgba(255, 255, 255, 0.075)",
    hairline="rgba(255, 255, 255, 0.07)",
    border_strong="rgba(255, 255, 255, 0.13)",
    text="#F3F4F6",
    text_secondary="#B8C0CE",
    text_muted="#798294",
    accent="#6366F1",
    accent_top="#6F72F6",
    accent_bottom="#4F46E5",
    accent_hover_top="#6366F1",
    accent_hover_bottom="#4338CA",
    accent_pressed="#3730A3",
    accent_edge="#4338CA",
    accent_soft="rgba(99, 102, 241, 0.18)",
    accent_text="#A5B4FC",
    success="#10B981",
    success_soft="rgba(16, 185, 129, 0.15)",
    warning="#F59E0B",
    warning_soft="rgba(245, 158, 11, 0.15)",
    danger="#EF4444",
    danger_soft="rgba(239, 68, 68, 0.16)",
    amber_soft="rgba(245, 158, 11, 0.16)",
    amber_ink="#FBBF24",
    emerald_soft="rgba(16, 185, 129, 0.16)",
    emerald_ink="#34D399",
    purple_soft="rgba(139, 92, 246, 0.18)",
    purple_ink="#C4B5FD",
    slate_soft="rgba(148, 163, 184, 0.14)",
    slate_ink="#CBD5E1",
    canvas_bg="#0A0C10",
    input_bg="#11141B",
    scrollbar_handle="rgba(255, 255, 255, 0.15)",
    scrollbar_hover="rgba(255, 255, 255, 0.28)",
)

PALETTES: Dict[str, ThemePalette] = {
    "light": LIGHT_PRO_PALETTE,
    "dark": DARK_PRO_PALETTE,
}


def get_palette(theme_name: str) -> ThemePalette:
    return PALETTES.get(theme_name, LIGHT_PRO_PALETTE)


def build_stylesheet(p: ThemePalette, font_family: str = "Inter") -> str:
    check_url = (ASSETS_DIR / "check_white.svg").as_posix()
    chevron_url = (ASSETS_DIR / "chevron_down.svg").as_posix()
    return f"""
/* ==== Base Typography (Inter Pro) ==== */
QWidget {{
    font-family: "{font_family}", "Segoe UI", sans-serif;
    font-size: 13px;
    color: {p.text};
}}

QMainWindow, #AppRootFrame {{
    background-color: {p.shell_bg};
}}

#AppRootFrame {{
    border: 1px solid {p.window_border};
    border-radius: 10px;
}}

#AppRootFrame[maximized="true"] {{
    border: none;
    border-radius: 0px;
}}

/* ==== Unified Seamless Titlebar ==== */
#CustomTitleBar {{
    background-color: transparent;
    border: none;
}}

#BrandNameLabel {{
    font-size: 14px;
    font-weight: 700;
    color: {p.text};
    letter-spacing: -0.3px;
}}

#VersionChip {{
    background-color: {p.accent_soft};
    color: {p.accent_text};
    border-radius: 8px;
    padding: 2px 7px;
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
    border-radius: 10px;
    padding: 3px 10px;
    font-size: 11px;
    font-weight: 600;
}}

#TitleUpdateChip {{
    background-color: {p.accent_soft};
    color: {p.accent_text};
    border: 1px solid {p.accent};
    border-radius: 10px;
    padding: 3px 10px;
    font-size: 11px;
    font-weight: 600;
}}

#TitleUpdateChip:hover {{
    background-color: {p.accent};
    color: #FFFFFF;
}}

QPushButton#TitleIconBtn {{
    background: transparent;
    border: none;
    border-radius: 7px;
    padding: 0px;
    min-width: 30px;
    max-width: 30px;
    min-height: 28px;
    max-height: 28px;
}}

QPushButton#TitleIconBtn:hover {{
    background-color: {p.surface_hover};
}}

QPushButton#TitleCloseBtn {{
    background: transparent;
    border: none;
    border-radius: 7px;
    padding: 0px;
    min-width: 32px;
    max-width: 32px;
    min-height: 28px;
    max-height: 28px;
}}

QPushButton#TitleCloseBtn:hover {{
    background-color: {p.danger};
}}

/* ==== Left Sidebar Navigation (Seamless Rail) ==== */
#NavSidebar {{
    background-color: transparent;
    border: none;
}}

#NavSectionHeader {{
    color: {p.text_muted};
    font-size: 10px;
    font-weight: 700;
    letter-spacing: 0.8px;
    padding: 10px 12px 4px 12px;
}}

QPushButton#NavItemBtn {{
    background: transparent;
    border: none;
    border-radius: 9px;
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
    background-color: {p.surface};
    border: 1px solid {p.card_border};
    color: {p.text};
}}

QPushButton#NavItemBtn[upcoming="true"] {{
    color: {p.text_muted};
}}

QPushButton#NavItemBtn[upcoming="true"][active="true"] {{
    background-color: {p.surface};
    border: 1px solid {p.card_border};
    color: {p.text};
}}

#NavBadge {{
    background-color: {p.accent_soft};
    color: {p.accent_text};
    border-radius: 7px;
    padding: 1px 6px;
    font-size: 10px;
    font-weight: 700;
}}

#NavBadgeGreen {{
    background-color: {p.success_soft};
    color: {p.success};
    border-radius: 7px;
    padding: 1px 6px;
    font-size: 10px;
    font-weight: 700;
}}

#NavSoonBadge {{
    background-color: {p.slate_soft};
    color: {p.text_muted};
    border-radius: 6px;
    padding: 1px 6px;
    font-size: 9.5px;
    font-weight: 600;
}}

#SidebarFooter {{
    color: {p.text_muted};
    font-size: 11px;
    padding: 4px 12px;
}}

/* ==== Floating Elevated Workspace Sheet (Linear / Figma Light Pro!) ==== */
#WorkspaceSheet {{
    background-color: {p.sheet_bg};
    border: 1px solid {p.sheet_border};
    border-radius: 14px;
}}

#SubNavBar {{
    background-color: {p.sheet_bg};
    border-bottom: 1px solid {p.hairline};
    border-top-left-radius: 14px;
    border-top-right-radius: 14px;
}}

#InspectorPane {{
    background-color: {p.inspector_bg};
    border: none;
    border-left: 1px solid {p.hairline};
    border-top-right-radius: 13px;
    border-bottom-right-radius: 13px;
}}

/* ==== Hairline-Separated Cards & Surfaces ==== */
#Card, #HistoryCard, #RoadmapCard, #ResultCard {{
    background-color: {p.card_bg};
    border: 1px solid {p.card_border};
    border-radius: 12px;
}}

#TonalCard {{
    background-color: {p.tile_bg};
    border: none;
    border-radius: 11px;
}}

#QueueItemCard {{
    background-color: {p.tile_bg};
    border: 1px solid transparent;
    border-radius: 10px;
}}

#QueueItemCard:hover {{
    background-color: {p.tile_hover};
    border-color: {p.card_border};
}}

#PageTitle {{
    font-size: 20px;
    font-weight: 700;
    color: {p.text};
    letter-spacing: -0.4px;
}}

#PageSubtitle {{
    font-size: 12.5px;
    color: {p.text_muted};
}}

#SectionTitle {{
    font-size: 14px;
    font-weight: 700;
    color: {p.text};
    letter-spacing: -0.2px;
}}

#MicroHeader {{
    font-size: 10.5px;
    font-weight: 700;
    letter-spacing: 0.65px;
    color: {p.text_muted};
}}

#FieldLabel {{
    font-size: 11.5px;
    font-weight: 600;
    color: {p.text_secondary};
}}

#MutedLabel {{
    font-size: 12px;
    color: {p.text_muted};
}}

#ActiveModeBar {{
    background-color: {p.accent_soft};
    border: none;
    border-radius: 9px;
}}

#ActiveModeLabel {{
    color: {p.accent_text};
    font-size: 12px;
    font-weight: 600;
}}

/* ==== Tonal Borderless Preset Tiles (Zero Clutter!) ==== */
QPushButton#PresetBtn {{
    background-color: {p.tile_bg};
    border: 1px solid transparent;
    border-radius: 11px;
    padding: 8px 9px;
    text-align: left;
    color: {p.text};
}}

QPushButton#PresetBtn:hover {{
    background-color: {p.surface};
    border-color: {p.border_strong};
}}

QPushButton#PresetBtn[selected="true"] {{
    background-color: {p.accent_soft};
    border: 1.5px solid {p.accent};
}}

/* ==== Step Pills ==== */
#StepPill {{
    background-color: {p.surface};
    border: 1px solid {p.card_border};
    border-radius: 9px;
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

/* ==== Specular Tactile Primary & Secondary Buttons ==== */
QPushButton#PrimaryBtn {{
    background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {p.accent_top}, stop:1 {p.accent_bottom});
    color: #FFFFFF;
    border: 1px solid {p.accent_edge};
    border-radius: 10px;
    padding: 9px 16px;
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
    border-color: {p.hairline};
    color: {p.text_muted};
}}

QPushButton#SecondaryBtn {{
    background-color: {p.surface};
    color: {p.text};
    border: 1px solid {p.border_strong};
    border-radius: 9px;
    padding: 7px 12px;
    font-size: 12.5px;
    font-weight: 600;
}}

QPushButton#SecondaryBtn:hover {{
    background-color: {p.surface_alt};
    border-color: {p.accent};
}}

QPushButton#SecondaryBtn:disabled {{
    color: {p.text_muted};
    border-color: {p.hairline};
}}

QPushButton#GhostBtn {{
    background: transparent;
    color: {p.text_secondary};
    border: none;
    border-radius: 8px;
    padding: 5px 9px;
    font-size: 12px;
    font-weight: 600;
}}

QPushButton#GhostBtn:hover {{
    background-color: {p.surface_hover};
    color: {p.text};
}}

QPushButton#DangerBtn {{
    background-color: {p.danger_soft};
    color: {p.danger};
    border: none;
    border-radius: 9px;
    padding: 7px 12px;
    font-size: 12px;
    font-weight: 600;
}}

QPushButton#DangerBtn:hover {{
    background-color: {p.danger};
    color: #FFFFFF;
}}

QPushButton#SuccessBtn {{
    background-color: {p.success};
    color: #FFFFFF;
    border: none;
    border-radius: 9px;
    padding: 8px 14px;
    font-size: 12.5px;
    font-weight: 600;
}}

QPushButton#SuccessBtn:hover {{
    background-color: #047857;
}}

/* ==== Format Pill Tiles ==== */
QPushButton#FormatCardBtn {{
    background-color: {p.tile_bg};
    border: 1px solid transparent;
    border-radius: 9px;
    padding: 7px 8px;
    text-align: center;
    color: {p.text_secondary};
    font-weight: 600;
    font-size: 12px;
}}

QPushButton#FormatCardBtn:hover {{
    background-color: {p.surface};
    border-color: {p.border_strong};
    color: {p.text};
}}

QPushButton#FormatCardBtn:checked {{
    background-color: {p.accent_soft};
    border: 1.5px solid {p.accent};
    color: {p.accent_text};
}}

/* ==== Seamless Borderless Inspector Disclosures ==== */
#InspectorSection {{
    background: transparent;
    border: none;
    border-top: 1px solid {p.hairline};
    border-radius: 0px;
}}

QPushButton#InspectorHeader {{
    background: transparent;
    border: none;
    border-radius: 8px;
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
    background-color: {p.tile_bg};
    border: 1px solid transparent;
    border-radius: 8px;
    padding: 5px 4px;
    color: {p.text_secondary};
    font-size: 11.5px;
    font-weight: 600;
}}

QPushButton#SwatchBtn:hover {{
    background-color: {p.surface};
    border-color: {p.border_strong};
}}

QPushButton#SwatchBtn:checked {{
    background-color: {p.accent_soft};
    border: 1.5px solid {p.accent};
    color: {p.accent_text};
}}

/* ==== Clean Modern Inputs ==== */
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox {{
    background-color: {p.input_bg};
    color: {p.text};
    border: 1px solid {p.border_strong};
    border-radius: 8px;
    padding: 6px 9px;
    min-height: 18px;
    selection-background-color: {p.accent};
    selection-color: #FFFFFF;
}}

QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus {{
    border: 1.5px solid {p.accent};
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
    background-color: {p.surface};
    color: {p.text};
    border: 1px solid {p.border_strong};
    border-radius: 9px;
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
    width: 17px;
    height: 17px;
    border-radius: 5px;
    border: 1.5px solid {p.border_strong};
    background-color: {p.input_bg};
}}

QCheckBox::indicator:checked {{
    background-color: {p.accent};
    border-color: {p.accent};
    image: url("{check_url}");
}}

/* ==== Progress Bar ==== */
QProgressBar {{
    background-color: {p.tile_bg};
    border: none;
    border-radius: 5px;
    text-align: center;
    color: {p.text_secondary};
    font-size: 10.5px;
    font-weight: 600;
    min-height: 10px;
    max-height: 12px;
}}

QProgressBar::chunk {{
    background-color: {p.accent};
    border-radius: 5px;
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

/* ==== Status Pills ==== */
#PillInfo {{
    background-color: {p.accent_soft};
    color: {p.accent_text};
    border-radius: 7px;
    padding: 2px 8px;
    font-size: 11px;
    font-weight: 600;
}}

#PillSuccess {{
    background-color: {p.success_soft};
    color: {p.success};
    border-radius: 7px;
    padding: 2px 8px;
    font-size: 11px;
    font-weight: 600;
}}

#PillWarning {{
    background-color: {p.warning_soft};
    color: {p.warning};
    border-radius: 7px;
    padding: 2px 8px;
    font-size: 11px;
    font-weight: 600;
}}

#PillDanger {{
    background-color: {p.danger_soft};
    color: {p.danger};
    border-radius: 7px;
    padding: 2px 8px;
    font-size: 11px;
    font-weight: 600;
}}

#PillNeutral {{
    background-color: {p.slate_soft};
    color: {p.slate_ink};
    border-radius: 7px;
    padding: 2px 8px;
    font-size: 11px;
    font-weight: 600;
}}

/* ==== High-Contrast Sonner/Linear Floating Toast ==== */
#ToastWidget {{
    background-color: #161822;
    border: 1px solid rgba(255, 255, 255, 0.12);
    border-radius: 10px;
}}

QDialog {{
    background-color: {p.shell_bg};
    color: {p.text};
}}

QToolTip {{
    background-color: #161822;
    color: #F8FAFC;
    border: 1px solid rgba(255, 255, 255, 0.12);
    border-radius: 7px;
    padding: 5px 9px;
    font-size: 12px;
}}
"""
