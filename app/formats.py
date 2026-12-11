"""Input extension sets, target-format matrix and display labels.

Pure data plus extension/category helpers — importing it has no side effects.
"""
from __future__ import annotations

from pathlib import Path
from typing import Dict, List, Set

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
