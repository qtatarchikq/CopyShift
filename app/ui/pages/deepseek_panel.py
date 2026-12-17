"""DeepSeek Cloud Documents & OCR studio panel («Документы DeepSeek») inside AI Studio."""
from __future__ import annotations

import threading
from pathlib import Path
from typing import Any, Dict, List, Optional

from PySide6.QtCore import QObject, Qt, QThread, Signal
from PySide6.QtGui import QDragEnterEvent, QDropEvent
from PySide6.QtWidgets import (
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from app.ai_deepseek import (
    DEEPSEEK_TASKS,
    DeepSeekTaskResult,
    run_deepseek_document_task,
)
from app.config import get_deepseek_config, has_deepseek_api_key, save_deepseek_config
from app.services import format_bytes, open_path_in_os, resolve_artifact_path, reveal_in_explorer
from app.ui.result_actions import save_file_via_dialog
from app.ui.theme import ThemePalette
from app.ui.ui_constants import ALL_FILES_FILTER, TOAST_DONE, TOAST_SAVED
from app.ui.widgets import SegmentedControl, ToggleSwitch, clear_layout, safe_stop_thread, start_worker_thread

_SUPPORTED_FILTER = (
    "Документы и фото (*.pdf *.docx *.doc *.txt *.md *.csv *.xlsx *.jpg *.jpeg *.png *.webp *.tif *.tiff *.bmp *.heic);;"
    + ALL_FILES_FILTER
)


class _DeepSeekTaskWorker(QObject):
    """Background QThread worker for streaming DeepSeek API & OCR requests."""

    delta = Signal(str)
    progress = Signal(dict)
    finished = Signal(object)
    failed = Signal(str)
    cancelled = Signal()

    def __init__(
        self,
        *,
        task_id: str,
        prompt_text: str,
        source_files: List[Path],
        output_format: str,
        model: str,
        mask_pii: bool,
        thinking: bool,
        cancel_event: threading.Event,
    ) -> None:
        super().__init__()
        self._task_id = task_id
        self._prompt_text = prompt_text
        self._source_files = list(source_files)
        self._output_format = output_format
        self._model = model
        self._mask_pii = mask_pii
        self._thinking = thinking
        self._cancel_event = cancel_event

    def run(self) -> None:
        try:
            res = run_deepseek_document_task(
                self._task_id,
                self._prompt_text,
                self._source_files,
                output_format=self._output_format,
                model=self._model,
                mask_personal_data=self._mask_pii,
                thinking=self._thinking,
                on_delta=lambda chunk: self.delta.emit(chunk),
                on_progress=lambda st: self.progress.emit(st),
                cancel_event=self._cancel_event,
            )
            self.finished.emit(res)
        except InterruptedError:
            self.cancelled.emit()
        except Exception as exc:
            self.failed.emit(str(exc))


class DeepSeekStudioPanel(QWidget):
    """Copy-center cloud AI panel powered by DeepSeek V4.1 Flash, V4 Pro, and Standalone OCR API."""

    toast_requested = Signal(str, str)
    history_changed = Signal()
    open_settings_requested = Signal()

    def __init__(self, palette: ThemePalette, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._palette = palette
        self._task_id: str = "ocr_to_word"
        self._files: List[Path] = []
        self._task_btns: Dict[str, QPushButton] = {}
        self._busy: bool = False
        self._cancel_event: Optional[threading.Event] = None
        self._worker_thread: Optional[QThread] = None
        self._worker_obj: Optional[_DeepSeekTaskWorker] = None
        self._last_result: Optional[DeepSeekTaskResult] = None

        self.setAcceptDrops(True)
        self._build_ui()
        self.apply_theme(palette)
        self._select_task("ocr_to_word")
        self.refresh_config()

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        host = QWidget()
        root = QVBoxLayout(host)
        root.setContentsMargins(20, 14, 20, 18)
        root.setSpacing(12)

        # 1. Missing API key notice banner
        self._no_key_banner = QFrame()
        self._no_key_banner.setObjectName("Card")
        nk_lay = QHBoxLayout(self._no_key_banner)
        nk_lay.setContentsMargins(14, 10, 14, 10)
        nk_lay.setSpacing(10)
        nk_col = QVBoxLayout()
        nk_col.setSpacing(2)
        nk_t = QLabel("Облачный ИИ (DeepSeek) не подключён")
        nk_t.setObjectName("SectionTitle")
        nk_d = QLabel(
            "Укажите ключ в Настройках — появятся перепечатка сканов и фото в Word, "
            "составление заявлений, объявления на A4, проверка ошибок, перевод и перенос таблиц в Excel."
        )
        nk_d.setObjectName("MutedLabel")
        nk_d.setWordWrap(True)
        nk_col.addWidget(nk_t)
        nk_col.addWidget(nk_d)
        btn_cfg = QPushButton("Открыть Настройки →")
        btn_cfg.setObjectName("PrimaryBtn")
        btn_cfg.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_cfg.clicked.connect(self.open_settings_requested.emit)
        nk_lay.addLayout(nk_col, 1)
        nk_lay.addWidget(btn_cfg, 0, Qt.AlignmentFlag.AlignVCenter)
        root.addWidget(self._no_key_banner)

        # 2. Task presets 3x2 grid
        task_card = QFrame()
        task_card.setObjectName("Card")
        tc_lay = QVBoxLayout(task_card)
        tc_lay.setContentsMargins(16, 12, 16, 12)
        tc_lay.setSpacing(8)

        th = QHBoxLayout()
        t_lbl = QLabel("Задачи с текстом и документами (Облачный ИИ)")
        t_lbl.setObjectName("SectionTitle")
        self._cloud_pill = QLabel("Облачный ИИ · только по клику")
        self._cloud_pill.setObjectName("PillInfo")
        th.addWidget(t_lbl)
        th.addStretch(1)
        th.addWidget(self._cloud_pill)
        tc_lay.addLayout(th)

        grid = QGridLayout()
        grid.setSpacing(8)
        for idx, spec in enumerate(DEEPSEEK_TASKS):
            btn = QPushButton(spec["title"])
            btn.setObjectName("PresetBtn")
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setToolTip(spec["subtitle"])
            btn.clicked.connect(lambda _c, tid=spec["id"]: self._select_task(tid))
            self._task_btns[spec["id"]] = btn
            grid.addWidget(btn, idx // 3, idx % 3)
        tc_lay.addLayout(grid)

        self._lbl_task_sub = QLabel("")
        self._lbl_task_sub.setObjectName("MutedLabel")
        self._lbl_task_sub.setWordWrap(True)
        tc_lay.addWidget(self._lbl_task_sub)
        root.addWidget(task_card)

        # 3. Split workspace: Left (Files + Prompt + Options) | Right (Live Preview + Result)
        split = QHBoxLayout()
        split.setSpacing(12)

        # Left column
        left_card = QFrame()
        left_card.setObjectName("Card")
        ll = QVBoxLayout(left_card)
        ll.setContentsMargins(16, 14, 16, 14)
        ll.setSpacing(10)

        f_hdr = QHBoxLayout()
        f_title = QLabel("Файлы (перетащите сюда)")
        f_title.setObjectName("FieldLabel")
        b_add = QPushButton("Выбрать файлы…")
        b_add.setObjectName("SecondaryBtn")
        b_add.setCursor(Qt.CursorShape.PointingHandCursor)
        b_add.clicked.connect(self._pick_files)
        self._btn_clear_files = QPushButton("Очистить")
        self._btn_clear_files.setObjectName("GhostBtn")
        self._btn_clear_files.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_clear_files.setVisible(False)
        self._btn_clear_files.clicked.connect(self._clear_files)
        f_hdr.addWidget(f_title)
        f_hdr.addStretch(1)
        f_hdr.addWidget(b_add)
        f_hdr.addWidget(self._btn_clear_files)
        ll.addLayout(f_hdr)

        self._files_box = QFrame()
        self._files_box.setObjectName("TonalCard")
        self._files_lay = QVBoxLayout(self._files_box)
        self._files_lay.setContentsMargins(10, 8, 10, 8)
        self._files_lay.setSpacing(4)
        ll.addWidget(self._files_box)

        p_lbl = QLabel("Инструкция или исходный текст:")
        p_lbl.setObjectName("FieldLabel")
        ll.addWidget(p_lbl)
        self._edit_prompt = QPlainTextEdit()
        self._edit_prompt.setMinimumHeight(110)
        self._edit_prompt.setMaximumHeight(180)
        ll.addWidget(self._edit_prompt)

        # Options row
        opt_row = QHBoxLayout()
        opt_row.setSpacing(8)
        fmt_col = QVBoxLayout()
        fmt_col.setSpacing(3)
        fl = QLabel("Формат результата:")
        fl.setObjectName("FieldLabel")
        self._seg_fmt = SegmentedControl([("docx", "Word .DOCX"), ("txt", "TXT"), ("xlsx", "Excel .XLSX")], initial="docx")
        fmt_col.addWidget(fl)
        fmt_col.addWidget(self._seg_fmt)

        mod_col = QVBoxLayout()
        mod_col.setSpacing(3)
        ml = QLabel("Режим ИИ:")
        ml.setObjectName("FieldLabel")
        self._seg_model = SegmentedControl(
            [("deepseek-flash", "Быстрый (Фото+Текст)"), ("deepseek-v4-pro", "Макс. умный (Текст)")],
            initial="deepseek-flash",
        )
        self._seg_model.setToolTip("Быстрый (DeepSeek Flash) понимает фото и текст; Макс. умный (V4 Pro) — для сложных текстов и договоров")
        self._seg_model.changed.connect(self._on_model_changed)
        mod_col.addWidget(ml)
        mod_col.addWidget(self._seg_model)

        opt_row.addLayout(fmt_col, 1)
        opt_row.addLayout(mod_col, 1)
        ll.addLayout(opt_row)

        self._chk_mask_pii = ToggleSwitch("Скрывать паспорт, СНИЛС, ИНН и телефоны перед отправкой", checked=True)
        self._chk_mask_pii.toggled.connect(lambda v: save_deepseek_config({"mask_pii": v}))
        self._chk_thinking = ToggleSwitch("Глубокое обдумывание (точнее для сложных текстов, чуть дольше)", checked=False)
        self._chk_thinking.toggled.connect(lambda v: save_deepseek_config({"thinking": v}))
        ll.addWidget(self._chk_mask_pii)
        ll.addWidget(self._chk_thinking)

        # Progress & CTA
        self._prog_lbl = QLabel("")
        self._prog_lbl.setObjectName("MutedLabel")
        self._prog_lbl.setVisible(False)
        self._prog_bar = QProgressBar()
        self._prog_bar.setRange(0, 100)
        self._prog_bar.setVisible(False)
        ll.addWidget(self._prog_lbl)
        ll.addWidget(self._prog_bar)

        cta_row = QHBoxLayout()
        cta_row.setSpacing(8)
        self._btn_run = QPushButton("Выполнить (DeepSeek)")
        self._btn_run.setObjectName("PrimaryBtn")
        self._btn_run.setMinimumHeight(40)
        self._btn_run.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_run.clicked.connect(self._run_task)

        self._btn_cancel = QPushButton("Отменить")
        self._btn_cancel.setObjectName("SecondaryBtn")
        self._btn_cancel.setMinimumHeight(40)
        self._btn_cancel.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_cancel.setVisible(False)
        self._btn_cancel.clicked.connect(self._cancel_task)
        cta_row.addWidget(self._btn_run, 1)
        cta_row.addWidget(self._btn_cancel)
        ll.addLayout(cta_row)

        # Right column: live text output + result actions
        right_card = QFrame()
        right_card.setObjectName("Card")
        rl = QVBoxLayout(right_card)
        rl.setContentsMargins(16, 14, 16, 14)
        rl.setSpacing(8)

        rh = QHBoxLayout()
        rt = QLabel("Предпросмотр результата")
        rt.setObjectName("SectionTitle")
        self._lbl_meta = QLabel("")
        self._lbl_meta.setObjectName("MutedLabel")
        rh.addWidget(rt)
        rh.addStretch(1)
        rh.addWidget(self._lbl_meta)
        rl.addLayout(rh)

        self._out_preview = QPlainTextEdit()
        self._out_preview.setReadOnly(True)
        self._out_preview.setPlaceholderText("Здесь появится распознанный или сгенерированный текст в реальном времени…")
        rl.addWidget(self._out_preview, 1)

        # Result strip
        self._res_box = QFrame()
        self._res_box.setObjectName("TonalCard")
        self._res_box.setVisible(False)
        rbl = QVBoxLayout(self._res_box)
        rbl.setContentsMargins(10, 8, 10, 8)
        rbl.setSpacing(6)
        self._res_lbl = QLabel("")
        self._res_lbl.setWordWrap(True)
        self._res_lbl.setStyleSheet("font-weight: 700; font-size: 12px;")
        rbl.addWidget(self._res_lbl)

        ra = QHBoxLayout()
        ra.setSpacing(6)
        b_open = QPushButton("Открыть файл")
        b_open.setObjectName("SuccessBtn")
        b_open.setCursor(Qt.CursorShape.PointingHandCursor)
        b_open.clicked.connect(self._open_result)
        b_save = QPushButton("На флешку…")
        b_save.setObjectName("SecondaryBtn")
        b_save.setCursor(Qt.CursorShape.PointingHandCursor)
        b_save.clicked.connect(self._save_result)
        b_dir = QPushButton("Папка")
        b_dir.setObjectName("GhostBtn")
        b_dir.setCursor(Qt.CursorShape.PointingHandCursor)
        b_dir.clicked.connect(self._reveal_result)
        ra.addWidget(b_open)
        ra.addWidget(b_save)
        ra.addWidget(b_dir)
        ra.addStretch(1)
        rbl.addLayout(ra)
        rl.addWidget(self._res_box)

        split.addWidget(left_card, 5)
        split.addWidget(right_card, 5)
        root.addLayout(split, 1)

        scroll.setWidget(host)
        outer.addWidget(scroll)
        self._refresh_files_list()

    # =========================================================================
    # State & Config Sync
    # =========================================================================
    def refresh_config(self) -> None:
        cfg = get_deepseek_config()
        has_key = has_deepseek_api_key()
        self._no_key_banner.setVisible(not has_key)
        self._seg_model.set_value(str(cfg.get("model") or "deepseek-flash"), emit=False)
        self._chk_mask_pii.setChecked(bool(cfg.get("mask_pii", True)))
        self._chk_thinking.setChecked(bool(cfg.get("thinking", False)))
        if has_key:
            self._cloud_pill.setText("Облачный ИИ подключён")
            self._cloud_pill.setObjectName("PillSuccess")
        else:
            self._cloud_pill.setText("Ключ не указан")
            self._cloud_pill.setObjectName("PillWarning")
        self._cloud_pill.style().unpolish(self._cloud_pill)
        self._cloud_pill.style().polish(self._cloud_pill)

    def _on_model_changed(self, model_id: str) -> None:
        save_deepseek_config({"model": model_id})

    def _select_task(self, task_id: str) -> None:
        self._task_id = task_id
        for tid, btn in self._task_btns.items():
            btn.setChecked(tid == task_id)
        spec = next((t for t in DEEPSEEK_TASKS if t["id"] == task_id), DEEPSEEK_TASKS[0])
        self._lbl_task_sub.setText(spec["subtitle"])
        self._edit_prompt.setPlaceholderText(spec["placeholder"])
        self._seg_fmt.set_value(spec.get("default_format", "docx"), emit=False)
        self._btn_run.setText(f"{spec['title']} (ИИ)")

    # =========================================================================
    # File Selection & Drag-and-Drop
    # =========================================================================
    def _pick_files(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(self, "Выберите файлы для DeepSeek", "", _SUPPORTED_FILTER)
        if paths:
            self.add_paths([Path(p) for p in paths])

    def add_paths(self, paths: List[Path]) -> None:
        existing = {str(p.resolve()) for p in self._files}
        added = 0
        for p in paths:
            if p.is_file():
                key = str(p.resolve())
                if key not in existing:
                    self._files.append(p)
                    existing.add(key)
                    added += 1
        if added:
            self._refresh_files_list()

    def _remove_file(self, idx: int) -> None:
        if 0 <= idx < len(self._files):
            self._files.pop(idx)
            self._refresh_files_list()

    def _clear_files(self) -> None:
        self._files.clear()
        self._refresh_files_list()

    def _refresh_files_list(self) -> None:
        clear_layout(self._files_lay)
        self._btn_clear_files.setVisible(bool(self._files))
        if not self._files:
            lbl = QLabel("Файлы не приложены — можно просто ввести текст ниже или перетащить фото / PDF / DOCX.")
            lbl.setObjectName("MutedLabel")
            lbl.setWordWrap(True)
            lbl.setStyleSheet("font-size: 11.5px;")
            self._files_lay.addWidget(lbl)
            return
        for idx, p in enumerate(self._files):
            row = QHBoxLayout()
            row.setSpacing(6)
            sz = format_bytes(p.stat().st_size) if p.is_file() else ""
            name_lbl = QLabel(f"{p.name}  ({sz})" if sz else p.name)
            name_lbl.setStyleSheet("font-size: 12px;")
            rm = QPushButton("×")
            rm.setObjectName("GhostBtn")
            rm.setFixedSize(22, 22)
            rm.setCursor(Qt.CursorShape.PointingHandCursor)
            rm.clicked.connect(lambda _c, i=idx: self._remove_file(i))
            row.addWidget(name_lbl, 1)
            row.addWidget(rm)
            self._files_lay.addLayout(row)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent) -> None:
        paths = [Path(u.toLocalFile()) for u in event.mimeData().urls() if u.isLocalFile() and u.toLocalFile()]
        if paths:
            self.add_paths(paths)
            event.acceptProposedAction()

    # =========================================================================
    # Execution (GUI-safe QThread streaming)
    # =========================================================================
    def _run_task(self) -> None:
        if self._busy:
            return
        if not has_deepseek_api_key():
            self.toast_requested.emit("Сначала введите API-ключ DeepSeek в Настройках.", "warning")
            self.open_settings_requested.emit()
            return
        prompt_text = self._edit_prompt.toPlainText().strip()
        if not self._files and not prompt_text:
            self.toast_requested.emit("Приложите файл или введите текст/инструкцию.", "warning")
            return

        self._busy = True
        self._cancel_event = threading.Event()
        self._btn_run.setEnabled(False)
        self._btn_cancel.setVisible(True)
        self._prog_lbl.setText("Подключаемся к DeepSeek API…")
        self._prog_lbl.setVisible(True)
        self._prog_bar.setValue(8)
        self._prog_bar.setVisible(True)
        self._out_preview.clear()
        self._lbl_meta.setText("")
        self._res_box.setVisible(False)

        worker = _DeepSeekTaskWorker(
            task_id=self._task_id,
            prompt_text=prompt_text,
            source_files=list(self._files),
            output_format=self._seg_fmt.value(),
            model=self._seg_model.value(),
            mask_pii=self._chk_mask_pii.isChecked(),
            thinking=self._chk_thinking.isChecked(),
            cancel_event=self._cancel_event,
        )
        worker.delta.connect(self._on_delta)
        worker.progress.connect(self._on_progress)
        worker.finished.connect(self._on_finished)
        worker.failed.connect(self._on_failed)
        worker.cancelled.connect(self._on_cancelled)
        self._worker_thread = start_worker_thread(
            self,
            worker,
            (worker.finished, worker.failed, worker.cancelled),
            on_thread_finished=self._on_thread_done,
        )
        self._worker_obj = worker

    def _cancel_task(self) -> None:
        if self._cancel_event is not None:
            self._cancel_event.set()
            self._prog_lbl.setText("Отменяем запрос…")

    def _on_thread_done(self, thread: QThread) -> None:
        if self._worker_thread is thread:
            self._worker_thread = None
            self._worker_obj = None

    def _finish_busy(self) -> None:
        self._busy = False
        self._cancel_event = None
        self._btn_run.setEnabled(True)
        self._btn_cancel.setVisible(False)
        self._prog_lbl.setVisible(False)
        self._prog_bar.setVisible(False)

    def _on_delta(self, chunk: str) -> None:
        cursor = self._out_preview.textCursor()
        cursor.movePosition(cursor.MoveOperation.End)
        cursor.insertText(chunk)
        self._out_preview.setTextCursor(cursor)
        self._out_preview.ensureCursorVisible()

    def _on_progress(self, st: Dict[str, Any]) -> None:
        pct = int(st.get("progress_pct") or 0)
        self._prog_bar.setValue(max(5, min(100, pct)))
        if st.get("detail"):
            self._prog_lbl.setText(str(st["detail"]))

    def _on_finished(self, res: DeepSeekTaskResult) -> None:
        self._finish_busy()
        self._last_result = res
        # Replace streamed preview with final unmasked text so user sees restored PII cleanly
        self._out_preview.setPlainText(res.text)
        sec = res.duration_ms / 1000.0
        tok = int(res.usage.get("total_tokens") or 0)
        pii_note = f" · скрыто личных данных: {res.pii_masked_count}" if res.pii_masked_count else ""
        tok_note = f" · {tok} ток." if tok else ""
        self._lbl_meta.setText(f"{res.model_used} · {sec:.1f} с{tok_note}{pii_note}")
        self._res_lbl.setText(f"{TOAST_DONE}{res.primary.name} ({format_bytes(res.primary.size_bytes)})")
        self._res_box.setVisible(True)
        self.history_changed.emit()
        self.toast_requested.emit(f"{TOAST_DONE}{res.primary.name}", "success")

    def _on_failed(self, err: str) -> None:
        self._finish_busy()
        self.toast_requested.emit(err or "Ошибка DeepSeek API.", "error")

    def _on_cancelled(self) -> None:
        self._finish_busy()
        self.toast_requested.emit("Запрос DeepSeek отменён.", "info")

    # =========================================================================
    # Result Actions & Lifecycle
    # =========================================================================
    def _primary_path(self) -> Optional[Path]:
        if not self._last_result:
            return None
        return resolve_artifact_path(str(self._last_result.output_dir), self._last_result.primary.rel_path)

    def _open_result(self) -> None:
        p = self._primary_path()
        if p:
            open_path_in_os(p)

    def _save_result(self) -> None:
        p = self._primary_path()
        if not p:
            return
        saved, err = save_file_via_dialog(self, p, title="Сохранить результат DeepSeek")
        if saved:
            self.toast_requested.emit(f"{TOAST_SAVED}{saved.name}", "success")
        elif err:
            self.toast_requested.emit(f"Ошибка сохранения: {err}", "error")

    def _reveal_result(self) -> None:
        p = self._primary_path()
        if p:
            reveal_in_explorer(p)

    def apply_theme(self, palette: ThemePalette) -> None:
        self._palette = palette
        self._seg_fmt.set_theme(palette.is_dark, palette.accent)
        self._seg_model.set_theme(palette.is_dark, palette.accent)
        self._chk_mask_pii.set_theme(palette.accent, palette.is_dark, palette.text_secondary)
        self._chk_thinking.set_theme(palette.accent, palette.is_dark, palette.text_secondary)

    def shutdown(self) -> None:
        if self._cancel_event is not None:
            self._cancel_event.set()
        safe_stop_thread(self._worker_thread, timeout_ms=4000)
        self._worker_thread = None
        self._worker_obj = None
