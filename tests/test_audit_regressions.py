"""Regression & memory-leak stress tests verifying all CopyShift v2.1 audit fixes."""
from __future__ import annotations

import gc
import os
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path

import psutil
import pymupdf
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import app.config as app_config
import app.history as app_history
from app.converters.ai_bg import remove_background_to_rgba
from app.converters.ai_models import release_ai_session
from app.converters.ai_scan import clean_scan_image, warp_document_perspective
from app.converters.ai_upscale import upscale_image_ai
from app.converters.documents import convert_document_file
from app.converters.images import probe_image
from app.converters.pdf_tools import pdf_to_docx, release_pdf_memory
from app.converters.router import run_batch_job
from app.ipc import LocalIPCListener, generate_ipc_token
from app.models import AiBgBatchOptions, AiUpscaleOptions, ConversionOptions, JobStatus
from app.services import CopyShiftCore
from app.watcher import WatchFolderService


def test_watcher_seen_pruning_no_leak() -> None:
    with tempfile.TemporaryDirectory(prefix="cs_watch_leak_") as td:
        tmp = Path(td)
        wdir = tmp / "in"
        odir = tmp / "out"
        wdir.mkdir()
        odir.mkdir()
        orig_out = app_config._CURRENT_OUTPUT_DIR
        app_config._CURRENT_OUTPUT_DIR = odir
        ws = WatchFolderService(poll_interval=0.08)
        try:
            # Pre-populate 15 files before start -> all snapshotted into _seen
            created = []
            for i in range(15):
                f = wdir / f"old_{i}.txt"
                f.write_text(f"data {i}", encoding="utf-8")
                created.append(f)

            ws.configure(enabled=True, watch_dir=str(wdir), preset_id="docs_to_pdf")
            assert len(ws._seen) == 15

            # Delete all 15 files and wait 2 ticks -> _seen must be pruned back to 0!
            for f in created:
                f.unlink()
            deadline = time.monotonic() + 2.5
            while time.monotonic() < deadline and len(ws._seen) > 0:
                time.sleep(0.08)
            assert len(ws._seen) == 0, f"WatchFolderService._seen leaked {len(ws._seen)} stale paths!"
        finally:
            ws.stop(persist=False)
            app_config._CURRENT_OUTPUT_DIR = orig_out
    print("  [PASS] WatchFolderService._seen prunes disappeared files (zero RAM leak)")


def test_xml_control_chars_pdf_and_txt_to_docx() -> None:
    with tempfile.TemporaryDirectory(prefix="cs_xml_ctrl_") as td:
        tmp = Path(td)
        # 1. TXT with illegal XML 1.0 control chars (\x00, \x0b, \x1f) -> DOCX
        bad_txt = tmp / "invoice_ctrl.txt"
        bad_txt.write_bytes("Счёт №123\x00\x0b\x0c\x1f — оплачено\nИтого: 1500 ₽".encode("utf-8"))
        outs, _ = convert_document_file(bad_txt, tmp, "invoice_ctrl", "docx", ConversionOptions(target_format="docx"))
        assert len(outs) == 1 and outs[0].is_file() and outs[0].stat().st_size > 1000

        # 2. PDF containing control char text -> DOCX
        pdf_p = tmp / "ctrl.pdf"
        doc = pymupdf.open()
        page = doc.new_page()
        page.insert_text((72, 72), "CopyShift\x00Test\x0bOK", fontsize=12)
        doc.save(str(pdf_p))
        doc.close()
        outs2, _ = pdf_to_docx(pdf_p, tmp, "ctrl_out", ConversionOptions(target_format="docx"))
        assert len(outs2) == 1 and outs2[0].is_file() and outs2[0].stat().st_size > 1000
    print("  [PASS] XML 1.0 control chars sanitized cleanly in TXT/PDF -> DOCX")


def test_svg_xxe_probe_and_empty_error_dir_cleanup() -> None:
    with tempfile.TemporaryDirectory(prefix="cs_svg_dir_") as td:
        tmp = Path(td)
        xxe_svg = tmp / "xxe.svg"
        xxe_svg.write_text('<!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///C:/Windows/win.ini">]><svg>&xxe;</svg>', encoding="utf-8")
        assert probe_image(xxe_svg) == (None, None), "XXE SVG must be rejected by probe_image"

        # Total failure in run_batch_job should not leave an empty job directory behind
        orig_out = app_config._CURRENT_OUTPUT_DIR
        app_config._CURRENT_OUTPUT_DIR = tmp / "out"
        try:
            bad_img = tmp / "corrupt.jpg"
            bad_img.write_bytes(b"not a real jpeg")
            job = JobStatus(job_id="fail_cleanup_test", status="queued", total_files=1)
            res = run_batch_job(job, [("f1", bad_img, "corrupt.jpg")], ConversionOptions(target_format="png"), {})
            assert res.status == "error"
            assert not (tmp / "out" / "fail_cleanup_test").exists(), "Empty error directory was leaked!"
        finally:
            app_config._CURRENT_OUTPUT_DIR = orig_out
    print("  [PASS] SVG XXE probe guard & empty failure directory cleanup")


def test_degenerate_quad_and_cancel_cleanup() -> None:
    im = Image.new("RGB", (300, 300), (240, 240, 240))
    try:
        collinear = [(0.1, 0.1), (0.5, 0.5), (0.9, 0.9), (0.3, 0.3)]
        warped = warp_document_perspective(im, collinear, lock_a4=True)
        assert warped.size == im.size
        warped.close()
    finally:
        im.close()

    with tempfile.TemporaryDirectory(prefix="cs_ai_cancel_") as td:
        tmp = Path(td)
        orig_out = app_config._CURRENT_OUTPUT_DIR
        app_config._CURRENT_OUTPUT_DIR = tmp / "out"
        core = CopyShiftCore()
        try:
            img_p = tmp / "sample.jpg"
            Image.new("RGB", (120, 120), (100, 140, 220)).save(img_p, format="JPEG")
            ev = threading.Event()
            ev.set()
            try:
                core.run_ai_bg_batch([img_p], AiBgBatchOptions(model_id="u2netp"), cancel_event=ev)
                raise AssertionError("Expected InterruptedError")
            except InterruptedError:
                pass
            # Must not leave orphaned job folder in out/
            leftover = list((tmp / "out").glob("aibg_*")) if (tmp / "out").is_dir() else []
            assert not leftover, f"Cancelled AI job left orphaned dir: {leftover}"
        finally:
            core.shutdown()
            app_config._CURRENT_OUTPUT_DIR = orig_out
    print("  [PASS] Degenerate perspective quad safety & cancelled AI folder cleanup")


def test_ipc_socket_timeout_no_hang() -> None:
    tok = generate_ipc_token()
    listener = LocalIPCListener(token=tok, on_ingest=lambda _p, _f: None)
    port = listener.start()
    try:
        # Open a stalled TCP connection that never sends a newline
        sock = socket.create_connection(("127.0.0.1", port), timeout=1.0)
        sock.sendall(b'{"partial": true')
        t0 = time.monotonic()
        listener.stop()
        elapsed = time.monotonic() - t0
        sock.close()
        assert elapsed < 3.5, f"IPC listener hung on stalled client ({elapsed:.2f}s)"
    finally:
        listener.stop()
    print("  [PASS] IPC socket timeout prevents hung handler threads")


def test_preview_dialog_unlocks_pdf_and_ai_studio_cache() -> None:
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    os.environ["COPYSHIFT_DISABLE_AUTO_UPDATE"] = "1"
    from PySide6.QtWidgets import QApplication
    from app.ui.dialogs import NativePreviewDialog
    from app.ui.main_window import CopyShiftMainWindow

    app = QApplication.instance() or QApplication(["test_audit_ui"])
    with tempfile.TemporaryDirectory(prefix="cs_dlg_unlock_") as td:
        tmp = Path(td)
        pdf_p = tmp / "lock_check.pdf"
        doc = pymupdf.open()
        doc.new_page().insert_text((50, 50), "PDF unlock check")
        doc.save(str(pdf_p))
        doc.close()

        # Open in NativePreviewDialog and close via accept() (NOT closeEvent!)
        dlg = NativePreviewDialog(pdf_p)
        dlg.accept()
        app.processEvents()
        # On Windows, unlink() fails with PermissionError if PyMuPDF still holds the file handle!
        pdf_p.unlink()
        assert not pdf_p.exists()

        # Verify AiStudioPage thumbnail & preview caching + clean shutdown()
        img1 = tmp / "photo1.jpg"
        img2 = tmp / "photo2.jpg"
        Image.new("RGB", (320, 240), (37, 99, 235)).save(img1, format="JPEG")
        Image.new("RGB", (320, 240), (16, 185, 129)).save(img2, format="JPEG")

        core = CopyShiftCore()
        win = CopyShiftMainWindow(core)
        try:
            win.navigate_to("ai_tools")
            ai = win.ai_studio_page
            ai.add_paths([img1, img2], switch_mode="bg")
            assert len(ai._thumb_cache) == 2
            # Switching tabs reuses cached preview cleanly
            ai._switch_mode("scan")
            ai._switch_mode("upscale")
            ai._switch_mode("bg")
            assert ai._preview_cache is not None
        finally:
            win.close()
            assert len(win.ai_studio_page._thumb_cache) == 0
            assert win.ai_studio_page._preview_cache is None
    print("  [PASS] NativePreviewDialog unlocks PDF on accept() & AiStudioPage caches + shuts down cleanly")


def test_ai_pipeline_memory_stability() -> None:
    proc = psutil.Process(os.getpid())
    sample = Image.new("RGB", (240, 240), (220, 220, 215))
    d = ImageDraw.Draw(sample)
    d.rounded_rectangle((60, 40, 180, 200), radius=20, fill=(35, 85, 200))

    try:
        # Warmup once so ONNX session & allocator pools initialize
        r0 = remove_background_to_rgba(sample, model_id="u2netp")
        r0.close()
        u0, _ = upscale_image_ai(sample, model_id="span_2x", tile_size=256)
        u0.close()
        c0 = clean_scan_image(sample, mode="color_clean")
        c0.close()
        gc.collect()
        rss_before = proc.memory_info().rss

        for _ in range(6):
            r = remove_background_to_rgba(sample, model_id="u2netp")
            r.close()
            c = clean_scan_image(sample, mode="color_clean")
            c.close()
            u, _ = upscale_image_ai(sample, model_id="span_2x", tile_size=256)
            u.close()

        release_ai_session()
        release_pdf_memory()
        gc.collect()
        rss_after = proc.memory_info().rss
        delta_mb = (rss_after - rss_before) / (1024 * 1024)
        assert delta_mb < 35.0, f"AI pipeline RSS grew unexpectedly by {delta_mb:+.1f} MB!"
        print(f"  [PASS] AI pipeline 18x memory stress test (RSS delta: {delta_mb:+.1f} MB)")
    finally:
        sample.close()


if __name__ == "__main__":
    print("Running CopyShift v2.1 audit regression & memory-leak tests...")
    test_watcher_seen_pruning_no_leak()
    test_xml_control_chars_pdf_and_txt_to_docx()
    test_svg_xxe_probe_and_empty_error_dir_cleanup()
    test_degenerate_quad_and_cancel_cleanup()
    test_ipc_socket_timeout_no_hang()
    test_preview_dialog_unlocks_pdf_and_ai_studio_cache()
    test_ai_pipeline_memory_stability()
    print("ALL AUDIT REGRESSION TESTS PASSED!")
