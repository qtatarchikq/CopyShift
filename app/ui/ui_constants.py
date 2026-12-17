"""Shared UI constants — one source for values duplicated across app/ui modules.

Every value is byte-identical to the literal it replaces; extracting them must
never change user-visible strings, widget sizes, or stylesheet output.
"""
from __future__ import annotations

# Fluent Blue — default accent color of custom widgets and SVG icons.
ACCENT_BLUE = "#0067C0"

# Suffix of every file dialog filter that offers "all files".
ALL_FILES_FILTER = "Все файлы (*.*)"

# Toast prefixes.
TOAST_DONE = "Готово: "
TOAST_SAVED = "Сохранено: "

# Identical button labels shared by result cards across pages.
BTN_OPEN_FOLDER = "Открыть папку"
BTN_PREVIEW = "Просмотр"
