"""Watch Folder («Автопапка») workspace tab for CopyShift v2.0."""
from __future__ import annotations

from pathlib import Path
from typing import List, Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from app.config import get_all_presets
from app.models import HistoryEntry, WatchFolderStatus
from app.services import CopyShiftCore, format_bytes, open_path_in_os, resolve_artifact_path, reveal_in_explorer
from app.ui.theme import ThemePalette
from app.ui.widgets import ToggleSwitch, clear_layout
from app.watcher import validate_watch_directory


class WatchPage(QWidget):
    """Dedicated Watch Folder workstation tab with live status and auto-processed feed."""

    toast_requested = Signal(str, str)
    watch_status_changed = Signal(object)

    def __init__(self, core: CopyShiftCore, palette: ThemePalette, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._core = core
        self._palette = palette
        self._feed_entries: List[HistoryEntry] = []

        self._build_ui()
        self.apply_theme(palette)
        self.refresh_presets()
        self.sync_status(self._core.watch_service.get_status())

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 16, 20, 16)
        root.setSpacing(14)

        # Page header
        hdr = QHBoxLayout()
        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        t = QLabel("Автопапка (автоматическая обработка)")
        t.setObjectName("PageTitle")
        sub = QLabel("Новые файлы, попавшие в выбранную папку (например, из Telegram или со сканера), автоматически конвертируются по заданному сценарию.")
        sub.setObjectName("PageSubtitle")
        sub.setWordWrap(True)
        title_col.addWidget(t)
        title_col.addWidget(sub)
        hdr.addLayout(title_col, 1)

        self._status_pill = QLabel("Остановлена")
        self._status_pill.setObjectName("PillNeutral")
        hdr.addWidget(self._status_pill, 0, Qt.AlignmentFlag.AlignTop)
        root.addLayout(hdr)

        # Configuration card
        cfg_card = QFrame()
        cfg_card.setObjectName("Card")
        c_lay = QVBoxLayout(cfg_card)
        c_lay.setContentsMargins(16, 14, 16, 14)
        c_lay.setSpacing(10)

        lbl_dir = QLabel("Отслеживаемая папка для входящих файлов:")
        lbl_dir.setObjectName("FieldLabel")
        c_lay.addWidget(lbl_dir)

        dir_row = QHBoxLayout()
        dir_row.setSpacing(8)
        self._edit_dir = QLineEdit()
        self._edit_dir.setPlaceholderText("Выберите отдельную папку (не совпадающую с папкой сохранения)…")
        btn_pick = QPushButton("Выбрать папку…")
        btn_pick.setObjectName("SecondaryBtn")
        btn_pick.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_pick.clicked.connect(self._pick_watch_dir)
        btn_open = QPushButton("Открыть")
        btn_open.setObjectName("GhostBtn")
        btn_open.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_open.clicked.connect(self._open_watch_dir)
        dir_row.addWidget(self._edit_dir, 1)
        dir_row.addWidget(btn_pick)
        dir_row.addWidget(btn_open)
        c_lay.addLayout(dir_row)

        preset_row = QHBoxLayout()
        preset_row.setSpacing(10)
        lbl_pr = QLabel("Сценарий обработки:")
        lbl_pr.setObjectName("FieldLabel")
        self._cmb_preset = QComboBox()
        preset_row.addWidget(lbl_pr)
        preset_row.addWidget(self._cmb_preset, 1)
        c_lay.addLayout(preset_row)

        opts_row = QHBoxLayout()
        opts_row.setSpacing(20)
        self._chk_recursive = ToggleSwitch("Следить за вложенными подпапками", checked=False)
        self._chk_auto_start = ToggleSwitch("Запускать автопапку при старте", checked=False)
        opts_row.addWidget(self._chk_recursive)
        opts_row.addWidget(self._chk_auto_start)
        opts_row.addStretch(1)
        c_lay.addLayout(opts_row)

        note = QLabel("Безопасность: старые файлы в папке не трогаются; оригиналы клиентов никогда не удаляются и не перезаписываются.")
        note.setObjectName("MutedLabel")
        note.setWordWrap(True)
        c_lay.addWidget(note)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)
        self._btn_toggle = QPushButton("Запустить автопапку")
        self._btn_toggle.setObjectName("PrimaryBtn")
        self._btn_toggle.setMinimumHeight(40)
        self._btn_toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_toggle.clicked.connect(self._toggle_watch)

        self._btn_save_only = QPushButton("Сохранить настройки")
        self._btn_save_only.setObjectName("SecondaryBtn")
        self._btn_save_only.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_save_only.clicked.connect(self._save_without_toggling)

        btn_row.addWidget(self._btn_toggle)
        btn_row.addWidget(self._btn_save_only)
        btn_row.addStretch(1)
        c_lay.addLayout(btn_row)

        self._err_lbl = QLabel("")
        self._err_lbl.setStyleSheet(f"color: {self._palette.danger}; font-size: 12px; font-weight: 600;")
        self._err_lbl.setWordWrap(True)
        self._err_lbl.setVisible(False)
        c_lay.addWidget(self._err_lbl)

        root.addWidget(cfg_card)

        # Live stats row
        stats_row = QHBoxLayout()
        stats_row.setSpacing(10)
        self._stat_done = self._make_stat_card("Обработано за смену", "0")
        self._stat_err = self._make_stat_card("Ошибок", "0")
        self._stat_last = self._make_stat_card("Последний файл", "—")
        stats_row.addWidget(self._stat_done[0], 1)
        stats_row.addWidget(self._stat_err[0], 1)
        stats_row.addWidget(self._stat_last[0], 2)
        root.addLayout(stats_row)

        # Live event feed
        feed_hdr = QLabel("Журнал автоматической обработки")
        feed_hdr.setObjectName("SectionTitle")
        root.addWidget(feed_hdr)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        self._feed_host = QWidget()
        self._feed_lay = QVBoxLayout(self._feed_host)
        self._feed_lay.setContentsMargins(0, 0, 4, 0)
        self._feed_lay.setSpacing(8)

        self._feed_empty = QLabel("Пока нет файлов, обработанных автопапкой за эту смену.")
        self._feed_empty.setObjectName("MutedLabel")
        self._feed_empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._feed_empty.setStyleSheet("padding: 24px;")
        self._feed_lay.addWidget(self._feed_empty)
        self._feed_lay.addStretch(1)

        scroll.setWidget(self._feed_host)
        root.addWidget(scroll, 1)

    @staticmethod
    def _make_stat_card(label: str, initial: str) -> tuple[QFrame, QLabel]:
        card = QFrame()
        card.setObjectName("Card")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(14, 10, 14, 10)
        lay.setSpacing(2)
        t = QLabel(label)
        t.setObjectName("MutedLabel")
        v = QLabel(initial)
        v.setMinimumWidth(0)
        v.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        v.setStyleSheet("font-size: 15px; font-weight: 700;")
        lay.addWidget(t)
        lay.addWidget(v)
        return card, v

    def refresh_presets(self) -> None:
        cur = self._cmb_preset.currentData() or self._core.watch_service.get_status().preset_id
        self._cmb_preset.clear()
        for p in get_all_presets():
            label = f"★ {p['name']}" if p.get("is_custom") else p["name"]
            self._cmb_preset.addItem(label, p["id"])
        idx = self._cmb_preset.findData(cur)
        if idx >= 0:
            self._cmb_preset.setCurrentIndex(idx)

    def _pick_watch_dir(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Выберите папку для отслеживания")
        if not folder:
            return
        resolved, err = validate_watch_directory(folder)
        if err or resolved is None:
            self._show_error(err or "Некорректная папка.")
            return
        self._err_lbl.setVisible(False)
        self._edit_dir.setText(str(resolved))

    def _open_watch_dir(self) -> None:
        raw = self._edit_dir.text().strip()
        try:
            if raw and Path(raw).is_dir():
                open_path_in_os(raw)
                return
        except OSError:
            pass
        self.toast_requested.emit("Сначала выберите существующую отслеживаемую папку", "warning")

    def _toggle_watch(self) -> None:
        st = self._core.watch_service.get_status()
        target_enabled = not st.running
        self._apply_watch_config(enabled=target_enabled)

    def _save_without_toggling(self) -> None:
        st = self._core.watch_service.get_status()
        self._apply_watch_config(enabled=st.running)

    def _apply_watch_config(self, enabled: bool) -> None:
        watch_dir = self._edit_dir.text().strip()
        preset_id = str(self._cmb_preset.currentData() or "photos_to_a4_pdf")
        try:
            new_status = self._core.watch_service.configure(
                enabled=enabled,
                watch_dir=watch_dir,
                preset_id=preset_id,
                auto_start=self._chk_auto_start.isChecked(),
                recursive=self._chk_recursive.isChecked(),
            )
            self._err_lbl.setVisible(False)
            self.sync_status(new_status)
            self.watch_status_changed.emit(new_status)
            if new_status.running:
                self.toast_requested.emit("Автопапка запущена и ждёт новые файлы", "success")
            else:
                self.toast_requested.emit("Настройки автопапки сохранены", "info")
        except ValueError as exc:
            self._show_error(str(exc))

    def _show_error(self, msg: str) -> None:
        self._err_lbl.setText(msg)
        self._err_lbl.setVisible(True)
        self.toast_requested.emit(msg, "error")

    def sync_status(self, status: WatchFolderStatus, new_entry: Optional[HistoryEntry] = None) -> None:
        if status.watch_dir and not self._edit_dir.hasFocus():
            self._edit_dir.setText(status.watch_dir)
        idx = self._cmb_preset.findData(status.preset_id)
        if idx >= 0:
            self._cmb_preset.setCurrentIndex(idx)
        self._chk_recursive.setChecked(status.recursive)
        self._chk_auto_start.setChecked(status.auto_start)

        if status.running:
            self._status_pill.setText("● Активна")
            self._status_pill.setObjectName("PillSuccess")
            self._btn_toggle.setText("Остановить автопапку")
            self._btn_toggle.setObjectName("DangerBtn")
        else:
            self._status_pill.setText("Остановлена")
            self._status_pill.setObjectName("PillNeutral")
            self._btn_toggle.setText("Запустить автопапку")
            self._btn_toggle.setObjectName("PrimaryBtn")
        for w in (self._status_pill, self._btn_toggle):
            w.style().unpolish(w)
            w.style().polish(w)

        self._stat_done[1].setText(str(status.processed_count))
        self._stat_err[1].setText(str(status.error_count))
        last_txt = f"{status.last_file} ({status.last_time})" if status.last_file else "—"
        self._stat_last[1].setText(last_txt)
        self._stat_last[1].setToolTip(last_txt)

        if status.last_error:
            self._err_lbl.setText(status.last_error)
            self._err_lbl.setVisible(True)
        else:
            self._err_lbl.setVisible(False)

        if new_entry is not None:
            self._feed_entries.insert(0, new_entry)
            self._feed_entries = self._feed_entries[:25]
            self._rebuild_feed()

    def seed_feed_entries(self, entries: List[HistoryEntry]) -> None:
        """Populate live shift feed with watch events recorded before WatchPage was lazily constructed."""
        if not entries:
            return
        seen = {e.job_id for e in self._feed_entries}
        merged = list(self._feed_entries)
        for e in entries:
            if e.job_id not in seen:
                merged.append(e)
                seen.add(e.job_id)
        self._feed_entries = merged[:25]
        self._rebuild_feed()

    def _rebuild_feed(self) -> None:
        clear_layout(self._feed_lay)

        if not self._feed_entries:
            self._feed_empty = QLabel("Пока нет файлов, обработанных автопапкой за эту смену.")
            self._feed_empty.setObjectName("MutedLabel")
            self._feed_empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self._feed_empty.setStyleSheet("padding: 24px;")
            self._feed_lay.addWidget(self._feed_empty)
            self._feed_lay.addStretch(1)
            return

        for entry in self._feed_entries:
            card = QFrame()
            card.setObjectName("HistoryCard")
            row = QHBoxLayout(card)
            row.setContentsMargins(12, 9, 12, 9)
            row.setSpacing(10)

            col = QVBoxLayout()
            col.setSpacing(2)
            disp_title = entry.title if len(entry.title) <= 46 else f"{entry.title[:43]}…"
            t = QLabel(disp_title)
            t.setMinimumWidth(0)
            t.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            t.setStyleSheet("font-weight: 700; font-size: 13px;")
            t.setToolTip(entry.title)
            meta = QLabel(
                f"{entry.timestamp.replace('T', ' ')}  ·  {entry.preset_label or 'Авто'}  ·  {format_bytes(entry.total_output_bytes)}"
            )
            meta.setObjectName("MutedLabel")
            meta.setMinimumWidth(0)
            meta.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            col.addWidget(t)
            col.addWidget(meta)
            row.addLayout(col, 1)

            primary_path = (
                resolve_artifact_path(entry.output_dir, entry.primary_artifact.rel_path)
                if entry.primary_artifact
                else None
            )
            btn_open = QPushButton("Открыть")
            btn_open.setObjectName("SecondaryBtn")
            btn_open.setCursor(Qt.CursorShape.PointingHandCursor)
            btn_open.setEnabled(primary_path is not None)
            if primary_path:
                btn_open.clicked.connect(lambda _c, p=primary_path: open_path_in_os(p))

            btn_dir = QPushButton("Открыть папку")
            btn_dir.setToolTip("Показать файлы результата в Проводнике")
            btn_dir.setObjectName("GhostBtn")
            btn_dir.setCursor(Qt.CursorShape.PointingHandCursor)
            btn_dir.setEnabled(bool(entry.output_dir))
            btn_dir.clicked.connect(lambda _c, d=entry.output_dir, p=primary_path: reveal_in_explorer(p or d))

            row.addWidget(btn_open)
            row.addWidget(btn_dir)
            self._feed_lay.addWidget(card)

        self._feed_lay.addStretch(1)

    def apply_theme(self, palette: ThemePalette) -> None:
        self._palette = palette
        self._err_lbl.setStyleSheet(f"color: {palette.danger}; font-size: 12px; font-weight: 600;")
        for sw in (self._chk_recursive, self._chk_auto_start):
            sw.set_theme(palette.accent, palette.is_dark, palette.text_secondary)
