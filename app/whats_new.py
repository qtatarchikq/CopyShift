"""Release highlights for the «Что нового» dialog.

Keep the entries in sync with `CHANGELOG.md`: one short title plus one line of
description per bullet, ordered by importance. `get_whats_new` does an exact
version lookup so a dialog is shown only when highlights for that version exist.
"""
from __future__ import annotations

WHATS_NEW: dict[str, list[tuple[str, str]]] = {
    "2.4.0": [
        (
            "Макеты печати",
            "2/4/6/9 страниц на лист, брошюра, печать PDF и сохранение макетов в PDF.",
        ),
        (
            "История: поиск и фильтры",
            "Поиск по названию и пресету, фильтры по статусу, формату и периоду, счётчик результатов.",
        ),
        (
            "Режим «для почты»",
            "Целевой размер файла 200/500/1000/2000 КБ для JPEG и WebP.",
        ),
        (
            "Автовосстановление после сбоя Word",
            "При ошибке 0x800706BA конвертация автоматически переключается на LibreOffice.",
        ),
        (
            "Предупреждение о FAT/exFAT",
            "Папка вывода проверяется заранее — ограничения файловой системы видны до начала работы.",
        ),
        (
            "Диагностика ИИ-моделей",
            "Понятные сообщения, если модель не найдена или не загружается.",
        ),
        (
            "Превью двойным кликом",
            "Двойной клик по элементу очереди открывает превью.",
        ),
        (
            "Чистка интерфейса",
            "Удалена неактивная навигация «Скоро» и остаточные /api/ URL.",
        ),
    ],
}


def get_whats_new(version: str) -> list[tuple[str, str]]:
    """Return release highlights for `version`; unknown versions yield an empty list."""
    return list(WHATS_NEW.get(version, ()))
