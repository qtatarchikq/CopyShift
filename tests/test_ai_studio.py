"""Native pytest module for CopyShift v2.1 AI Studio: model registry, live ONNX, batch services, UI.

All six legacy scenarios keep their original checks (conditions, values, messages).
Isolation: the autouse ``_isolated_user_settings`` fixture in ``tests/conftest.py``
redirects the settings store, and this module uses ``tmp_path``/``monkeypatch`` for
the output/history folders — real user folders are never touched and models are
never downloaded. The module can still be launched directly (``python
tests/test_ai_studio.py``): it re-enters pytest on itself, so
``tests/test_runner_bridge.py`` keeps passing until the bridge is retired.
"""
from __future__ import annotations

import os
import threading
import zipfile
from pathlib import Path

import numpy as np
import pymupdf
import pytest
from PIL import Image, ImageDraw

import app.config as app_config
import app.history as app_history
from app.converters.ai_bg import (
    DEFAULT_BG_MODEL,
    composite_on_background,
    process_bg_removal_image,
    remove_background_to_rgba,
    trim_rgba_canvas,
)
from app.converters.ai_models import (
    AI_MODELS,
    DEFAULT_SCAN_MODEL,
    DEFAULT_UPSCALE_MODEL,
    get_ai_models_status,
    is_model_installed,
    is_onnx_available,
    is_trusted_model_url,
    release_ai_session,
    resolve_model_id,
)
from app.converters.ai_scan import (
    clean_scan_image,
    detect_document_corners,
    warp_document_perspective,
)
from app.converters.ai_upscale import upscale_image_ai
from app.models import AiBgBatchOptions, AiScanOptions, AiUpscaleOptions
from app.services import CopyShiftCore


def _make_product_photo(size: tuple[int, int] = (420, 420)) -> Image.Image:
    """Create a bright studio-like subject on a contrasting backdrop for BG removal tests."""
    w, h = size
    im = Image.new("RGB", (w, h), (236, 240, 245))
    d = ImageDraw.Draw(im)
    # Dark blue backpack/bottle silhouette in center
    d.rounded_rectangle((w * 0.28, h * 0.16, w * 0.72, h * 0.86), radius=36, fill=(30, 58, 138))
    d.ellipse((w * 0.36, h * 0.24, w * 0.64, h * 0.52), fill=(245, 158, 11))
    return im


def _make_phone_document_photo() -> Image.Image:
    """Create a synthetic phone photo of a skewed white sheet with text & blue stamp on a dark desk."""
    im = Image.new("RGB", (640, 820), (48, 38, 32))
    d = ImageDraw.Draw(im)
    # Skewed white paper quadrilateral
    poly = [(95, 75), (565, 110), (595, 745), (55, 715)]
    d.polygon(poly, fill=(238, 236, 230))
    # Dark text bars inside paper
    for y in range(175, 580, 48):
        d.rectangle((140, y, 500, y + 12), fill=(32, 34, 40))
    # Blue round official stamp at bottom-right
    d.ellipse((390, 560, 495, 665), outline=(24, 92, 220), width=7)
    d.ellipse((410, 580, 475, 645), outline=(24, 92, 220), width=3)
    return im


def _make_shadowed_scan() -> Image.Image:
    """Create a flat document with a heavy diagonal shadow, dark text, and a vivid blue stamp."""
    w, h = 480, 640
    arr = np.zeros((h, w, 3), dtype=np.float32)
    yy, xx = np.mgrid[0:h, 0:w]
    # Heavy diagonal lighting drop from 235 (top-left) down to 115 (bottom-right)
    illum = 235.0 - 120.0 * ((xx / w) * 0.6 + (yy / h) * 0.4)
    arr[:, :, 0] = illum
    arr[:, :, 1] = illum * 0.99
    arr[:, :, 2] = illum * 0.96
    im = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8), mode="RGB")
    d = ImageDraw.Draw(im)
    # Dark text lines
    for y in range(80, 380, 42):
        d.rectangle((50, y, 420, y + 10), fill=(25, 25, 28))
    # Vivid blue stamp in the shadowed bottom-right zone
    d.ellipse((280, 430, 400, 550), fill=(35, 95, 210))
    return im


def test_model_registry_and_preinstalled() -> None:
    assert is_onnx_available() is True
    st = get_ai_models_status()
    assert st["total_count"] == 9, f"Expected 9 catalog models, got {st['total_count']}"
    assert st["installed_count"] == 9, f"Expected all 9 models preinstalled, got {st['installed_count']}"
    assert st["total_installed_bytes"] > 300_000_000

    for mid, meta in AI_MODELS.items():
        assert is_model_installed(mid), f"Model {mid} must be preinstalled"
        assert is_trusted_model_url(meta["url"]), f"URL for {mid} must pass allowlist"

    # Security checks
    assert is_trusted_model_url("https://huggingface.co/owner/repo/resolve/main/m.onnx") is True
    assert is_trusted_model_url("https://cas-bridge.xethub.hf.co/blob/abc") is True
    assert is_trusted_model_url("http://github.com/evil/model.onnx") is False
    assert is_trusted_model_url("https://evil.example.com/model.onnx") is False

    # Legacy alias compatibility
    assert resolve_model_id("u2net_human_seg") == "birefnet_lite"
    assert resolve_model_id("isnet_general") == "birefnet_lite"
    print("  [PASS] Model registry, 9/9 preinstalled weights, and URL allowlist")


def test_bg_removal_live_onnx() -> None:
    prod = _make_product_photo((360, 360))
    try:
        # 1. Fast model (u2netp 320px) + trim
        rgba_fast = remove_background_to_rgba(prod, model_id="u2netp")
        assert rgba_fast.mode == "RGBA"
        assert rgba_fast.size == prod.size
        trimmed = trim_rgba_canvas(rgba_fast, padding_pct=5.0)
        assert trimmed.width <= prod.width and trimmed.height <= prod.height
        rgba_fast.close()
        trimmed.close()

        # 2. Flagship BiRefNet Pro (1024px + sigmoid!)
        rgba_pro = process_bg_removal_image(
            prod,
            model_id=DEFAULT_BG_MODEL,
            bg_mode="transparent",
            auto_trim=False,
        )
        assert rgba_pro.mode == "RGBA"
        assert rgba_pro.size == prod.size
        alpha = np.asarray(rgba_pro.getchannel("A"))
        # Center subject must be opaque; top-left corner must be transparent
        assert int(alpha[180, 180]) > 180, f"BiRefNet center alpha too low: {alpha[180, 180]}"
        assert int(alpha[10, 10]) < 80, f"BiRefNet background alpha too high: {alpha[10, 10]}"

        solid = composite_on_background(rgba_pro, "#FFFFFF")
        assert solid.mode == "RGB" and solid.size == prod.size
        solid.close()
        rgba_pro.close()
    finally:
        prod.close()
    print("  [PASS] Live ONNX background removal (u2netp 320px + BiRefNet Pro 1024px)")


def test_scan_perspective_and_shadow_clean_live() -> None:
    # 1. Shadow removal preserving blue rubber stamp
    shadowed = _make_shadowed_scan()
    try:
        color_clean = clean_scan_image(shadowed, mode="color_clean", strength=0.9, sharpen=True)
        arr = np.asarray(color_clean)
        # Shadowed paper corner (bottom-left empty paper) should become bright white > 225
        paper_patch = arr[560:610, 30:80].mean()
        assert paper_patch > 225.0, f"Shadowed paper not whitened enough: {paper_patch:.1f}"
        # Dark text line stays dark
        text_patch = arr[82:88, 100:200].mean()
        assert text_patch < 90.0, f"Text washed out: {text_patch:.1f}"
        # Blue rubber stamp preserves strong blue chroma (B - R > 45)
        stamp_patch = arr[470:510, 320:360].mean(axis=(0, 1))
        assert (stamp_patch[2] - stamp_patch[0]) > 45.0, f"Blue stamp lost color: {stamp_patch}"
        color_clean.close()

        bw = clean_scan_image(shadowed, mode="bw_scanner", strength=0.9, sharpen=True)
        bw_arr = np.asarray(bw)
        assert np.allclose(bw_arr[:, :, 0], bw_arr[:, :, 2], atol=1), "B&W scanner output must be neutral grayscale"
        assert bw_arr[560:610, 30:80].mean() > 240.0
        bw.close()
    finally:
        shadowed.close()

    # 2. Live DocAligner FastViT Pro + LCNet Fast corner detection & homography warp
    doc_photo = _make_phone_document_photo()
    try:
        for mid in (DEFAULT_SCAN_MODEL, "docaligner_fast"):
            quad, conf = detect_document_corners(doc_photo, model_id=mid)
            assert len(quad) == 4
            assert conf > 0.35, f"DocAligner {mid} confidence unexpectedly low: {conf}"
            warped = warp_document_perspective(doc_photo, quad, lock_a4=True)
            assert warped.width >= 200 and warped.height >= 280
            ratio = warped.width / float(warped.height)
            assert abs(ratio - (210.0 / 297.0)) < 0.03, f"lock_a4 ratio mismatch: {ratio:.3f}"
            # Corners of warped paper should be bright paper, not dark desk!
            w_arr = np.asarray(warped)
            assert w_arr[40:80, 40:80].mean() > 170.0
            warped.close()
    finally:
        doc_photo.close()
    print("  [PASS] Live DocAligner Pro/Fast + perspective warp + shadow clean (stamp preserved)")


def test_upscale_tiled_live_onnx() -> None:
    # Small colorful image to test seamless tiled inference with overlap=16
    small = _make_product_photo((160, 120))
    try:
        # 1. SPAN 2x (tile_size=96 forces 2x2 overlapping tiles!)
        ticks = []
        up2, info2 = upscale_image_ai(
            small,
            model_id="span_2x",
            tile_size=96,
            overlap=16,
            sharpen_pct=15,
            on_progress=lambda st: ticks.append(st),
        )
        assert up2.size == (320, 240), f"Expected 320x240, got {up2.size}"
        assert info2["tiles"] == 4
        assert len(ticks) == 4
        up2.close()

        # 2. Real-ESRGAN 4x Pro
        up4, info4 = upscale_image_ai(
            small,
            model_id=DEFAULT_UPSCALE_MODEL,
            tile_size=128,
            overlap=16,
        )
        assert up4.size == (640, 480), f"Expected 640x480, got {up4.size}"
        assert info4["scale"] == 4
        up4.close()

        # 3. Cancellation check
        cancel = threading.Event()
        cancel.set()
        try:
            upscale_image_ai(small, model_id="span_2x", cancel_event=cancel)
            raise AssertionError("Expected InterruptedError when cancel_event is set")
        except InterruptedError:
            pass
    finally:
        small.close()
    print("  [PASS] Live tiled ONNX upscaling (SPAN 2× + Real-ESRGAN 4× + cancel)")


def test_core_batch_services_and_history(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(app_config, "_CURRENT_OUTPUT_DIR", tmp_path / "out")
    monkeypatch.setattr(app_history, "_HISTORY_FILE", tmp_path / "history.json")
    core = CopyShiftCore()
    try:
        p1 = tmp_path / "item_1.jpg"
        p2 = tmp_path / "item_2.jpg"
        _make_product_photo((240, 240)).save(p1, format="JPEG", quality=92)
        _make_product_photo((240, 240)).save(p2, format="JPEG", quality=92)

        # Batch BG removal -> 2 PNGs + ZIP + History
        bg_res = core.run_ai_bg_batch(
            [p1, p2],
            AiBgBatchOptions(model_id="u2netp", bg_mode="transparent", output_format="png", auto_trim=True),
        )
        assert len(bg_res.outputs) == 2
        assert bg_res.zip_path is not None and bg_res.zip_path.is_file()
        with zipfile.ZipFile(bg_res.zip_path, "r") as zf:
            assert len(zf.namelist()) == 2
        assert bg_res.history_entry is not None

        # Batch Scan cleanup merged into single multi-page A4 PDF
        s1 = tmp_path / "doc_1.jpg"
        s2 = tmp_path / "doc_2.jpg"
        _make_phone_document_photo().save(s1, format="JPEG", quality=92)
        _make_phone_document_photo().save(s2, format="JPEG", quality=92)
        scan_res = core.run_ai_scan_batch(
            [s1, s2],
            AiScanOptions(model_id="docaligner_fast", clean_mode="color_clean", output_format="pdf", merge_pdf=True),
        )
        assert len(scan_res.outputs) == 1
        pdf_file = scan_res.output_dir / scan_res.primary.rel_path
        assert pdf_file.is_file()
        doc = pymupdf.open(str(pdf_file))
        try:
            assert len(doc) == 2, f"Expected 2-page merged A4 PDF, got {len(doc)}"
        finally:
            doc.close()

        # Single Upscale 2x
        up_res = core.run_ai_upscale_batch(
            [p1],
            AiUpscaleOptions(model_id="span_2x", output_format="jpg", sharpen_pct=10),
        )
        assert len(up_res.outputs) == 1
        out_up = up_res.output_dir / up_res.primary.rel_path
        assert out_up.is_file()
        with Image.open(out_up) as im:
            assert im.size == (480, 480)

        hist = app_history.list_history()
        assert len(hist) == 3, f"Expected 3 AI jobs in Shift History, got {len(hist)}"
    finally:
        core.shutdown()
    print("  [PASS] CopyShiftCore AI batch services, multi-page A4 PDF, ZIP & History")


def test_native_ai_studio_ui() -> None:
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    os.environ["COPYSHIFT_DISABLE_AUTO_UPDATE"] = "1"
    from PySide6.QtWidgets import QApplication

    from app.ui.main_window import CopyShiftMainWindow

    app = QApplication.instance() or QApplication(["test_ai_studio"])
    core = CopyShiftCore()
    win = CopyShiftMainWindow(core)
    try:
        win.navigate_to("ai_tools")
        ai_page = win.ai_studio_page
        for sub in ("bg", "scan", "upscale", "models"):
            ai_page._switch_mode(sub)
            app.processEvents()
        assert "9/9" in ai_page._engine_pill.text()

        # Verify Light & Dark Pro theme toggle without errors
        win.toggle_theme()
        app.processEvents()
        win.toggle_theme()
        app.processEvents()
    finally:
        win.close()
        core.shutdown()
        release_ai_session()
    print("  [PASS] Native PySide6 AiStudioPage (4 sub-tabs + Light/Dark Pro)")


if __name__ == "__main__":
    # Direct-launch compatibility for `tests/test_runner_bridge.py` (being retired
    # by the integration step): re-enter pytest on this module so the run uses the
    # same fixtures and isolation as the native pytest invocation.
    print("Running CopyShift v2.1 AI Studio verification suite...")
    exit_code = pytest.main([str(Path(__file__).resolve()), "-q"])
    if exit_code == 0:
        print("ALL AI STUDIO TESTS PASSED!")
    raise SystemExit(exit_code)
