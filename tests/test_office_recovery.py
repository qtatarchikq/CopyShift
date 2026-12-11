"""Tests for Office COM crash recovery (plan 2.4.0, P2.1).

The real Word/Excel/PowerPoint are never touched: the recovery helper works with
injected converter callables and monkeypatched module attributes, so these tests
run on any machine and cover the retry, LibreOffice fallback and fatal paths.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.converters import documents
from app.models import ConversionOptions


class _FakeComError(Exception):
    """Stand-in for ``pywintypes.com_error``; ``_hresult_of()`` reads ``.hresult``."""

    def __init__(self, hresult: int) -> None:
        super().__init__(hresult, "fake Office COM crash")
        self.hresult = hresult


class _FakeWinError(OSError):
    """OSError carrying a Windows ``winerror`` (signed 32-bit, like CPython stores it)."""

    def __init__(self, winerror: int) -> None:
        super().__init__("fake winerror")
        self.winerror = winerror


def _make_paths(tmp_path: Path) -> tuple[Path, Path]:
    src = tmp_path / "report.docx"
    out = tmp_path / "report.pdf"
    src.write_bytes(b"PK\x03\x04fake ooxml payload")
    return src, out


def test_retryable_crash_restarts_host_and_retries_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    src, out = _make_paths(tmp_path)
    calls: list[tuple[object, ...]] = []
    restarts: list[bool] = []

    def converter(*args: object, **kwargs: object) -> bool:
        calls.append(args)
        if len(calls) == 1:
            raise _FakeComError(0x800706BA)  # RPC_E_SERVER_DIED / Word closed
        return True

    monkeypatch.setattr(documents, "_restart_office_com_host", lambda: restarts.append(True))

    engine = documents._office_convert_with_recovery(
        converter,
        src,
        out,
        "pdf",
        engine_name="Microsoft Word (COM)",
    )

    assert engine == "Microsoft Word (COM)"
    assert len(calls) == 2, "retryable COM crash must be retried exactly once"
    assert restarts == [True], "the crashed COM host must be restarted before the retry"
    assert calls[0] == (src, out, "pdf")


def test_fallback_to_libreoffice_after_repeated_crash(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src, out = _make_paths(tmp_path)
    calls: list[tuple[object, ...]] = []
    lo_calls: list[tuple[object, ...]] = []

    def converter(*args: object, **kwargs: object) -> bool:
        calls.append(args)
        raise _FakeComError(0x800706BE)  # RPC_E_SERVERFAULT

    def fake_libreoffice(src_path: Path, out_path: Path, target_ext: str) -> bool:
        lo_calls.append((src_path, out_path, target_ext))
        out_path.write_bytes(b"%PDF-1.4 fake")
        return True

    monkeypatch.setattr(documents, "_restart_office_com_host", lambda: None)
    monkeypatch.setattr(documents, "_libreoffice_convert", fake_libreoffice)

    engine = documents._office_convert_with_recovery(
        converter,
        src,
        out,
        "pdf",
        engine_name="Microsoft Word (COM)",
        fallback_engine_name="LibreOffice",
    )

    assert engine == "LibreOffice"
    assert len(calls) == 2, "the Office call must be retried once before falling back"
    assert lo_calls == [(src, out, "pdf")], "LibreOffice must receive the same source/output/format"
    assert out.is_file()


def test_fatal_error_when_libreoffice_unavailable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src, out = _make_paths(tmp_path)
    calls: list[tuple[object, ...]] = []
    lo_calls: list[object] = []

    def converter(*args: object, **kwargs: object) -> bool:
        calls.append(args)
        raise _FakeComError(0x800706BA)

    def no_libreoffice(*args: object, **kwargs: object) -> bool:
        lo_calls.append(args)
        return False  # soffice missing: LibreOffice cannot save the document

    monkeypatch.setattr(documents, "_restart_office_com_host", lambda: None)
    monkeypatch.setattr(documents, "_libreoffice_convert", no_libreoffice)

    with pytest.raises(RuntimeError, match="не ответил") as excinfo:
        documents._office_convert_with_recovery(
            converter,
            src,
            out,
            "pdf",
            engine_name="Microsoft Word (COM)",
        )

    message = str(excinfo.value)
    assert "Microsoft Word (COM)" in message
    assert "не открыт" in message
    assert "0x800706BA" in message
    assert len(calls) == 2
    assert len(lo_calls) == 1


def test_non_retryable_error_is_not_retried_or_fallen_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src, out = _make_paths(tmp_path)
    calls: list[tuple[object, ...]] = []
    lo_called: list[bool] = []

    def converter(*args: object, **kwargs: object) -> bool:
        calls.append(args)
        raise _FakeComError(0x80070005)  # E_ACCESSDENIED: not a crash, do not retry

    monkeypatch.setattr(documents, "_restart_office_com_host", lambda: None)
    monkeypatch.setattr(documents, "_libreoffice_convert", lambda *a, **k: lo_called.append(True) or True)

    with pytest.raises(_FakeComError):
        documents._office_convert_with_recovery(converter, src, out, "pdf")

    assert len(calls) == 1
    assert lo_called == []


@pytest.mark.parametrize("hresult", [0x800706BA, 0x80010108, 0x800706BE])
def test_is_retryable_office_error_accepts_known_crash_codes(hresult: int) -> None:
    exc = _FakeComError(hresult)
    assert documents._hresult_of(exc) == hresult
    assert documents._is_retryable_office_error(exc) is True


def test_is_retryable_office_error_rejects_access_denied() -> None:
    assert documents._is_retryable_office_error(_FakeComError(0x80070005)) is False


def test_hresult_of_reads_signed_hresult_and_oserror_winerror() -> None:
    signed = _FakeComError(-0x7FF8F946)  # 0x800706BA stored as a signed 32-bit int
    assert documents._hresult_of(signed) == 0x800706BA
    assert documents._is_retryable_office_error(signed) is True

    winerror = _FakeWinError(-0x7FF8F942)  # 0x800706BE as CPython stores winerror
    assert documents._hresult_of(winerror) == 0x800706BE
    assert documents._is_retryable_office_error(winerror) is True


def test_hresult_of_returns_none_for_plain_exception() -> None:
    assert documents._hresult_of(RuntimeError("no hresult")) is None
    assert documents._is_retryable_office_error(RuntimeError("no hresult")) is False


def test_document_to_pdf_retries_broken_word_host(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Public entry point proves the wrapper sits around the real Word converter call."""
    src = tmp_path / "отчёт.docx"
    out = tmp_path / "отчёт.pdf"
    src.write_bytes(b"PK\x03\x04fake ooxml payload")
    calls: list[str] = []

    def fake_word(src_path: Path, out_path: Path, target_ext: str) -> bool:
        calls.append(target_ext)
        if len(calls) == 1:
            raise _FakeComError(0x800706BA)
        out_path.write_bytes(b"%PDF-1.4 fake")
        return True

    monkeypatch.setattr(documents, "_ms_word_convert", fake_word)
    monkeypatch.setattr(documents, "_restart_office_com_host", lambda: None)

    engine = documents.document_to_pdf(src, out, ConversionOptions(target_format="pdf"))

    assert engine == "Microsoft Word (COM)"
    assert calls == ["pdf", "pdf"]
    assert out.is_file()


def test_document_to_pdf_falls_back_when_word_keeps_crashing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src = tmp_path / "отчёт.docx"
    out = tmp_path / "отчёт.pdf"
    src.write_bytes(b"PK\x03\x04fake ooxml payload")

    def fake_word(*args: object, **kwargs: object) -> bool:
        raise _FakeComError(0x80010108)

    def fake_libreoffice(src_path: Path, out_path: Path, target_ext: str) -> bool:
        out_path.write_bytes(b"%PDF-1.4 fake")
        return True

    monkeypatch.setattr(documents, "_ms_word_convert", fake_word)
    monkeypatch.setattr(documents, "_libreoffice_convert", fake_libreoffice)
    monkeypatch.setattr(documents, "_restart_office_com_host", lambda: None)

    engine = documents.document_to_pdf(src, out, ConversionOptions(target_format="pdf"))

    assert engine == "LibreOffice"
    assert out.is_file()
