"""DeepSeek Cloud API client for CopyShift (DeepSeek-V4.1-Flash, V4-Pro, Standalone OCR API, DPAPI key storage).

Zero external HTTP dependencies (stdlib urllib.request + Windows DPAPI via ctypes):
- Models (current API as of 2026-12-14):
  * ``deepseek-flash`` (DeepSeek-V4.1-Flash-1214) — multimodal (text + Vision), 1M context, thinking/non-thinking
  * ``deepseek-v4-pro`` (DeepSeek-V4-Pro-0813) — text-only max quality, 1M context
- Standalone OCR API: ``POST https://api.deepseek.com/v1/tools/ocr`` (PDF/Office/images up to 100 MB, stateless)
- Balance check: ``GET https://api.deepseek.com/user/balance``
"""
from __future__ import annotations

import base64
import ctypes
import io
import json
import mimetypes
import os
import re
import shutil
import threading
import time
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple, cast

from PIL import Image

from app.config import get_output_dir
from app.converters.images import flatten_to_rgb, load_image
from app.converters.router import sanitize_filename
from app.history import record_job_history
from app.logging_setup import get_logger
from app.meta import APP_NAME, APP_VERSION
from app.models import FileConversionResult, HistoryEntry, JobStatus, OutputArtifact

_LOG = get_logger("deepseek")

DEEPSEEK_API_BASE = "https://api.deepseek.com"
DEFAULT_DEEPSEEK_MODEL = "deepseek-flash"

_JSON_MIME = "application/json"
DEFAULT_API_TIMEOUT_SECONDS = 120.0
_BALANCE_TIMEOUT_SECONDS = 12.0
_OCR_PURPOSE_RICH = "rich_layout_recognition"
_OCR_PURPOSE_TEXT = "text_recognition"
_OCR_MAX_FILE_BYTES = 100 * 1024 * 1024
_VISION_MAX_IMAGE_SIDE = 2048
_MIN_CHAT_MAX_TOKENS = 256

DEEPSEEK_MODELS: Dict[str, Dict[str, Any]] = {
    "deepseek-flash": {
        "id": "deepseek-flash",
        "display_name": "DeepSeek V4.1 Flash",
        "short_label": "Flash (Фото + Текст)",
        "vision": True,
        "context_tokens": 1_048_576,
        "price_hint": "$0.15 / $0.60 за 1M (непик)",
        "description": "Быстрая мультимодальная модель: понимает фото, таблицы, сканы и документы до 1M токенов.",
    },
    "deepseek-v4-pro": {
        "id": "deepseek-v4-pro",
        "display_name": "DeepSeek V4 Pro",
        "short_label": "V4 Pro (Только текст)",
        "vision": False,
        "context_tokens": 1_048_576,
        "price_hint": "$0.66 / $1.98 за 1M (непик)",
        "description": "Максимальное качество для сложных текстов, договоров и редактуры (без картинок).",
    },
}

DEEPSEEK_TASKS: List[Dict[str, str]] = [
    {
        "id": "ocr_to_word",
        "title": "Фото / PDF → Word",
        "subtitle": "Перепечатать скан или фото документа в редактируемый Word с сохранением таблиц",
        "placeholder": "Доп. пожелания (необязательно), например: «сохрани таблицу и исправь опечатки»",
        "default_format": "docx",
    },
    {
        "id": "compose_doc",
        "title": "Написать заявление",
        "subtitle": "Составить грамотное заявление, резюме, объяснительную или доверенность по паре фраз",
        "placeholder": "Опишите документ, например: «Заявление директору школы №12 от Ивановой М.С., прошу освободить сына Иванова А. от занятий 15 декабря по семейным обстоятельствам»",
        "default_format": "docx",
    },
    {
        "id": "poster_a4",
        "title": "Объявление на A4",
        "subtitle": "Крупная аккуратная табличка или объявление на лист A4 сразу в печать",
        "placeholder": "Текст объявления, например: «Вход со двора. Копицентр СОВА работает с 09:00 до 20:00 без выходных»",
        "default_format": "docx",
    },
    {
        "id": "proofread_doc",
        "title": "Исправить ошибки",
        "subtitle": "Убрать опечатки, расставить запятые и исправить кривые переносы строк",
        "placeholder": "Вставьте текст сюда или приложите файл Word / PDF / TXT. Можно уточнить стиль (официальный, деловой).",
        "default_format": "docx",
    },
    {
        "id": "translate_doc",
        "title": "Перевести документ",
        "subtitle": "Перевод документа или фото с сохранением абзацев и таблиц",
        "placeholder": "Укажите нужный язык (по умолчанию: иностранный → на русский; русский → на английский)",
        "default_format": "docx",
    },
    {
        "id": "extract_table",
        "title": "Таблица → в Excel",
        "subtitle": "Перенести таблицу или реквизиты с фото/скана/PDF в аккуратный Excel или Word",
        "placeholder": "Что перенести, например: «Перенеси таблицу цен в Excel» или «Выпиши все реквизиты и суммы из договора»",
        "default_format": "xlsx",
    },
]

_OCR_SUPPORTED_EXTS = {"pdf", "doc", "docx", "ppt", "pptx", "png", "jpg", "jpeg", "webp", "gif", "bmp", "tif", "tiff"}
_VISION_IMAGE_EXTS = {"png", "jpg", "jpeg", "webp", "gif", "bmp", "tif", "tiff", "heic", "heif"}
_XML_ILLEGAL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_OCR_REF_BOX_RE = re.compile(r"<\|ref\|>.*?<\|/ref\|>\s*<\|box\|>.*?<\|/box\|>\s*", re.DOTALL)
_OCR_ANY_TAG_RE = re.compile(r"<\|/?(?:ref|box|det|page|img)[^|]*\|>")


# =============================================================================
# Windows DPAPI Secret Protection (zero-dependency per-user encryption)
# =============================================================================
class _DATA_BLOB(ctypes.Structure):
    _fields_ = [
        ("cbData", ctypes.c_uint32),
        ("pbData", ctypes.POINTER(ctypes.c_char)),
    ]


_CRYPTPROTECT_UI_FORBIDDEN = 0x1


def protect_secret(plaintext: str) -> str:
    """Encrypt a secret string using Windows DPAPI (per-user, machine-bound)."""
    raw = (plaintext or "").strip()
    if not raw:
        return ""
    data = raw.encode("utf-8")
    if os.name == "nt":
        try:
            crypt32 = ctypes.windll.crypt32
            kernel32 = ctypes.windll.kernel32
            crypt32.CryptProtectData.argtypes = [
                ctypes.POINTER(_DATA_BLOB),
                ctypes.c_wchar_p,
                ctypes.POINTER(_DATA_BLOB),
                ctypes.c_void_p,
                ctypes.c_void_p,
                ctypes.c_uint32,
                ctypes.POINTER(_DATA_BLOB),
            ]
            crypt32.CryptProtectData.restype = ctypes.c_int
            kernel32.LocalFree.argtypes = [ctypes.c_void_p]
            kernel32.LocalFree.restype = ctypes.c_void_p

            buf = ctypes.create_string_buffer(data, len(data))
            in_blob = _DATA_BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
            out_blob = _DATA_BLOB()
            ok = crypt32.CryptProtectData(
                ctypes.byref(in_blob),
                "CopyShift DeepSeek API Key",
                None,
                None,
                None,
                _CRYPTPROTECT_UI_FORBIDDEN,
                ctypes.byref(out_blob),
            )
            if ok and out_blob.cbData > 0 and out_blob.pbData:
                try:
                    enc = ctypes.string_at(out_blob.pbData, out_blob.cbData)
                    return "dpapi:" + base64.b64encode(enc).decode("ascii")
                finally:
                    kernel32.LocalFree(ctypes.cast(out_blob.pbData, ctypes.c_void_p))
        except Exception as exc:
            _LOG.warning("DPAPI CryptProtectData unavailable, using fallback encoding: %s", exc)
    # Non-Windows fallback (or rare restricted environment)
    return "b64:" + base64.b64encode(data).decode("ascii")


def unprotect_secret(stored: str) -> str:
    """Decrypt a secret previously encrypted by `protect_secret()`."""
    token = (stored or "").strip()
    if not token:
        return ""
    if token.startswith("dpapi:"):
        if os.name != "nt":
            return ""
        try:
            enc = base64.b64decode(token[6:].encode("ascii"))
            crypt32 = ctypes.windll.crypt32
            kernel32 = ctypes.windll.kernel32
            crypt32.CryptUnprotectData.argtypes = [
                ctypes.POINTER(_DATA_BLOB),
                ctypes.c_void_p,
                ctypes.POINTER(_DATA_BLOB),
                ctypes.c_void_p,
                ctypes.c_void_p,
                ctypes.c_uint32,
                ctypes.POINTER(_DATA_BLOB),
            ]
            crypt32.CryptUnprotectData.restype = ctypes.c_int
            kernel32.LocalFree.argtypes = [ctypes.c_void_p]
            kernel32.LocalFree.restype = ctypes.c_void_p

            buf = ctypes.create_string_buffer(enc, len(enc))
            in_blob = _DATA_BLOB(len(enc), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
            out_blob = _DATA_BLOB()
            ok = crypt32.CryptUnprotectData(
                ctypes.byref(in_blob),
                None,
                None,
                None,
                None,
                _CRYPTPROTECT_UI_FORBIDDEN,
                ctypes.byref(out_blob),
            )
            if ok and out_blob.cbData > 0 and out_blob.pbData:
                try:
                    raw = ctypes.string_at(out_blob.pbData, out_blob.cbData)
                    return raw.decode("utf-8", errors="ignore").strip()
                finally:
                    kernel32.LocalFree(ctypes.cast(out_blob.pbData, ctypes.c_void_p))
        except Exception as exc:
            _LOG.warning("DPAPI CryptUnprotectData failed: %s", exc)
            return ""
    if token.startswith("b64:"):
        try:
            return base64.b64decode(token[4:].encode("ascii")).decode("utf-8", errors="ignore").strip()
        except Exception:
            return ""
    # Legacy plain string if ever migrated manually
    return token


# =============================================================================
# Local PII Masking / Unmasking (protects client personal data in cloud calls)
# =============================================================================
_PII_PATTERNS: Tuple[Tuple[str, re.Pattern[str]], ...] = (
    ("СНИЛС", re.compile(r"\b\d{3}-\d{3}-\d{3}[\s-]\d{2}\b")),
    ("КАРТА", re.compile(r"\b(?:\d{4}[\s-]){3}\d{4}\b")),
    ("ПАСПОРТ", re.compile(r"\b\d{2}\s?\d{2}\s+\d{6}\b")),
    ("ИНН", re.compile(r"(?i)(ИНН[\s:№-]{1,4})(\d{10,12})\b")),
    ("ТЕЛ", re.compile(r"(?<!\d)(?:\+7|8)[\s(-]{0,2}\d{3}[\s)-]{0,2}\d{3}[\s-]?\d{2}[\s-]?\d{2}(?!\d)")),
    ("EMAIL", re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")),
)


def mask_pii(text: str) -> Tuple[str, Dict[str, str]]:
    """Replace Russian personal identifiers (passport, SNILS, INN, card, phone, email) with placeholders."""
    if not text:
        return text, {}
    mapping: Dict[str, str] = {}
    reverse: Dict[str, str] = {}
    counters: Dict[str, int] = {}
    masked = text

    for label, pattern in _PII_PATTERNS:
        def _repl(match: re.Match[str], lbl: str = label) -> str:
            if match.lastindex and match.lastindex >= 2:
                prefix = match.group(1)
                val = match.group(2)
            else:
                prefix = ""
                val = match.group(0)
            if val in reverse:
                return prefix + reverse[val]
            idx = counters.get(lbl, 0) + 1
            counters[lbl] = idx
            placeholder = f"[{lbl}_{idx}]"
            mapping[placeholder] = val
            reverse[val] = placeholder
            return prefix + placeholder

        masked = pattern.sub(_repl, masked)

    return masked, mapping


def unmask_pii(text: str, mapping: Dict[str, str]) -> str:
    """Restore previously masked PII tokens locally after receiving a cloud response."""
    if not text or not mapping:
        return text
    restored = text
    for placeholder, original in mapping.items():
        restored = restored.replace(placeholder, original)
    return restored


# =============================================================================
# Error Humanization & HTTP Helpers
# =============================================================================
def _humanize_http_error(exc: urllib.error.HTTPError) -> str:
    code = int(getattr(exc, "code", 0) or 0)
    detail = ""
    try:
        raw = exc.read().decode("utf-8", errors="replace")
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            err_obj = parsed.get("error")
            if isinstance(err_obj, dict) and err_obj.get("message"):
                detail = str(err_obj["message"]).strip()
            elif parsed.get("message"):
                detail = str(parsed["message"]).strip()
    except Exception:
        pass

    if code == 401:
        return "Неверный API-ключ DeepSeek — проверьте ключ в Настройках."
    if code == 402:
        return "Недостаточно средств на балансе DeepSeek API — пополните баланс в кабинете DeepSeek."
    if code == 413:
        return "Файл слишком большой для одного запроса DeepSeek API (уменьшите размер или разделите PDF)."
    if code == 422:
        return f"DeepSeek API не смог обработать запрос: {detail or 'некорректные параметры'}."
    if code == 429:
        return "Превышен лимит запросов DeepSeek API — подождите несколько секунд и повторите."
    if code >= 500:
        return f"Сервер DeepSeek временно недоступен (HTTP {code}) — повторите попытку чуть позже."
    return f"Ошибка DeepSeek API (HTTP {code}): {detail or exc.reason}"


def _require_api_key(api_key: Optional[str] = None) -> str:
    key = (api_key or "").strip()
    if not key:
        from app.settings_store import get_deepseek_api_key

        key = get_deepseek_api_key()
    if not key:
        raise ValueError("API-ключ DeepSeek не задан — введите его в разделе «Настройки → Облачный ИИ (DeepSeek API)».")
    return key


def _auth_headers(api_key: str, content_type: Optional[str] = _JSON_MIME) -> Dict[str, str]:
    headers = {
        "Authorization": f"Bearer {api_key}",
        "User-Agent": f"{APP_NAME}/{APP_VERSION}",
        "Accept": _JSON_MIME,
    }
    if content_type:
        headers["Content-Type"] = content_type
    return headers


# =============================================================================
# Balance Endpoint (GET /user/balance)
# =============================================================================
def get_deepseek_balance(api_key: Optional[str] = None, timeout: float = _BALANCE_TIMEOUT_SECONDS) -> Dict[str, Any]:
    """Query `GET https://api.deepseek.com/user/balance` and return parsed balance info."""
    key = _require_api_key(api_key)
    req = urllib.request.Request(
        f"{DEEPSEEK_API_BASE}/user/balance",
        headers=_auth_headers(key, content_type=None),
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as exc:
        raise RuntimeError(_humanize_http_error(exc)) from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise RuntimeError("Нет подключения к DeepSeek API — проверьте интернет.") from exc

    if not isinstance(data, dict):
        raise RuntimeError("Неожиданный ответ от DeepSeek API при проверке баланса.")

    is_avail = bool(data.get("is_available", False))
    raw_infos = data.get("balance_infos")
    infos = raw_infos if isinstance(raw_infos, list) else []
    parts: List[str] = []
    for item in infos:
        if not isinstance(item, dict):
            continue
        cur = str(item.get("currency") or "USD").upper()
        tot = str(item.get("total_balance") or "0")
        sym = "$" if cur == "USD" else ("¥" if cur == "CNY" else f"{cur} ")
        parts.append(f"{sym}{tot}" if sym in ("$", "¥") else f"{tot} {cur}")
    summary = " · ".join(parts) if parts else ("Доступен" if is_avail else "Баланс 0")
    return {
        "is_available": is_avail,
        "balance_infos": infos,
        "summary": summary,
    }


# =============================================================================
# Standalone OCR API (POST /v1/tools/ocr)
# =============================================================================
def clean_ocr_markup(text: str) -> str:
    """Strip DeepSeek OCR `<|ref|>/<|box|>` coordinate tags while preserving headings, text & tables."""
    if not text:
        return ""
    cleaned = _OCR_REF_BOX_RE.sub("", text)
    cleaned = _OCR_ANY_TAG_RE.sub("", cleaned)
    cleaned = _XML_ILLEGAL_RE.sub("", cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip()


def _extract_ocr_pages_from_response(data: Any) -> List[str]:
    """Parse page-by-page recognized text from DeepSeek `/v1/tools/ocr` JSON payload."""
    if isinstance(data, str):
        cleaned = clean_ocr_markup(data)
        return [cleaned] if cleaned else []
    if not isinstance(data, dict):
        return []

    pages: List[str] = []
    raw_pages = data.get("pages")
    if isinstance(raw_pages, list):
        for p in raw_pages:
            if isinstance(p, str):
                pages.append(clean_ocr_markup(p))
            elif isinstance(p, dict):
                txt = (
                    p.get("markdown")
                    or p.get("text")
                    or p.get("content")
                    or p.get("result")
                    or ""
                )
                pages.append(clean_ocr_markup(str(txt)))
        return [p for p in pages if p]

    for key in ("markdown", "text", "content", "result"):
        val = data.get(key)
        if isinstance(val, str) and val.strip():
            return [clean_ocr_markup(val)]
        if isinstance(val, dict):
            nested = _extract_ocr_pages_from_response(val)
            if nested:
                return nested
    return []


def _build_multipart_body(
    fields: Dict[str, str],
    file_field: str,
    filename: str,
    file_bytes: bytes,
    content_type: str,
) -> Tuple[bytes, str]:
    boundary = f"----CopyShiftBoundary{uuid.uuid4().hex}"
    chunks: List[bytes] = []
    for k, v in fields.items():
        chunks.append(
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="{k}"\r\n\r\n'
            f"{v}\r\n".encode("utf-8")
        )
    safe_fname = filename.replace('"', "_").replace("\r", "").replace("\n", "")
    chunks.append(
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="{file_field}"; filename="{safe_fname}"\r\n'
        f"Content-Type: {content_type}\r\n\r\n".encode("utf-8")
    )
    chunks.append(file_bytes)
    chunks.append(f"\r\n--{boundary}--\r\n".encode("utf-8"))
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


def run_deepseek_ocr(
    file_path: Path,
    *,
    purpose: str = _OCR_PURPOSE_RICH,
    api_key: Optional[str] = None,
    cancel_event: Optional[threading.Event] = None,
    timeout: float = DEFAULT_API_TIMEOUT_SECONDS,
) -> List[str]:
    """Recognize text & layout in a PDF, Office document, or image via `POST /v1/tools/ocr`."""
    if cancel_event is not None and cancel_event.is_set():
        raise InterruptedError("Распознавание отменено пользователем.")
    key = _require_api_key(api_key)
    src = Path(file_path)
    if not src.is_file():
        raise FileNotFoundError(f"Файл не найден: {src}")

    ext = src.suffix.lower().lstrip(".")
    upload_name = src.name
    if ext in ("heic", "heif", "svg"):
        # Convert HEIC/SVG to JPEG/PNG in memory so /v1/tools/ocr accepts it cleanly
        raw_im = load_image(src, dpi=220)
        try:
            rgb = flatten_to_rgb(raw_im)
            buf = io.BytesIO()
            try:
                rgb.save(buf, format="JPEG", quality=92, optimize=True)
                file_bytes = buf.getvalue()
            finally:
                buf.close()
                if rgb is not raw_im:
                    rgb.close()
        finally:
            raw_im.close()
        upload_name = f"{src.stem}.jpg"
        mime = "image/jpeg"
    else:
        if ext not in _OCR_SUPPORTED_EXTS:
            raise ValueError(f"Формат .{ext} не поддерживается DeepSeek OCR API.")
        size = src.stat().st_size
        if size > _OCR_MAX_FILE_BYTES:
            raise ValueError("Файл превышает лимит 100 МБ для DeepSeek OCR API.")
        file_bytes = src.read_bytes()
        mime = mimetypes.guess_type(upload_name)[0] or "application/octet-stream"

    valid_purpose = purpose if purpose in (_OCR_PURPOSE_TEXT, _OCR_PURPOSE_RICH) else _OCR_PURPOSE_RICH
    body, ct = _build_multipart_body(
        fields={"purpose": valid_purpose},
        file_field="file",
        filename=upload_name,
        file_bytes=file_bytes,
        content_type=mime,
    )

    if cancel_event is not None and cancel_event.is_set():
        raise InterruptedError("Распознавание отменено пользователем.")

    req = urllib.request.Request(
        f"{DEEPSEEK_API_BASE}/v1/tools/ocr",
        data=body,
        headers=_auth_headers(key, content_type=ct),
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw_resp = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        raise RuntimeError(_humanize_http_error(exc)) from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise RuntimeError("Не удалось подключиться к DeepSeek OCR API — проверьте интернет.") from exc

    if cancel_event is not None and cancel_event.is_set():
        raise InterruptedError("Распознавание отменено пользователем.")

    try:
        parsed = json.loads(raw_resp)
    except ValueError:
        parsed = raw_resp

    pages = _extract_ocr_pages_from_response(parsed)
    if not pages:
        raise RuntimeError("DeepSeek OCR не обнаружил читаемого текста в документе.")
    return pages


# =============================================================================
# Chat Completions with SSE Streaming & Vision (deepseek-flash / deepseek-v4-pro)
# =============================================================================
def _encode_image_for_vision(src_path: Path, max_side: int = _VISION_MAX_IMAGE_SIDE) -> str:
    """Load, EXIF-orient, downscale if needed, and encode an image as a JPEG data URL for deepseek-flash."""
    raw = load_image(src_path, dpi=220, max_side=max_side)
    try:
        rgb = flatten_to_rgb(raw)
        try:
            if max(rgb.size) > max_side:
                if rgb is raw:
                    rgb = rgb.copy()
                rgb.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
            buf = io.BytesIO()
            try:
                rgb.save(buf, format="JPEG", quality=88, optimize=True)
                b64 = base64.b64encode(buf.getvalue()).decode("ascii")
            finally:
                buf.close()
        finally:
            if rgb is not raw:
                rgb.close()
    finally:
        raw.close()
    return f"data:image/jpeg;base64,{b64}"


def deepseek_chat_complete(
    messages: List[Dict[str, Any]],
    *,
    model: str = DEFAULT_DEEPSEEK_MODEL,
    thinking: bool = False,
    reasoning_effort: str = "low",
    temperature: float = 0.2,
    max_tokens: int = 8192,
    api_key: Optional[str] = None,
    on_delta: Optional[Callable[[str], None]] = None,
    cancel_event: Optional[threading.Event] = None,
    timeout: float = DEFAULT_API_TIMEOUT_SECONDS,
) -> Tuple[str, Dict[str, int]]:
    """Call `POST https://api.deepseek.com/chat/completions` with SSE streaming and cancel support."""
    if cancel_event is not None and cancel_event.is_set():
        raise InterruptedError("Запрос отменён пользователем.")
    key = _require_api_key(api_key)
    model_id = model if model in DEEPSEEK_MODELS else DEFAULT_DEEPSEEK_MODEL

    payload: Dict[str, Any] = {
        "model": model_id,
        "messages": messages,
        "stream": True,
        "stream_options": {"include_usage": True},
        "max_tokens": max(_MIN_CHAT_MAX_TOKENS, int(max_tokens)),
        "thinking": {"type": "enabled" if thinking else "disabled"},
    }
    if thinking:
        payload["reasoning_effort"] = reasoning_effort if reasoning_effort in ("low", "high", "max") else "low"
    else:
        payload["temperature"] = float(temperature)

    req = urllib.request.Request(
        f"{DEEPSEEK_API_BASE}/chat/completions",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers=_auth_headers(key, content_type=_JSON_MIME),
        method="POST",
    )

    chunks: List[str] = []
    usage: Dict[str, int] = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}

    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            for raw_line in resp:
                if cancel_event is not None and cancel_event.is_set():
                    raise InterruptedError("Запрос отменён пользователем.")
                line = raw_line.decode("utf-8", errors="replace").strip()
                if not line or not line.startswith("data:"):
                    continue
                data_str = line[5:].strip()
                if data_str == "[DONE]":
                    break
                try:
                    event = json.loads(data_str)
                except ValueError:
                    continue
                if not isinstance(event, dict):
                    continue
                if isinstance(event.get("usage"), dict):
                    for k in ("prompt_tokens", "completion_tokens", "total_tokens"):
                        if event["usage"].get(k) is not None:
                            usage[k] = int(event["usage"][k])
                choices = event.get("choices")
                if isinstance(choices, list) and choices:
                    delta = choices[0].get("delta") if isinstance(choices[0], dict) else None
                    if isinstance(delta, dict):
                        piece = delta.get("content")
                        if piece:
                            text_piece = str(piece)
                            chunks.append(text_piece)
                            if on_delta:
                                try:
                                    on_delta(text_piece)
                                except Exception:
                                    pass
    except InterruptedError:
        raise
    except urllib.error.HTTPError as exc:
        raise RuntimeError(_humanize_http_error(exc)) from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise RuntimeError("Не удалось подключиться к DeepSeek API — проверьте интернет.") from exc

    full_text = "".join(chunks).strip()
    if not full_text:
        raise RuntimeError("DeepSeek API вернул пустой ответ.")
    return full_text, usage


# =============================================================================
# Clean Markdown -> DOCX / XLSX Export Helpers
# =============================================================================
_BOLD_SPLIT_RE = re.compile(r"(\*\*[^*]+\*\*)")


def _append_rich_runs(para: Any, text: str, *, base_pt: float, force_bold: bool = False) -> None:
    from docx.shared import Pt

    clean = _XML_ILLEGAL_RE.sub("", text)
    for part in _BOLD_SPLIT_RE.split(clean):
        if not part:
            continue
        is_bold = force_bold
        content = part
        if part.startswith("**") and part.endswith("**") and len(part) > 4:
            is_bold = True
            content = part[2:-2]
        run = para.add_run(content)
        run.font.size = Pt(base_pt)
        if is_bold:
            run.bold = True


def _is_md_table_sep(line: str) -> bool:
    stripped = line.strip().strip("|").strip()
    if not stripped:
        return False
    return all(ch in "-:| " for ch in stripped) and "-" in stripped


def _parse_md_table_row(line: str) -> List[str]:
    inner = line.strip()
    if inner.startswith("|"):
        inner = inner[1:]
    if inner.endswith("|"):
        inner = inner[:-1]
    return [c.strip() for c in inner.split("|")]


def markdown_to_docx(text: str, out_path: Path, *, doc_style: str = "standard") -> Path:
    """Render Markdown / structured Russian text cleanly into a print-ready .docx file."""
    import docx
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Cm, Pt

    doc = docx.Document()
    sec = doc.sections[0]
    if doc_style == "poster":
        sec.top_margin = Cm(2.0)
        sec.bottom_margin = Cm(2.0)
        sec.left_margin = Cm(2.0)
        sec.right_margin = Cm(2.0)
        font_name = "Calibri"
        base_pt = 22.0
    elif doc_style == "statement":
        sec.top_margin = Cm(2.0)
        sec.bottom_margin = Cm(2.0)
        sec.left_margin = Cm(3.0)
        sec.right_margin = Cm(1.5)
        font_name = "Times New Roman"
        base_pt = 14.0
    else:
        sec.top_margin = Cm(2.0)
        sec.bottom_margin = Cm(2.0)
        sec.left_margin = Cm(2.5)
        sec.right_margin = Cm(1.5)
        font_name = "Calibri"
        base_pt = 11.5

    # BaseStyle.font exists at runtime, but pyright cannot infer it from the
    # unannotated property in the py.typed python-docx package.
    normal = cast(Any, doc.styles["Normal"])
    normal.font.name = font_name
    normal.font.size = Pt(base_pt)

    lines = text.replace("\r\n", "\n").splitlines()
    i = 0
    in_header_block = doc_style == "statement"

    while i < len(lines):
        raw_line = lines[i]
        stripped = raw_line.strip()

        if not stripped:
            in_header_block = False
            i += 1
            continue

        # Markdown table block
        if "|" in stripped and i + 1 < len(lines) and _is_md_table_sep(lines[i + 1]):
            header_cells = _parse_md_table_row(stripped)
            i += 2
            body_rows: List[List[str]] = []
            while i < len(lines) and "|" in lines[i] and lines[i].strip():
                body_rows.append(_parse_md_table_row(lines[i]))
                i += 1
            cols = max(len(header_cells), *(len(r) for r in body_rows)) if body_rows else len(header_cells)
            if cols > 0:
                tbl = doc.add_table(rows=1 + len(body_rows), cols=cols)
                tbl.style = "Table Grid"
                for c_idx in range(cols):
                    cell_txt = header_cells[c_idx] if c_idx < len(header_cells) else ""
                    p = tbl.rows[0].cells[c_idx].paragraphs[0]
                    _append_rich_runs(p, cell_txt, base_pt=min(base_pt, 11.0), force_bold=True)
                for r_idx, row_vals in enumerate(body_rows, start=1):
                    for c_idx in range(cols):
                        cell_txt = row_vals[c_idx] if c_idx < len(row_vals) else ""
                        p = tbl.rows[r_idx].cells[c_idx].paragraphs[0]
                        _append_rich_runs(p, cell_txt, base_pt=min(base_pt, 10.5))
                doc.add_paragraph()
            continue

        # Horizontal rule / page break marker
        if stripped in ("---", "***", "___"):
            i += 1
            continue

        # Headings (# / ## / ###)
        hm = re.match(r"^(#{1,3})\s+(.+)$", stripped)
        if hm:
            in_header_block = False
            level = len(hm.group(1))
            title_txt = hm.group(2).strip()
            p = doc.add_paragraph()
            if doc_style == "poster":
                p.alignment = WD_ALIGN_PARAGRAPH.CENTER
                p.paragraph_format.space_before = Pt(14)
                p.paragraph_format.space_after = Pt(12)
                sz = 42.0 if level == 1 else (30.0 if level == 2 else 24.0)
            elif doc_style == "statement":
                p.alignment = WD_ALIGN_PARAGRAPH.CENTER
                p.paragraph_format.space_before = Pt(14)
                p.paragraph_format.space_after = Pt(10)
                sz = 15.0 if level == 1 else 14.0
            else:
                p.paragraph_format.space_before = Pt(10)
                p.paragraph_format.space_after = Pt(5)
                sz = 16.0 if level == 1 else (13.5 if level == 2 else 12.0)
            _append_rich_runs(p, title_txt, base_pt=sz, force_bold=True)
            i += 1
            continue

        # Bullet items (- / * / •)
        bm = re.match(r"^(?:[-*•])\s+(.+)$", stripped)
        if bm:
            in_header_block = False
            p = doc.add_paragraph(style="List Bullet")
            p.paragraph_format.space_after = Pt(3)
            _append_rich_runs(p, bm.group(1).strip(), base_pt=base_pt)
            i += 1
            continue

        # Regular paragraph
        p = doc.add_paragraph()
        if doc_style == "poster":
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            p.paragraph_format.space_after = Pt(10)
        elif doc_style == "statement":
            if in_header_block and len(stripped) <= 65:
                p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
                p.paragraph_format.space_after = Pt(2)
            elif stripped.upper() in ("ЗАЯВЛЕНИЕ", "ОБЪЯСНИТЕЛЬНАЯ", "ДОВЕРЕННОСТЬ", "РЕЗЮМЕ", "РАСПИСКА"):
                in_header_block = False
                p.alignment = WD_ALIGN_PARAGRAPH.CENTER
                p.paragraph_format.space_before = Pt(16)
                p.paragraph_format.space_after = Pt(10)
                _append_rich_runs(p, stripped, base_pt=base_pt, force_bold=True)
                i += 1
                continue
            else:
                in_header_block = False
                p.paragraph_format.space_after = Pt(6)
        else:
            p.paragraph_format.space_after = Pt(5)
        _append_rich_runs(p, stripped, base_pt=base_pt)
        i += 1

    out_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(out_path))
    return out_path


def markdown_tables_to_xlsx(text: str, out_path: Path) -> Path:
    """Extract Markdown tables (or line rows as fallback) into a clean Excel .xlsx workbook."""
    import openpyxl
    from openpyxl.styles import Font
    from openpyxl.utils import get_column_letter

    wb = openpyxl.Workbook()
    try:
        ws = wb.active
        assert ws is not None  # a freshly created workbook always has a sheet
        ws.title = "Данные"
        lines = text.replace("\r\n", "\n").splitlines()
        rows_written = 0
        i = 0
        while i < len(lines):
            stripped = lines[i].strip()
            if "|" in stripped and i + 1 < len(lines) and _is_md_table_sep(lines[i + 1]):
                header = [_XML_ILLEGAL_RE.sub("", c) for c in _parse_md_table_row(stripped)]
                if rows_written > 0:
                    ws.append([])
                    rows_written += 1
                ws.append(header)
                rows_written += 1
                for cell in ws[rows_written]:
                    cell.font = Font(bold=True)
                i += 2
                while i < len(lines) and "|" in lines[i] and lines[i].strip():
                    vals = [_XML_ILLEGAL_RE.sub("", c) for c in _parse_md_table_row(lines[i])]
                    ws.append(vals)
                    rows_written += 1
                    i += 1
                continue
            i += 1

        if rows_written == 0:
            for ln in lines:
                s = _XML_ILLEGAL_RE.sub("", ln.strip())
                if not s:
                    continue
                if "\t" in s:
                    ws.append([p.strip() for p in s.split("\t")])
                elif ";" in s:
                    ws.append([p.strip() for p in s.split(";")])
                elif ":" in s and len(s.split(":", 1)[0]) <= 40:
                    k, v = s.split(":", 1)
                    ws.append([k.strip(), v.strip()])
                else:
                    ws.append([s])

        # Auto-fit column widths conservatively
        for col in ws.columns:
            max_len = 0
            # MergedCell has no column_letter property; derive it from the column index
            # (the stubs type `.column` as Optional, but it is always an int at runtime).
            col_letter = get_column_letter(cast(int, col[0].column))
            for cell in col:
                max_len = max(max_len, len(str(cell.value or "")))
            ws.column_dimensions[col_letter].width = min(60, max(12, max_len + 3))

        out_path.parent.mkdir(parents=True, exist_ok=True)
        wb.save(str(out_path))
    finally:
        wb.close()
    return out_path


# =============================================================================
# Direct OCR Export (used by both ConvertPage PDF->DOCX/TXT and DeepSeek Panel)
# =============================================================================
def ocr_file_to_output(
    src_path: Path,
    out_dir: Path,
    stem: str,
    target_format: str = "docx",
    *,
    rich_layout: bool = True,
    api_key: Optional[str] = None,
    cancel_event: Optional[threading.Event] = None,
) -> Tuple[List[Path], str]:
    """Run DeepSeek Standalone OCR API on `src_path` and export clean `.docx` or `.txt`."""
    purpose = _OCR_PURPOSE_RICH if rich_layout else _OCR_PURPOSE_TEXT
    pages = run_deepseek_ocr(src_path, purpose=purpose, api_key=api_key, cancel_event=cancel_event)
    joined = (
        "\n\n---\n\n".join(pages)
        if len(pages) > 1
        else pages[0]
    )
    fmt = target_format.lower().lstrip(".")
    if fmt == "txt":
        out_path = out_dir / f"{stem}.txt"
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(joined, encoding="utf-8")
        return [out_path], "DeepSeek OCR API (TXT)"

    out_path = out_dir / f"{stem}.docx"
    markdown_to_docx(joined, out_path, doc_style="standard")
    return [out_path], "DeepSeek OCR API (DOCX)"


# =============================================================================
# High-Level Copy-Center Document Task Runner
# =============================================================================
@dataclass
class DeepSeekTaskResult:
    job_id: str
    task_id: str
    title: str
    model_used: str
    text: str
    output_dir: Path
    primary: OutputArtifact
    outputs: List[OutputArtifact]
    duration_ms: int
    usage: Dict[str, int] = field(default_factory=dict)
    pii_masked_count: int = 0
    history_entry: Optional[HistoryEntry] = None


def _extract_local_text_from_file(path: Path) -> str:
    """Extract readable text from DOCX, TXT/MD/CSV, XLSX, or text-layer PDF locally."""
    ext = path.suffix.lower().lstrip(".")
    if ext in ("txt", "md", "csv", "json", "html", "htm"):
        from app.converters.documents import _read_text_smart

        return _read_text_smart(path).strip()
    if ext == "docx":
        from app.converters.documents import _docx_to_txt

        return _docx_to_txt(path).strip()
    if ext == "xlsx":
        import openpyxl

        rows_txt: List[str] = []
        with path.open("rb") as fh:
            wb = openpyxl.load_workbook(fh, read_only=True, data_only=True)
            try:
                for sheet in wb.worksheets[:5]:
                    rows_txt.append(f"## Лист: {sheet.title}")
                    for row in sheet.iter_rows(values_only=True):
                        if any(v is not None and str(v).strip() for v in row):
                            rows_txt.append(" | ".join("" if v is None else str(v) for v in row))
            finally:
                wb.close()
        return "\n".join(rows_txt).strip()
    if ext == "pdf":
        import pymupdf

        with pymupdf.open(str(path)) as doc:
            # With an explicit "text" argument PyMuPDF always returns str.
            parts = [cast(str, doc[i].get_text("text")).strip() for i in range(len(doc))]
        return "\n\n".join(p for p in parts if p).strip()
    return ""


def _system_prompt_for_task(task_id: str, output_format: str) -> str:
    common = (
        "Ты — профессиональный редактор и верстальщик документов в российском копицентре. "
        "Отвечай строго готовым текстом документа на русском языке (если не указан другой язык) "
        "без лишних вступлений, пояснений и комментариев вокруг. "
        "Если во входном тексте встречаются токены вида [ПАСПОРТ_1], [ТЕЛ_1], [СНИЛС_1], [ИНН_1], "
        "[КАРТА_1], [EMAIL_1] — обязательно сохраняй их точно в неизменном виде."
    )
    if task_id == "compose_doc":
        return (
            common
            + " Оформи официальный документ по российским стандартам: шапка адресата и заявителя "
            "короткими строками в начале, затем пустая строка, затем заголовок (например, ЗАЯВЛЕНИЕ), "
            "затем грамотный основной текст, в конце строка с датой и местом для подписи."
        )
    if task_id == "poster_a4":
        return (
            common
            + " Оформи текст как чёткое объявление на лист A4: главный заголовок через `# Заголовок`, "
            "подзаголовок через `## Подзаголовок`, короткие акценты жирным `**...**`. Максимум читаемости."
        )
    if task_id == "proofread_doc":
        return (
            common
            + " Исправь орфографические, пунктуационные и стилистические ошибки, убери случайные разрывы строк "
            "и лишние пробелы, сохранив исходный смысл, структуру заголовков и таблицы в Markdown."
        )
    if task_id == "translate_doc":
        return (
            common
            + " Выполни точный естественный перевод документа, сохраняя структуру абзацев, заголовков и таблиц. "
            "Если язык перевода не указан явно: иностранный текст переводи на русский, русский — на английский."
        )
    if task_id == "extract_table":
        if output_format == "xlsx":
            return (
                common
                + " Извлеки данные и верни ТОЛЬКО аккуратную Markdown-таблицу (`| Столбец 1 | Столбец 2 |` "
                "и разделитель `| --- | --- |`) без постороннего текста до и после таблицы."
            )
        return (
            common
            + " Извлеки ключевые данные, реквизиты и таблицы, оформив их аккуратными заголовками и Markdown-таблицами."
        )
    return common


def run_deepseek_document_task(
    task_id: str,
    prompt_text: str = "",
    source_files: Sequence[Path] = (),
    *,
    output_format: str = "docx",
    model: Optional[str] = None,
    mask_personal_data: Optional[bool] = None,
    thinking: Optional[bool] = None,
    ocr_rich_layout: Optional[bool] = None,
    api_key: Optional[str] = None,
    on_delta: Optional[Callable[[str], None]] = None,
    on_progress: Optional[Callable[[Dict[str, Any]], None]] = None,
    cancel_event: Optional[threading.Event] = None,
) -> DeepSeekTaskResult:
    """Execute a copy-center DeepSeek workflow and export a ready-to-print DOCX / TXT / XLSX file."""
    from app.settings_store import get_deepseek_config

    cfg = get_deepseek_config()
    eff_model = model or str(cfg.get("model") or DEFAULT_DEEPSEEK_MODEL)
    eff_mask = bool(cfg.get("mask_pii", True)) if mask_personal_data is None else bool(mask_personal_data)
    eff_thinking = bool(cfg.get("thinking", False)) if thinking is None else bool(thinking)
    eff_rich = bool(cfg.get("ocr_rich_layout", True)) if ocr_rich_layout is None else bool(ocr_rich_layout)
    fmt = output_format.lower().lstrip(".")
    if fmt not in ("docx", "txt", "xlsx"):
        fmt = "docx"

    files = [Path(p) for p in source_files if Path(p).is_file()]
    clean_prompt = (prompt_text or "").strip()
    if not files and not clean_prompt:
        raise ValueError("Введите текст/инструкцию или приложите файл (фото, PDF, DOCX, TXT).")

    key = _require_api_key(api_key)
    t0 = time.perf_counter()
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    job_id = f"deepseek_{stamp}_{uuid.uuid4().hex[:5]}"
    job_out_dir = get_output_dir() / job_id

    def _emit_prog(pct: int, detail: str) -> None:
        if on_progress:
            try:
                on_progress({"progress_pct": pct, "detail": detail})
            except Exception:
                pass

    try:
        job_out_dir.mkdir(parents=True, exist_ok=True)
        usage: Dict[str, int] = {}
        pii_count = 0
        model_used = eff_model

        # Fast path: Pure Standalone OCR API when task == "ocr_to_word" and no extra LLM instruction
        if task_id == "ocr_to_word" and files and not clean_prompt:
            _emit_prog(15, f"Отправляем {len(files)} файл(ов) в DeepSeek OCR API…")
            all_pages: List[str] = []
            for idx, fpath in enumerate(files, start=1):
                _emit_prog(15 + int(70 * (idx - 1) / max(1, len(files))), f"Распознаём ({idx}/{len(files)}): {fpath.name}")
                pages = run_deepseek_ocr(
                    fpath,
                    purpose=_OCR_PURPOSE_RICH if eff_rich else _OCR_PURPOSE_TEXT,
                    api_key=key,
                    cancel_event=cancel_event,
                )
                if len(files) > 1:
                    all_pages.append(f"# {fpath.stem}\n\n" + "\n\n---\n\n".join(pages))
                else:
                    all_pages.extend(pages)
            result_text = "\n\n---\n\n".join(all_pages)
            model_used = "DeepSeek OCR API"
            if on_delta:
                try:
                    on_delta(result_text)
                except Exception:
                    pass
        else:
            # Build multimodal or text prompt for deepseek-flash / deepseek-v4-pro
            _emit_prog(15, "Подготавливаем файлы и текст…")
            content_parts: List[Dict[str, Any]] = []
            text_blocks: List[str] = []
            has_images = False

            for idx, fpath in enumerate(files, start=1):
                if cancel_event is not None and cancel_event.is_set():
                    raise InterruptedError("Задача отменена пользователем.")
                ext = fpath.suffix.lower().lstrip(".")
                if ext in _VISION_IMAGE_EXTS:
                    has_images = True
                    _emit_prog(20, f"Подготавливаем изображение для Vision: {fpath.name}")
                    data_url = _encode_image_for_vision(fpath, max_side=_VISION_MAX_IMAGE_SIDE)
                    content_parts.append(
                        {"type": "image_url", "image_url": {"url": data_url, "detail": "high"}}
                    )
                else:
                    extracted = _extract_local_text_from_file(fpath)
                    if not extracted and ext in _OCR_SUPPORTED_EXTS:
                        _emit_prog(25, f"Скан без текстового слоя — запускаем DeepSeek OCR: {fpath.name}")
                        ocr_pages = run_deepseek_ocr(
                            fpath,
                            purpose=_OCR_PURPOSE_RICH if eff_rich else _OCR_PURPOSE_TEXT,
                            api_key=key,
                            cancel_event=cancel_event,
                        )
                        extracted = "\n\n---\n\n".join(ocr_pages)
                    if extracted:
                        text_blocks.append(f"=== Файл: {fpath.name} ===\n{extracted}")

            # Automatically switch to deepseek-flash when images are attached (v4-pro is text-only)
            if has_images and not DEEPSEEK_MODELS.get(eff_model, {}).get("vision", False):
                model_used = DEFAULT_DEEPSEEK_MODEL

            user_text_parts: List[str] = []
            if clean_prompt:
                user_text_parts.append(clean_prompt)
            elif task_id == "ocr_to_word":
                user_text_parts.append("Распознай весь текст и таблицы с изображений максимально точно в Markdown.")
            elif task_id == "proofread_doc":
                user_text_parts.append("Исправь ошибки и аккуратно оформи приложенный документ.")
            elif task_id == "translate_doc":
                user_text_parts.append("Переведи приложенный документ с сохранением структуры.")
            elif task_id == "extract_table":
                user_text_parts.append("Извлеки все табличные данные и реквизиты из приложенных материалов.")

            if text_blocks:
                user_text_parts.append("\n\n".join(text_blocks))

            full_user_text = "\n\n".join(user_text_parts)
            pii_map: Dict[str, str] = {}
            if eff_mask and full_user_text:
                full_user_text, pii_map = mask_pii(full_user_text)
                pii_count = len(pii_map)

            if content_parts:
                content_parts.append({"type": "text", "text": full_user_text})
                user_msg: Dict[str, Any] = {"role": "user", "content": content_parts}
            else:
                user_msg = {"role": "user", "content": full_user_text}

            messages = [
                {"role": "system", "content": _system_prompt_for_task(task_id, fmt)},
                user_msg,
            ]

            _emit_prog(35, f"Генерируем ответ ({DEEPSEEK_MODELS.get(model_used, {}).get('display_name', model_used)})…")
            raw_reply, usage = deepseek_chat_complete(
                messages,
                model=model_used,
                thinking=eff_thinking,
                api_key=key,
                on_delta=on_delta,
                cancel_event=cancel_event,
            )
            result_text = unmask_pii(raw_reply, pii_map) if pii_map else raw_reply

        _emit_prog(90, f"Сохраняем результат ({fmt.upper()})…")
        base_stem = sanitize_filename(
            files[0].stem if files else f"DeepSeek_{task_id}",
            fallback="DeepSeek_Document",
        )
        suffix_map = {
            "ocr_to_word": "_ocr",
            "compose_doc": "_doc",
            "poster_a4": "_a4",
            "proofread_doc": "_clean",
            "translate_doc": "_tr",
            "extract_table": "_table",
        }
        out_stem = f"{base_stem}{suffix_map.get(task_id, '_ai')}"

        if fmt == "xlsx":
            out_path = job_out_dir / f"{out_stem}.xlsx"
            markdown_tables_to_xlsx(result_text, out_path)
        elif fmt == "txt":
            out_path = job_out_dir / f"{out_stem}.txt"
            out_path.write_text(result_text, encoding="utf-8")
        else:
            out_path = job_out_dir / f"{out_stem}.docx"
            style = "statement" if task_id == "compose_doc" else ("poster" if task_id == "poster_a4" else "standard")
            markdown_to_docx(result_text, out_path, doc_style=style)

        dur_ms = int((time.perf_counter() - t0) * 1000)
        art = OutputArtifact(
            name=out_path.name,
            rel_path=out_path.name,
            size_bytes=out_path.stat().st_size if out_path.is_file() else 0,
            ext=out_path.suffix.lower().lstrip("."),
            download_url=out_path.name,
            preview_url=None,
        )

        task_title = next((t["title"] for t in DEEPSEEK_TASKS if t["id"] == task_id), "DeepSeek ИИ")
        job = JobStatus(
            job_id=job_id,
            status="done",
            total_files=max(1, len(files)),
            completed_files=max(1, len(files)),
            failed_files=0,
            merged_mode=False,
            output_dir=str(job_out_dir),
            total_duration_ms=dur_ms,
            results=[
                FileConversionResult(
                    file_id="deepseek",
                    original_name=files[0].name if files else task_title,
                    status="done",
                    target_format=art.ext,
                    original_size=sum(f.stat().st_size for f in files) if files else len(clean_prompt.encode("utf-8")),
                    output_size=art.size_bytes,
                    duration_ms=dur_ms,
                    engine=model_used,
                    outputs=[art],
                )
            ],
        )
        hist = record_job_history(job, source="manual", preset_label=f"DeepSeek: {task_title}")
        _emit_prog(100, "Готово")
        return DeepSeekTaskResult(
            job_id=job_id,
            task_id=task_id,
            title=out_path.name,
            model_used=model_used,
            text=result_text,
            output_dir=job_out_dir,
            primary=art,
            outputs=[art],
            duration_ms=dur_ms,
            usage=usage,
            pii_masked_count=pii_count,
            history_entry=hist,
        )
    except Exception:
        shutil.rmtree(job_out_dir, ignore_errors=True)
        raise
