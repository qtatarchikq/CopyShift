"""Shift History («История заказов») workspace tab for CopyShift v2.0."""
from __future__ import annotations

from pathlib import Path
from typing import List, Optional

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from app.config import IMAGE_INPUTS, PDF_INPUTS
from app.history import (
    clear_history,
    delete_history_entry,
    filter_history_entries,
    history_entry_format,
    list_history,
)
from app.models import HistoryEntry
from app.services import (
    format_bytes,
    open_path_in_os,
    resolve_artifact_path,
    reveal_in_explorer,
)
from app.ui.dialogs import NativePreviewDialog
from app.ui.result_actions import save_file_via_dialog, save_files_into_folder
from app.ui.theme import ThemePalette
from app.ui.ui_constants import BTN_OPEN_FOLDER, BTN_PREVIEW, TOAST_SAVED
from app.ui.widgets import ElidedLabel, SegmentedControl, clear_layout

_PREVIEWABLE_SUFFIXES = IMAGE_INPUTS | PDF_INPUTS


class HistoryPage(QWidget):
    """Dedicated Shift History workstation tab with search, source filters, and quick file actions."""

    toast_requested = Signal(str, str)
    count_changed = Signal(int)

    def __init__(self, palette: ThemePalette, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._palette = palette
        self._entries: List[HistoryEntry] = []

        self._build_ui()
        self.apply_theme(palette)
        self.refresh()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 16, 20, 16)
        root.setSpacing(12)

        # Header
        hdr = QHBoxLayout()
        col = QVBoxLayout()
        col.setSpacing(2)
        t = QLabel("История заказов")
        t.setObjectName("PageTitle")
        sub = QLabel("Последние 25 выполненных конвертаций, фото на документы и задач ИИ-студии. Очистка списка не удаляет готовые файлы с диска.")
        sub.setObjectName("PageSubtitle")
        sub.setWordWrap(True)
        col.addWidget(t)
        col.addWidget(sub)
        hdr.addLayout(col, 1)

        btn_refresh = QPushButton("Обновить")
        btn_refresh.setObjectName("SecondaryBtn")
        btn_refresh.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_refresh.clicked.connect(self.refresh)

        self._btn_clear = QPushButton("Очистить историю")
        self._btn_clear.setObjectName("DangerBtn")
        self._btn_clear.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_clear.clicked.connect(self._clear_all)

        hdr.addWidget(btn_refresh)
        hdr.addWidget(self._btn_clear)
        root.addLayout(hdr)

        # Filter bar: free-text search + source segment
        flt = QHBoxLayout()
        flt.setSpacing(10)
        self._search = QLineEdit()
        self._search.setPlaceholderText("Поиск по названию файла или сценарию…")
        self._search.setClearButtonEnabled(True)
        self._search.setToolTip("Ищет по названию файла, выбранному сценарию и источнику")

        # Debounce typing so long journals are not re-rendered on every keystroke.
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(300)
        self._search_timer.timeout.connect(self._render_entries)
        self._search.textChanged.connect(self._on_search_changed)

        self._seg_source = SegmentedControl(
            [("all", "Все заказы"), ("manual", "Вручную"), ("watch", "Автопапка")],
            initial="all",
        )
        self._seg_source.setFixedWidth(300)
        self._seg_source.changed.connect(lambda _v: self._render_entries())

        flt.addWidget(self._search, 1)
        flt.addWidget(self._seg_source)
        root.addLayout(flt)

        # Secondary filter row: status / format / period / reset / live counter
        flt2 = QHBoxLayout()
        flt2.setSpacing(8)

        self._cmb_status = QComboBox()
        for key, label in (("all", "Все"), ("success", "Успешные"), ("errors", "С ошибками")):
            self._cmb_status.addItem(label, key)
        self._cmb_status.setMinimumWidth(118)
        self._cmb_status.setToolTip("Показать только успешные заказы или заказы с ошибками")
        self._cmb_status.currentIndexChanged.connect(self._render_entries)

        self._cmb_format = QComboBox()
        self._cmb_format.addItem("Все", "all")
        self._cmb_format.setMinimumWidth(96)
        self._cmb_format.setToolTip("Фильтр по формату основного файла результата")
        self._cmb_format.currentIndexChanged.connect(self._render_entries)

        self._cmb_period = QComboBox()
        for key, label in ((0, "Все"), (1, "Сегодня"), (7, "7 дней"), (30, "30 дней")):
            self._cmb_period.addItem(label, key)
        self._cmb_period.setMinimumWidth(100)
        self._cmb_period.setToolTip("Показать заказы за последние N дней")
        self._cmb_period.currentIndexChanged.connect(self._render_entries)

        for lbl_text, cmb in (
            ("Статус:", self._cmb_status),
            ("Формат:", self._cmb_format),
            ("Период:", self._cmb_period),
        ):
            lbl = QLabel(lbl_text)
            lbl.setObjectName("FieldLabel")
            flt2.addWidget(lbl)
            flt2.addWidget(cmb)

        self._btn_reset = QPushButton("Сбросить")
        self._btn_reset.setObjectName("SecondaryBtn")
        self._btn_reset.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_reset.setToolTip("Сбросить поиск и все фильтры истории")
        self._btn_reset.clicked.connect(self._reset_filters)
        flt2.addWidget(self._btn_reset)

        self._lbl_count = QLabel("Показано 0 из 0")
        self._lbl_count.setObjectName("MutedLabel")
        flt2.addStretch(1)
        flt2.addWidget(self._lbl_count)
        root.addLayout(flt2)

        # Scrollable cards list
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        self._list_host = QWidget()
        self._list_lay = QVBoxLayout(self._list_host)
        self._list_lay.setContentsMargins(0, 0, 4, 0)
        self._list_lay.setSpacing(8)
        scroll.setWidget(self._list_host)
        root.addWidget(scroll, 1)

    def refresh(self) -> None:
        self._entries = list_history()
        self.count_changed.emit(len(self._entries))
        self._btn_clear.setEnabled(bool(self._entries))
        self._rebuild_format_filter()
        self._render_entries()

    def _on_search_changed(self, _text: str) -> None:
        self._search_timer.start()

    def _rebuild_format_filter(self) -> None:
        """Sync the «Формат» combo with the extensions present in loaded history."""
        current = self._cmb_format.currentData() or "all"
        formats = sorted({ext for ext in map(history_entry_format, self._entries) if ext})
        self._cmb_format.blockSignals(True)
        try:
            self._cmb_format.clear()
            self._cmb_format.addItem("Все", "all")
            for ext in formats:
                self._cmb_format.addItem(ext.upper(), ext)
            idx = self._cmb_format.findData(current)
            self._cmb_format.setCurrentIndex(idx if idx >= 0 else 0)
        finally:
            self._cmb_format.blockSignals(False)

    def _reset_filters(self) -> None:
        """Clear the search box and every history filter, then re-render once."""
        self._search_timer.stop()
        self._search.blockSignals(True)
        self._search.clear()
        self._search.blockSignals(False)
        self._seg_source.set_value("all")
        for cmb in (self._cmb_status, self._cmb_format, self._cmb_period):
            cmb.blockSignals(True)
            cmb.setCurrentIndex(0)
            cmb.blockSignals(False)
        self._render_entries()

    def _render_entries(self) -> None:
        self._search_timer.stop()
        clear_layout(self._list_lay)

        filtered = filter_history_entries(
            self._entries,
            query=self._search.text(),
            status=self._cmb_status.currentData() or "all",
            fmt=self._cmb_format.currentData() or "all",
            days=int(self._cmb_period.currentData() or 0),
        )
        src_filter = self._seg_source.value()
        if src_filter != "all":
            filtered = [e for e in filtered if e.source == src_filter]

        self._lbl_count.setText(f"Показано {len(filtered)} из {len(self._entries)}")

        if not filtered:
            empty = QLabel(
                "История пуста — завершённые конвертации, фото на документы и задачи ИИ-студии появятся здесь."
                if not self._entries
                else "Ничего не найдено — измените запрос или нажмите «Сбросить»."
            )
            empty.setObjectName("MutedLabel")
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            empty.setWordWrap(True)
            empty.setStyleSheet("padding: 36px;")
            self._list_lay.addWidget(empty)
            self._list_lay.addStretch(1)
            return

        for entry in filtered:
            card = self._build_entry_card(entry)
            self._list_lay.addWidget(card)
        self._list_lay.addStretch(1)

    def _build_entry_card(self, entry: HistoryEntry) -> QFrame:
        card = QFrame()
        card.setObjectName("HistoryCard")
        row = QHBoxLayout(card)
        row.setContentsMargins(14, 10, 14, 10)
        row.setSpacing(12)

        info = QVBoxLayout()
        info.setSpacing(4)

        top_line = QHBoxLayout()
        top_line.setSpacing(8)
        short_title = entry.title if len(entry.title) <= 46 else f"{entry.title[:43]}…"
        title = QLabel(short_title)
        title.setMinimumWidth(0)
        title.setToolTip(entry.title)
        title.setStyleSheet("font-weight: 700; font-size: 13.5px;")
        top_line.addWidget(title)

        if entry.preset_label:
            pill = QLabel(entry.preset_label)
            pill.setObjectName("PillInfo")
            top_line.addWidget(pill)

        if entry.source == "watch":
            wp = QLabel("Автопапка")
            wp.setObjectName("PillSuccess")
            top_line.addWidget(wp)

        if not entry.folder_exists:
            miss = QLabel("Папка удалена")
            miss.setObjectName("PillWarning")
            top_line.addWidget(miss)
        top_line.addStretch(1)

        ts = entry.timestamp.replace("T", " ")
        sec = entry.duration_ms / 1000.0
        meta = ElidedLabel(
            f"{ts}  ·  Выходных файлов: {entry.output_count} ({format_bytes(entry.total_output_bytes)})  ·  {sec:.1f} с"
        )
        meta.setObjectName("MutedLabel")

        info.addLayout(top_line)
        info.addWidget(meta)
        row.addLayout(info, 1)

        primary_path = (
            resolve_artifact_path(entry.output_dir, entry.primary_artifact.rel_path)
            if (entry.primary_artifact and entry.primary_exists)
            else None
        )
        all_files = self._entry_files(entry)

        btn_open = QPushButton("Открыть")
        btn_open.setObjectName("SecondaryBtn")
        btn_open.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_open.setEnabled(primary_path is not None or bool(all_files))
        if len(all_files) > 1:
            btn_open.setToolTip(f"Открыть папку со всеми {len(all_files)} файлами результата")
            btn_open.clicked.connect(lambda _c, d=entry.output_dir: open_path_in_os(d))
        elif primary_path:
            btn_open.clicked.connect(lambda _c, p=primary_path: open_path_in_os(p))

        can_preview = primary_path is not None and primary_path.suffix.lower().lstrip(".") in _PREVIEWABLE_SUFFIXES
        btn_prev = QPushButton(BTN_PREVIEW)
        btn_prev.setObjectName("SecondaryBtn")
        btn_prev.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_prev.setEnabled(can_preview)
        if can_preview and primary_path is not None:
            preview_files = all_files if len(all_files) > 1 else None
            btn_prev.clicked.connect(
                lambda _c, p=primary_path, fs=preview_files: NativePreviewDialog(p, parent=self, files=fs).exec()
            )
        else:
            btn_prev.setToolTip("Встроенный просмотр доступен для PDF и изображений")

        btn_save = QPushButton("Сохранить…")
        btn_save.setObjectName("SecondaryBtn")
        btn_save.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_save.setEnabled(primary_path is not None or bool(all_files))
        if len(all_files) > 1:
            btn_save.setToolTip(f"Сохранить все {len(all_files)} файлов в выбранную папку")
            btn_save.clicked.connect(lambda _c, files=all_files: self._save_all_as(files))
        elif primary_path:
            btn_save.clicked.connect(lambda _c, p=primary_path: self._save_as(p))

        btn_dir = QPushButton(BTN_OPEN_FOLDER)
        btn_dir.setToolTip("Показать файлы результата в Проводнике")
        btn_dir.setObjectName("GhostBtn")
        btn_dir.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_dir.setEnabled(entry.folder_exists)
        btn_dir.clicked.connect(lambda _c, p=primary_path, d=entry.output_dir: reveal_in_explorer(p or d))

        btn_del = QPushButton("✕")
        btn_del.setObjectName("GhostBtn")
        btn_del.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_del.setFixedSize(28, 28)
        btn_del.setToolTip("Убрать запись из истории")
        btn_del.clicked.connect(lambda _c, jid=entry.job_id: self._delete_one(jid))

        for w in (btn_open, btn_prev, btn_save, btn_dir, btn_del):
            w.setCursor(Qt.CursorShape.PointingHandCursor)
            row.addWidget(w)

        return card

    def _entry_files(self, entry: HistoryEntry) -> List[Path]:
        """All result files of a history entry (every page of every input, plus the ZIP bundle)."""
        if not entry.folder_exists or not entry.output_dir:
            return []
        try:
            root = Path(entry.output_dir)
            return sorted(p for p in root.iterdir() if p.is_file() and not p.name.startswith("."))
        except OSError:
            return []

    def _save_all_as(self, files: List[Path]) -> None:
        saved, failed, cancelled = save_files_into_folder(self, files)
        if cancelled:
            return
        if failed:
            self.toast_requested.emit(f"Сохранено {saved} файл(ов), ошибок: {failed}", "warning")
        else:
            self.toast_requested.emit(f"Сохранено файлов: {saved}", "success")

    def _save_as(self, src: Path) -> None:
        saved, error = save_file_via_dialog(self, src, title="Сохранить файл как…")
        if error:
            self.toast_requested.emit(error, "error")
        elif saved is not None:
            self.toast_requested.emit(f"{TOAST_SAVED}{saved.name}", "success")

    def _delete_one(self, job_id: str) -> None:
        if delete_history_entry(job_id):
            self.refresh()

    def _clear_all(self) -> None:
        count = len(self._entries)
        if count == 0:
            self.toast_requested.emit("Журнал истории уже пуст", "info")
            return
        reply = QMessageBox.question(
            self,
            "Очистить историю заказов",
            f"Удалить все записи из журнала истории ({count} шт.)?\n\nГотовые файлы в папке вывода на диске останутся нетронутыми.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        removed = clear_history()
        self.refresh()
        if removed:
            self.toast_requested.emit(f"Журнал очищен ({removed} записей); файлы на диске сохранены", "info")

    def apply_theme(self, palette: ThemePalette) -> None:
        self._palette = palette
        self._seg_source.set_theme(palette.is_dark, palette.accent)
