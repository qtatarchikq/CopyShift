# CopyShift — карта кода для рефакторинга

> Рабочий документ. Обновлять при изменении структуры. Дата среза: v2.4.1 (2026-12-11).

## 1. Что это

Windows-десктоп (PySide6/Qt 6, «Fluent 2 Blue»), полностью офлайн:
конвертация фото/PDF/Office-документов, «Фото на документы», ИИ-обработка на локальном ONNX CPU,
автопапка, история смены, автообновление. Python 3.14, `.venv`.

Масштаб: **64 .py / ~25 800 строк** (`app/` ~22 300, `tests/` ~3 400, `scripts/` ~160).

## 2. Слои и направление зависимостей

```
desktop_app.py            точка входа: single-instance, QApplication, связка сервисов сигналами
   │
   ├── app/ui/*           Qt-слой (main_window, theme, sidebar, widgets, dialogs, print_service, pages/*)
   ├── app/ipc.py         локальный IPC (второй экземпляр → первому)
   ├── app/updater.py     GitHub-обновления (скачивание, SHA256, delta)
   └── app/watcher.py     автопапка (QFileSystemWatcher-подобный поллинг)
          │
app/services/          CopyShiftCore — чистый Python-фасад: types, filesystem, queue, ai_ops, core
          │
app/converters/*       движки: router, images, pdf_tools, documents, id_photo, ai_*
          │
app/config.py · app/models.py · app/meta.py · app/logging_setup.py · app/history.py · app/capabilities.py
app/paths.py · app/formats.py · app/settings_store.py · app/presets.py · app/disk_checks.py · app/print_layout.py
app/whats_new.py  (составляющие config.py и независимые утилиты)
```

Правило: UI вызывает только `CopyShiftCore`; конвертеры не знают про Qt; конфиг/модели — листья без
обратных зависимостей. **Единственное известное нарушение:** `app/converters/id_photo.py` тянет приватные
`_artifact_from_path`, `sanitize_filename` из `app/converters/router.py`.
URL-поля артефактов (`download_url`, `preview_url`, `zip_url`) — **относительные пути** внутри выходной
папки задания; прежняя генерация `/api/...` удалена (v2.4.0), клиенты склеивают их с `output_dir`.

## 3. Ключевые файлы

| Файл | Строк | Ответственность |
|---|---|---|
| `app/services/` | ~1 250 | пакет: `types.py`, `filesystem.py`, `queue.py`, `ai_ops.py`, `core.py` — `CopyShiftCore` + housekeeping/пути/очистка, фасад `__init__.py` |
| `app/config.py` | ~170 | фасад: реэкспорт `paths`/`formats`/`settings_store`/`presets` + состояние выходной папки (`OUTPUT_DIR`, `get/set_output_dir`) и флаги UI (`last_seen_version`, `fat_warning_dismissed`) |
| `app/paths.py` | 26 | `APP_DIR`, `BUNDLE_DIR`, `ASSETS_DIR`, `WORK_DIR`, `_SETTINGS_DIR` (frozen/исходники) |
| `app/settings_store.py` | 253 | `settings.json` (атомарно + `.bak` + lock) и типизированные геттеры/сеттеры (тема, Mica, калибровка печати, окно, watch, обновления, AI-режим) |
| `app/presets.py` | 262 | каталог «Быстрых сценариев» (8 встроенных) + CRUD пользовательских (≤20) |
| `app/formats.py` | 87 | наборы входных расширений, `OUTPUT_MATRIX`, `FORMAT_LABELS`, `get_extension/get_category/get_allowed_targets` |
| `app/models.py` | 280 | pydantic-контракты всех операций, `JobStatus`, `OutputArtifact`, `HistoryEntry` |
| `app/converters/router.py` | 474 | диспетчер конвертаций + `run_batch_job` (батч-пайплайн, merged/DOC/PDF) |
| `app/converters/documents.py` | 1 129 | Office COM в выделенном STA-потоке, автовосстановление COM, LibreOffice, docx/xlsx/pptx |
| `app/converters/images.py` | 634 | загрузка/трансформации/PDF-страницы, `convert_image_file`, `save_with_target_size` |
| `app/converters/pdf_tools.py` | 768 | страницы, диапазоны, сжатие, склейка, наложение на A4 |
| `app/converters/id_photo.py` | 1 159 | миллиметровая раскладка листов, JPG/PDF-листы, калибровка |
| `app/converters/ai_*.py` | ~2 600 | модели ONNX (реестр/сессии/скачивание), bg, scan, upscale, ГОСТ-лицо |
| `app/ui/main_window.py` | 601 | безрамочное окно, Mica, таблица фабрик страниц, «Что нового»/FAT-предупреждение при старте |
| `app/ui/theme.py` | 1 053 | палитра + `build_stylesheet` (870 строк одной функцией) |
| `app/ui/widgets.py` | 858 | самописные контролы + PIL↔Qt хелперы + `start_worker_thread` |
| `app/ui/result_actions.py` | 66 | общие действия с результатом: «Сохранить как…» / «Сохранить все в папку» |
| `app/ui/pages/*` | ~8 900 | 8 страниц + переиспользуемые полотна/виджеты |
| `app/ui/pages/print_page.py` | 366 | «Печать»: N-up/буклет, превью-раскладка, печать и сохранение PDF |
| `app/history.py` | 244 | журнал смены (история) + фильтрация/подписи записей |
| `app/disk_checks.py` | 73 | FAT/exFAT-тома (ctypes `GetVolumeInformationW`) для предупреждения о больших файлах |
| `app/print_layout.py` | 169 | раскладка N-up/буклет, imposition PDF на сетку листа |
| `app/whats_new.py` | 45 | список «Что нового» по версиям |
| `app/watcher.py` | 513 | автопапка |
| `app/updater.py` | 898 | обновления |
| `app/ipc.py` | 165 | IPC между экземплярами |

## 4. Контракты, которые нельзя ломать

1. **Страница UI** (`app/ui/pages/*`): `QWidget`; `__init__(self, core, palette, parent)` (History/Help —
   только `palette`); `_build_ui()`; `apply_theme(palette: ThemePalette)`; `shutdown()`;
   сигнал `toast_requested = Signal(str, str)` + профильные (`history_changed`, `models_changed`,
   `count_changed`, `navigate_requested`, `watch_status_changed`, `theme_changed`, `mica_changed`, …).
   Регистрация — `MainWindow._PAGE_FACTORIES` (таблица `page_id → factory`, main_window.py:89–98) +
   `_ensure_page(page_id)`; фабрики связывают сигналы страницы с окном. Ленивость и кэш страниц сохранены.
   Новый раздел = `NavItemSpec` в `NAV_ITEMS`, метод `_create_<page>`, запись в `_PAGE_FACTORIES`
   (+ smoke-список в `desktop_app.py`).
2. **Сервис**: `CopyShiftCore` — единственная точка входа для UI и тестов; поля `queue`, `watch_service`,
   `update_service`; методы возвращают дата-классы из `models.py`.
3. **Потоки**: тяжёлые операции только в `QThread`/`ThreadPoolExecutor`; UI-поток не блокируется;
   старт воркера — `start_worker_thread(owner, worker, terminal_signals, on_thread_finished=…)`
   из `widgets.py` (moveToThread + quit/deleteLater на терминальных сигналах);
   остановка в `shutdown()` — `safe_stop_thread` + `is_thread_running`.
   Действия с результатом — `app/ui/result_actions.py` (`save_file_via_dialog`,
   `save_files_into_folder`), не дублировать QFileDialog в страницах.
4. **Файлы состояния** (формат менять только с миграцией): `%APPDATA%\CopyShift\settings.json`,
   `history.json`, `window_state`, `.bak`-резерв. `HistoryEntry.zip_url`, `OutputArtifact.download_url`
   сериализуются — переименование полей = миграция + `app/history.py:56-85`.
5. **Синхронизация версии**: `app/meta.py` ← источник; `scripts/bump_version.py --check` встроен в
   `CopyShift.spec` и CI; версия также в `installer/*.iss`, `pyproject.toml`, `uv.lock`.
6. **Сборка**: `CopyShift.spec` (PyInstaller, в spec-файле `hiddenimports`/`excludes`), `scripts/build.ps1`.

## 5. Внешние зависимости и окружение

- Office: Word/Excel/PowerPoint через COM (`win32com`), выделенный STA-хост, `office_com_batch_session()`;
  fallback на LibreOffice; `capabilities.py` определяет доступность.
- ONNX Runtime CPU, модели в `models/` (9 шт., реестр `ai_models.py`), скачивание с allowlist URL + checksum.
- Тесты — скрипты `python tests/test_*.py` (не pytest), требуют
  `QT_QPA_PLATFORM=offscreen`, `PYTHONPATH=.`, **`PYTHONUTF8=1`** (иначе cp1251-консоль падает на «×»).
  Для CI и локальных прогонов они обёрнуты в pytest через `tests/test_runner_bridge.py`
  (`pytest -m "not slow"` — только быстрый audit-набор); ruff-гейт задан в `pyproject.toml`,
  dev-зависимости — в `requirements-dev.txt`.
- **Покрытие и типы:** `coverage` (секции `[tool.coverage]` в `pyproject.toml`). Мост запускает
  скриптовые наборы под `coverage run --parallel-mode`, если выставлено `COPYSHIFT_COVERAGE=1`;
  в CI после `pytest` идут `coverage combine / report / xml`. Pyright — информационный шаг
  (`continue-on-error: true`, `[tool.pyright]`), не является гейтом.

## 6. Карта рисков (горячие точки)

| Точка | Почему риск |
|---|---|
| `router.run_batch_job` → `_BatchContext` | merged/parallel-ветки, stage-каталоги, ZIP, отмена, `release_pdf_memory` — состояние в классе, но весь конвейер в одном файле |
| `services.CopyShiftCore.run_conversion` + AI-батчи | run_conversion — тонкая обёртка (~23 строки) над `router.run_batch_job`; риск сместился в AI-батчи (4 ветки с `on_before_finish`/history) |
| `app/print_layout.py` | порядок страниц буклета и размеры листа: ошибка = неверная печать; покрыто `tests/test_print_layout.py` |
| `config.py` (фасад) | реэкспортирует `paths/formats/settings_store/presets`; `settings_store` резолвит `_SETTINGS_FILE` через `app.config` — тесты изолируют настройки заменой `app.config._SETTINGS_FILE`/`_CURRENT_OUTPUT_DIR` |
| `theme.build_stylesheet` (870 стр.) | единая строка CSS; правка цвета — регрессия по всем страницам (тест на токены есть) |
| `documents.py` Office COM | 20 `except Exception`, COM-таймауты, зомби-процессы |
| Дублирование действий с результатом (3 страницы) и QThread-обвязки (9 мест) | правка «в одном месте» → рассинхрон поведения |

## 7. Проверка перед/после рефакторинга

```powershell
$env:QT_QPA_PLATFORM='offscreen'; $env:PYTHONPATH='.'; $env:PYTHONUTF8='1'
.\.venv\Scripts\ruff.exe check app tests scripts desktop_app.py   # линтер (E9/F/I), ~1 c
.\.venv\Scripts\python.exe -m pytest -m "not slow"                # audit-набор через pytest, ~1 мин
.\.venv\Scripts\python.exe -m pytest                              # все 3 набора, минуты
.\.venv\Scripts\python.exe desktop_app.py --smoke-test        # ~2 c, JSON-отчёт окружения
.\.venv\Scripts\python.exe tests\test_audit_regressions.py    # 21 тест, «ALL AUDIT REGRESSION TESTS PASSED»
.\.venv\Scripts\python.exe tests\test_conversions.py          # реальные конвертации (Word COM, минуты)
.\.venv\Scripts\python.exe tests\test_ai_studio.py            # ONNX-пайплайны (минуты)
.\.venv\Scripts\python.exe scripts\bump_version.py --check    # синхронность версии
```

Покрытие (локально):

```powershell
$env:COPYSHIFT_COVERAGE='1'; .\.venv\Scripts\python.exe -m pytest -q   # pytest + coverage скриптовых наборов
.\.venv\Scripts\python.exe -m coverage combine
.\.venv\Scripts\python.exe -m coverage report --skip-covered
```

Правило: рефакторинг без изменения поведения → тесты зелёные **до и после**; изменение поведения →
сначала тест/регрессия, потом правка.

## 8. Протокол работы агента

1. Правка локальная: читать только затронутые файлы **и их потребителей/контракты** (grep по имени символа).
2. Не трогать формат `settings.json`/`history.json` без миграции.
3. Соблюдать направление зависимостей (раздел 2), не добавлять Qt в `converters/`, `services/`.
4. Каждое изменение — с прогоном smoke + затронутого набора тестов.
5. Крупные структурные шаги — отдельными коммитами, чтобы `git stash`/revert был безопасным.

## 9. Изменения v2.3.7 (поведение и контракты)

- **Постраничный прогресс:** `JobStatus` получил `current_file/page_done/page_total`; `pdf_to_images`,
  `convert_pdf_file`, `convert_document_file`, `convert_single_file` принимают `on_page(done, total)`;
  router обновляет `JobStatus` под `job_lock` и эмитит снапшот не чаще 4 раз в секунду; полоска
  считается долей готовых страниц. Контракт: `on_page` вызывается ровно `total` раз по возрастанию.
- **Параллельный рендер страниц:** `pdf_tools._render_pages` рендерит/кодирует страницы в потоках
  (до 8, по умолчанию `cpu//2`), `_PAGE_SLOTS` ограничивает число одновременных битмапов A4@300 DPI.
  PNG без `optimize=True` (в 3–4 раза быстрее при том же размере).
- **Карточка истории и результата:** показывают/открывают/сохраняют **все** артефакты
  (`_get_last_artifacts`, `_entry_files`), а не первый файл; сохранение нескольких — выбор папки.
- **Office COM teardown** всегда подтверждает stop-event (`try/finally` вокруг закрытия приложений),
  `CoUninitialize` не валит поток; `release_batch` ждёт максимум 4 с вместо 8 с.
- **ZIP-выдача:** уже сжатые форматы (jpg/png/webp/heic/zip/mp4…) кладутся в архив `ZIP_STORED`,
  PDF/DOCX/TXT — `ZIP_DEFLATED` (быстрее без потери размера).
- **Тесты:** `tests/test_conversions.py` — Test 5d (callback прогресса напрямую и через router),
  Test 5e (RSS стабилен на 6 повторах PDF→PNG), Test 5c (DOCX→JPG по страницам), Test 23 (карточка
  показывает все страницы).

## 10. Изменения v2.3.8

- **Параллельный ингест партий:** `CopyShiftCore.ingest_paths` пробует файлы (stat, размеры, превью,
  число страниц PDF) в пуле потоков (`ingest_probe_workers`: до 8, `cpu`-зависимо), но очередь
  сохраняет порядок перетаскивания/выбора — результаты собираются в порядке отправки.
  Замер: 120 файлов (80 JPG + 20 PDF + 20 PNG) — 1124 мс последовательно → **360 мс** (×3.1),
  порядок и 120/120 превью сохранены; Test 15b в `tests/test_conversions.py`.

## 11. Рефакторинг без изменения поведения (2.3.8)

- **Разгрузка `config.py`:** пути → `app/paths.py`, файл настроек → `app/settings_store.py`
  (путь резолвится через `import app.config` на каждый вызов — тестовая изоляция сохранена),
  пресеты → `app/presets.py`, форматы/матрица конвертаций → `app/formats.py`; `config.py` — фасад
  с реэкспортом (per-file ignore `F401`). Публичные имена и формы `_CURRENT_OUTPUT_DIR`/`OUTPUT_DIR`
  не изменились.
- **QThread-обвязка:** вместо 5 одинаковых копий `QThread`+`moveToThread`+`quit`/`deleteLater`
  (convert_page ×2, ai_studio, id_photo ×4) используется `start_worker_thread()` из `widgets.py`.
- **Действия с результатом:** «Сохранить как…»/«Сохранить все в папку» в convert/history/AI/IDPhoto
  переведены на `app/ui/result_actions.py`; поведение (диалоги, тосты, копии) прежнее.

## 12. Быстрые JPEG-превью (draft-декодирование)

- `load_image(src, dpi=…, *, max_side=…)`: для JPEG перед `load()` вызывается Pillow `draft()`
  с размером кадра, ужатым до `max_side` по длинной стороне, — libjpeg декодирует DCT-коэффициенты
  сразу с масштабом 1/2, 1/4 или 1/8, не распаковывая выброшенные пиксели. EXIF-поворот
  применяется после draft, поэтому ориентация не теряется. Не-JPEG форматы не затрагиваются.
- Точки применения: `create_image_thumbnail` (превью в очереди при добавлении файлов),
  `NativePreviewDialog` (крупный предпросмотр, cap 2400 px), `_render_result_preview_pixmap`
  (превью результата в AI Studio, 1600 px), `_make_thumb_pixmap` (мини-чипы 44 px — раньше
  там был ручной draft, теперь общий путь).
- Замер на 6000×4000 JPEG (24 МП): превью очереди 240 px — ~100 мс → **~26 мс** (×3.9),
  предпросмотр 2400 px — 84 мс → **42 мс** (×2.0), 1600 px — ×2.0; средняя |Δ| пикселей
  относительно полного декода — 0.32/255 (JPEG-масштабирование визуально неотличимо).
  Декодировано 24 → 6 МП (предпросмотр) и 24 → 0.4 МП (чип/превью очереди).
- Тест: Test 5f в `tests/test_conversions.py` (качество относительно эталона < 6/255,
  уменьшение растра, сохранение EXIF-ориентации).

## 13. Изменения v2.4.0

- **Навигация и информационные экраны:** раздел «Скоро» (`upcoming_page.py`, `UPCOMING_MODULES`) удалён;
  `nav` показывает только рабочие разделы. При первом запуске новой версии — диалог «Что нового»
  (`app/whats_new.py` → `WhatsNewDialog`), факт показа хранится в `settings.json` (`last_seen_version`).
  При старте — предупреждение, если выходная папка лежит на FAT/exFAT (`app/disk_checks.py`,
  `volume_filesystem` через ctypes), с чекбоксом «больше не показывать» (`fat_warning_dismissed`).
- **История:** фильтры над списком — поиск по имени источника с debounce 300 мс, формат, период
  (последние 24 ч / 7 / 30 дней), источник (все/файлы/папка); счётчик «Показано X из Y», пустые
  состояния и сброс. Логика — `history.filter_history_entries` / `history_entry_format` (UI без логики).
- **Размер результата:** `ConversionOptions.target_kb` (0…20480 КБ, 0 = без лимита); UI-селектор
  200/500/1000/2000 КБ только для JPG/WebP. `images.save_with_target_size` — бинарный поиск качества
  (35…min(95,quality)) с уменьшением растра, если даже q35 не влезает; применяется в `convert_image_file`
  и в `pdf_tools._save_rendered_page` для PDF→JPG/WebP.
- **Превью из очереди:** двойной клик по файлу в очереди открывает `NativePreviewDialog` (независимо
  от текущего режима конвертации).
- **Office COM:** при отключении RPC (`0x800706BA` и др.) хост перезапускается один раз
  (`_office_convert_with_recovery`), затем fallback на LibreOffice; ошибка содержит HRESULT и подсказку.
- **ИИ-модели:** `ai_models.missing_model_message` — понятное имя, путь и URL загрузки; AI Studio
  показывает баннер «ИИ-модели не установлены» с кнопкой папки; `get_onnx_session` падает с этим
  текстом до импорта `onnxruntime`.
- **Печать:** новый раздел «Печать» (`print_layouts`) — N-up (1/2/4/6/9), буклет (2…12 страниц на
  лист, дуплекс-порядок), A4/A3/A5, ориентация, поля/зазор/рамки; превью раскладки; печать через
  `QPrintDialog` и «Сохранить PDF». Раскладка — `app/print_layout.py` (`LayoutSpec`, `plan_sheets`,
  `impose_pdf`), без Qt.
- **Артефакты:** `download_url`/`preview_url`/`zip_url` — относительные имена внутри `output_dir`
  (удалён `_encode_url_path`).
- **PNG-кодирование:** `optimize=False` также в `ai_bg`/`ai_scan`/`ai_upscale` (самое дорогое —
  `ai_upscale`).

## 14. CI и покрытие (v2.4.0)

`ci.yml`: Python 3.14 (кэш pip) → `requirements-dev.txt` → `bump_version.py --check` + `compileall`
→ `fetch_models.py` → `ruff check` → `pytest -q` (скриптовые наборы мост запускает под
`coverage run --parallel-mode`, т.к. `COPYSHIFT_COVERAGE=1`) + `desktop_app.py --smoke-test`
→ `coverage combine/report/xml` → pyright (informational, `continue-on-error`).
Внешний `coverage run -m pytest` не используется: вложенный coverage ломает subprocess-мост
(`tests/test_runner_bridge.py:82`, child exit ≠ 0). Окружение CI: `PYTHONUTF8=1`, `PYTHONPATH=.`,
`QT_QPA_PLATFORM=offscreen`, `PYTHONWARNINGS=default::DeprecationWarning:app`.

## 15. Рефакторинги 2.4.0 (без изменения поведения)

- **`router.run_batch_job` → `_BatchContext`:** публичная функция стала тонким оркестратором
  (~20 строк) над классом состояния одного вызова; вынесены `_prep_part`, `_run_mode_a`,
  `_run_mode_b`, `_run_item`, `_claim_unique_out_path`, `_on_page_progress`, `_zip_results`,
  `_remove_empty_output_dir`. Сигнатура, имена файлов, порядок результатов, статусы, progress-события,
  COM-сессия и ZIP-настройки не менялись (дифференциальная проверка старый/новый код на 6 сценариях).
Важно: режимная логика (merged/parallel) исторически живёт в router, а не в services/.
- **`services.CopyShiftCore.run_conversion`:** оркестрация вынесена в `_new_conversion_job`,
  `_build_batch_inputs`, `_make_history_recorder`; сам метод — обёртка над `router.run_batch_job`.
  Очередь, статусы, `cancel_event`, progress-reporter, сигнатуры не изменились.
- **`MainWindow`:** ленивая регистрация страниц через `_PAGE_FACTORIES` и 8 методов `_create_*`
  (convert, id_photo, ai_tools, watch, history, print_layouts, help, settings); `_ensure_page` — кэш +
  фабрика + `apply_theme`; неизвестный `page_id` → `None` (без fallback-страницы).
- **Контрольная точка:** после рефакторингов полный `pytest` (все наборы) + `smoke` + `ruff` зелёные;
  поведение подтверждено сравнением сериализованных `JobStatus` до/после.

## 16. Исправления 2.4.1 (апдейтер)

- **Отмена загрузки:** `GitHubUpdaterService.cancel_download()` выставляет `_cancel_download`,
  петля скачивания поднимает `InterruptedError`; обработчик удаляет `.part`, сбрасывает прогресс и
  возвращает состояние `available` — повтор доступен, карточка не залипает в «Загрузка».
- **Delta внутри мажорной линии:** `should_prefer_delta_update` разрешает `CopyShift_Update_*.exe`
  при `installed and models_complete` и совпадении мажорной версии (`cur[0] == lat[0]`);
  `installer/CopyShift.iss` при `IncludeModels=0` не трогает `models/` (`[InstallDelete]` — только
  `{app}\_internal`), поэтому модели переживают delta-обновление.
- **Один перезапуск:** из `build_setup_install_args` убран `/RESTARTAPPLICATIONS`; перезапуск — только
  `/AUTORESTART=1` + `[Run] --after-update`. Установка полностью тихая: `/VERYSILENT` (вместо
  `/SILENT`) не показывает даже окно прогресса — CopyShift закрывается, обновляется в фоне и
  перезапускается.
- **Preflight прав:** `is_dir_writable()` проверяет запись в папку установки до `Popen`; при отказе —
  понятная ошибка вместо молчаливого провала тихой установки Inno.
- **Тесты:** `tests/test_conversions.py` (Test 20: аргументы установки, preflight, cancel на idle) и
  `tests/test_audit_regressions.py` (политика delta: внутри мажора / кросс-мажор / неполные модели).
