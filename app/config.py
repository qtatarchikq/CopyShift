from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

IS_FROZEN = bool(getattr(sys, "frozen", False))
BUNDLE_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
APP_DIR = Path(sys.executable).resolve().parent if IS_FROZEN else Path(__file__).resolve().parent.parent

ASSETS_DIR = (BUNDLE_DIR / "assets") if IS_FROZEN else (APP_DIR / "assets")

if IS_FROZEN:
    # Isolate temp workspace per process PID so simultaneous instances never clash
    WORK_DIR = Path(tempfile.gettempdir()) / f"CopyShift_tmp_{os.getpid()}"
else:
    WORK_DIR = APP_DIR / "workspace_tmp"

_SETTINGS_DIR = Path(os.environ.get("APPDATA") or Path.home()) / "CopyShift"
_SETTINGS_FILE = _SETTINGS_DIR / "settings.json"
_SETTINGS_LOCK = threading.Lock()
MAX_CUSTOM_PRESETS = 20

DEFAULT_WATCH_CONFIG: Dict[str, Any] = {
    "enabled": False,
    "watch_dir": "",
    "preset_id": "photos_to_a4_pdf",
    "preset_name": "Фото → A4 PDF",
    "options": {},
    "auto_start": False,
    "recursive": False,
}

DEFAULT_ID_PRINT_CONFIG: Dict[str, Any] = {
    "sheet_size": "4x6",
    "scale_x": 1.0,
    "scale_y": 1.0,
    "control_ruler": False,
    "auto_fit_on_load": True,
}


def _read_settings_unlocked() -> Dict[str, Any]:
    bak_file = _SETTINGS_FILE.with_name(f"{_SETTINGS_FILE.name}.bak")
    for idx, candidate in enumerate((_SETTINGS_FILE, bak_file)):
        try:
            if candidate.is_file():
                raw = json.loads(candidate.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    if idx == 1:
                        # Primary settings.json was corrupted — restore from .bak silently
                        try:
                            shutil.copy2(bak_file, _SETTINGS_FILE)
                        except OSError:
                            pass
                    return raw
        except Exception:
            continue
    return {}


def _write_settings_unlocked(data: Dict[str, Any]) -> None:
    _SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
    if _SETTINGS_FILE.is_file():
        try:
            if _SETTINGS_FILE.stat().st_size > 0:
                bak_file = _SETTINGS_FILE.with_name(f"{_SETTINGS_FILE.name}.bak")
                shutil.copy2(_SETTINGS_FILE, bak_file)
        except OSError:
            pass
    tmp_path = _SETTINGS_FILE.with_name(f"{_SETTINGS_FILE.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        tmp_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp_path, _SETTINGS_FILE)
    finally:
        tmp_path.unlink(missing_ok=True)


def load_settings() -> Dict[str, Any]:
    with _SETTINGS_LOCK:
        return dict(_read_settings_unlocked())


def update_settings(patch: Dict[str, Any]) -> Dict[str, Any]:
    with _SETTINGS_LOCK:
        data = _read_settings_unlocked()
        data.update(patch)
        try:
            _write_settings_unlocked(data)
        except OSError:
            pass
        return dict(data)


def _default_output_dir() -> Path:
    if IS_FROZEN:
        app_str = str(APP_DIR).lower()
        # Installed under AppData\Local\Programs or Program Files -> visible Documents\CopyShift folder
        if "appdata" in app_str or "program files" in app_str:
            docs = Path.home() / "Documents" / "CopyShift"
            try:
                docs.mkdir(parents=True, exist_ok=True)
                return docs
            except OSError:
                pass
    preferred = APP_DIR / ("CopyShift_Output" if IS_FROZEN else "output")
    try:
        preferred.mkdir(parents=True, exist_ok=True)
        probe = preferred / ".write_test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
        return preferred
    except OSError:
        fallback = Path.home() / "Documents" / "CopyShift"
        try:
            fallback.mkdir(parents=True, exist_ok=True)
            return fallback
        except OSError:
            tmp_fallback = Path(tempfile.gettempdir()) / "CopyShift_Output"
            try:
                tmp_fallback.mkdir(parents=True, exist_ok=True)
            except OSError:
                pass
            return tmp_fallback


def _load_saved_output_dir() -> Path:
    try:
        data = load_settings()
        raw = data.get("output_dir")
        if raw:
            p = Path(raw)
            p.mkdir(parents=True, exist_ok=True)
            return p
    except Exception:
        pass
    return _default_output_dir()


_CURRENT_OUTPUT_DIR: Path = _load_saved_output_dir()
OUTPUT_DIR = _CURRENT_OUTPUT_DIR


def get_output_dir() -> Path:
    global _CURRENT_OUTPUT_DIR, OUTPUT_DIR
    try:
        _CURRENT_OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        return _CURRENT_OUTPUT_DIR
    except OSError:
        fallback = _default_output_dir()
        _CURRENT_OUTPUT_DIR = fallback
        OUTPUT_DIR = fallback
        return fallback


def set_output_dir(new_path: str | Path) -> Path:
    global _CURRENT_OUTPUT_DIR, OUTPUT_DIR
    resolved = Path(new_path).expanduser().resolve()
    resolved.mkdir(parents=True, exist_ok=True)
    probe = resolved / f".copyshift_write_probe_{os.getpid()}.tmp"
    try:
        probe.write_text("ok", encoding="utf-8")
    finally:
        probe.unlink(missing_ok=True)
    _CURRENT_OUTPUT_DIR = resolved
    OUTPUT_DIR = resolved
    update_settings({"output_dir": str(resolved)})
    return resolved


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


def get_watch_config() -> Dict[str, Any]:
    data = load_settings()
    raw = data.get("watch_folder")
    merged = dict(DEFAULT_WATCH_CONFIG)
    if isinstance(raw, dict):
        for key in DEFAULT_WATCH_CONFIG:
            if key in raw:
                merged[key] = raw[key]
    return merged


def save_watch_config(cfg: Dict[str, Any]) -> Dict[str, Any]:
    merged = dict(DEFAULT_WATCH_CONFIG)
    for key in DEFAULT_WATCH_CONFIG:
        if key in cfg:
            merged[key] = cfg[key]
    update_settings({"watch_folder": merged})
    return merged


def get_update_prefs() -> Dict[str, Any]:
    data = load_settings()
    raw = data.get("updates")
    prefs = {"check_on_start": True}
    if isinstance(raw, dict) and "check_on_start" in raw:
        prefs["check_on_start"] = bool(raw["check_on_start"])
    return prefs


def save_update_prefs(check_on_start: bool) -> Dict[str, Any]:
    prefs = {"check_on_start": bool(check_on_start)}
    update_settings({"updates": prefs})
    return prefs


def get_theme() -> str:
    data = load_settings()
    raw = str(data.get("theme") or "light").strip().lower()
    return raw if raw in ("system", "light", "dark") else "light"


def set_theme(theme: str) -> str:
    raw = str(theme).strip().lower()
    cleaned = raw if raw in ("system", "light", "dark") else "light"
    update_settings({"theme": cleaned})
    return cleaned


def get_mica_enabled() -> bool:
    data = load_settings()
    if "mica_enabled" in data:
        return bool(data["mica_enabled"])
    return True


def set_mica_enabled(enabled: bool) -> bool:
    val = bool(enabled)
    update_settings({"mica_enabled": val})
    return val


def get_id_print_config() -> Dict[str, Any]:
    data = load_settings()
    raw = data.get("id_print_calibration")
    merged = dict(DEFAULT_ID_PRINT_CONFIG)
    if isinstance(raw, dict):
        sh = str(raw.get("sheet_size") or "").strip().lower()
        if sh in ("4x6", "10x15", "13x18", "a4"):
            merged["sheet_size"] = sh
        for axis in ("scale_x", "scale_y"):
            if axis in raw:
                try:
                    v = float(raw[axis])
                    merged[axis] = max(0.88, min(1.12, round(v, 5)))
                except (TypeError, ValueError):
                    pass
        if "control_ruler" in raw:
            merged["control_ruler"] = bool(raw["control_ruler"])
        if "auto_fit_on_load" in raw:
            merged["auto_fit_on_load"] = bool(raw["auto_fit_on_load"])
    return merged


def save_id_print_config(patch: Dict[str, Any]) -> Dict[str, Any]:
    cur = get_id_print_config()
    if "sheet_size" in patch:
        sh = str(patch["sheet_size"] or "").strip().lower()
        if sh in ("4x6", "10x15", "13x18", "a4"):
            cur["sheet_size"] = sh
    for axis in ("scale_x", "scale_y"):
        if axis in patch:
            try:
                v = float(patch[axis])
                cur[axis] = max(0.88, min(1.12, round(v, 5)))
            except (TypeError, ValueError):
                pass
    if "control_ruler" in patch:
        cur["control_ruler"] = bool(patch["control_ruler"])
    if "auto_fit_on_load" in patch:
        cur["auto_fit_on_load"] = bool(patch["auto_fit_on_load"])
    update_settings({"id_print_calibration": cur})
    return cur


def get_ai_perf_mode() -> str:
    data = load_settings()
    raw = str(data.get("ai_perf_mode") or "auto").strip().lower()
    return raw if raw in ("eco", "auto", "max") else "auto"


def set_ai_perf_mode(mode: str) -> str:
    raw = str(mode or "auto").strip().lower()
    cleaned = raw if raw in ("eco", "auto", "max") else "auto"
    update_settings({"ai_perf_mode": cleaned})
    return cleaned


def get_window_state() -> Dict[str, Any]:
    data = load_settings()
    raw = data.get("window_state")
    if not isinstance(raw, dict):
        return {}
    out: Dict[str, Any] = {}
    for k in ("x", "y", "width", "height"):
        if k in raw:
            try:
                out[k] = int(raw[k])
            except (TypeError, ValueError):
                pass
    if "maximized" in raw:
        out["maximized"] = bool(raw["maximized"])
    if "sidebar_compact" in raw and raw["sidebar_compact"] is not None:
        out["sidebar_compact"] = bool(raw["sidebar_compact"])
    return out


def save_window_state(state: Dict[str, Any]) -> Dict[str, Any]:
    clean: Dict[str, Any] = {}
    for k in ("x", "y", "width", "height"):
        if k in state and state[k] is not None:
            try:
                clean[k] = int(state[k])
            except (TypeError, ValueError):
                pass
    if "maximized" in state:
        clean["maximized"] = bool(state["maximized"])
    if "sidebar_compact" in state and state["sidebar_compact"] is not None:
        clean["sidebar_compact"] = bool(state["sidebar_compact"])
    update_settings({"window_state": clean})
    return clean


for _d in (WORK_DIR, _CURRENT_OUTPUT_DIR):
    try:
        _d.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass

IMAGE_INPUTS: Set[str] = {
    "jpg", "jpeg", "png", "webp", "heic", "heif", "avif",
    "bmp", "tif", "tiff", "gif", "ico", "svg",
}

PDF_INPUTS: Set[str] = {"pdf"}

WORD_INPUTS: Set[str] = {"docx", "doc", "rtf", "odt"}
EXCEL_INPUTS: Set[str] = {"xlsx", "xls", "csv"}
POWERPOINT_INPUTS: Set[str] = {"pptx", "ppt"}
TEXT_INPUTS: Set[str] = {"txt", "md", "html", "htm"}

DOC_INPUTS: Set[str] = WORD_INPUTS | EXCEL_INPUTS | POWERPOINT_INPUTS | TEXT_INPUTS
ALL_INPUTS: Set[str] = IMAGE_INPUTS | PDF_INPUTS | DOC_INPUTS

# Target output formats by input category
OUTPUT_MATRIX: Dict[str, List[str]] = {
    "image": ["jpg", "png", "pdf", "webp", "tiff", "bmp", "ico", "avif"],
    "pdf": ["jpg", "png", "pdf", "docx", "tiff", "webp", "txt"],
    "word": ["pdf", "jpg", "png", "docx", "html", "txt"],
    "excel": ["pdf", "xlsx", "csv", "jpg", "png", "html"],
    "powerpoint": ["pdf", "jpg", "png"],
    "text": ["pdf", "docx", "html", "txt", "jpg", "png"],
}

FORMAT_LABELS: Dict[str, str] = {
    "jpg": "JPG (Фото)",
    "png": "PNG (Без потерь)",
    "pdf": "PDF (Документ)",
    "webp": "WebP (Веб)",
    "tiff": "TIFF (Полиграфия)",
    "bmp": "BMP",
    "ico": "ICO (Иконка)",
    "avif": "AVIF (Сжатый)",
    "docx": "DOCX (Word)",
    "xlsx": "XLSX (Excel)",
    "csv": "CSV (Таблица)",
    "html": "HTML",
    "txt": "TXT (Текст)",
}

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
        "description": "Склеить фото/сканы по 1 на лист в один PDF A4 (300 DPI)",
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
        "name": "iPhone HEIC → JPG",
        "description": "Быстро перевести фото с телефона в стандартный JPG",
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
        "name": "PDF → JPG 300 DPI",
        "description": "Разложить страницы PDF в чёткие картинки для печати/редакции",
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


def get_extension(filename: str) -> str:
    return Path(filename).suffix.lower().lstrip(".")


def get_category(ext: str) -> str:
    ext = ext.lower().lstrip(".")
    if ext in IMAGE_INPUTS:
        return "image"
    if ext in PDF_INPUTS:
        return "pdf"
    if ext in WORD_INPUTS:
        return "word"
    if ext in EXCEL_INPUTS:
        return "excel"
    if ext in POWERPOINT_INPUTS:
        return "powerpoint"
    if ext in TEXT_INPUTS:
        return "text"
    return "unknown"


def get_allowed_targets(ext: str) -> List[str]:
    cat = get_category(ext)
    return OUTPUT_MATRIX.get(cat, [])
