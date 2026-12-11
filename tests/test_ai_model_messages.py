"""P2.4 diagnostics for missing ONNX AI models: human-readable messages instead of raw errors."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.converters import ai_models


def test_missing_model_message_unknown_id_is_human_readable() -> None:
    message = ai_models.missing_model_message("нет_такой")
    assert "не установлена" in message
    assert "нет_такой" in message
    assert "«ИИ-обработка»" in message


def test_missing_model_message_known_id_contains_path_and_url() -> None:
    meta = ai_models.get_model_meta("silueta")
    message = ai_models.missing_model_message("silueta")
    assert "не установлена" in message
    assert "Ожидаемый файл:" in message
    assert meta["filename"] in message
    assert meta["url"] in message
    assert "Скачать:" in message
    assert "«ИИ-обработка»" in message


def test_get_onnx_session_missing_model_raises_readable_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    expected_path = tmp_path / "silueta.onnx"

    def _fail_download(*_args: object, **_kwargs: object) -> None:
        pytest.fail("get_onnx_session must not attempt a network download for a missing file")

    monkeypatch.setattr(ai_models, "get_model_path", lambda _model_id: expected_path)
    monkeypatch.setattr(ai_models, "download_ai_model", _fail_download)

    with pytest.raises(RuntimeError, match="не установлена") as exc_info:
        ai_models.get_onnx_session("silueta")

    assert str(expected_path) in str(exc_info.value)
    assert "Скачать:" in str(exc_info.value)
