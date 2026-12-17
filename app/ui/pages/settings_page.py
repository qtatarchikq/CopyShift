"""Settings, Local Engines status, and GitHub Auto-Updater workspace tab for CopyShift v2.0."""
from __future__ import annotations

import threading
import time
from typing import Optional

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from app.ai_deepseek import get_deepseek_balance
from app.config import (
    get_ai_perf_mode,
    get_deepseek_config,
    get_mica_enabled,
    get_output_dir,
    get_theme,
    has_deepseek_api_key,
    save_deepseek_config,
    set_ai_perf_mode,
    set_deepseek_api_key,
    set_output_dir,
)
from app.converters.ai_models import (
    AI_MODELS_DIR,
    BUNDLED_MODELS_DIR,
    get_ai_models_status,
    get_onnx_runtime_info,
    release_ai_session,
)
from app.converters.capabilities import detect_capabilities
from app.logging_setup import LOGS_DIR, build_diagnostics_report, get_active_log_file
from app.meta import APP_AUTHOR, APP_COPYRIGHT, APP_DESCRIPTION, APP_NAME, APP_VERSION, GITHUB_REPO_URL
from app.models import UpdateStatus
from app.services import (
    CopyShiftCore,
    cleanup_old_output_jobs,
    format_bytes,
    open_path_in_os,
    scan_old_output_jobs,
)
from app.ui.theme import ThemePalette
from app.ui.widgets import SegmentedControl, ToggleSwitch, clear_layout
from app.ui.win_dwm import is_mica_supported


class SettingsPage(QWidget):
    """Settings, appearance, local engines, and GitHub Releases updater page."""

    theme_changed = Signal(str)
    mica_changed = Signal(bool)
    toast_requested = Signal(str, str)
    storage_cleaned = Signal()
    deepseek_config_changed = Signal()
    _ds_balance_ready = Signal(bool, str)
    engines_ready = Signal(object)

    def __init__(self, core: CopyShiftCore, palette: ThemePalette, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._core = core
        self._palette = palette
        self._ds_balance_ready.connect(self._on_ds_balance_ready)
        self._engines_payload = None
        self._engines_loading = False
        self._engines_run_at = 0.0
        self.engines_ready.connect(self._on_engines_ready)
        self._build_ui()
        self.apply_theme(palette)
        self.refresh_engines()
        self.sync_update_status(self._core.update_service.get_status())

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        host = QWidget()
        root = QVBoxLayout(host)
        root.setContentsMargins(20, 16, 20, 20)
        root.setSpacing(14)

        t = QLabel("Настройки и система")
        t.setObjectName("PageTitle")
        sub = QLabel("Папка сохранения, оформление интерфейса, локальные движки и обновления с GitHub.")
        sub.setObjectName("PageSubtitle")
        sub.setWordWrap(True)
        sub.setMinimumWidth(0)
        sub.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        root.addWidget(t)
        root.addWidget(sub)

        # 1. Output Folder & Theme (2-column row)
        top_row = QHBoxLayout()
        top_row.setSpacing(12)

        # Output folder card
        out_card = QFrame()
        out_card.setObjectName("Card")
        ol = QVBoxLayout(out_card)
        ol.setContentsMargins(16, 14, 16, 14)
        ol.setSpacing(8)
        ot = QLabel("Папка для готовых файлов")
        ot.setObjectName("SectionTitle")
        ol.addWidget(ot)
        osub = QLabel("Сюда сохраняются готовые PDF, фото на документы и результаты ИИ-студии.")
        osub.setObjectName("MutedLabel")
        osub.setWordWrap(True)
        ol.addWidget(osub)

        out_r = QHBoxLayout()
        self._edit_out = QLineEdit(str(get_output_dir()))
        self._edit_out.setReadOnly(True)
        b_pick = QPushButton("Изменить…")
        b_pick.setObjectName("SecondaryBtn")
        b_pick.setCursor(Qt.CursorShape.PointingHandCursor)
        b_pick.clicked.connect(self._choose_output_dir)
        b_open = QPushButton("Открыть")
        b_open.setObjectName("GhostBtn")
        b_open.setCursor(Qt.CursorShape.PointingHandCursor)
        b_open.clicked.connect(lambda: open_path_in_os(get_output_dir()))
        out_r.addWidget(self._edit_out, 1)
        out_r.addWidget(b_pick)
        out_r.addWidget(b_open)
        ol.addLayout(out_r)

        # Manual cleanup of old CopyShift orders (> 7 days) + automatic housekeeping note
        clean_box = QFrame()
        clean_box.setObjectName("TonalCard")
        cl = QHBoxLayout(clean_box)
        cl.setContentsMargins(11, 9, 11, 9)
        cl.setSpacing(10)

        clean_info = QVBoxLayout()
        clean_info.setSpacing(2)
        self._lbl_old_jobs = QLabel("Заказов старше 7 дней нет")
        self._lbl_old_jobs.setStyleSheet("font-weight: 600; font-size: 12px;")
        clean_hint = QLabel(
            "Временные файлы и старые установщики очищаются автоматически при запуске."
        )
        clean_hint.setObjectName("MutedLabel")
        clean_hint.setStyleSheet("font-size: 11px;")
        clean_hint.setWordWrap(True)
        clean_info.addWidget(self._lbl_old_jobs)
        clean_info.addWidget(clean_hint)
        cl.addLayout(clean_info, 1)

        self._btn_clean_old = QPushButton("Очистить старше 7 дней")
        self._btn_clean_old.setObjectName("SecondaryBtn")
        self._btn_clean_old.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_clean_old.setEnabled(False)
        self._btn_clean_old.setToolTip(
            "Удаляет только папки заказов CopyShift старше 7 дней (с подтверждением)"
        )
        self._btn_clean_old.clicked.connect(self._confirm_clean_old_orders)
        cl.addWidget(self._btn_clean_old, 0, Qt.AlignmentFlag.AlignVCenter)
        ol.addWidget(clean_box)

        ol.addStretch(1)
        top_row.addWidget(out_card, 3)

        # Theme & Fluent appearance card
        th_card = QFrame()
        th_card.setObjectName("Card")
        tl = QVBoxLayout(th_card)
        tl.setContentsMargins(16, 14, 16, 14)
        tl.setSpacing(8)
        tt = QLabel("Тема оформления")
        tt.setObjectName("SectionTitle")
        tl.addWidget(tt)
        self._seg_theme = SegmentedControl(
            [("system", "Как в Windows"), ("light", "Светлая"), ("dark", "Тёмная")],
            initial=get_theme(),
        )
        self._seg_theme.changed.connect(self.theme_changed.emit)
        tl.addWidget(self._seg_theme)

        mica_ok = is_mica_supported()
        self._chk_mica = ToggleSwitch(
            "Прозрачность окна (Windows 11)",
            checked=get_mica_enabled() if mica_ok else False,
        )
        self._chk_mica.setEnabled(mica_ok)
        self._chk_mica.toggled.connect(self.mica_changed.emit)
        tl.addWidget(self._chk_mica)
        if not mica_ok:
            mica_note = QLabel("На Windows 10 используется стандартное оформление.")
            mica_note.setObjectName("MutedLabel")
            mica_note.setWordWrap(True)
            mica_note.setMinimumWidth(0)
            mica_note.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            mica_note.setStyleSheet("font-size: 11px;")
            tl.addWidget(mica_note)

        top_row.addWidget(th_card, 2)
        root.addLayout(top_row)

        # 2. GitHub Auto-Updater card
        upd_card = QFrame()
        upd_card.setObjectName("Card")
        ul = QVBoxLayout(upd_card)
        ul.setContentsMargins(16, 14, 16, 14)
        ul.setSpacing(10)

        uh = QHBoxLayout()
        ut = QLabel("Обновления программы")
        ut.setObjectName("SectionTitle")
        self._upd_badge = QLabel(f"Версия v{APP_VERSION}")
        self._upd_badge.setObjectName("PillInfo")
        uh.addWidget(ut)
        uh.addStretch(1)
        uh.addWidget(self._upd_badge)
        ul.addLayout(uh)

        self._upd_msg = QLabel("Программа работает полностью на компьютере. Обновления проверяются и скачиваются с GitHub.")
        self._upd_msg.setObjectName("MutedLabel")
        self._upd_msg.setWordWrap(True)
        ul.addWidget(self._upd_msg)

        # Compact release notes preview box (shown only when a newer release has notes)
        self._upd_notes_box = QFrame()
        self._upd_notes_box.setObjectName("TonalCard")
        self._upd_notes_box.setVisible(False)
        nl = QVBoxLayout(self._upd_notes_box)
        nl.setContentsMargins(12, 9, 12, 9)
        nl.setSpacing(4)
        self._upd_notes_hdr = QLabel("Что нового")
        self._upd_notes_hdr.setStyleSheet("font-weight: 700; font-size: 12px;")
        self._upd_notes_lbl = QLabel("")
        self._upd_notes_lbl.setObjectName("MutedLabel")
        self._upd_notes_lbl.setWordWrap(True)
        nl.addWidget(self._upd_notes_hdr)
        nl.addWidget(self._upd_notes_lbl)
        ul.addWidget(self._upd_notes_box)

        self._upd_progress_lbl = QLabel("")
        self._upd_progress_lbl.setObjectName("MutedLabel")
        self._upd_progress_lbl.setStyleSheet("font-size: 11.5px; font-weight: 600;")
        self._upd_progress_lbl.setVisible(False)
        ul.addWidget(self._upd_progress_lbl)

        self._upd_progress = QProgressBar()
        self._upd_progress.setRange(0, 100)
        self._upd_progress.setVisible(False)
        ul.addWidget(self._upd_progress)

        self._chk_upd_start = ToggleSwitch(
            "Тихо проверять обновления при запуске программы",
            checked=self._core.update_service.get_status().check_on_start,
        )
        self._chk_upd_start.toggled.connect(self._on_upd_pref_toggled)
        ul.addWidget(self._chk_upd_start)

        ub_row = QHBoxLayout()
        ub_row.setSpacing(8)
        self._btn_check_upd = QPushButton("Проверить сейчас")
        self._btn_check_upd.setObjectName("SecondaryBtn")
        self._btn_check_upd.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_check_upd.clicked.connect(self._check_updates)

        self._btn_install_upd = QPushButton("Скачать и установить")
        self._btn_install_upd.setObjectName("PrimaryBtn")
        self._btn_install_upd.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_install_upd.setVisible(False)
        self._btn_install_upd.clicked.connect(self._install_update)

        self._btn_cancel_upd = QPushButton("Отменить загрузку")
        self._btn_cancel_upd.setObjectName("GhostBtn")
        self._btn_cancel_upd.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_cancel_upd.setVisible(False)
        self._btn_cancel_upd.clicked.connect(self._cancel_update)

        self._btn_open_rel = QPushButton("Страница релизов")
        self._btn_open_rel.setObjectName("GhostBtn")
        self._btn_open_rel.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_open_rel.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(f"{GITHUB_REPO_URL}/releases")))

        ub_row.addWidget(self._btn_check_upd)
        ub_row.addWidget(self._btn_install_upd)
        ub_row.addWidget(self._btn_cancel_upd)
        ub_row.addWidget(self._btn_open_rel)
        ub_row.addStretch(1)
        ul.addLayout(ub_row)
        root.addWidget(upd_card)

        # 3. Local Engines Status Card
        eng_card = QFrame()
        eng_card.setObjectName("Card")
        el = QVBoxLayout(eng_card)
        el.setContentsMargins(16, 14, 16, 14)
        el.setSpacing(10)

        eh = QHBoxLayout()
        eh.setSpacing(10)
        et = QLabel("Компоненты программы и скорость ИИ")
        et.setObjectName("SectionTitle")
        et.setWordWrap(True)
        et.setMinimumWidth(0)
        et.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._lbl_ai_perf = QLabel("Нагрузка на процессор:")
        self._lbl_ai_perf.setObjectName("MutedLabel")
        self._lbl_ai_perf.setStyleSheet("font-size: 11.5px; font-weight: 600;")
        self._seg_ai_perf = SegmentedControl(
            [("eco", "Тихо"), ("auto", "Оптимально"), ("max", "Максимум")],
            initial=get_ai_perf_mode(),
        )
        self._seg_ai_perf.setMinimumWidth(0)
        self._seg_ai_perf.setToolTip("Сколько мощности процессора отдавать встроенным нейросетям")
        self._seg_ai_perf.changed.connect(self._on_ai_perf_changed)
        b_models = QPushButton("Папка модулей")
        b_models.setObjectName("GhostBtn")
        b_models.setCursor(Qt.CursorShape.PointingHandCursor)
        b_models.clicked.connect(self._open_models_dir)
        eh.addWidget(et, 1)
        el.addLayout(eh)
        ctl_row = QHBoxLayout()
        ctl_row.setSpacing(10)
        ctl_row.addWidget(self._lbl_ai_perf)
        ctl_row.addWidget(self._seg_ai_perf)
        ctl_row.addWidget(b_models)
        ctl_row.addStretch(1)
        el.addLayout(ctl_row)

        self._eng_grid = QGridLayout()
        self._eng_grid.setSpacing(8)
        el.addLayout(self._eng_grid)
        root.addWidget(eng_card)

        # 3.5 Cloud AI — DeepSeek API Card (optional; 100% offline when key is empty)
        ds_card = QFrame()
        ds_card.setObjectName("Card")
        dsl = QVBoxLayout(ds_card)
        dsl.setContentsMargins(16, 14, 16, 14)
        dsl.setSpacing(10)

        ds_cfg = get_deepseek_config()
        ds_has_key = has_deepseek_api_key()

        ds_hdr = QHBoxLayout()
        ds_t = QLabel("Облачный ИИ для документов (DeepSeek · по желанию)")
        ds_t.setObjectName("SectionTitle")
        ds_t.setWordWrap(True)
        ds_t.setMinimumWidth(0)
        ds_t.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._ds_badge = QLabel("Ключ сохранён" if ds_has_key else "Не подключён (без интернета)")
        self._ds_badge.setObjectName("PillSuccess" if ds_has_key else "PillNeutral")
        ds_hdr.addWidget(ds_t)
        ds_hdr.addStretch(1)
        ds_hdr.addWidget(self._ds_badge)
        dsl.addLayout(ds_hdr)

        ds_sub = QLabel(
            "Перепечатывает сканы и фото в Word, составляет заявления и объявления A4, проверяет ошибки и переносит таблицы в Excel. "
            "Ключ надёжно шифруется средствами Windows. Без ключа программа работает полностью без интернета."
        )
        ds_sub.setObjectName("MutedLabel")
        ds_sub.setWordWrap(True)
        dsl.addWidget(ds_sub)

        key_row = QHBoxLayout()
        key_row.setSpacing(6)
        self._edit_ds_key = QLineEdit()
        self._edit_ds_key.setEchoMode(QLineEdit.EchoMode.Password)
        self._edit_ds_key.setPlaceholderText(
            "Ключ сохранён (введите новый для замены)" if ds_has_key else "Вставьте ключ sk-… из platform.deepseek.com"
        )
        self._btn_ds_show = QPushButton("Показать")
        self._btn_ds_show.setObjectName("GhostBtn")
        self._btn_ds_show.setCheckable(True)
        self._btn_ds_show.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_ds_show.toggled.connect(self._toggle_ds_key_visibility)

        b_ds_save = QPushButton("Сохранить ключ")
        b_ds_save.setObjectName("PrimaryBtn")
        b_ds_save.setCursor(Qt.CursorShape.PointingHandCursor)
        b_ds_save.clicked.connect(self._save_deepseek_key)

        self._btn_ds_clear = QPushButton("Удалить")
        self._btn_ds_clear.setObjectName("GhostBtn")
        self._btn_ds_clear.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_ds_clear.setVisible(ds_has_key)
        self._btn_ds_clear.clicked.connect(self._clear_deepseek_key)

        key_row.addWidget(self._edit_ds_key, 1)
        key_row.addWidget(self._btn_ds_show)
        key_row.addWidget(b_ds_save)
        key_row.addWidget(self._btn_ds_clear)
        dsl.addLayout(key_row)

        ds_opt = QHBoxLayout()
        ds_opt.setSpacing(10)
        ds_ml = QLabel("Режим по умолчанию:")
        ds_ml.setObjectName("MutedLabel")
        ds_ml.setStyleSheet("font-size: 11.5px; font-weight: 600;")
        self._seg_ds_model = SegmentedControl(
            [("deepseek-flash", "Быстрый (Фото+Текст)"), ("deepseek-v4-pro", "Макс. умный (Текст)")],
            initial=str(ds_cfg.get("model") or "deepseek-flash"),
        )
        self._seg_ds_model.setMinimumWidth(0)
        self._seg_ds_model.changed.connect(self._on_ds_model_changed)

        self._btn_ds_check = QPushButton("Проверить ключ и баланс")
        self._btn_ds_check.setObjectName("SecondaryBtn")
        self._btn_ds_check.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_ds_check.clicked.connect(self._check_deepseek_balance)

        ds_opt.addWidget(ds_ml)
        ds_opt.addWidget(self._seg_ds_model)
        ds_opt.addStretch(1)
        ds_opt.addWidget(self._btn_ds_check)
        dsl.addLayout(ds_opt)

        self._chk_ds_mask = ToggleSwitch(
            "Скрывать паспорт, СНИЛС, ИНН и телефоны перед отправкой (защита данных клиентов)",
            checked=bool(ds_cfg.get("mask_pii", True)),
        )
        self._chk_ds_mask.toggled.connect(self._on_ds_mask_toggled)
        self._chk_ds_rich = ToggleSwitch(
            "Сохранять таблицы и структуру страницы при распознавании сканов",
            checked=bool(ds_cfg.get("ocr_rich_layout", True)),
        )
        self._chk_ds_rich.toggled.connect(self._on_ds_rich_toggled)
        dsl.addWidget(self._chk_ds_mask)
        dsl.addWidget(self._chk_ds_rich)
        root.addWidget(ds_card)

        # 4. About & Diagnostics Card
        ab_card = QFrame()
        ab_card.setObjectName("Card")
        al = QHBoxLayout(ab_card)
        al.setContentsMargins(16, 12, 16, 12)
        al.setSpacing(8)
        about_txt = QLabel(
            f"<b>{APP_NAME} v{APP_VERSION}</b> — {APP_DESCRIPTION}<br>"
            f"<span style='font-size: 11.5px;'>Автор: {APP_AUTHOR}  ·  {APP_COPYRIGHT}  ·  Нативный интерфейс PySide6 · Windows 11 Fluent 2 Blue</span>"
        )
        about_txt.setWordWrap(True)
        b_log = QPushButton("Лог")
        b_log.setObjectName("GhostBtn")
        b_log.setToolTip("Открыть папку ротируемых логов CopyShift")
        b_log.setCursor(Qt.CursorShape.PointingHandCursor)
        b_log.clicked.connect(self._open_logs_dir)

        b_diag = QPushButton("Диагностика")
        b_diag.setObjectName("SecondaryBtn")
        b_diag.setToolTip("Скопировать технический отчёт (без личных файлов) в буфер обмена")
        b_diag.setCursor(Qt.CursorShape.PointingHandCursor)
        b_diag.clicked.connect(self._copy_diagnostics)

        b_gh = QPushButton("GitHub")
        b_gh.setObjectName("SecondaryBtn")
        b_gh.setCursor(Qt.CursorShape.PointingHandCursor)
        b_gh.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(GITHUB_REPO_URL)))
        al.addWidget(about_txt, 1)
        al.addWidget(b_log)
        al.addWidget(b_diag)
        al.addWidget(b_gh)
        root.addWidget(ab_card)

        root.addStretch(1)
        scroll.setWidget(host)
        outer.addWidget(scroll)

    def _choose_output_dir(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Выберите папку для готовых файлов", str(get_output_dir()))
        if not folder:
            return
        try:
            new_dir = set_output_dir(folder)
            self._edit_out.setText(str(new_dir))
            self.refresh_storage_summary()
            paused = self._core.watch_service.check_output_dir_conflict(new_dir)
            if paused:
                self.toast_requested.emit("Автопапка приостановлена из-за пересечения с новой папкой сохранения", "warning")
            else:
                self.toast_requested.emit(f"Папка сохранения обновлена: {new_dir}", "success")
        except OSError:
            self.toast_requested.emit("Нет прав на запись в выбранную папку", "error")

    def refresh_storage_summary(self) -> None:
        old_dirs, total_bytes = scan_old_output_jobs(older_than_days=7)
        cnt = len(old_dirs)
        if cnt > 0:
            self._lbl_old_jobs.setText(f"Старых заказов (>7 дн.): {cnt} · {format_bytes(total_bytes)}")
            self._btn_clean_old.setEnabled(True)
        else:
            self._lbl_old_jobs.setText("Заказов старше 7 дней нет")
            self._btn_clean_old.setEnabled(False)

    def _confirm_clean_old_orders(self) -> None:
        old_dirs, total_bytes = scan_old_output_jobs(older_than_days=7)
        if not old_dirs:
            self.refresh_storage_summary()
            self.toast_requested.emit("Заказов старше 7 дней не найдено.", "info")
            return

        cnt = len(old_dirs)
        out_dir = get_output_dir()
        box = QMessageBox(self)
        box.setWindowTitle("Очистка старых заказов")
        box.setIcon(QMessageBox.Icon.Question)
        box.setText(f"Удалить старые заказы CopyShift старше 7 дней ({cnt} шт., {format_bytes(total_bytes)})?")
        box.setInformativeText(
            f"Удаляются только служебные папки заказов CopyShift в:\n{out_dir}\n\n"
            "Ваши личные папки и свежие заказы за последние 7 дней не затрагиваются."
        )
        btn_del = box.addButton("Удалить", QMessageBox.ButtonRole.AcceptRole)
        btn_cancel = box.addButton("Отмена", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(btn_cancel)
        box.exec()
        if box.clickedButton() is not btn_del:
            return

        deleted, freed = cleanup_old_output_jobs(older_than_days=7)
        self.refresh_storage_summary()
        if deleted > 0:
            self.storage_cleaned.emit()
        if deleted == cnt:
            self.toast_requested.emit(
                f"Удалено старых заказов: {deleted} (освобождено {format_bytes(freed)})",
                "success",
            )
        elif deleted > 0:
            self.toast_requested.emit(
                f"Удалено {deleted} из {cnt} (освобождено {format_bytes(freed)}). Часть файлов открыта в другой программе.",
                "warning",
            )
        else:
            self.toast_requested.emit(
                "Не удалось удалить старые заказы — возможно, файлы открыты в другой программе.",
                "warning",
            )

    def _open_models_dir(self) -> None:
        target = BUNDLED_MODELS_DIR if BUNDLED_MODELS_DIR.is_dir() else AI_MODELS_DIR
        try:
            target.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        open_path_in_os(target)

    def _open_logs_dir(self) -> None:
        log_file = get_active_log_file()
        target = log_file.parent if log_file else LOGS_DIR
        try:
            target.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        open_path_in_os(target)

    def _copy_diagnostics(self) -> None:
        report = build_diagnostics_report()
        cb = QApplication.clipboard()
        if cb is not None:
            cb.setText(report)
            self.toast_requested.emit("Диагностический отчёт скопирован в буфер обмена.", "success")
        else:
            self.toast_requested.emit("Буфер обмена недоступен.", "warning")

    def _on_ai_perf_changed(self, mode: str) -> None:
        saved = set_ai_perf_mode(mode)
        release_ai_session()
        info = get_onnx_runtime_info()
        self.refresh_engines()
        mode_labels = {"eco": "Тихо", "auto": "Оптимально", "max": "Максимум"}
        n = int(info["threads"])
        if n % 10 == 1 and n % 100 != 11:
            unit = "поток"
        elif 2 <= n % 10 <= 4 and not (12 <= n % 100 <= 14):
            unit = "потока"
        else:
            unit = "потоков"
        self.toast_requested.emit(
            f"Режим ИИ: {mode_labels.get(saved, saved)} ({n} {unit} CPU)",
            "info",
        )

    def refresh_engines(self, force: bool = False) -> None:
        self._edit_out.setText(str(get_output_dir()))
        self.refresh_storage_summary()
        self._seg_ai_perf.set_value(get_ai_perf_mode(), emit=False)

        now = time.monotonic()
        if self._engines_payload is not None and not force and now - self._engines_run_at < 3.0:
            return
        if self._engines_loading:
            return
        self._engines_loading = True
        self._engines_run_at = now

        clear_layout(self._eng_grid)
        box = QFrame()
        box.setObjectName("TonalCard")
        bl = QHBoxLayout(box)
        bl.setContentsMargins(10, 8, 10, 8)
        lbl = QLabel("Проверяем окружение…")
        lbl.setObjectName("MutedLabel")
        bl.addWidget(lbl, 1)
        self._eng_grid.addWidget(box, 0, 0)

        threading.Thread(target=self._refresh_engines_worker, name="copyshift-engine-detect", daemon=True).start()

    def _refresh_engines_worker(self) -> None:
        try:
            payload = {
                "caps": detect_capabilities(),
                "ai": get_ai_models_status(),
                "ort": get_onnx_runtime_info(),
            }
        except Exception:
            payload = None
        self.engines_ready.emit(payload)

    def _on_engines_ready(self, payload) -> None:
        self._engines_loading = False
        if payload is None:
            return
        self._engines_payload = payload
        caps = payload["caps"]
        ai = payload["ai"]
        ort_info = payload["ort"]
        installed_cnt = int(ai["installed_count"])
        total_cnt = int(ai["total_count"])
        sz_txt = format_bytes(int(ai["total_installed_bytes"]))
        accel_lbl = "DirectML + CPU" if ort_info["directml_available"] else f"CPU · {ort_info['threads']} пот."

        has_office = bool(caps.pywin32 and (caps.ms_word or caps.ms_excel or caps.ms_powerpoint))
        rows = [
            ("Фотографии и iPhone (HEIC)", "Поддержка JPG, PNG, HEIC, WebP", True),
            ("Работа с PDF и печать 1:1", "Точный масштаб в миллиметрах", True),
            ("Microsoft Office", "Word / Excel / PowerPoint готовы" if has_office else "Не обнаружен", has_office),
            ("LibreOffice (запасной)", "Готов к конвертации" if caps.libreoffice else "Не установлен", bool(caps.libreoffice)),
            (
                f"Локальный ИИ ({accel_lbl})",
                f"Готов · {installed_cnt}/{total_cnt} модулей ({sz_txt})" if ai["onnx_available"] else "Недоступен",
                bool(ai["onnx_available"]),
            ),
            ("Автообновление", "Проверка и установка с защитой подлинности", True),
        ]
        self._render_engine_rows(rows)

    def _render_engine_rows(self, rows) -> None:
        clear_layout(self._eng_grid)
        for idx, (title, detail, ok) in enumerate(rows):
            box = QFrame()
            box.setObjectName("TonalCard")
            bl = QHBoxLayout(box)
            bl.setContentsMargins(10, 8, 10, 8)
            col = QVBoxLayout()
            col.setSpacing(1)
            tl = QLabel(title)
            tl.setStyleSheet("font-weight: 700; font-size: 12.5px;")
            dl = QLabel(detail)
            dl.setObjectName("MutedLabel")
            col.addWidget(tl)
            col.addWidget(dl)
            pill = QLabel("Готов" if ok else "Нет")
            pill.setObjectName("PillSuccess" if ok else "PillNeutral")
            bl.addLayout(col, 1)
            bl.addWidget(pill)
            self._eng_grid.addWidget(box, idx // 2, idx % 2)

    def _on_upd_pref_toggled(self, checked: bool) -> None:
        self._core.update_service.set_check_on_start(checked)

    def _check_updates(self) -> None:
        self._btn_check_upd.setEnabled(False)
        self._btn_check_upd.setText("Проверяем…")
        self._upd_badge.setText("Проверка…")
        self._upd_badge.setObjectName("PillInfo")
        self._upd_badge.style().unpolish(self._upd_badge)
        self._upd_badge.style().polish(self._upd_badge)

        def _worker() -> None:
            try:
                self._core.update_service.check_for_updates(silent=False)
            except Exception:
                pass

        threading.Thread(target=_worker, name="copyshift-manual-update-check", daemon=True).start()

    def _install_update(self) -> None:
        self._btn_install_upd.setEnabled(False)
        self._btn_check_upd.setEnabled(False)
        try:
            self._core.update_service.start_download_and_install()
        except Exception as exc:
            self._btn_install_upd.setEnabled(True)
            self._btn_check_upd.setEnabled(True)
            self.toast_requested.emit(str(exc) or "Не удалось запустить обновление.", "error")

    def _cancel_update(self) -> None:
        svc = getattr(self._core, "update_service", None)
        if svc is not None:
            svc.cancel_download()

    def sync_update_status(self, st: UpdateStatus) -> None:
        is_busy = st.status in ("checking", "downloading", "installing")
        self._btn_check_upd.setEnabled(not is_busy)
        self._btn_check_upd.setText("Проверяем…" if st.status == "checking" else "Проверить сейчас")
        self._btn_cancel_upd.setVisible(st.status == "downloading")

        msg = st.message or "CopyShift работает полностью локально. Проверка обновлений идёт напрямую через GitHub Releases."
        if st.checked_at and st.status in ("up_to_date", "available", "offline", "error"):
            msg = f"{msg} (проверено в {st.checked_at})"
        self._upd_msg.setText(msg)

        # Show release notes when a newer version is available
        notes_clean = (st.release_notes or "").strip()
        show_notes = bool(st.update_available and notes_clean and st.status in ("available", "downloading", "installing", "error"))
        self._upd_notes_box.setVisible(show_notes)
        if show_notes:
            hdr_ver = f"Что нового в v{st.latest_version}" if st.latest_version else "Что нового"
            if st.published_at:
                hdr_ver += f" · {st.published_at}"
            self._upd_notes_hdr.setText(hdr_ver)
            clipped = notes_clean[:420] + ("…" if len(notes_clean) > 420 else "")
            self._upd_notes_lbl.setText(clipped)

        size_str = f" ({format_bytes(st.asset_size)})" if st.asset_size else ""

        if st.status == "checking":
            self._upd_badge.setText("Проверка…")
            self._upd_badge.setObjectName("PillInfo")
            self._btn_install_upd.setVisible(False)
            self._upd_progress.setVisible(False)
            self._upd_progress_lbl.setVisible(False)
        elif st.status == "available":
            self._upd_badge.setText(f"Доступна v{st.latest_version}")
            self._upd_badge.setObjectName("PillSuccess")
            self._btn_install_upd.setText(f"Скачать и установить v{st.latest_version}{size_str}")
            self._btn_install_upd.setEnabled(True)
            self._btn_install_upd.setVisible(st.can_auto_install)
            self._upd_progress.setVisible(False)
            self._upd_progress_lbl.setVisible(False)
        elif st.status == "downloading":
            self._upd_badge.setText(f"Загрузка {st.progress_pct}%")
            self._upd_badge.setObjectName("PillInfo")
            self._upd_progress.setVisible(True)
            self._upd_progress.setValue(st.progress_pct)
            self._upd_progress_lbl.setVisible(True)
            if st.total_bytes > 0:
                self._upd_progress_lbl.setText(
                    f"Загружено {format_bytes(st.downloaded_bytes)} из {format_bytes(st.total_bytes)} ({st.progress_pct}%)"
                )
            else:
                self._upd_progress_lbl.setText(f"Загружено {format_bytes(st.downloaded_bytes)}…")
            self._btn_install_upd.setVisible(False)
        elif st.status == "installing":
            self._upd_badge.setText("Установка…")
            self._upd_badge.setObjectName("PillInfo")
            self._upd_progress.setVisible(True)
            self._upd_progress.setValue(100)
            self._upd_progress_lbl.setVisible(True)
            self._upd_progress_lbl.setText("Запускаем установщик — CopyShift перезапустится автоматически…")
            self._btn_install_upd.setVisible(False)
        elif st.status == "up_to_date":
            self._upd_badge.setText(f"Актуально · v{APP_VERSION}")
            self._upd_badge.setObjectName("PillSuccess")
            self._btn_install_upd.setVisible(False)
            self._upd_progress.setVisible(False)
            self._upd_progress_lbl.setVisible(False)
        elif st.status == "offline":
            self._upd_badge.setText("Офлайн")
            self._upd_badge.setObjectName("PillWarning")
            self._btn_install_upd.setVisible(False)
            self._upd_progress.setVisible(False)
            self._upd_progress_lbl.setVisible(False)
        elif st.status == "error":
            self._upd_badge.setText("Ошибка")
            self._upd_badge.setObjectName("PillDanger")
            self._upd_progress.setVisible(False)
            self._upd_progress_lbl.setVisible(False)
            if st.update_available and st.can_auto_install:
                self._btn_install_upd.setText(f"Повторить загрузку v{st.latest_version}{size_str}")
                self._btn_install_upd.setEnabled(True)
                self._btn_install_upd.setVisible(True)
            else:
                self._btn_install_upd.setVisible(False)
        else:
            self._upd_badge.setText(f"Версия v{APP_VERSION}")
            self._upd_badge.setObjectName("PillNeutral")
            self._btn_install_upd.setVisible(False)
            self._upd_progress.setVisible(False)
            self._upd_progress_lbl.setVisible(False)

        self._upd_badge.style().unpolish(self._upd_badge)
        self._upd_badge.style().polish(self._upd_badge)

    def _toggle_ds_key_visibility(self, visible: bool) -> None:
        self._edit_ds_key.setEchoMode(
            QLineEdit.EchoMode.Normal if visible else QLineEdit.EchoMode.Password
        )
        self._btn_ds_show.setText("Скрыть" if visible else "Показать")

    def _save_deepseek_key(self) -> None:
        raw = self._edit_ds_key.text().strip()
        if not raw:
            self.toast_requested.emit("Введите API-ключ DeepSeek (sk-…)", "warning")
            return
        set_deepseek_api_key(raw)
        self._edit_ds_key.clear()
        self._edit_ds_key.setPlaceholderText("Ключ сохранён (введите новый для замены)")
        self._btn_ds_clear.setVisible(True)
        self._set_ds_badge("Ключ сохранён", "PillSuccess")
        self.deepseek_config_changed.emit()
        self.toast_requested.emit("API-ключ DeepSeek зашифрован (DPAPI) и сохранён.", "success")

    def _clear_deepseek_key(self) -> None:
        set_deepseek_api_key("")
        self._edit_ds_key.clear()
        self._edit_ds_key.setPlaceholderText("Вставьте ключ sk-… из platform.deepseek.com")
        self._btn_ds_clear.setVisible(False)
        self._set_ds_badge("Не подключён (без интернета)", "PillNeutral")
        self.deepseek_config_changed.emit()
        self.toast_requested.emit("Ключ DeepSeek удалён — программа работает полностью без интернета.", "info")

    def _on_ds_model_changed(self, model_id: str) -> None:
        save_deepseek_config({"model": model_id})
        self.deepseek_config_changed.emit()

    def _on_ds_mask_toggled(self, checked: bool) -> None:
        save_deepseek_config({"mask_pii": checked})
        self.deepseek_config_changed.emit()

    def _on_ds_rich_toggled(self, checked: bool) -> None:
        save_deepseek_config({"ocr_rich_layout": checked})
        self.deepseek_config_changed.emit()

    def _set_ds_badge(self, text: str, obj_name: str) -> None:
        self._ds_badge.setText(text)
        self._ds_badge.setObjectName(obj_name)
        self._ds_badge.style().unpolish(self._ds_badge)
        self._ds_badge.style().polish(self._ds_badge)

    def _check_deepseek_balance(self) -> None:
        typed = self._edit_ds_key.text().strip()
        if not typed and not has_deepseek_api_key():
            self.toast_requested.emit("Сначала введите и сохраните API-ключ DeepSeek.", "warning")
            return
        self._btn_ds_check.setEnabled(False)
        self._btn_ds_check.setText("Проверяем…")
        self._set_ds_badge("Проверка…", "PillInfo")

        def _worker() -> None:
            try:
                info = get_deepseek_balance(api_key=typed or None)
                ok_flag, msg_txt = True, f"Баланс: {info['summary']}"
            except Exception as exc:
                ok_flag, msg_txt = False, str(exc)
            try:
                self._ds_balance_ready.emit(ok_flag, msg_txt)
            except RuntimeError:
                pass

        threading.Thread(target=_worker, name="copyshift-deepseek-balance", daemon=True).start()

    def _on_ds_balance_ready(self, ok: bool, message: str) -> None:
        self._btn_ds_check.setEnabled(True)
        self._btn_ds_check.setText("Проверить ключ и баланс")
        if ok:
            self._set_ds_badge(message, "PillSuccess")
            self.toast_requested.emit(f"DeepSeek API подключён ({message})", "success")
        else:
            self._set_ds_badge("Ошибка ключа", "PillDanger")
            self.toast_requested.emit(message, "error")

    def sync_theme_pref(self, pref: str) -> None:
        if pref in ("system", "light", "dark"):
            self._seg_theme.set_value(pref, emit=False)

    def apply_theme(self, palette: ThemePalette) -> None:
        self._palette = palette
        self._seg_theme.set_theme(palette.is_dark, palette.accent)
        self._seg_ai_perf.set_theme(palette.is_dark, palette.accent)
        self._seg_ds_model.set_theme(palette.is_dark, palette.accent)
        self._chk_mica.set_theme(palette.accent, palette.is_dark, palette.text_secondary)
        self._chk_upd_start.set_theme(palette.accent, palette.is_dark, palette.text_secondary)
        self._chk_ds_mask.set_theme(palette.accent, palette.is_dark, palette.text_secondary)
        self._chk_ds_rich.set_theme(palette.accent, palette.is_dark, palette.text_secondary)
