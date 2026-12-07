"""Main custom frameless Microsoft Fluent 2 (WinUI 3 · Fluent Blue) window for CopyShift."""
from __future__ import annotations

from pathlib import Path
from typing import Dict, List, Optional

from PySide6.QtCore import QEvent, QPoint, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QKeySequence, QMouseEvent, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QMainWindow,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from app.config import (
    ASSETS_DIR,
    get_mica_enabled,
    get_theme,
    set_mica_enabled,
    set_theme,
)
from app.meta import APP_TITLE
from app.models import HistoryEntry, UpdateStatus, WatchFolderStatus
from app.services import CopyShiftCore
from app.ui.icons import clear_icon_cache
from app.ui.pages.ai_studio_page import AiStudioPage
from app.ui.pages.convert_page import ConvertPage
from app.ui.pages.help_page import HelpPage
from app.ui.pages.history_page import HistoryPage
from app.ui.pages.id_photo_page import IdPhotoPage
from app.ui.pages.settings_page import SettingsPage
from app.ui.pages.upcoming_page import UPCOMING_MODULES, UpcomingModulePage
from app.ui.pages.watch_page import WatchPage
from app.ui.sidebar import NAV_ITEMS, NavigationSidebar
from app.ui.theme import ThemePalette, build_stylesheet, get_palette
from app.ui.titlebar import CustomTitleBar
from app.ui.widgets import ToastOverlay, apply_soft_shadow
from app.ui.win_dwm import (
    apply_windows_dwm_style,
    detect_windows_dark_theme,
    load_bundled_fonts,
)

_RESIZE_MARGIN = 6


def resolve_effective_theme(theme_pref: str) -> str:
    """Resolve user preference ('system' | 'light' | 'dark') to effective 'light' or 'dark'."""
    if theme_pref == "dark":
        return "dark"
    if theme_pref == "light":
        return "light"
    return "dark" if detect_windows_dark_theme() else "light"


class CopyShiftMainWindow(QMainWindow):
    """Custom frameless native Windows desktop shell with floating workspace sheet & sidebar rail."""

    watch_event_received = Signal(object, object)
    update_event_received = Signal(object)
    ipc_ingest_received = Signal(list, bool)
    exit_requested = Signal()

    def __init__(self, core: CopyShiftCore) -> None:
        super().__init__()
        self._core = core
        self._font_family = load_bundled_fonts()
        self._theme_pref = get_theme()
        self._theme_name = resolve_effective_theme(self._theme_pref)
        self._mica_enabled = get_mica_enabled()
        self._mica_active = False
        self._user_compact_override: Optional[bool] = None
        self._auto_compact_updating = False
        self._palette: ThemePalette = get_palette(self._theme_name)
        self._pages: Dict[str, QWidget] = {}
        self._page_titles: Dict[str, str] = {spec.page_id: spec.title for spec in NAV_ITEMS}

        self.setWindowTitle(APP_TITLE)
        self.setWindowFlags(
            Qt.WindowType.Window
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowMinMaxButtonsHint
            | Qt.WindowType.WindowSystemMenuHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, False)
        self.setMinimumSize(1020, 680)
        self.resize(1280, 820)
        self.setMouseTracking(True)

        icon_path = ASSETS_DIR / "copyshift.ico"
        if icon_path.is_file():
            self.setWindowIcon(QIcon(str(icon_path)))

        self._build_shell()
        self._connect_signals()
        self._apply_theme(self._theme_pref, persist=False)

        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self)

    def _build_shell(self) -> None:
        self._root_frame = QFrame(self)
        self._root_frame.setObjectName("AppRootFrame")
        self._root_frame.setProperty("maximized", "false")
        self.setCentralWidget(self._root_frame)

        outer = QVBoxLayout(self._root_frame)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # 1. Unified Seamless Titlebar
        self._titlebar = CustomTitleBar(self._palette, self._root_frame)
        outer.addWidget(self._titlebar)

        # 2. Body: Left Rail + Floating Elevated Workspace Sheet (Linear / Figma Light Pro!)
        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 10, 10)
        body.setSpacing(2)

        self._sidebar = NavigationSidebar(self._palette, self._root_frame)
        body.addWidget(self._sidebar)

        self._workspace_sheet = QFrame(self._root_frame)
        self._workspace_sheet.setObjectName("WorkspaceSheet")
        ws_lay = QVBoxLayout(self._workspace_sheet)
        ws_lay.setContentsMargins(0, 0, 0, 0)
        ws_lay.setSpacing(0)

        self._stack = QStackedWidget()
        self._register_pages()
        ws_lay.addWidget(self._stack, 1)

        apply_soft_shadow(self._workspace_sheet, blur=14.0, offset_y=1.0, color=QColor(0, 0, 0, 14))
        body.addWidget(self._workspace_sheet, 1)

        outer.addLayout(body, 1)

        # 3. Floating Sonner/Linear Toast overlay
        self._toast = ToastOverlay(self._root_frame)

    def _register_pages(self) -> None:
        self.convert_page = ConvertPage(self._core, self._palette, self)
        self.id_photo_page = IdPhotoPage(self._core, self._palette, self)
        self.ai_studio_page = AiStudioPage(self._core, self._palette, self)
        self.watch_page = WatchPage(self._core, self._palette, self)
        self.history_page = HistoryPage(self._palette, self)
        self.help_page = HelpPage(self._palette, self)
        self.settings_page = SettingsPage(self._core, self._palette, self)

        self._add_page("convert", self.convert_page)
        self._add_page("id_photo", self.id_photo_page)
        self._add_page("ai_tools", self.ai_studio_page)
        self._add_page("watch", self.watch_page)
        self._add_page("history", self.history_page)

        for mod_id, spec in UPCOMING_MODULES.items():
            page = UpcomingModulePage(spec, self._palette, self)
            page.navigate_requested.connect(self.navigate_to)
            self._add_page(mod_id, page)

        self._add_page("help", self.help_page)
        self._add_page("settings", self.settings_page)
        self.navigate_to("convert")

    def _add_page(self, page_id: str, widget: QWidget) -> None:
        self._pages[page_id] = widget
        self._stack.addWidget(widget)

    def _connect_signals(self) -> None:
        self._titlebar.theme_toggle_requested.connect(self.toggle_theme)
        self._titlebar.help_requested.connect(lambda: self.navigate_to("help"))
        self._titlebar.watch_chip_clicked.connect(lambda: self.navigate_to("watch"))
        self._titlebar.update_chip_clicked.connect(lambda: self.navigate_to("settings"))
        self._titlebar.minimize_requested.connect(self.showMinimized)
        self._titlebar.maximize_restore_requested.connect(self._toggle_maximize_restore)
        self._titlebar.close_requested.connect(self.close)

        # Global F1 hotkey opens built-in Operator Guide from any tab
        self._help_shortcut = QShortcut(QKeySequence("F1"), self)
        self._help_shortcut.activated.connect(lambda: self.navigate_to("help"))

        self._sidebar.page_selected.connect(self.navigate_to)
        self._sidebar.compact_changed.connect(self._on_sidebar_compact_changed)
        self.help_page.navigate_requested.connect(self.navigate_to)

        self.convert_page.toast_requested.connect(self.show_toast)
        self.convert_page.history_changed.connect(self._on_history_changed)
        self.convert_page.open_id_photo_requested.connect(self._open_photo_in_studio)

        self.id_photo_page.toast_requested.connect(self.show_toast)
        self.id_photo_page.history_changed.connect(self._on_history_changed)

        self.ai_studio_page.toast_requested.connect(self.show_toast)
        self.ai_studio_page.history_changed.connect(self._on_history_changed)
        self.ai_studio_page.models_changed.connect(self._on_ai_models_changed)

        self.watch_page.toast_requested.connect(self.show_toast)
        self.watch_page.watch_status_changed.connect(self._sync_watch_indicators)

        self.history_page.toast_requested.connect(self.show_toast)
        self.history_page.count_changed.connect(
            lambda n: self._sidebar.set_badge("history", str(n) if n > 0 else "")
        )

        self.settings_page.theme_changed.connect(lambda mode: self._apply_theme(mode, persist=True))
        self.settings_page.mica_changed.connect(self._on_mica_toggled)
        self.settings_page.toast_requested.connect(self.show_toast)

        self.watch_event_received.connect(self._on_watch_event_ui)
        self.update_event_received.connect(self._on_update_event_ui)
        self.ipc_ingest_received.connect(self._on_ipc_ingest_ui)
        self.exit_requested.connect(self._graceful_exit_for_update)

        self._sync_watch_indicators(self._core.watch_service.get_status())
        self.history_page.refresh()

    def navigate_to(self, page_id: str) -> None:
        w = self._pages.get(page_id)
        if w is None:
            return
        self._stack.setCurrentWidget(w)
        self._sidebar.set_active_page(page_id, animate=self.isVisible())
        self._titlebar.set_breadcrumb(self._page_titles.get(page_id, page_id))
        if page_id == "history":
            self.history_page.refresh()
        elif page_id == "ai_tools":
            self.ai_studio_page.refresh_models_ui()
        elif page_id == "id_photo":
            self.id_photo_page.refresh_ai_models()
        elif page_id == "watch":
            self.watch_page.refresh_presets()
        elif page_id == "settings":
            self.settings_page.refresh_engines()
            self.settings_page.sync_update_status(self._core.update_service.get_status())

    def _on_ai_models_changed(self) -> None:
        self.id_photo_page.refresh_ai_models()
        self.settings_page.refresh_engines()

    def _open_photo_in_studio(self, photo_path: Path) -> None:
        self.navigate_to("id_photo")
        self.id_photo_page.load_photo(photo_path)

    def _on_history_changed(self) -> None:
        self.history_page.refresh()

    def _sync_watch_indicators(self, status: WatchFolderStatus) -> None:
        self._titlebar.set_watch_active(status.running, status.processed_count)
        self._sidebar.set_badge("watch", "ВКЛ" if status.running else "", green=True)

    def _on_watch_event_ui(self, status: WatchFolderStatus, entry: Optional[HistoryEntry]) -> None:
        self.watch_page.sync_status(status, new_entry=entry)
        self._sync_watch_indicators(status)
        if entry is not None:
            self.history_page.refresh()
            self.show_toast(f"Автопапка: готово «{entry.title}»", "success")

    def _on_update_event_ui(self, status: UpdateStatus) -> None:
        self.settings_page.sync_update_status(status)
        if status.update_available and status.latest_version:
            self._titlebar.set_update_available(status.latest_version)
            self._sidebar.set_badge("settings", "NEW")
        else:
            self._titlebar.set_update_available("")
            self._sidebar.set_badge("settings", "")
        if status.status == "error" and status.message:
            self.show_toast(status.message, "error")

    def _graceful_exit_for_update(self) -> None:
        """Close any active modal dialogs, shut down cleanly, and exit Qt loop immediately for upgrade."""
        app = QApplication.instance()
        if app is not None:
            for top in list(app.topLevelWidgets()):
                if top is not self and top.isVisible():
                    try:
                        top.close()
                    except Exception:
                        pass
        self.close()
        if app is not None:
            app.quit()

    def _on_ipc_ingest_ui(self, paths: List[Path], focus: bool) -> None:
        if focus:
            if self.isMinimized():
                self.showNormal()
            self.raise_()
            self.activateWindow()
        if paths:
            self.navigate_to("convert")
            self.convert_page.add_paths(paths)

    def toggle_theme(self) -> None:
        nxt = "light" if self._palette.is_dark else "dark"
        self._apply_theme(nxt, persist=True)

    def _on_mica_toggled(self, enabled: bool) -> None:
        self._mica_enabled = bool(enabled)
        set_mica_enabled(self._mica_enabled)
        self._sync_dwm_and_stylesheet()

    def _sync_dwm_and_stylesheet(self) -> None:
        mica_active = apply_windows_dwm_style(
            self,
            dark_mode=self._palette.is_dark,
            border_hex=self._palette.window_border,
            mica=self._mica_enabled,
        )
        self._mica_active = bool(mica_active)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, self._mica_active)
        app = QApplication.instance()
        if app is not None:
            app.setStyleSheet(
                build_stylesheet(
                    self._palette,
                    font_family=self._font_family,
                    mica_active=self._mica_active,
                )
            )

    def _apply_theme(self, theme_pref: str, persist: bool = True) -> None:
        pref = theme_pref if theme_pref in ("system", "light", "dark") else "system"
        self._theme_pref = pref
        self._theme_name = resolve_effective_theme(pref)
        if persist:
            set_theme(pref)
        self._palette = get_palette(self._theme_name)
        clear_icon_cache()

        self._sync_dwm_and_stylesheet()
        self._titlebar.apply_theme(self._palette)
        self._sidebar.apply_theme(self._palette)
        self._toast.apply_theme(self._palette.is_dark)
        for page in self._pages.values():
            if hasattr(page, "apply_theme"):
                page.apply_theme(self._palette)  # type: ignore[attr-defined]
        self.settings_page.sync_theme_pref(self._theme_pref)

    def _on_sidebar_compact_changed(self, compact: bool) -> None:
        self._titlebar.set_sidebar_compact(compact)
        if not self._auto_compact_updating:
            self._user_compact_override = bool(compact)

    def _sync_responsive_sidebar(self) -> None:
        """WinUI 3 NavigationView adaptive auto-compact below 1160px width."""
        if self._user_compact_override is not None:
            return
        want_compact = self.width() < 1160
        if self._sidebar.is_compact() != want_compact:
            self._auto_compact_updating = True
            try:
                self._sidebar.set_compact(want_compact)
            finally:
                self._auto_compact_updating = False

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._sync_responsive_sidebar()
        prev_mica = self._mica_active
        mica_active = apply_windows_dwm_style(
            self,
            dark_mode=self._palette.is_dark,
            border_hex=self._palette.window_border,
            mica=self._mica_enabled,
        )
        if bool(mica_active) != prev_mica:
            self._mica_active = bool(mica_active)
            self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, self._mica_active)
            app = QApplication.instance()
            if app is not None:
                app.setStyleSheet(
                    build_stylesheet(
                        self._palette,
                        font_family=self._font_family,
                        mica_active=self._mica_active,
                    )
                )

    def show_toast(self, text: str, kind: str = "info") -> None:
        self._toast.show_message(text, kind=kind)

    def _toggle_maximize_restore(self) -> None:
        if self.isMaximized():
            self.showNormal()
        else:
            self.showMaximized()

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange:
            is_max = self.isMaximized()
            self._root_frame.setProperty("maximized", "true" if is_max else "false")
            self._root_frame.style().unpolish(self._root_frame)
            self._root_frame.style().polish(self._root_frame)
            self._titlebar.set_maximized_state(is_max)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._sync_responsive_sidebar()
        self._toast.reposition()

    def _detect_resize_edges(self, local_pos: QPoint) -> Qt.Edge:
        if self.isMaximized():
            return Qt.Edge(0)
        m = _RESIZE_MARGIN
        edges = Qt.Edge(0)
        if local_pos.x() <= m:
            edges |= Qt.Edge.LeftEdge
        elif local_pos.x() >= self.width() - m:
            edges |= Qt.Edge.RightEdge
        if local_pos.y() <= m:
            edges |= Qt.Edge.TopEdge
        elif local_pos.y() >= self.height() - m:
            edges |= Qt.Edge.BottomEdge
        return edges

    @staticmethod
    def _cursor_for_edges(edges: Qt.Edge) -> Optional[Qt.CursorShape]:
        left = bool(edges & Qt.Edge.LeftEdge)
        right = bool(edges & Qt.Edge.RightEdge)
        top = bool(edges & Qt.Edge.TopEdge)
        bottom = bool(edges & Qt.Edge.BottomEdge)
        if (left and top) or (right and bottom):
            return Qt.CursorShape.SizeFDiagCursor
        if (right and top) or (left and bottom):
            return Qt.CursorShape.SizeBDiagCursor
        if left or right:
            return Qt.CursorShape.SizeHorCursor
        if top or bottom:
            return Qt.CursorShape.SizeVerCursor
        return None

    def eventFilter(self, obj, event) -> bool:
        if isinstance(event, QMouseEvent) and self.isVisible() and not self.isMaximized():
            if isinstance(obj, QWidget) and obj.window() is self:
                local_pos = self.mapFromGlobal(event.globalPosition().toPoint())
                edges = self._detect_resize_edges(local_pos)
                if event.type() == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
                    if edges != Qt.Edge(0) and self.windowHandle():
                        self.windowHandle().startSystemResize(edges)
                        return True
                elif event.type() == QEvent.Type.MouseMove and event.buttons() == Qt.MouseButton.NoButton:
                    cursor = self._cursor_for_edges(edges)
                    if cursor is not None:
                        self.setCursor(cursor)
                    elif self.cursor().shape() in (
                        Qt.CursorShape.SizeFDiagCursor,
                        Qt.CursorShape.SizeBDiagCursor,
                        Qt.CursorShape.SizeHorCursor,
                        Qt.CursorShape.SizeVerCursor,
                    ):
                        self.unsetCursor()
        return super().eventFilter(obj, event)

    def closeEvent(self, event) -> None:
        app = QApplication.instance()
        if app is not None:
            app.removeEventFilter(self)
        for page in (self.convert_page, self.id_photo_page, self.ai_studio_page):
            try:
                page.shutdown()
            except Exception:
                pass
        self._core.shutdown()
        clear_icon_cache()
        super().closeEvent(event)
