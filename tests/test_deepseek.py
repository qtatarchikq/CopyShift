"""Offline unit tests for DeepSeek Cloud API integration (DPAPI, PII masking, OCR, SSE, DOCX/XLSX, UI)."""
from __future__ import annotations

import io
import json
import os
import threading
import urllib.error
from pathlib import Path
from typing import Any, List

import docx
import openpyxl
import pymupdf
import pytest
from PIL import Image

import app.ai_deepseek
import app.history
from app.ai_deepseek import (
    clean_ocr_markup,
    deepseek_chat_complete,
    get_deepseek_balance,
    markdown_tables_to_xlsx,
    markdown_to_docx,
    mask_pii,
    protect_secret,
    run_deepseek_document_task,
    run_deepseek_ocr,
    unmask_pii,
    unprotect_secret,
)
from app.config import (
    get_deepseek_api_key,
    get_deepseek_config,
    has_deepseek_api_key,
    save_deepseek_config,
    set_deepseek_api_key,
)
from app.converters.pdf_tools import pdf_to_docx, pdf_to_txt
from app.logging_setup import _redact_user_home
from app.models import ConversionOptions


class _FakeHttpResponse:
    """Minimal context-manager mock for `urllib.request.urlopen()`."""

    def __init__(self, body: bytes = b"", lines: List[bytes] | None = None) -> None:
        self._body = body
        self._lines = list(lines) if lines is not None else body.splitlines(keepends=True)

    def read(self) -> bytes:
        return self._body

    def __iter__(self):
        return iter(self._lines)

    def __enter__(self) -> _FakeHttpResponse:
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> bool:
        return False


def _make_sample_pdf(path: Path, text: str = "Тестовый скан CopyShift") -> Path:
    doc = pymupdf.open()
    try:
        page = doc.new_page(width=595, height=842)
        if text:
            page.insert_text((72, 100), text)
        doc.save(str(path))
    finally:
        doc.close()
    return path


def _make_sample_image(path: Path) -> Path:
    im = Image.new("RGB", (160, 100), (245, 245, 245))
    try:
        im.save(path, format="PNG")
    finally:
        im.close()
    return path


# =============================================================================
# 1. Windows DPAPI Secret Encryption & Settings Store
# =============================================================================
def test_dpapi_secret_roundtrip_and_empty() -> None:
    assert protect_secret("") == ""
    assert unprotect_secret("") == ""

    secret = "sk-test-copyshift-1234567890abcdef"
    enc = protect_secret(secret)
    assert enc != secret
    assert secret not in enc
    if os.name == "nt":
        assert enc.startswith("dpapi:")
    else:
        assert enc.startswith("b64:")
    assert unprotect_secret(enc) == secret


def test_deepseek_settings_persistence_never_stores_plaintext(_isolated_user_settings: Path) -> None:
    assert not has_deepseek_api_key()
    assert get_deepseek_api_key() == ""

    raw_key = "sk-copyshift-secret-9876543210abcd"
    assert set_deepseek_api_key(raw_key) is True
    assert has_deepseek_api_key() is True
    assert get_deepseek_api_key() == raw_key

    raw_json = _isolated_user_settings.read_text(encoding="utf-8")
    assert raw_key not in raw_json

    updated = save_deepseek_config({"model": "deepseek-v4-pro", "mask_pii": False, "thinking": True, "ocr_rich_layout": False})
    assert updated["model"] == "deepseek-v4-pro"
    assert updated["mask_pii"] is False
    assert updated["thinking"] is True
    assert updated["ocr_rich_layout"] is False

    loaded = get_deepseek_config()
    assert loaded["model"] == "deepseek-v4-pro"
    assert loaded["mask_pii"] is False
    assert loaded["thinking"] is True
    assert loaded["ocr_rich_layout"] is False

    assert set_deepseek_api_key("") is False
    assert has_deepseek_api_key() is False
    assert get_deepseek_api_key() == ""


# =============================================================================
# 2. Local Russian PII Masking / Unmasking & Log Redaction
# =============================================================================
def test_mask_and_unmask_russian_pii_roundtrip() -> None:
    src = (
        "Паспорт: 45 12 123456, СНИЛС 123-456-789 01, "
        "ИНН: 7707083893, карта 4276 1234 5678 9012, "
        "тел. +7 (999) 123-45-67, почта ivan.petrov@example.ru. "
        "Повтор телефона: +7 (999) 123-45-67."
    )
    masked, mapping = mask_pii(src)

    for sensitive in (
        "45 12 123456",
        "123-456-789 01",
        "7707083893",
        "4276 1234 5678 9012",
        "+7 (999) 123-45-67",
        "ivan.petrov@example.ru",
    ):
        assert sensitive not in masked

    assert "[ПАСПОРТ_1]" in masked
    assert "[СНИЛС_1]" in masked
    assert "ИНН: [ИНН_1]" in masked
    assert "[КАРТА_1]" in masked
    assert masked.count("[ТЕЛ_1]") == 2
    assert "[EMAIL_1]" in masked
    assert len(mapping) == 6
    assert unmask_pii(masked, mapping) == src


def test_logging_redacts_api_keys() -> None:
    msg = "Authorization failed for key sk-1234567890abcdef1234 on request"
    redacted = _redact_user_home(msg)
    assert "sk-1234567890abcdef1234" not in redacted
    assert "sk-***REDACTED***" in redacted


# =============================================================================
# 3. OCR Markup Cleanup & Markdown -> DOCX / XLSX Export
# =============================================================================
def test_clean_ocr_markup_strips_coordinate_tags() -> None:
    raw = (
        "<|ref|>title<|/ref|><|box|>[[10, 20, 300, 50]]<|/box|># Договор аренды\n\n\n"
        "<|ref|>table<|/ref|><|box|>[[10, 60, 500, 200]]<|/box|>"
        "| Услуга | Цена |\n| --- | --- |\n| Печать A4 | 15 ₽ |\n"
    )
    cleaned = clean_ocr_markup(raw)
    assert "<|ref|>" not in cleaned
    assert "<|box|>" not in cleaned
    assert "# Договор аренды" in cleaned
    assert "| Печать A4 | 15 ₽ |" in cleaned


@pytest.mark.parametrize("style", ["standard", "statement", "poster"])
def test_markdown_to_docx_styles_and_tables(tmp_path: Path, style: str) -> None:
    md = (
        "Директору школы №12\n"
        "от Ивановой М.С.\n\n"
        "ЗАЯВЛЕНИЕ\n\n"
        "# Заголовок раздела\n\n"
        "Прошу рассмотреть **важный** вопрос.\n\n"
        "- Пункт первый\n"
        "- Пункт второй\n\n"
        "| Позиция | Кол-во | Сумма |\n"
        "| --- | --- | --- |\n"
        "| Ксерокопия | 10 | 100 ₽ |\n"
    )
    out = tmp_path / f"doc_{style}.docx"
    markdown_to_docx(md, out, doc_style=style)
    assert out.is_file() and out.stat().st_size > 1000

    loaded = docx.Document(str(out))
    all_text = "\n".join(p.text for p in loaded.paragraphs)
    assert "Заголовок раздела" in all_text
    assert "важный" in all_text
    assert len(loaded.tables) == 1
    assert loaded.tables[0].rows[0].cells[0].text == "Позиция"
    assert loaded.tables[0].rows[1].cells[0].text == "Ксерокопия"


def test_markdown_tables_to_xlsx_table_and_fallback(tmp_path: Path) -> None:
    md = (
        "| Услуга | Цена |\n"
        "| --- | --- |\n"
        "| Фото 3x4 | 350 |\n"
        "| Ламинирование A4 | 90 |\n"
    )
    out = tmp_path / "prices.xlsx"
    markdown_tables_to_xlsx(md, out)
    assert out.is_file()

    wb = openpyxl.load_workbook(out)
    try:
        ws = wb.active
        assert ws["A1"].value == "Услуга"
        assert ws["A1"].font.bold is True
        assert ws["B2"].value == "350"
        assert ws["A3"].value == "Ламинирование A4"
    finally:
        wb.close()

    # Fallback when no Markdown table is present
    out_fb = tmp_path / "kv.xlsx"
    markdown_tables_to_xlsx("Организация: Копицентр СОВА\nТелефон: +7 999 000-00-00", out_fb)
    wb2 = openpyxl.load_workbook(out_fb)
    try:
        ws2 = wb2.active
        assert ws2["A1"].value == "Организация"
        assert ws2["B1"].value == "Копицентр СОВА"
    finally:
        wb2.close()


# =============================================================================
# 4. Mocked HTTP: Balance, Standalone OCR, PDF Converter Hook, SSE Streaming
# =============================================================================
def test_get_deepseek_balance_and_http_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    payload = json.dumps(
        {
            "is_available": True,
            "balance_infos": [{"currency": "USD", "total_balance": "12.45"}],
        }
    ).encode("utf-8")
    monkeypatch.setattr("urllib.request.urlopen", lambda req, timeout=12: _FakeHttpResponse(payload))

    info = get_deepseek_balance(api_key="sk-test-key-1234567890")
    assert info["is_available"] is True
    assert "$12.45" in info["summary"]

    def _raise_401(req, timeout=12):
        raise urllib.error.HTTPError(
            req.full_url, 401, "Unauthorized", {}, io.BytesIO(b'{"error":{"message":"invalid key"}}')
        )

    monkeypatch.setattr("urllib.request.urlopen", _raise_401)
    with pytest.raises(RuntimeError, match="Неверный API-ключ DeepSeek"):
        get_deepseek_balance(api_key="sk-bad-key-1234567890")

    def _raise_402(req, timeout=12):
        raise urllib.error.HTTPError(
            req.full_url, 402, "Payment Required", {}, io.BytesIO(b'{"error":{"message":"no balance"}}')
        )

    monkeypatch.setattr("urllib.request.urlopen", _raise_402)
    with pytest.raises(RuntimeError, match="Недостаточно средств"):
        get_deepseek_balance(api_key="sk-empty-key-1234567890")


def test_run_deepseek_ocr_and_pdf_converter_hook(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    pdf_path = _make_sample_pdf(tmp_path / "scan.pdf", text="")
    captured_urls: List[str] = []

    def _fake_urlopen(req, timeout=120):
        captured_urls.append(req.full_url)
        assert b"rich_layout_recognition" in req.data
        resp = {
            "pages": [
                {"markdown": "<|ref|>text<|/ref|><|box|>[[0,0,10,10]]<|/box|># Справка\n\nВыдана Иванову И.И."}
            ]
        }
        return _FakeHttpResponse(json.dumps(resp, ensure_ascii=False).encode("utf-8"))

    monkeypatch.setattr("urllib.request.urlopen", _fake_urlopen)
    set_deepseek_api_key("sk-ocr-test-key-1234567890")

    pages = run_deepseek_ocr(pdf_path)
    assert len(pages) == 1
    assert "Выдана Иванову И.И." in pages[0]
    assert captured_urls[-1].endswith("/v1/tools/ocr")

    out_dir = tmp_path / "conv_out"
    out_dir.mkdir()
    opts_docx = ConversionOptions(target_format="docx", use_deepseek_ocr=True)
    outs_docx, engine_docx = pdf_to_docx(pdf_path, out_dir, "scan_ocr", opts_docx)
    assert "DeepSeek OCR" in engine_docx
    assert outs_docx[0].is_file() and outs_docx[0].suffix == ".docx"

    opts_txt = ConversionOptions(target_format="txt", use_deepseek_ocr=True)
    outs_txt, engine_txt = pdf_to_txt(pdf_path, out_dir, "scan_ocr", opts_txt)
    assert "DeepSeek OCR" in engine_txt
    assert "Выдана Иванову И.И." in outs_txt[0].read_text(encoding="utf-8")


def test_deepseek_chat_streaming_and_cancellation(monkeypatch: pytest.MonkeyPatch) -> None:
    sse_lines = [
        b'data: {"choices":[{"delta":{"content":"\xd0\x9f\xd1\x80\xd0\xb8\xd0\xb2\xd0\xb5\xd1\x82, "}}]}\n',
        b'data: {"choices":[{"delta":{"content":"\xd0\xa1\xd0\x9e\xd0\x92\xd0\x90!"}}]}\n',
        b'data: {"choices":[],"usage":{"prompt_tokens":10,"completion_tokens":5,"total_tokens":15}}\n',
        b"data: [DONE]\n",
    ]
    monkeypatch.setattr("urllib.request.urlopen", lambda req, timeout=120: _FakeHttpResponse(lines=sse_lines))

    deltas: List[str] = []
    text, usage = deepseek_chat_complete(
        [{"role": "user", "content": "Тест"}],
        model="deepseek-flash",
        api_key="sk-stream-key-1234567890",
        on_delta=deltas.append,
    )
    assert text == "Привет, СОВА!"
    assert deltas == ["Привет, ", "СОВА!"]
    assert usage["total_tokens"] == 15

    # Cancellation midway through stream
    cancel_ev = threading.Event()

    def _cancel_on_first(chunk: str) -> None:
        cancel_ev.set()

    with pytest.raises(InterruptedError):
        deepseek_chat_complete(
            [{"role": "user", "content": "Тест"}],
            api_key="sk-stream-key-1234567890",
            on_delta=_cancel_on_first,
            cancel_event=cancel_ev,
        )


# =============================================================================
# 5. End-to-End Task Runner (PII Masking + Vision Auto-Fallback + History)
# =============================================================================
def test_document_task_masks_pii_and_switches_vision_model(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(app.ai_deepseek, "get_output_dir", lambda: tmp_path / "out")
    monkeypatch.setattr(app.history, "_HISTORY_FILE", tmp_path / "history.json")
    set_deepseek_api_key("sk-e2e-test-key-1234567890")

    img_path = _make_sample_image(tmp_path / "photo_doc.png")
    sent_payloads: List[dict] = []

    def _fake_urlopen(req, timeout=120):
        body = json.loads(req.data.decode("utf-8"))
        sent_payloads.append(body)
        reply = "Заявление от гражданина с паспортом [ПАСПОРТ_1] и тел. [ТЕЛ_1]."
        line = ("data: " + json.dumps({"choices": [{"delta": {"content": reply}}]}, ensure_ascii=False) + "\n").encode("utf-8")
        return _FakeHttpResponse(lines=[line, b"data: [DONE]\n"])

    monkeypatch.setattr("urllib.request.urlopen", _fake_urlopen)

    res = run_deepseek_document_task(
        "compose_doc",
        prompt_text="Составь заявление, паспорт 45 12 654321, телефон +7 912 345-67-89",
        source_files=[img_path],
        output_format="docx",
        model="deepseek-v4-pro",  # text-only model -> must auto-switch to deepseek-flash due to image
        mask_personal_data=True,
    )

    assert len(sent_payloads) == 1
    sent_json = json.dumps(sent_payloads[0], ensure_ascii=False)
    assert sent_payloads[0]["model"] == "deepseek-flash"
    assert res.model_used == "deepseek-flash"
    assert "45 12 654321" not in sent_json
    assert "+7 912 345-67-89" not in sent_json
    assert "[ПАСПОРТ_1]" in sent_json

    # Unmasked locally in final text & saved .docx
    assert "45 12 654321" in res.text
    assert "+7 912 345-67-89" in res.text
    assert res.pii_masked_count == 2
    saved_docx = res.output_dir / res.primary.rel_path
    assert saved_docx.is_file()
    loaded = docx.Document(str(saved_docx))
    joined = "\n".join(p.text for p in loaded.paragraphs)
    assert "45 12 654321" in joined
    assert res.history_entry is not None
    from app.services import _COPYSHIFT_JOB_DIR_RE

    assert _COPYSHIFT_JOB_DIR_RE.match(res.job_id) is not None


# =============================================================================
# 6. Offscreen PySide6 Smoke Test (DeepSeekStudioPanel + SettingsPage)
# =============================================================================
def test_deepseek_ui_widgets_offscreen_smoke() -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from app.services import CopyShiftCore
    from app.ui.pages.deepseek_panel import DeepSeekStudioPanel
    from app.ui.pages.settings_page import SettingsPage
    from app.ui.theme import get_palette

    qapp = QApplication.instance() or QApplication([])
    assert qapp is not None

    light = get_palette("light")
    dark = get_palette("dark")

    panel = DeepSeekStudioPanel(light)
    try:
        panel.apply_theme(dark)
        panel.apply_theme(light)
        panel.refresh_config()
        assert panel._no_key_banner.isHidden() is False
        set_deepseek_api_key("sk-ui-smoke-key-1234567890")
        panel.refresh_config()
        assert panel._no_key_banner.isHidden() is True
    finally:
        panel.shutdown()
        panel.close()

    core = CopyShiftCore()
    settings = SettingsPage(core, light)
    try:
        settings.apply_theme(dark)
        settings.apply_theme(light)
        assert settings._btn_ds_clear.isHidden() is False
    finally:
        settings.close()
        core.shutdown()
