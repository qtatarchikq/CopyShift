"""Bespoke Light & Dark QSS design system for CopyShift v2.0 native Windows desktop UI."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict

from app.config import ASSETS_DIR


@dataclass(frozen=True)
class ThemePalette:
    name: str
    window_bg: str
    window_border: str
    titlebar_bg: str
    sidebar_bg: str
    sidebar_border: str
    surface: str
    surface_alt: str
    surface_hover: str
    card_bg: str
    card_border: str
    border: str
    border_strong: str
    text: str
    text_secondary: str
    text_muted: str
    accent: str
    accent_hover: str
    accent_pressed: str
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


LIGHT_PALETTE = ThemePalette(
    name="light",
    window_bg="#F3F5F9",
    window_border="#CBD5E1",
    titlebar_bg="#FFFFFF",
    sidebar_bg="#EBF0F6",
    sidebar_border="#DCE3ED",
    surface="#FFFFFF",
    surface_alt="#F7F9FC",
    surface_hover="#EDF2F8",
    card_bg="#FFFFFF",
    card_border="#DFE6F0",
    border="#DDE4EE",
    border_strong="#C4D0DF",
    text="#0F172A",
    text_secondary="#334155",
    text_muted="#64748B",
    accent="#2563EB",
    accent_hover="#1D4ED8",
    accent_pressed="#1E40AF",
    accent_soft="#E8F0FE",
    accent_text="#1D4ED8",
    success="#059669",
    success_soft="#DCFCE7",
    warning="#D97706",
    warning_soft="#FEF3C7",
    danger="#DC2626",
    danger_soft="#FEE2E2",
    amber_soft="#FEF3C7",
    amber_ink="#B45309",
    emerald_soft="#D1FAE5",
    emerald_ink="#047857",
    purple_soft="#EDE9FE",
    purple_ink="#6D28D9",
    slate_soft="#E2E8F0",
    slate_ink="#334155",
    canvas_bg="#E5EAF2",
    input_bg="#FFFFFF",
    scrollbar_handle="#C5D0DF",
    scrollbar_hover="#94A3B8",
)

DARK_PALETTE = ThemePalette(
    name="dark",
    window_bg="#10141C",
    window_border="#283244",
    titlebar_bg="#141923",
    sidebar_bg="#131822",
    sidebar_border="#222B3B",
    surface="#181F2B",
    surface_alt="#141A24",
    surface_hover="#222C3D",
    card_bg="#1A2230",
    card_border="#283347",
    border="#263144",
    border_strong="#384760",
    text="#F1F5F9",
    text_secondary="#CBD5E1",
    text_muted="#8A9BB3",
    accent="#3B82F6",
    accent_hover="#2563EB",
    accent_pressed="#1D4ED8",
    accent_soft="#1B2E4E",
    accent_text="#93C5FD",
    success="#10B981",
    success_soft="#11382B",
    warning="#F59E0B",
    warning_soft="#3A2B11",
    danger="#EF4444",
    danger_soft="#3D191D",
    amber_soft="#382A14",
    amber_ink="#FBBF24",
    emerald_soft="#133429",
    emerald_ink="#34D399",
    purple_soft="#2A1F47",
    purple_ink="#C4B5FD",
    slate_soft="#232D3F",
    slate_ink="#CBD5E1",
    canvas_bg="#0B0E14",
    input_bg="#131924",
    scrollbar_handle="#334155",
    scrollbar_hover="#475569",
)

PALETTES: Dict[str, ThemePalette] = {
    "light": LIGHT_PALETTE,
    "dark": DARK_PALETTE,
}


def get_palette(theme_name: str) -> ThemePalette:
    return PALETTES.get(theme_name, LIGHT_PALETTE)


def build_stylesheet(p: ThemePalette) -> str:
    check_url = (ASSETS_DIR / "check_white.svg").as_posix()
    chevron_url = (ASSETS_DIR / "chevron_down.svg").as_posix()
    return f"""
/* ==== Base Typography & Window Frame ==== */
QWidget {{
    font-family: "Segoe UI", "Segoe UI Variable Text", sans-serif;
    font-size: 13px;
    color: {p.text};
}}

QMainWindow, #AppRootFrame {{
    background-color: {p.window_bg};
}}

#AppRootFrame {{
    border: 1px solid {p.window_border};
    border-radius: 10px;
}}

#AppRootFrame[maximized="true"] {{
    border: none;
    border-radius: 0px;
}}

/* ==== Custom Frameless Titlebar ==== */
#CustomTitleBar {{
    background-color: {p.titlebar_bg};
    border-bottom: 1px solid {p.border};
    border-top-left-radius: 9px;
    border-top-right-radius: 9px;
}}

#CustomTitleBar[maximized="true"] {{
    border-top-left-radius: 0px;
    border-top-right-radius: 0px;
}}

#BrandNameLabel {{
    font-size: 14px;
    font-weight: 700;
    color: {p.text};
    letter-spacing: -0.2px;
}}

#VersionChip {{
    background-color: {p.accent_soft};
    color: {p.accent_text};
    border-radius: 9px;
    padding: 2px 7px;
    font-size: 11px;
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
    border-radius: 11px;
    padding: 3px 10px;
    font-size: 11.5px;
    font-weight: 600;
}}

#TitleUpdateChip {{
    background-color: {p.accent_soft};
    color: {p.accent_text};
    border: 1px solid {p.accent};
    border-radius: 11px;
    padding: 3px 10px;
    font-size: 11.5px;
    font-weight: 600;
}}

#TitleUpdateChip:hover {{
    background-color: {p.accent};
    color: #FFFFFF;
}}

QPushButton#TitleIconBtn {{
    background: transparent;
    border: none;
    border-radius: 6px;
    padding: 0px;
    min-width: 32px;
    max-width: 32px;
    min-height: 28px;
    max-height: 28px;
}}

QPushButton#TitleIconBtn:hover {{
    background-color: {p.surface_hover};
}}

QPushButton#TitleCloseBtn {{
    background: transparent;
    border: none;
    border-radius: 6px;
    padding: 0px;
    min-width: 34px;
    max-width: 34px;
    min-height: 28px;
    max-height: 28px;
}}

QPushButton#TitleCloseBtn:hover {{
    background-color: {p.danger};
}}

/* ==== Left Sidebar Navigation ==== */
#NavSidebar {{
    background-color: {p.sidebar_bg};
    border-right: 1px solid {p.sidebar_border};
    border-bottom-left-radius: 9px;
}}

#NavSidebar[maximized="true"] {{
    border-bottom-left-radius: 0px;
}}

#NavSectionHeader {{
    color: {p.text_muted};
    font-size: 10.5px;
    font-weight: 700;
    letter-spacing: 0.7px;
    padding: 10px 12px 4px 12px;
}}

QPushButton#NavItemBtn {{
    background: transparent;
    border: 1px solid transparent;
    border-radius: 9px;
    padding: 8px 10px;
    text-align: left;
    color: {p.text_secondary};
    font-size: 13px;
    font-weight: 600;
}}

QPushButton#NavItemBtn:hover {{
    background-color: {p.surface_hover};
    color: {p.text};
}}

QPushButton#NavItemBtn[active="true"] {{
    background-color: {p.surface};
    border: 1px solid {p.card_border};
    color: {p.accent_text};
}}

QPushButton#NavItemBtn[upcoming="true"] {{
    color: {p.text_muted};
    font-weight: 500;
}}

QPushButton#NavItemBtn[upcoming="true"]:hover {{
    color: {p.text_secondary};
    background-color: {p.surface_hover};
}}

QPushButton#NavItemBtn[upcoming="true"][active="true"] {{
    background-color: {p.surface};
    border: 1px solid {p.card_border};
    color: {p.text};
    font-weight: 600;
}}

#NavBadge {{
    background-color: {p.accent_soft};
    color: {p.accent_text};
    border-radius: 8px;
    padding: 1px 6px;
    font-size: 10.5px;
    font-weight: 700;
}}

#NavBadgeGreen {{
    background-color: {p.success_soft};
    color: {p.success};
    border-radius: 8px;
    padding: 1px 6px;
    font-size: 10.5px;
    font-weight: 700;
}}

#NavSoonBadge {{
    background-color: {p.slate_soft};
    color: {p.text_muted};
    border-radius: 7px;
    padding: 1px 6px;
    font-size: 10px;
    font-weight: 600;
}}

#SidebarFooter {{
    color: {p.text_muted};
    font-size: 11px;
    padding: 4px 10px;
}}

/* ==== Cards & Panels ==== */
#Card, #PanelCard, #PresetCard, #QueueItemCard, #ResultCard, #HistoryCard, #RoadmapCard {{
    background-color: {p.card_bg};
    border: 1px solid {p.card_border};
    border-radius: 12px;
}}

#SettingsSidePanel {{
    background-color: {p.card_bg};
    border: 1px solid {p.card_border};
    border-radius: 14px;
}}

#SectionTitle {{
    font-size: 15px;
    font-weight: 700;
    color: {p.text};
}}

#PageTitle {{
    font-size: 20px;
    font-weight: 700;
    color: {p.text};
    letter-spacing: -0.3px;
}}

#PageSubtitle {{
    font-size: 12.5px;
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
    border: 1px solid {p.border};
    border-radius: 9px;
}}

#ActiveModeLabel {{
    color: {p.accent_text};
    font-size: 12px;
    font-weight: 600;
}}

/* ==== Preset Grid Cards ==== */
QPushButton#PresetBtn {{
    background-color: {p.card_bg};
    border: 1px solid {p.card_border};
    border-radius: 11px;
    padding: 8px 10px;
    text-align: left;
    color: {p.text};
}}

QPushButton#PresetBtn:hover {{
    border-color: {p.accent};
    background-color: {p.surface_alt};
}}

QPushButton#PresetBtn[selected="true"] {{
    border: 1.5px solid {p.accent};
    background-color: {p.accent_soft};
}}

/* ==== Drop Zone ==== */
#DropZoneFrame {{
    background-color: {p.card_bg};
    border: 1.5px dashed {p.border_strong};
    border-radius: 14px;
}}

#DropZoneFrame[dragActive="true"] {{
    border: 2px dashed {p.accent};
    background-color: {p.accent_soft};
}}

#StepPill {{
    background-color: {p.surface_alt};
    border: 1px solid {p.border};
    border-radius: 9px;
    padding: 6px 10px;
}}

#StepNum {{
    background-color: {p.accent};
    color: #FFFFFF;
    border-radius: 9px;
    font-size: 11px;
    font-weight: 700;
    min-width: 18px;
    max-width: 18px;
    min-height: 18px;
    max-height: 18px;
}}

/* ==== Buttons ==== */
QPushButton#PrimaryBtn {{
    background-color: {p.accent};
    color: #FFFFFF;
    border: none;
    border-radius: 10px;
    padding: 10px 16px;
    font-size: 13.5px;
    font-weight: 700;
}}

QPushButton#PrimaryBtn:hover {{
    background-color: {p.accent_hover};
}}

QPushButton#PrimaryBtn:pressed {{
    background-color: {p.accent_pressed};
}}

QPushButton#PrimaryBtn:disabled {{
    background-color: {p.border_strong};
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
    background-color: {p.surface_hover};
    border-color: {p.accent};
}}

QPushButton#SecondaryBtn:disabled {{
    color: {p.text_muted};
    border-color: {p.border};
}}

QPushButton#GhostBtn {{
    background: transparent;
    color: {p.text_secondary};
    border: 1px solid transparent;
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
    border: 1px solid transparent;
    border-radius: 8px;
    padding: 6px 11px;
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
    font-weight: 700;
}}

QPushButton#SuccessBtn:hover {{
    background-color: #047857;
}}

/* ==== Format / Segmented Buttons ==== */
QPushButton#FormatCardBtn {{
    background-color: {p.surface_alt};
    border: 1px solid {p.border};
    border-radius: 9px;
    padding: 7px 8px;
    text-align: center;
    color: {p.text};
    font-weight: 600;
    font-size: 12.5px;
}}

QPushButton#FormatCardBtn:hover {{
    border-color: {p.accent};
    background-color: {p.surface_hover};
}}

QPushButton#FormatCardBtn:checked {{
    background-color: {p.accent};
    border-color: {p.accent};
    color: #FFFFFF;
}}

QPushButton#SegBtn {{
    background-color: {p.surface_alt};
    border: 1px solid {p.border};
    border-radius: 8px;
    padding: 5px 5px;
    color: {p.text_secondary};
    font-size: 12px;
    font-weight: 600;
}}

QPushButton#SegBtn:hover {{
    border-color: {p.accent};
    color: {p.text};
}}

QPushButton#SegBtn:checked {{
    background-color: {p.accent};
    border-color: {p.accent};
    color: #FFFFFF;
}}

QPushButton#SegBtn:disabled {{
    color: {p.text_muted};
    background-color: {p.surface_alt};
    border-color: {p.border};
}}

/* ==== Collapsible Sections ==== */
#CollapsibleBox {{
    background-color: {p.surface_alt};
    border: 1px solid {p.border};
    border-radius: 10px;
}}

QPushButton#CollapsibleHeader {{
    background: transparent;
    border: none;
    border-radius: 9px;
    padding: 8px 10px;
    text-align: left;
    color: {p.text};
    font-weight: 600;
    font-size: 12.5px;
}}

QPushButton#CollapsibleHeader:hover {{
    background-color: {p.surface_hover};
}}

#CollapsibleSummary {{
    color: {p.text_muted};
    font-size: 11px;
    font-weight: 500;
}}

/* ==== Form Inputs ==== */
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
    width: 17px;
    height: 17px;
    border-radius: 5px;
    border: 1.5px solid {p.border_strong};
    background-color: {p.input_bg};
}}

QCheckBox::indicator:hover {{
    border-color: {p.accent};
}}

QCheckBox::indicator:checked {{
    background-color: {p.accent};
    border-color: {p.accent};
    image: url("{check_url}");
}}

/* ==== Sliders ==== */
QSlider::groove:horizontal {{
    border: none;
    height: 5px;
    background-color: {p.border_strong};
    border-radius: 3px;
}}

QSlider::sub-page:horizontal {{
    background-color: {p.accent};
    border-radius: 3px;
}}

QSlider::handle:horizontal {{
    background-color: {p.surface};
    border: 2px solid {p.accent};
    width: 14px;
    height: 14px;
    margin: -5px 0;
    border-radius: 8px;
}}

QSlider::handle:horizontal:hover {{
    background-color: {p.accent};
}}

/* ==== Progress Bar ==== */
QProgressBar {{
    background-color: {p.surface_alt};
    border: 1px solid {p.border};
    border-radius: 6px;
    text-align: center;
    color: {p.text_secondary};
    font-size: 11px;
    font-weight: 600;
    min-height: 14px;
    max-height: 16px;
}}

QProgressBar::chunk {{
    background-color: {p.accent};
    border-radius: 5px;
}}

/* ==== Lists & Scroll Areas ==== */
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
    margin: 0px;
}}

QScrollBar:vertical {{
    background: transparent;
    width: 8px;
    margin: 2px 1px;
}}

QScrollBar::handle:vertical {{
    background-color: {p.scrollbar_handle};
    border-radius: 4px;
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
    height: 8px;
    margin: 1px 2px;
}}

QScrollBar::handle:horizontal {{
    background-color: {p.scrollbar_handle};
    border-radius: 4px;
    min-width: 28px;
}}

QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal,
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{
    background: none;
    width: 0px;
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

/* ==== Toast & Dialogs ==== */
#ToastWidget {{
    background-color: {p.card_bg};
    border: 1.5px solid {p.accent};
    border-radius: 11px;
    padding: 8px 14px;
}}

QDialog {{
    background-color: {p.window_bg};
    color: {p.text};
}}

QToolTip {{
    background-color: {p.card_bg};
    color: {p.text};
    border: 1px solid {p.border_strong};
    border-radius: 6px;
    padding: 5px 8px;
    font-size: 12px;
}}
"""
