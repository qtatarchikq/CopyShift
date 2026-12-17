"""Main custom frameless Microsoft Fluent 2 (WinUI 3 · Fluent Blue) window for CopyShift."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, cast

from PySide6.QtCore import QEvent, QPoint, QRect, Qt, QTimer, Signal
from PySide6.QtGui import QGuiApplication, QIcon, QKeySequence, QMouseEvent, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QMainWindow,
    QMessageBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from app.config import (
    ASSETS_DIR,
    get_fat_warning_dismissed,
    get_last_seen_version,
    get_mica_enabled,
    get_output_dir,
    get_theme,
    get_window_state,
    save_window_state,
    set_fat_warning_dismissed,
    set_last_seen_version,
    set_mica_enabled,
    set_theme,
)
from app.disk_checks import is_risky_filesystem
from app.history import list_history
from app.meta import APP_TITLE, APP_VERSION
from app.models import HistoryEntry, UpdateStatus, WatchFolderStatus
from app.services import CopyShiftCore
from app.ui.dialogs import WhatsNewDialog
from app.ui.icons import clear_icon_cache
from app.ui.pages.convert_page import ConvertPage
from app.ui.sidebar import NAV_ITEMS, NavigationSidebar
from app.ui.theme import ThemePalette, build_stylesheet, get_palette
from app.ui.titlebar import CustomTitleBar
from app.ui.widgets import ToastOverlay
from app.ui.win_dwm import (
    apply_windows_dwm_style,
    detect_windows_dark_theme,
    load_bundled_fonts,
)
from app.usage_stats import track
from app.whats_new import get_whats_new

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
        self._start_maximized = False
        self._first_show_done = False
        self._palette: ThemePalette = get_palette(self._theme_name)
        self._pages: Dict[str, QWidget] = {}
        self._PAGE_FACTORIES: Dict[str, Callable[[], QWidget]] = {
            "convert": self._create_convert_page,
            "id_photo": self._create_id_photo_page,
            "ai_tools": self._create_ai_tools_page,
            "watch": self._create_watch_page,
            "history": self._create_history_page,
            "print_layouts": self._create_print_layouts_page,
            "help": self._create_help_page,
            "settings": self._create_settings_page,
        }
        self._watch_session_entries: List[HistoryEntry] = []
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
        self._clamp_to_screen()
        self.setMouseTracking(True)

        icon_path = ASSETS_DIR / "copyshift.ico"
        if icon_path.is_file():
            self.setWindowIcon(QIcon(str(icon_path)))

        self._build_shell()
        self._restore_window_state()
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

        body.addWidget(self._workspace_sheet, 1)

        outer.addLayout(body, 1)

        # 3. Floating Sonner/Linear Toast overlay
        self._toast = ToastOverlay(self._root_frame)

    def _register_pages(self) -> None:
        # Construct ONLY the initial active tab on cold start; all other tabs build lazily on first visit!
        self._ensure_page("convert")
        self.navigate_to("convert")

    def _add_page(self, page_id: str, widget: QWidget) -> None:
        self._pages[page_id] = widget
        self._stack.addWidget(widget)

    def _ensure_page(self, page_id: str) -> Optional[QWidget]:
        """Lazily build the requested page once, then reuse it from the stack."""
        existing = self._pages.get(page_id)
        if existing is not None:
            return existing

        factory = self._PAGE_FACTORIES.get(page_id)
        if factory is None:
            return None
        page = factory()
        if hasattr(page, "apply_theme"):
            page.apply_theme(self._palette)  # type: ignore[attr-defined]
        self._add_page(page_id, page)
        return page

    def _create_convert_page(self) -> QWidget:
        page = ConvertPage(self._core, self._palette, self)
        page.toast_requested.connect(self.show_toast)
        page.history_changed.connect(self._on_history_changed)
        page.open_id_photo_requested.connect(self._open_photo_in_studio)
        return page

    def _create_id_photo_page(self) -> QWidget:
        from app.ui.pages.id_photo_page import IdPhotoPage

        page = IdPhotoPage(self._core, self._palette, self)
        page.toast_requested.connect(self.show_toast)
        page.history_changed.connect(self._on_history_changed)
        return page

    def _create_ai_tools_page(self) -> QWidget:
        from app.ui.pages.ai_studio_page import AiStudioPage

        page = AiStudioPage(self._core, self._palette, self)
        page.toast_requested.connect(self.show_toast)
        page.history_changed.connect(self._on_history_changed)
        page.models_changed.connect(self._on_ai_models_changed)
        page.open_settings_requested.connect(lambda: self.navigate_to("settings"))
        return page

    def _create_watch_page(self) -> QWidget:
        from app.ui.pages.watch_page import WatchPage

        page = WatchPage(self._core, self._palette, self)
        if self._watch_session_entries:
            page.seed_feed_entries(self._watch_session_entries)
        page.toast_requested.connect(self.show_toast)
        page.watch_status_changed.connect(self._sync_watch_indicators)
        return page

    def _create_history_page(self) -> QWidget:
        from app.ui.pages.history_page import HistoryPage

        page = HistoryPage(self._palette, self)
        page.toast_requested.connect(self.show_toast)
        page.count_changed.connect(lambda n: self._sidebar.set_badge("history", str(n) if n > 0 else ""))
        return page

    def _create_print_layouts_page(self) -> QWidget:
        from app.ui.pages.print_page import PrintPage

        page = PrintPage(self._palette, self)
        page.toast_requested.connect(self.show_toast)
        return page

    def _create_help_page(self) -> QWidget:
        from app.ui.pages.help_page import HelpPage

        page = HelpPage(self._palette, self)
        page.navigate_requested.connect(self.navigate_to)
        return page

    def _create_settings_page(self) -> QWidget:
        from app.ui.pages.settings_page import SettingsPage

        page = SettingsPage(self._core, self._palette, self)
        page.theme_changed.connect(lambda mode: self._apply_theme(mode, persist=True))
        page.mica_changed.connect(self._on_mica_toggled)
        page.toast_requested.connect(self.show_toast)
        page.storage_cleaned.connect(self._on_history_changed)
        page.deepseek_config_changed.connect(self._on_deepseek_config_changed)
        page.sync_theme_pref(self._theme_pref)
        return page

    def _on_deepseek_config_changed(self) -> None:
        if "ai_tools" in self._pages:
            self._pages["ai_tools"]._deepseek_panel.refresh_config()  # type: ignore[attr-defined]

    @property
    def convert_page(self) -> Any:
        return self._ensure_page("convert")

    @property
    def id_photo_page(self) -> Any:
        return self._ensure_page("id_photo")

    @property
    def ai_studio_page(self) -> Any:
        return self._ensure_page("ai_tools")

    @property
    def watch_page(self) -> Any:
        return self._ensure_page("watch")

    @property
    def history_page(self) -> Any:
        return self._ensure_page("history")

    @property
    def help_page(self) -> Any:
        return self._ensure_page("help")

    @property
    def settings_page(self) -> Any:
        return self._ensure_page("settings")

    def _restore_window_state(self) -> None:
        st = get_window_state()
        if not st:
            self._clamp_to_screen()
            return
        w = max(self.minimumWidth(), int(st.get("width", 1280)))
        h = max(self.minimumHeight(), int(st.get("height", 820)))

        screens = QGuiApplication.screens()
        if screens:
            primary = QGuiApplication.primaryScreen() or screens[0]
            p_geo = primary.availableGeometry()
            w = min(w, max(self.minimumWidth(), p_geo.width()))
            h = min(h, max(self.minimumHeight(), p_geo.height()))
        self.resize(w, h)

        if "x" in st and "y" in st and screens:
            cand = QRect(int(st["x"]), int(st["y"]), w, h)
            visible_on_any = any(
                cand.intersected(scr.availableGeometry()).width() >= 120
                and cand.intersected(scr.availableGeometry()).height() >= 80
                for scr in screens
            )
            if visible_on_any:
                self.move(cand.topLeft())

        if "sidebar_compact" in st:
            compact = bool(st["sidebar_compact"])
            self._user_compact_override = compact
            self._auto_compact_updating = True
            try:
                self._sidebar.set_compact(compact)
                self._titlebar.set_sidebar_compact(compact)
            finally:
                self._auto_compact_updating = False

        self._start_maximized = bool(st.get("maximized", False))

    def _clamp_to_screen(self) -> None:
        """Clamp minimum/default window size to the primary screen's available area."""
        screens = QGuiApplication.screens()
        if not screens:
            return
        prim = QGuiApplication.primaryScreen() or screens[0]
        g = prim.availableGeometry()
        self.setMinimumSize(min(1020, g.width()), min(680, g.height()))
        self.resize(min(1280, g.width()), min(820, g.height()))

    def _persist_window_state(self) -> None:
        if os.environ.get("QT_QPA_PLATFORM") == "offscreen":
            return
        if self.testAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen):
            return
        try:
            is_max = self.isMaximized()
            rect = self.normalGeometry() if is_max else self.geometry()
            if rect.width() < self.minimumWidth() or rect.height() < self.minimumHeight():
                return
            save_window_state(
                {
                    "x": rect.x(),
                    "y": rect.y(),
                    "width": rect.width(),
                    "height": rect.height(),
                    "maximized": is_max,
                    "sidebar_compact": self._user_compact_override,
                }
            )
        except Exception:
            pass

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

        self.watch_event_received.connect(self._on_watch_event_ui)
        self.update_event_received.connect(self._on_update_event_ui)
        self.ipc_ingest_received.connect(self._on_ipc_ingest_ui)
        self.exit_requested.connect(self._graceful_exit_for_update)

        self._sync_watch_indicators(self._core.watch_service.get_status())
        try:
            n_hist = len(list_history())
            self._sidebar.set_badge("history", str(n_hist) if n_hist > 0 else "")
        except Exception:
            pass

    def navigate_to(self, page_id: str) -> None:
        w = self._ensure_page(page_id)
        if w is None:
            return
        track("pages", name=page_id)
        self._stack.setCurrentWidget(w)
        self._sidebar.set_active_page(page_id, animate=self.isVisible())
        self._titlebar.set_breadcrumb(self._page_titles.get(page_id, page_id))
        if page_id == "history":
            w.refresh()  # type: ignore[attr-defined]
        elif page_id == "ai_tools":
            w.refresh_models_ui()  # type: ignore[attr-defined]
        elif page_id == "id_photo":
            w.refresh_ai_models()  # type: ignore[attr-defined]
        elif page_id == "watch":
            w.refresh_presets()  # type: ignore[attr-defined]
        elif page_id == "settings":
            w.refresh_engines()  # type: ignore[attr-defined]
            w.sync_update_status(self._core.update_service.get_status())  # type: ignore[attr-defined]

    def _on_ai_models_changed(self) -> None:
        if "id_photo" in self._pages:
            self._pages["id_photo"].refresh_ai_models()  # type: ignore[attr-defined]
        if "settings" in self._pages:
            self._pages["settings"].refresh_engines()  # type: ignore[attr-defined]

    def _open_photo_in_studio(self, photo_path: Path) -> None:
        self.navigate_to("id_photo")
        self.id_photo_page.load_photo(photo_path)

    def _on_history_changed(self) -> None:
        if "history" in self._pages:
            self._pages["history"].refresh()  # type: ignore[attr-defined]
        else:
            try:
                n_hist = len(list_history())
                self._sidebar.set_badge("history", str(n_hist) if n_hist > 0 else "")
            except Exception:
                pass

    def _sync_watch_indicators(self, status: WatchFolderStatus) -> None:
        self._titlebar.set_watch_active(status.running, status.processed_count)
        self._sidebar.set_badge("watch", "ВКЛ" if status.running else "", green=True)

    def _on_watch_event_ui(self, status: WatchFolderStatus, entry: Optional[HistoryEntry]) -> None:
        if entry is not None:
            self._watch_session_entries.insert(0, entry)
            self._watch_session_entries = self._watch_session_entries[:25]
        if "watch" in self._pages:
            self._pages["watch"].sync_status(status, new_entry=entry)  # type: ignore[attr-defined]
        self._sync_watch_indicators(status)
        if entry is not None:
            self._on_history_changed()
            self.show_toast(f"Автопапка: готово «{entry.title}»", "success")

    def _on_update_event_ui(self, status: UpdateStatus) -> None:
        if "settings" in self._pages:
            self._pages["settings"].sync_update_status(status)  # type: ignore[attr-defined]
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
            # instance() is typed as QCoreApplication, but the running instance is a QApplication.
            for top in list(cast(QApplication, app).topLevelWidgets()):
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
            css = build_stylesheet(
                self._palette,
                font_family=self._font_family,
                mica_active=self._mica_active,
            )
            # instance() is typed as QCoreApplication, but the running instance is a QApplication.
            qt_app = cast(QApplication, app)
            if qt_app.styleSheet() != css:
                qt_app.setStyleSheet(css)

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
        if "settings" in self._pages:
            self._pages["settings"].sync_theme_pref(self._theme_pref)  # type: ignore[attr-defined]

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
        if not self._first_show_done:
            self._first_show_done = True
            if (
                self._start_maximized
                and os.environ.get("QT_QPA_PLATFORM") != "offscreen"
                and not self.testAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
            ):
                self.showMaximized()
            QTimer.singleShot(0, self._maybe_warn_risky_output_disk)
            QTimer.singleShot(0, self._maybe_show_whats_new)
            if os.environ.get("QT_QPA_PLATFORM") != "offscreen":
                QTimer.singleShot(140, self._prewarm_pages)
        self._sync_responsive_sidebar()
        self._sync_dwm_and_stylesheet()

    def _prewarm_pages(self) -> None:
        """Build the remaining tabs lazily, one per event-loop tick, so first navigation is instant."""
        if getattr(self, "_prewarmed", False) or not self.isVisible():
            return
        self._prewarmed = True
        order = ("history", "watch", "print_layouts", "help", "id_photo", "ai_tools", "settings")

        def build_step(i: int) -> None:
            if i >= len(order) or not self.isVisible():
                return
            try:
                self._ensure_page(order[i])
            except Exception:
                pass
            QTimer.singleShot(0, lambda: build_step(i + 1))

        QTimer.singleShot(0, lambda: build_step(0))

    def _ui_quiet_mode(self) -> bool:
        """Startup popups (WhatsNew, disk warnings) must not run in headless tests."""
        return os.environ.get("QT_QPA_PLATFORM") == "offscreen" or self.testAttribute(
            Qt.WidgetAttribute.WA_DontShowOnScreen
        )

    def _maybe_show_whats_new(self) -> None:
        """Show «Что нового» once per version (only after the version bump)."""
        if self._ui_quiet_mode():
            return
        items = get_whats_new(APP_VERSION)
        if not items or get_last_seen_version() == APP_VERSION:
            return
        dlg = WhatsNewDialog(APP_VERSION, items, self)
        dlg.exec()
        set_last_seen_version(APP_VERSION)

    def _maybe_warn_risky_output_disk(self) -> None:
        """Warn once when the output folder lives on FAT32/exFAT (4 GB limit, slow)."""
        if self._ui_quiet_mode() or get_fat_warning_dismissed():
            return
        try:
            if not is_risky_filesystem(get_output_dir()):
                return
        except Exception:
            return
        box = QMessageBox(self)
        box.setWindowTitle("Папка результатов на FAT32/exFAT")
        box.setIcon(QMessageBox.Icon.Warning)
        box.setText("Папка результатов находится на FAT32 или exFAT.")
        box.setInformativeText(
            "На FAT32 отдельный файл не может быть больше 4 ГБ, а запись идёт медленнее.\n"
            "Лучше выбрать другую папку: Настройки → Папка результатов."
        )
        never = QCheckBox("Больше не показывать")
        box.setCheckBox(never)
        box.exec()
        if never.isChecked():
            set_fat_warning_dismissed(True)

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
        self._persist_window_state()
        app = QApplication.instance()
        if app is not None:
            app.removeEventFilter(self)
        for page in list(self._pages.values()):
            if hasattr(page, "shutdown"):
                try:
                    page.shutdown()  # type: ignore[attr-defined]
                except Exception:
                    pass
        self._core.shutdown()
        clear_icon_cache()
        super().closeEvent(event)
