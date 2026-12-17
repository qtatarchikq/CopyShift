"""QSS template parts for the CopyShift Fluent 2 theme.

The giant stylesheet template previously living inside
:func:`app.ui.theme.build_stylesheet` is split here into ordered, logical
parts.  Each part is a ``str.format``-style template: palette fields are
referenced by name (``{text}``, ``{accent}`` …) and literal CSS braces are
doubled (``{{`` / ``}}``) exactly as in the original f-string template.

:func:`assemble_stylesheet` formats the parts against the palette plus the
derived values (bevels, toast colours, asset URLs) and joins them in
``QSS_PARTS`` order.  The assembled text is byte-identical to the original
single-template version — verified by sha256 in tests — so the parts must
never be reordered or "improved".
"""
from __future__ import annotations

from dataclasses import asdict
from typing import TYPE_CHECKING, Dict, Tuple

from app.config import ASSETS_DIR

if TYPE_CHECKING:
    from app.ui.theme import ThemePalette

# ---------------------------------------------------------------------------
# Base typography & application frame
# ---------------------------------------------------------------------------

QSS_BASE = """\
/* ==== Base Typography (Windows 11 Fluent 2) ==== */
QWidget {{
    font-family: "{font_family}", "Inter", "Segoe UI", sans-serif;
    font-size: 13px;
    color: {text};
}}

QMainWindow, #AppRootFrame {{
    background-color: {root_bg};
}}

#AppRootFrame {{
    border: 1px solid {window_border};
    border-radius: 10px;
}}

#AppRootFrame[maximized="true"] {{
    border: none;
    border-radius: 0px;
}}
"""

# ---------------------------------------------------------------------------
# Frameless titlebar
# ---------------------------------------------------------------------------

QSS_TITLEBAR = """\
/* ==== Fluent 2 Frameless Titlebar ==== */
#CustomTitleBar {{
    background-color: transparent;
    border: none;
}}

#BrandNameLabel {{
    font-size: 13.5px;
    font-weight: 700;
    color: {text};
    letter-spacing: -0.2px;
}}

#VersionChip {{
    background-color: {accent_soft};
    color: {accent_text};
    border-radius: 5px;
    padding: 2px 6px;
    font-size: 10.5px;
    font-weight: 700;
}}

#TitleBreadcrumb {{
    color: {text_muted};
    font-size: 12.5px;
    font-weight: 500;
}}

#TitleStatusChip {{
    background-color: {success_soft};
    color: {success};
    border: none;
    border-radius: 6px;
    padding: 3px 10px;
    font-size: 11px;
    font-weight: 600;
}}

#TitleUpdateChip {{
    background-color: {accent_soft};
    color: {accent_text};
    border: 1px solid {accent};
    border-radius: 6px;
    padding: 3px 10px;
    font-size: 11px;
    font-weight: 600;
}}

#TitleUpdateChip:hover {{
    background-color: {accent};
    color: {text_on_accent};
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
    background-color: {surface_hover};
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
    background-color: {surface_hover};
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
"""

# ---------------------------------------------------------------------------
# NavigationView sidebar
# ---------------------------------------------------------------------------

QSS_SIDEBAR = """\
/* ==== WinUI 3 NavigationView Sidebar ==== */
#NavSidebar {{
    background-color: transparent;
    border: none;
}}

#NavSectionHeader {{
    color: {text_muted};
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
    background-color: {surface_hover};
}}

QPushButton#NavItemBtn {{
    background: transparent;
    border: none;
    border-radius: 6px;
    padding: 7px 10px;
    text-align: left;
    color: {text_secondary};
    font-size: 13px;
    font-weight: 500;
}}

QPushButton#NavItemBtn:hover {{
    background-color: {surface_hover};
    color: {text};
}}

QPushButton#NavItemBtn[active="true"] {{
    background-color: {surface_hover};
    border: none;
    color: {text};
}}

QPushButton#NavItemBtn[upcoming="true"] {{
    color: {text_muted};
}}

QPushButton#NavItemBtn[upcoming="true"][active="true"] {{
    background-color: {surface_hover};
    border: none;
    color: {text};
}}

#NavBadge {{
    background-color: {accent_soft};
    color: {accent_text};
    border-radius: 5px;
    padding: 1px 6px;
    font-size: 10px;
    font-weight: 700;
}}

#NavBadgeGreen {{
    background-color: {success_soft};
    color: {success};
    border-radius: 5px;
    padding: 1px 6px;
    font-size: 10px;
    font-weight: 700;
}}

#NavSoonBadge {{
    background-color: {slate_soft};
    color: {text_muted};
    border-radius: 5px;
    padding: 1px 6px;
    font-size: 9.5px;
    font-weight: 600;
}}

#SidebarFooter {{
    color: {text_muted};
    font-size: 11px;
    padding: 4px 12px;
}}
"""

# ---------------------------------------------------------------------------
# Layered content sheet
# ---------------------------------------------------------------------------

QSS_CONTENT_SHEET = """\
/* ==== WinUI 3 Layered Content Sheet (LayerFillColorDefault) ==== */
#WorkspaceSheet {{
    background-color: {sheet_fill};
    border: 1px solid {sheet_border};
    border-radius: 10px;
}}

#SubNavBar {{
    background-color: transparent;
    border-bottom: 1px solid {hairline};
    border-top-left-radius: 10px;
    border-top-right-radius: 10px;
}}

#InspectorPane {{
    background-color: {inspector_bg};
    border: none;
    border-left: 1px solid {hairline};
    border-top-right-radius: 9px;
    border-bottom-right-radius: 9px;
}}
"""

# ---------------------------------------------------------------------------
# Cards & surfaces
# ---------------------------------------------------------------------------

QSS_CARDS = """\
/* ==== WinUI 3 Cards & Surfaces (8px Radius) ==== */
#Card, #HistoryCard, #RoadmapCard, #ResultCard {{
    background-color: {card_bg};
    border: 1px solid {card_border};
    border-radius: 8px;
}}

#TonalCard {{
    background-color: {tile_bg};
    border: 1px solid {hairline};
    border-radius: 8px;
}}

#QueueItemCard {{
    background-color: {card_bg};
    border: 1px solid {card_border};
    border-radius: 7px;
}}

#QueueItemCard:hover {{
    background-color: {tile_hover};
    border-color: {border_strong};
}}

#PageTitle {{
    font-size: 21px;
    font-weight: 600;
    color: {text};
    letter-spacing: -0.3px;
}}

#PageSubtitle {{
    font-size: 12.5px;
    color: {text_muted};
}}

#SectionTitle {{
    font-size: 14px;
    font-weight: 600;
    color: {text};
    letter-spacing: -0.1px;
}}

#MicroHeader {{
    font-size: 11px;
    font-weight: 600;
    letter-spacing: 0.35px;
    color: {text_muted};
}}

#FieldLabel {{
    font-size: 12px;
    font-weight: 600;
    color: {text_secondary};
}}

#MutedLabel {{
    font-size: 12px;
    color: {text_muted};
}}

#ActiveModeBar {{
    background-color: {accent_soft};
    border: 1px solid {hairline};
    border-radius: 6px;
}}

#ActiveModeLabel {{
    color: {accent_text};
    font-size: 12px;
    font-weight: 600;
}}
"""

# ---------------------------------------------------------------------------
# Preset action tiles
# ---------------------------------------------------------------------------

QSS_PRESET_TILES = """\
/* ==== WinUI 3 Preset Action Tiles ==== */
QPushButton#PresetBtn {{
    background-color: {card_bg};
    {ctrl_bevel}
    border-radius: 8px;
    padding: 8px 9px;
    text-align: left;
    color: {text};
}}

QPushButton#PresetBtn:hover {{
    background-color: {surface_alt};
    border-color: {border_strong};
}}

QPushButton#PresetBtn[selected="true"] {{
    background-color: {accent_soft};
    border: 1.5px solid {accent};
}}
"""

# ---------------------------------------------------------------------------
# Step pills
# ---------------------------------------------------------------------------

QSS_STEP_PILLS = """\
/* ==== Step Pills ==== */
#StepPill {{
    background-color: {card_bg};
    border: 1px solid {card_border};
    border-radius: 7px;
    padding: 5px 10px;
}}

#StepNum {{
    background-color: {accent_soft};
    color: {accent_text};
    border-radius: 9px;
    font-size: 10.5px;
    font-weight: 700;
    min-width: 18px;
    max-width: 18px;
    min-height: 18px;
    max-height: 18px;
}}
"""

# ---------------------------------------------------------------------------
# Accent & standard buttons
# ---------------------------------------------------------------------------

QSS_BUTTONS = """\
/* ==== WinUI 3 Accent & Standard Buttons (6px Radius + Elevation Bevel) ==== */
QPushButton#PrimaryBtn {{
    background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {accent_top}, stop:1 {accent_bottom});
    color: {text_on_accent};
    {primary_bevel}
    border-radius: 6px;
    padding: 8px 16px;
    font-size: 13px;
    font-weight: 600;
}}

QPushButton#PrimaryBtn:hover {{
    background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {accent_hover_top}, stop:1 {accent_hover_bottom});
}}

QPushButton#PrimaryBtn:pressed {{
    background-color: {accent_pressed};
}}

QPushButton#PrimaryBtn:disabled {{
    background-color: {tile_bg};
    border: 1px solid {hairline};
    color: {text_muted};
}}

QPushButton#SecondaryBtn {{
    background-color: {surface};
    color: {text};
    {ctrl_bevel}
    border-radius: 6px;
    padding: 6px 12px;
    font-size: 12.5px;
    font-weight: 500;
}}

QPushButton#SecondaryBtn:hover {{
    background-color: {tile_hover};
}}

QPushButton#SecondaryBtn:pressed {{
    background-color: {tile_bg};
    border-color: {hairline};
}}

QPushButton#SecondaryBtn:disabled {{
    color: {text_muted};
    border-color: {hairline};
}}

QPushButton#GhostBtn {{
    background: transparent;
    color: {text_secondary};
    border: none;
    border-radius: 6px;
    padding: 5px 9px;
    font-size: 12px;
    font-weight: 500;
}}

QPushButton#GhostBtn:hover {{
    background-color: {surface_hover};
    color: {text};
}}

QPushButton#GhostBtn:disabled {{
    background: transparent;
    color: {text_muted};
}}

QPushButton#DangerBtn {{
    background-color: {danger_soft};
    color: {danger};
    border: 1px solid transparent;
    border-radius: 6px;
    padding: 6px 12px;
    font-size: 12px;
    font-weight: 600;
}}

QPushButton#DangerBtn:hover {{
    background-color: {danger};
    color: {text_on_accent};
}}

QPushButton#DangerBtn:disabled {{
    background-color: {tile_bg};
    color: {text_muted};
    border: 1px solid {hairline};
}}

QPushButton#SuccessBtn {{
    background-color: {success};
    color: {text_on_accent};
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
    background-color: {tile_bg};
    color: {text_muted};
    border: 1px solid {hairline};
}}
"""

# ---------------------------------------------------------------------------
# Format pill tiles
# ---------------------------------------------------------------------------

QSS_FORMAT_TILES = """\
/* ==== Format Pill Tiles ==== */
QPushButton#FormatCardBtn {{
    background-color: {surface};
    {ctrl_bevel}
    border-radius: 6px;
    padding: 7px 8px;
    text-align: center;
    color: {text_secondary};
    font-weight: 600;
    font-size: 12px;
}}

QPushButton#FormatCardBtn:hover {{
    background-color: {tile_hover};
    color: {text};
}}

QPushButton#FormatCardBtn:checked {{
    background-color: {accent_soft};
    border: 1.5px solid {accent};
    color: {accent_text};
}}

QPushButton#FormatCardBtn:disabled {{
    background-color: {tile_bg};
    border: 1px solid {hairline};
    color: {text_muted};
}}
"""

# ---------------------------------------------------------------------------
# Expander disclosures
# ---------------------------------------------------------------------------

QSS_EXPANDER = """\
/* ==== Seamless WinUI 3 Expander Disclosures ==== */
#InspectorSection {{
    background: transparent;
    border: none;
    border-top: 1px solid {hairline};
    border-radius: 0px;
}}

QPushButton#InspectorHeader {{
    background: transparent;
    border: none;
    border-radius: 6px;
    padding: 6px 4px;
    text-align: left;
    color: {text};
    font-weight: 600;
    font-size: 12.5px;
}}

QPushButton#InspectorHeader:hover {{
    background-color: {surface_hover};
}}

#CollapsibleSummary {{
    color: {text_muted};
    font-size: 11px;
    font-weight: 500;
}}
"""

# ---------------------------------------------------------------------------
# Swatch buttons
# ---------------------------------------------------------------------------

QSS_SWATCH_BUTTONS = """\
/* ==== Swatch Buttons ==== */
QPushButton#SwatchBtn {{
    background-color: {surface};
    {ctrl_bevel}
    border-radius: 6px;
    padding: 5px 4px;
    color: {text_secondary};
    font-size: 11.5px;
    font-weight: 600;
}}

QPushButton#SwatchBtn:hover {{
    background-color: {tile_hover};
}}

QPushButton#SwatchBtn:checked {{
    background-color: {accent_soft};
    border: 1.5px solid {accent};
    color: {accent_text};
}}
"""

# ---------------------------------------------------------------------------
# Inputs: line edits, combo boxes, spin boxes, checkboxes
# ---------------------------------------------------------------------------

QSS_INPUTS = """\
/* ==== Signature WinUI 3 Inputs (Bottom Fluent Blue Focus Bar!) ==== */
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox {{
    background-color: {input_bg};
    color: {text};
    {input_bevel}
    border-radius: 6px;
    padding: 6px 9px;
    min-height: 18px;
    selection-background-color: {accent};
    selection-color: {text_on_accent};
}}

QLineEdit:hover, QComboBox:hover, QSpinBox:hover, QDoubleSpinBox:hover {{
    background-color: {surface_alt};
}}

QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus {{
    background-color: {input_bg};
    border: 1px solid {border_strong};
    border-bottom: 2px solid {accent};
}}

QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled {{
    background-color: {tile_bg};
    color: {text_muted};
    border: 1px solid {hairline};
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
    background-color: {surface_hover};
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
    background-color: {card_bg};
    color: {text};
    border: 1px solid {border_strong};
    border-radius: 8px;
    padding: 4px;
    selection-background-color: {accent_soft};
    selection-color: {accent_text};
}}

QCheckBox {{
    spacing: 8px;
    color: {text_secondary};
    font-size: 12.5px;
}}

QCheckBox::indicator {{
    width: 18px;
    height: 18px;
    border-radius: 4px;
    border: 1.5px solid {border_strong};
    background-color: {input_bg};
}}

QCheckBox::indicator:checked {{
    background-color: {accent};
    border-color: {accent};
    image: url("{check_url}");
}}
"""

# ---------------------------------------------------------------------------
# Progress bar
# ---------------------------------------------------------------------------

QSS_PROGRESS_BAR = """\
/* ==== WinUI 3 Thin Progress Bar ==== */
QProgressBar {{
    background-color: {slate_soft};
    border: none;
    border-radius: 3px;
    text-align: center;
    color: transparent;
    min-height: 5px;
    max-height: 5px;
}}

QProgressBar::chunk {{
    background-color: {accent};
    border-radius: 3px;
}}
"""

# ---------------------------------------------------------------------------
# Scrollbars & lists
# ---------------------------------------------------------------------------

QSS_SCROLLBARS = """\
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
    background-color: {scrollbar_handle};
    border-radius: 3.5px;
    min-height: 28px;
}}

QScrollBar::handle:vertical:hover {{
    background-color: {scrollbar_hover};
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
    background-color: {scrollbar_handle};
    border-radius: 3.5px;
    min-width: 28px;
}}

QScrollBar::handle:horizontal:hover {{
    background-color: {scrollbar_hover};
}}

QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal,
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{
    background: none;
    width: 0px;
}}
"""

# ---------------------------------------------------------------------------
# Semantic badges
# ---------------------------------------------------------------------------

QSS_BADGES = """\
/* ==== WinUI 3 Semantic Badges ==== */
#PillInfo {{
    background-color: {accent_soft};
    color: {accent_text};
    border-radius: 5px;
    padding: 2px 8px;
    font-size: 11px;
    font-weight: 600;
}}

#PillSuccess {{
    background-color: {success_soft};
    color: {success};
    border-radius: 5px;
    padding: 2px 8px;
    font-size: 11px;
    font-weight: 600;
}}

#PillWarning {{
    background-color: {warning_soft};
    color: {warning};
    border-radius: 5px;
    padding: 2px 8px;
    font-size: 11px;
    font-weight: 600;
}}

#PillDanger {{
    background-color: {danger_soft};
    color: {danger};
    border-radius: 5px;
    padding: 2px 8px;
    font-size: 11px;
    font-weight: 600;
}}

#PillNeutral {{
    background-color: {slate_soft};
    color: {slate_ink};
    border-radius: 5px;
    padding: 2px 8px;
    font-size: 11px;
    font-weight: 600;
}}
"""

# ---------------------------------------------------------------------------
# Toast, dialogs & message boxes
# ---------------------------------------------------------------------------

QSS_TOAST_DIALOG = """\
/* ==== WinUI 3 InfoBar Toast ==== */
#ToastWidget {{
    background-color: {toast_bg};
    border: 1px solid {toast_border};
    border-radius: 8px;
}}

QDialog {{
    background-color: {shell_bg};
    color: {text};
}}

QMessageBox QPushButton, QDialogButtonBox QPushButton {{
    background-color: {surface};
    color: {text};
    {ctrl_bevel}
    border-radius: 6px;
    padding: 6px 14px;
    min-width: 72px;
    font-weight: 600;
}}

QMessageBox QPushButton:hover, QDialogButtonBox QPushButton:hover {{
    background-color: {tile_hover};
}}

QMessageBox QPushButton:pressed, QDialogButtonBox QPushButton:pressed {{
    background-color: {tile_bg};
}}
"""

# ---------------------------------------------------------------------------
# Menus
# ---------------------------------------------------------------------------

QSS_MENUS = """\
QMenu {{
    background-color: {card_bg};
    color: {text};
    border: 1px solid {border_strong};
    border-radius: 8px;
    padding: 4px;
}}

QMenu::item {{
    padding: 6px 18px;
    border-radius: 4px;
}}

QMenu::item:selected {{
    background-color: {accent_soft};
    color: {accent_text};
}}

QMenu::item:disabled {{
    color: {text_muted};
}}

QMenu::separator {{
    height: 1px;
    background: {hairline};
    margin: 4px 6px;
}}
"""

# ---------------------------------------------------------------------------
# Tooltips
# ---------------------------------------------------------------------------

QSS_TOOLTIPS = """\
QToolTip {{
    background-color: {tooltip_bg};
    color: {tooltip_fg};
    border: 1px solid {tooltip_border};
    border-radius: 6px;
    padding: 5px 9px;
    font-size: 12px;
}}
"""

# Assembly order: DO NOT reorder — the joined text must stay byte-identical
# to the original single-template stylesheet.
QSS_PARTS: Tuple[str, ...] = (
    QSS_BASE,
    QSS_TITLEBAR,
    QSS_SIDEBAR,
    QSS_CONTENT_SHEET,
    QSS_CARDS,
    QSS_PRESET_TILES,
    QSS_STEP_PILLS,
    QSS_BUTTONS,
    QSS_FORMAT_TILES,
    QSS_EXPANDER,
    QSS_SWATCH_BUTTONS,
    QSS_INPUTS,
    QSS_PROGRESS_BAR,
    QSS_SCROLLBARS,
    QSS_BADGES,
    QSS_TOAST_DIALOG,
    QSS_MENUS,
    QSS_TOOLTIPS,
)


def assemble_stylesheet(p: ThemePalette, font_family: str, mica_active: bool = False) -> str:
    """Build the full QSS string from :data:`QSS_PARTS` for palette *p*."""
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

    values: Dict[str, str] = asdict(p)
    values.update(
        font_family=font_family,
        check_url=check_url,
        chevron_url=chevron_url,
        chevron_up_url=chevron_up_url,
        root_bg=root_bg,
        sheet_fill=sheet_fill,
        ctrl_bevel=ctrl_bevel,
        input_bevel=input_bevel,
        primary_bevel=primary_bevel,
        toast_bg=toast_bg,
        toast_border=toast_border,
        tooltip_bg=tooltip_bg,
        tooltip_fg=tooltip_fg,
        tooltip_border=tooltip_border,
        success_hover_bg=success_hover_bg,
        success_hover_fg=success_hover_fg,
    )
    return "\n" + "\n".join(part.format_map(values) for part in QSS_PARTS)
