"""Shift History («История заказов») workspace tab for CopyShift v2.0."""
from __future__ import annotations

from pathlib import Path
from typing import List, Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from app.config import IMAGE_INPUTS, PDF_INPUTS, get_output_dir
from app.history import clear_history, delete_history_entry, list_history
from app.models import HistoryEntry
from app.services import (
    copy_artifact_to_dest,
    format_bytes,
    open_path_in_os,
    resolve_artifact_path,
    reveal_in_explorer,
)
from app.ui.dialogs import NativePreviewDialog
from app.ui.theme import ThemePalette
from app.ui.widgets import SegmentedControl, clear_layout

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

        # Filter bar
        flt = QHBoxLayout()
        flt.setSpacing(10)
        self._search = QLineEdit()
        self._search.setPlaceholderText("Поиск по названию файла или сценарию…")
        self._search.setClearButtonEnabled(True)
        self._search.textChanged.connect(self._render_entries)

        self._seg_source = SegmentedControl(
            [("all", "Все заказы"), ("manual", "Вручную"), ("watch", "Автопапка")],
            initial="all",
        )
        self._seg_source.setFixedWidth(300)
        self._seg_source.changed.connect(lambda _v: self._render_entries())

        flt.addWidget(self._search, 1)
        flt.addWidget(self._seg_source)
        root.addLayout(flt)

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
        self._render_entries()

    def _render_entries(self) -> None:
        clear_layout(self._list_lay)

        query = self._search.text().strip().lower()
        src_filter = self._seg_source.value()

        filtered: List[HistoryEntry] = []
        for e in self._entries:
            if src_filter != "all" and e.source != src_filter:
                continue
            if query:
                hay = f"{e.title} {e.preset_label} {e.timestamp}".lower()
                if query not in hay:
                    continue
            filtered.append(e)

        if not filtered:
            empty = QLabel(
                "История заказов пока пуста — завершённые конвертации и листы фото появятся здесь."
                if not self._entries
                else "По вашему фильтру ничего не найдено."
            )
            empty.setObjectName("MutedLabel")
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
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
        meta = QLabel(
            f"{ts}  ·  Выходных файлов: {entry.output_count} ({format_bytes(entry.total_output_bytes)})  ·  {sec:.1f} с"
        )
        meta.setObjectName("MutedLabel")
        meta.setMinimumWidth(0)
        meta.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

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
        btn_prev = QPushButton("Просмотр")
        btn_prev.setObjectName("SecondaryBtn")
        btn_prev.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_prev.setEnabled(can_preview)
        if can_preview and primary_path is not None:
            btn_prev.clicked.connect(lambda _c, p=primary_path: NativePreviewDialog(p, parent=self).exec())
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

        btn_dir = QPushButton("Открыть папку")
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
        dest = QFileDialog.getExistingDirectory(
            self,
            f"Сохранить все {len(files)} файлов в папку",
            str(get_output_dir()),
        )
        if not dest:
            return
        target = Path(dest)
        saved = 0
        failed = 0
        for p in files:
            try:
                copy_artifact_to_dest(p, target / p.name)
                saved += 1
            except OSError:
                failed += 1
        if failed:
            self.toast_requested.emit(f"Сохранено {saved} файл(ов), ошибок: {failed}", "warning")
        else:
            self.toast_requested.emit(f"Сохранено файлов: {saved}", "success")

    def _save_as(self, src: Path) -> None:
        ext = src.suffix.lstrip(".")
        filt = f"Файл .{ext.upper()} (*.{ext});;Все файлы (*.*)" if ext else "Все файлы (*.*)"
        dest, _ = QFileDialog.getSaveFileName(self, "Сохранить файл как…", str(get_output_dir() / src.name), filt)
        if dest:
            try:
                saved = copy_artifact_to_dest(src, Path(dest))
                self.toast_requested.emit(f"Сохранено: {saved.name}", "success")
            except OSError as exc:
                self.toast_requested.emit(str(exc), "error")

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
