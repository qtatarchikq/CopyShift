"""Scenario («Быстрые сценарии») catalog: built-in presets plus user-defined ones.

Built-ins are a data table; custom presets live in settings and are validated,
capped at `MAX_CUSTOM_PRESETS` and written under the same settings lock.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from app.settings_store import (
    _SETTINGS_LOCK,
    MAX_CUSTOM_PRESETS,
    _read_settings_unlocked,
    _write_settings_unlocked,
    load_settings,
)

COPY_CENTER_PRESETS = [
    {
        "id": "passport_a4",
        "name": "Паспорт → 1 лист A4",
        "description": "2 разворота друг под другом на один лист A4 (автоповорот)",
        "icon": "passport",
        "settings": {
            "target_format": "pdf",
            "merge_to_single_pdf": True,
            "sheet_layout": "passport_a4",
            "page_size": "a4_portrait",
            "page_margin_mm": 8,
            "sheet_gap_mm": 10,
            "fit_mode": "contain",
            "auto_rotate_layout": True,
            "repeat_single_on_sheet": False,
            "cut_lines": False,
            "dpi": 300,
            "quality": 92,
            "color_mode": "bw_scan",
            "merged_filename": "Паспорт_A4",
        },
    },
    {
        "id": "four_photos_a4",
        "name": "4 фото на лист A4",
        "description": "Сетка 2×2 на A4 (если 1 фото — размножит на все 4) + линии реза",
        "icon": "grid4",
        "settings": {
            "target_format": "pdf",
            "merge_to_single_pdf": True,
            "sheet_layout": "grid_2x2_a4",
            "page_size": "a4_portrait",
            "page_margin_mm": 6,
            "sheet_gap_mm": 6,
            "fit_mode": "contain",
            "auto_rotate_layout": True,
            "repeat_single_on_sheet": True,
            "cut_lines": True,
            "dpi": 300,
            "quality": 94,
            "color_mode": "original",
            "merged_filename": "Фото_4_на_A4",
        },
    },
    {
        "id": "photos_to_a4_pdf",
        "name": "Фото → A4 PDF",
        "description": "Склеить фото и сканы по 1 на лист в один PDF A4 для печати",
        "icon": "print-pdf",
        "settings": {
            "target_format": "pdf",
            "merge_to_single_pdf": True,
            "sheet_layout": "single",
            "page_size": "a4_auto",
            "page_margin_mm": 6,
            "fit_mode": "contain",
            "cut_lines": False,
            "dpi": 300,
            "quality": 92,
            "color_mode": "original",
            "merged_filename": "Документ_печать",
        },
    },
    {
        "id": "heic_to_jpg",
        "name": "Фото с iPhone → JPG",
        "description": "Перевести фото с iPhone (HEIC) в обычный JPG для печати",
        "icon": "phone-jpg",
        "settings": {
            "target_format": "jpg",
            "merge_to_single_pdf": False,
            "sheet_layout": "single",
            "dpi": 300,
            "quality": 94,
            "color_mode": "original",
            "resize_preset": "original",
        },
    },
    {
        "id": "docs_to_pdf",
        "name": "Документы → PDF",
        "description": "Word, Excel, PowerPoint в PDF без слетевшей вёрстки",
        "icon": "doc-pdf",
        "settings": {
            "target_format": "pdf",
            "merge_to_single_pdf": False,
            "sheet_layout": "single",
            "fit_excel_width": True,
            "color_mode": "original",
            "dpi": 300,
        },
    },
    {
        "id": "bw_laser_print",
        "name": "Ч/Б для печати",
        "description": "Контрастный Ч/Б (отбеливает фон сканов, экономит тонер)",
        "icon": "bw-scan",
        "settings": {
            "target_format": "pdf",
            "merge_to_single_pdf": True,
            "sheet_layout": "single",
            "page_size": "a4_auto",
            "page_margin_mm": 6,
            "color_mode": "bw_scan",
            "cut_lines": False,
            "dpi": 300,
            "quality": 88,
        },
    },
    {
        "id": "compress_gosuslugi",
        "name": "Сжать для Госуслуг",
        "description": "Уменьшить вес PDF/фото для почты и порталов (до минимума)",
        "icon": "compress",
        "settings": {
            "target_format": "pdf",
            "merge_to_single_pdf": False,
            "sheet_layout": "single",
            "pdf_compress": "medium",
            "dpi": 150,
            "quality": 76,
            "color_mode": "original",
        },
    },
    {
        "id": "pdf_to_jpg_300",
        "name": "PDF → Картинки (JPG)",
        "description": "Разложить страницы PDF в чёткие картинки для печати и правки",
        "icon": "pdf-images",
        "settings": {
            "target_format": "jpg",
            "merge_to_single_pdf": False,
            "sheet_layout": "single",
            "dpi": 300,
            "quality": 92,
            "color_mode": "original",
        },
    },
]


def get_custom_presets() -> List[Dict[str, Any]]:
    data = load_settings()
    raw_list = data.get("custom_presets")
    if not isinstance(raw_list, list):
        return []
    cleaned: List[Dict[str, Any]] = []
    for item in raw_list:
        if (
            isinstance(item, dict)
            and isinstance(item.get("id"), str)
            and isinstance(item.get("name"), str)
            and isinstance(item.get("settings"), dict)
        ):
            cleaned.append(
                {
                    "id": item["id"],
                    "name": item["name"],
                    "description": str(item.get("description") or ""),
                    "icon": str(item.get("icon") or "custom"),
                    "is_custom": True,
                    "settings": dict(item["settings"]),
                }
            )
    return cleaned[:MAX_CUSTOM_PRESETS]


def add_custom_preset(preset: Dict[str, Any]) -> Dict[str, Any]:
    with _SETTINGS_LOCK:
        data = _read_settings_unlocked()
        existing = data.get("custom_presets")
        if not isinstance(existing, list):
            existing = []
        clean_name = str(preset.get("name") or "").strip()
        if not clean_name:
            raise ValueError("Введите название сценария.")
        pid = str(preset["id"]).strip()
        existing = [it for it in existing if not (isinstance(it, dict) and it.get("id") == pid)]
        if len(existing) >= MAX_CUSTOM_PRESETS:
            raise ValueError(f"Можно сохранить не более {MAX_CUSTOM_PRESETS} своих сценариев.")
        entry = {
            "id": pid,
            "name": clean_name[:48],
            "description": str(preset.get("description") or "").strip()[:120],
            "icon": str(preset.get("icon") or "custom"),
            "is_custom": True,
            "settings": dict(preset["settings"]),
        }
        existing.append(entry)
        data["custom_presets"] = existing
        try:
            _write_settings_unlocked(data)
        except OSError as exc:
            raise ValueError(f"Не удалось сохранить сценарий на диск: {exc}") from exc
        return dict(entry)


def delete_custom_preset(preset_id: str) -> bool:
    with _SETTINGS_LOCK:
        data = _read_settings_unlocked()
        existing = data.get("custom_presets")
        if not isinstance(existing, list):
            return False
        kept = [item for item in existing if isinstance(item, dict) and item.get("id") != preset_id]
        if len(kept) == len(existing):
            return False
        data["custom_presets"] = kept
        try:
            _write_settings_unlocked(data)
        except OSError:
            return False
        return True


def get_all_presets() -> List[Dict[str, Any]]:
    builtins = [{**p, "is_custom": False} for p in COPY_CENTER_PRESETS]
    return builtins + get_custom_presets()


def find_preset_by_id(preset_id: str) -> Optional[Dict[str, Any]]:
    for p in get_all_presets():
        if p["id"] == preset_id:
            return p
    return None
