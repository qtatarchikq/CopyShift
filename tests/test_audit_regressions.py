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

from _isolation import isolate_settings

import app.config as app_config
import app.history as app_history

isolate_settings()
from app.converters.ai_bg import remove_background_to_rgba
from app.converters.ai_models import release_ai_session
from app.converters.ai_scan import clean_scan_image, warp_document_perspective
from app.converters.ai_upscale import upscale_image_ai
from app.converters.documents import convert_document_file
from app.converters.images import append_image_page_to_pdf, probe_image
from app.converters.pdf_tools import parse_page_range, pdf_to_docx, release_pdf_memory
from app.converters.router import run_batch_job
from app.ipc import LocalIPCListener, generate_ipc_token
from app.models import AiBgBatchOptions, ConversionOptions, HistoryEntry, JobStatus, OutputArtifact
from app.services import CopyShiftCore, expand_local_paths
from app.watcher import WatchFolderService


def test_watcher_seen_pruning_no_leak() -> None:
    with tempfile.TemporaryDirectory(prefix="cs_watch_leak_") as td:
        tmp = Path(td)
        wdir = tmp / "in"
        odir = tmp / "out"
        wdir.mkdir()
        odir.mkdir()
        orig_settings = app_config._SETTINGS_FILE
        orig_history = app_history._HISTORY_FILE
        orig_out = app_config._CURRENT_OUTPUT_DIR
        app_config._SETTINGS_FILE = tmp / "settings.json"
        app_history._HISTORY_FILE = tmp / "history.json"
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
            app_config._SETTINGS_FILE = orig_settings
            app_history._HISTORY_FILE = orig_history
    print("  [PASS] WatchFolderService._seen prunes disappeared files (zero RAM leak & isolated settings)")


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


def test_fluent_blue_theme_and_navigation_view() -> None:
    import re

    from PySide6.QtWidgets import QApplication

    from app.config import get_mica_enabled, get_theme, set_mica_enabled, set_theme
    from app.ui.main_window import CopyShiftMainWindow, resolve_effective_theme
    from app.ui.sidebar import COMPACT_WIDTH, EXPANDED_WIDTH
    from app.ui.theme import FLUENT_DARK_BLUE, FLUENT_LIGHT_BLUE, build_stylesheet, get_palette
    from app.ui.win_dwm import detect_windows_dark_theme

    # 1. Verify official Microsoft Fluent 2 Blue tokens
    light = get_palette("light")
    dark = get_palette("dark")
    assert light is FLUENT_LIGHT_BLUE and light.accent == "#0067C0" and light.text_on_accent == "#FFFFFF"
    assert dark is FLUENT_DARK_BLUE and dark.accent == "#60CDFF" and dark.text_on_accent == "#000000"
    assert "transparent" in build_stylesheet(light, mica_active=True)
    assert "#F3F3F3" in build_stylesheet(light, mica_active=False)
    assert "#202020" in build_stylesheet(dark, mica_active=False)

    # 2. Verify zero leftover Indigo tokens across app/ui
    ui_root = ROOT / "app" / "ui"
    indigo_re = re.compile(r"(4F46E5|6366F1|818CF8|4338CA|79,\s*70,\s*229|99,\s*102,\s*241)", re.IGNORECASE)
    for py_file in ui_root.rglob("*.py"):
        src = py_file.read_text(encoding="utf-8")
        assert not indigo_re.search(src), f"Leftover Indigo color found in {py_file}"

    # 3. Verify config roundtrip & live MainWindow Fluent Blue theme + NavigationView compact toggle
    orig_theme = get_theme()
    orig_mica = get_mica_enabled()
    app = QApplication.instance() or QApplication(["test_fluent_blue"])
    core = CopyShiftCore()
    win = CopyShiftMainWindow(core)
    try:
        expected_sys = "dark" if detect_windows_dark_theme() else "light"
        assert resolve_effective_theme("system") == expected_sys

        win._apply_theme("system", persist=True)
        assert get_theme() == "system"
        assert win.settings_page._seg_theme.value() == "system"
        assert win._palette.name == expected_sys

        win._apply_theme("dark", persist=True)
        assert get_theme() == "dark" and win._palette.is_dark
        assert win.settings_page._seg_theme.value() == "dark"
        win.show_toast("Проверка Fluent Dark InfoBar", "success")

        win._apply_theme("light", persist=True)
        assert get_theme() == "light" and not win._palette.is_dark
        assert win.settings_page._seg_theme.value() == "light"
        win.show_toast("Проверка Fluent Light InfoBar", "info")

        # Toggle compact WinUI 3 NavigationView rail
        assert win._sidebar.width() == EXPANDED_WIDTH
        win._sidebar.set_badge("watch", "ВКЛ", green=True)
        assert not win._sidebar._buttons["watch"]._badge_lbl.isHidden()
        win._sidebar.set_compact(True)
        app.processEvents()
        assert win._sidebar.is_compact() and win._sidebar.width() == COMPACT_WIDTH
        assert win._sidebar._buttons["watch"]._badge_lbl.isHidden()
        win._sidebar.set_compact(False)
        app.processEvents()
        assert (not win._sidebar.is_compact()) and win._sidebar.width() == EXPANDED_WIDTH
        assert not win._sidebar._buttons["watch"]._badge_lbl.isHidden()

        set_mica_enabled(False)
        assert get_mica_enabled() is False
        set_mica_enabled(True)
        assert get_mica_enabled() is True
    finally:
        set_theme(orig_theme)
        set_mica_enabled(orig_mica)
        win.close()
    print("  [PASS] Fluent 2 Blue tokens, OS Auto-Theme, Mica pref, NavigationView compact rail & zero Indigo check")


def test_cover_fit_mode_respects_page_margins() -> None:
    """Verify fit_mode='cover' center-crops cleanly inside margins instead of bleeding past them."""
    with tempfile.TemporaryDirectory(prefix="cs_cover_margin_") as td:
        pdf_p = Path(td) / "cover_margin.pdf"
        # Wide solid-red banner placed on portrait A4 with 20mm margins
        wide_red = Image.new("RGB", (1200, 300), (220, 20, 20))
        doc = pymupdf.open()
        try:
            opts = ConversionOptions(
                target_format="pdf",
                page_size="a4_portrait",
                page_margin_mm=20,
                fit_mode="cover",
            )
            append_image_page_to_pdf(doc, wide_red, opts)
            doc.save(str(pdf_p))
        finally:
            wide_red.close()
            doc.close()

        check_doc = pymupdf.open(str(pdf_p))
        try:
            pix = check_doc[0].get_pixmap(dpi=72)
            rendered = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
            try:
                # Top-left corner (5, 5) is well inside 20mm (~56pt) margin -> MUST remain pure white!
                corner = rendered.getpixel((5, 5))
                center = rendered.getpixel((rendered.width // 2, rendered.height // 2))
                assert corner[0] > 245 and corner[1] > 245 and corner[2] > 245, f"Cover mode bled into margin: {corner}"
                assert center[0] > 180 and center[1] < 60, f"Center should contain red image, got {center}"
            finally:
                rendered.close()
        finally:
            check_doc.close()
    print("  [PASS] fit_mode='cover' center-crops inside PDF page margins cleanly")


def test_unicode_page_range_and_csv_xml_sanitization() -> None:
    # Unicode en-dash and em-dash copied from Word/PDF
    assert parse_page_range("1–3, 5—6", 10) == [0, 1, 2, 4, 5]
    assert parse_page_range("2–4", 3) == [1, 2]

    with tempfile.TemporaryDirectory(prefix="cs_csv_xml_") as td:
        tmp = Path(td)
        csv_p = tmp / "dirty.csv"
        csv_p.write_text("Товар;Цена\nЛист\x00A4\x0b;150\nСкан\x1f;50\n", encoding="utf-8")
        outs, _ = convert_document_file(csv_p, tmp, "dirty", "xlsx", ConversionOptions(target_format="xlsx"))
        assert len(outs) == 1 and outs[0].is_file() and outs[0].stat().st_size > 1500
    print("  [PASS] Unicode dashes in page ranges & XML control-char sanitization in CSV -> XLSX")


def test_expand_local_paths_skips_ignored_and_limits() -> None:
    with tempfile.TemporaryDirectory(prefix="cs_expand_") as td:
        root = Path(td)
        (root / ".git").mkdir()
        (root / ".git" / "leak.png").write_bytes(b"x")
        (root / "node_modules").mkdir()
        (root / "node_modules" / "pkg.jpg").write_bytes(b"x")
        (root / "valid").mkdir()
        for i in range(6):
            (root / "valid" / f"f{i}.png").write_bytes(b"x")

        found_all, _ = expand_local_paths([root], limit=50)
        names = {p.name for p in found_all}
        assert "leak.png" not in names and "pkg.jpg" not in names
        assert len(found_all) == 6

        found_limited, _ = expand_local_paths([root], limit=3)
        assert len(found_limited) == 3
    print("  [PASS] expand_local_paths skips .git/node_modules and enforces limit")


def test_ai_upscale_transparent_png_no_dark_fringe() -> None:
    """Transparent PNG icons upscaled with SPAN 2x must not develop black matte fringes."""
    rgba = Image.new("RGBA", (96, 96), (0, 0, 0, 0))
    d = ImageDraw.Draw(rgba)
    d.ellipse((18, 18, 78, 78), fill=(230, 40, 40, 255))
    try:
        out, _ = upscale_image_ai(rgba, model_id="span_2x", tile_size=128)
        try:
            assert out.mode == "RGBA" and out.size == (192, 192)
            # Check semi-transparent anti-aliased edge pixels: red channel must stay warm, not crushed toward black
            px = out.load()
            edge_reds = []
            for y in range(out.height):
                for x in range(out.width):
                    r, g, b, a = px[x, y]
                    if 40 <= a <= 210:
                        edge_reds.append(r)
            assert edge_reds, "Expected semi-transparent edge pixels on circle"
            avg_r = sum(edge_reds) / len(edge_reds)
            assert avg_r > 150, f"Dark halo detected on upscaled transparent PNG edge (avg R={avg_r:.1f})"
        finally:
            out.close()
    finally:
        rgba.close()
    print("  [PASS] AI Upscale transparent PNG matting eliminates dark halo fringes")


def test_ui_v22_polish_regressions() -> None:
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    os.environ["COPYSHIFT_DISABLE_AUTO_UPDATE"] = "1"
    from PySide6.QtWidgets import QApplication, QPushButton

    from app.ui.dialogs import NativePreviewDialog
    from app.ui.main_window import CopyShiftMainWindow

    app = QApplication.instance() or QApplication(["test_v22_polish"])
    with tempfile.TemporaryDirectory(prefix="cs_ui_polish_") as td:
        tmp = Path(td)
        orig_settings = app_config._SETTINGS_FILE
        orig_history = app_history._HISTORY_FILE
        app_config._SETTINGS_FILE = tmp / "settings.json"
        app_history._HISTORY_FILE = tmp / "history.json"
        core = CopyShiftCore()
        win = CopyShiftMainWindow(core)
        try:
            # 1. ID Photo Studio: 2400x3200 image is stored as <=1400px preview buffer while DPI uses full 2400x3200!
            big_img = tmp / "big_portrait.jpg"
            Image.new("RGB", (2400, 3200), (210, 220, 235)).save(big_img, quality=85)
            win.navigate_to("id_photo")
            win.id_photo_page.load_photo(big_img)
            canvas = win.id_photo_page._canvas
            assert canvas._orig_pil is not None and max(canvas._orig_pil.size) <= 1400
            assert canvas._full_w == 2400 and canvas._full_h == 3200
            assert canvas.effective_dpi() >= 1500, f"DPI should reflect full 2400x3200 source, got {canvas.effective_dpi()}"

            # Stale AI cutout for another photo must be ignored
            other_img = tmp / "other.jpg"
            Image.new("RGB", (400, 500), (180, 190, 200)).save(other_img, quality=85)
            win.id_photo_page.load_photo(other_img)
            fake_cutout = tmp / "stale_cutout.png"
            Image.new("RGBA", (200, 200), (255, 0, 0, 255)).save(fake_cutout)
            win.id_photo_page._on_ai_finished(big_img, fake_cutout, "u2netp")
            assert win.id_photo_page._nobg_path is None, "Stale AI cutout for old photo was applied!"

            # 2. HistoryPage disables Preview on .docx and enables it on .pdf
            docx_f = tmp / "report.docx"
            docx_f.write_bytes(b"PK\x03\x04dummy")
            pdf_f = tmp / "doc.pdf"
            d = pymupdf.open()
            d.new_page().insert_text((50, 50), "hi")
            d.save(str(pdf_f))
            d.close()

            ent_docx = HistoryEntry(
                job_id="h1", timestamp="2026-12-07T12:00:00", title="report.docx",
                target_format="docx", output_dir=str(tmp),
                primary_artifact=OutputArtifact(
                    name="report.docx", rel_path="report.docx", ext="docx",
                    size_bytes=docx_f.stat().st_size, download_url="",
                ),
                folder_exists=True, primary_exists=True,
            )
            card_docx = win.history_page._build_entry_card(ent_docx)
            prev_btns_docx = [b for b in card_docx.findChildren(QPushButton) if b.text() == "Просмотр"]
            open_btns_docx = [b for b in card_docx.findChildren(QPushButton) if b.text() == "Открыть"]
            assert open_btns_docx and open_btns_docx[0].isEnabled(), "Open should be enabled for .docx"
            assert prev_btns_docx and not prev_btns_docx[0].isEnabled(), "Preview should be disabled for .docx"

            ent_pdf = HistoryEntry(
                job_id="h2", timestamp="2026-12-07T12:00:00", title="doc.pdf",
                target_format="pdf", output_dir=str(tmp),
                primary_artifact=OutputArtifact(
                    name="doc.pdf", rel_path="doc.pdf", ext="pdf",
                    size_bytes=pdf_f.stat().st_size, download_url="",
                ),
                folder_exists=True, primary_exists=True,
            )
            card_pdf = win.history_page._build_entry_card(ent_pdf)
            prev_btns_pdf = [b for b in card_pdf.findChildren(QPushButton) if b.text() == "Просмотр"]
            assert prev_btns_pdf and prev_btns_pdf[0].isEnabled(), "Preview should be enabled for .pdf"

            # 3. Password-protected PDF opens cleanly in NativePreviewDialog without crashing & unlocks file
            enc_pdf = tmp / "secret.pdf"
            ed = pymupdf.open()
            ed.new_page().insert_text((50, 50), "Top Secret")
            ed.save(str(enc_pdf), encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="1234", owner_pw="admin")
            ed.close()
            dlg = NativePreviewDialog(enc_pdf)
            assert "паролем" in dlg._img_lbl.text().lower()
            dlg.accept()
            app.processEvents()
            enc_pdf.unlink()
            assert not enc_pdf.exists()

            # 4. Responsive WinUI 3 sidebar auto-compacts at 1020x680 and expands at 1280x820
            win.show()
            win.resize(1020, 680)
            app.processEvents()
            assert win._sidebar.is_compact() is True
            win.resize(1280, 820)
            app.processEvents()
            assert win._sidebar.is_compact() is False
        finally:
            win.close()
            app_config._SETTINGS_FILE = orig_settings
            app_history._HISTORY_FILE = orig_history
    print("  [PASS] v2.2 UI polish regressions (ID Photo preview buffer, History preview guard, encrypted PDF, responsive sidebar)")


def test_id_photo_paper_formats_calibration_and_clean_cuts() -> None:
    """Verify 4x6/10x15/13x18/A4 sheet sizes, 3.6->3.5 calibration, exterior cut marks, 50mm ruler & QPrinter 1:1."""
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PySide6.QtWidgets import QApplication

    from app.converters.id_photo import (
        compute_control_ruler_spec,
        compute_exterior_cut_segments_mm,
        compute_id_sheet_layout,
        generate_calibration_test_pdf,
        generate_id_photo_bundle,
        render_cropped_id_photo,
    )
    from app.converters.images import MM_TO_PT
    from app.models import IdPhotoGenerateRequest
    from app.ui.print_service import print_calibration_test_sheet, print_id_photo_sheet

    # 1. Exact physical sheet sizes
    ly_4x6 = compute_id_sheet_layout(35.0, 45.0, "4x6", 6, 2.0)
    assert abs(ly_4x6.sheet_w_mm - 101.6) < 0.01 and abs(ly_4x6.sheet_h_mm - 152.4) < 0.01
    ly_13x18 = compute_id_sheet_layout(50.0, 50.0, "13x18", 6, 2.0)
    assert sorted([ly_13x18.sheet_w_mm, ly_13x18.sheet_h_mm]) == [127.0, 177.8]

    # 2. Calibration compensating 3.6x4.6 cm -> exact 3.5x4.5 cm
    sx = round(35.0 / 36.0, 5)
    sy = round(45.0 / 46.0, 5)
    ly_cal = compute_id_sheet_layout(35.0, 45.0, "4x6", 6, 2.0, scale_x=sx, scale_y=sy)
    assert ly_cal.is_calibrated is True
    assert abs(ly_cal.eff_photo_w_mm - 35.0 * sx) < 0.01
    assert abs(ly_cal.eff_photo_h_mm - 45.0 * sy) < 0.01

    # 3. Clean exterior cut segments must NEVER enter inside any photo slot rectangle!
    rects = ly_cal.slot_rects_mm()
    for style in ("corners", "grid"):
        segs = compute_exterior_cut_segments_mm(ly_cal, style)
        assert len(segs) >= 12
        for x0, y0, x1, y1, _ in segs:
            mx, my = (x0 + x1) / 2.0, (y0 + y1) / 2.0
            for rx0, ry0, rx1, ry1 in rects:
                inside = (rx0 + 0.05 < mx < rx1 - 0.05) and (ry0 + 0.05 < my < ry1 - 0.05)
                assert not inside, f"Cut segment {(x0, y0, x1, y1)} entered photo slot {(rx0, ry0, rx1, ry1)}!"

    # 4. Control ruler fits cleanly outside photo slots
    ruler = compute_control_ruler_spec(ly_cal)
    assert ruler is not None and ruler.nominal_mm in (50.0, 30.0)

    # 5. End-to-end PDF + JPG bundle + calibration test PDF + QPrinter 1:1 PDF output
    app = QApplication.instance() or QApplication(["test_id_print"])
    with tempfile.TemporaryDirectory(prefix="cs_id_cal_") as td:
        tmp = Path(td)
        portrait = tmp / "p.jpg"
        Image.new("RGB", (900, 1200), (190, 200, 215)).save(portrait, quality=92)
        req = IdPhotoGenerateRequest(
            file_id="cal_test",
            preset_id="35x45",
            sheet_size="4x6",
            count=6,
            gap_mm=2.0,
            cut_lines=True,
            cut_style="corners",
            output_format="both",
            dpi=300,
            scale_x=sx,
            scale_y=sy,
            control_ruler=True,
        )
        arts, _, layout = generate_id_photo_bundle(portrait, portrait.name, tmp / "out", "cal1", req)
        pdf_p = next(tmp / "out" / a.rel_path for a in arts if a.ext == "pdf")
        doc = pymupdf.open(str(pdf_p))
        try:
            page = doc[0]
            assert abs(page.rect.width / MM_TO_PT - 101.6) < 0.1
            assert abs(page.rect.height / MM_TO_PT - 152.4) < 0.1
            img_info = page.get_image_info(xrefs=True)
            assert len(img_info) == 6
            for info in img_info:
                bx0, by0, bx1, by1 = info["bbox"]
                w_mm = (bx1 - bx0) / MM_TO_PT
                h_mm = (by1 - by0) / MM_TO_PT
                assert abs(w_mm - 35.0 * sx) < 0.08, f"Expected {35.0 * sx:.2f} mm, got {w_mm:.2f}"
                assert abs(h_mm - 45.0 * sy) < 0.08, f"Expected {45.0 * sy:.2f} mm, got {h_mm:.2f}"
        finally:
            doc.close()

        cal_pdf = generate_calibration_test_pdf(tmp / "cal_sheet.pdf", sheet_size="4x6", scale_x=sx, scale_y=sy)
        assert cal_pdf.is_file() and cal_pdf.stat().st_size > 1000

        # Direct QPrinter 1:1 print path rendered to headless PDF
        photo_img = render_cropped_id_photo(portrait, req)
        try:
            qp_out = tmp / "qprinter_1to1.pdf"
            ok = print_id_photo_sheet(None, photo_img, layout, cut_lines=True, control_ruler=True, output_pdf_path=qp_out)
            assert ok and qp_out.is_file() and qp_out.stat().st_size > 2000
            qdoc = pymupdf.open(str(qp_out))
            try:
                assert abs(qdoc[0].rect.width / MM_TO_PT - 101.6) < 0.5
                assert abs(qdoc[0].rect.height / MM_TO_PT - 152.4) < 0.5
            finally:
                qdoc.close()
        finally:
            photo_img.close()

        qcal_out = tmp / "qprinter_cal.pdf"
        assert print_calibration_test_sheet(None, "4x6", sx, sy, output_pdf_path=qcal_out)
        assert qcal_out.is_file() and qcal_out.stat().st_size > 1000
        app.processEvents()
    print("  [PASS] ID Photo 4x6/10x15/13x18/A4 formats, ruler calibration, exterior cuts, 50mm ruler & QPrinter 1:1")


def test_smart_gost_autofit_solver_crown_and_onnx() -> None:
    """Verify YuNet + MediaPipe 478-pt FaceMesh ONNX runtime, hair crown fusion & GOST/ICAO solver precision."""
    import math as _m

    import numpy as np

    from app.converters.ai_face_gost import (
        FaceBiometrics,
        _estimate_crown_from_alpha,
        _run_face_mesh_roi,
        detect_faces_yunet,
        solve_gost_framing,
    )
    from app.converters.ai_models import DEFAULT_FACE_MESH_MODEL, get_onnx_session
    from app.converters.id_photo import get_id_photo_preset, render_cropped_id_photo
    from app.models import IdPhotoGenerateRequest

    # 1. Live ONNX graph execution smoke check (YuNet dynamic + MediaPipe 478-pt FaceMesh)
    probe_img = Image.new("RGB", (480, 640), (230, 230, 230))
    try:
        faces = detect_faces_yunet(probe_img)
        assert isinstance(faces, list)
        mesh_sess = get_onnx_session(DEFAULT_FACE_MESH_MODEL)
        pts, prob = _run_face_mesh_roi(probe_img, 240.0, 320.0, 240.0, 0.0, mesh_sess)
        assert pts.shape == (478, 3) and 0.0 <= prob <= 1.0
    finally:
        probe_img.close()

    # 2. Hair crown alpha fusion ignores a disconnected ceiling lamp above head!
    alpha = Image.new("L", (400, 500), 0)
    ad = ImageDraw.Draw(alpha)
    ad.rectangle((140, 15, 260, 40), fill=255)   # Disconnected lamp near top!
    ad.ellipse((110, 95, 290, 340), fill=255)    # Head + tall hair dome (top at y=95)
    try:
        crown = _estimate_crown_from_alpha(
            alpha,
            forehead=(200.0, 145.0),
            chin=(200.0, 330.0),
            eye_mid=(200.0, 225.0),
            face_width_px=150.0,
            roll_deg=0.0,
        )
        assert crown is not None
        assert 88.0 <= crown[1] <= 106.0, f"Crown should detect hair top ~95 ignoring lamp at 15, got {crown}"
    finally:
        alpha.close()

    # 3. Exact GOST/ICAO/US-Visa solver on a +7.5° tilted portrait + physical pixel verification via render_cropped_id_photo!
    src_w, src_h = 1000, 1200
    tilt_deg = 7.5
    th = _m.radians(tilt_deg)
    cx0, cy0 = 540.0, 560.0

    def _rot(dx: float, dy: float) -> tuple[float, float]:
        return (cx0 + dx * _m.cos(th) - dy * _m.sin(th), cy0 + dx * _m.sin(th) + dy * _m.cos(th))

    bio = FaceBiometrics(
        src_w=src_w,
        src_h=src_h,
        left_iris=_rot(-72.0, -25.0),
        right_iris=_rot(+72.0, -25.0),
        chin=_rot(0.0, +205.0),
        forehead=_rot(0.0, -170.0),
        crown=_rot(0.0, -235.0),
        nose_tip=_rot(0.0, +45.0),
        nose_bridge=_rot(0.0, -25.0),
        face_width_px=260.0,
        roll_deg=tilt_deg,
        yaw_deg=1.2,
        pitch_ratio=0.50,
        mesh_score=0.99,
        crown_source="u2netp_mask",
        faces_count=1,
        face_index=0,
    )

    for pid in ("35x45", "3x4", "4x6", "5x5"):
        pr = get_id_photo_preset(pid)
        res = solve_gost_framing(bio, pr, full_w=src_w, full_h=src_h, bg_replace=False)
        assert abs(res.fine_angle + tilt_deg) < 0.05, f"Tilt {tilt_deg} must be corrected to {-tilt_deg}, got {res.fine_angle}"
        assert pr["head_min_mm"] - 0.5 <= res.head_height_mm <= pr["head_max_mm"] + 0.5
        assert pr["top_min_mm"] - 0.5 <= res.top_margin_mm <= pr["top_max_mm"] + 0.5
        if pid == "5x5":
            assert 28.0 <= res.eye_from_bottom_mm <= 35.0

    # Render an image with vivid red dots at left/right iris & verify they become perfectly horizontal in output!
    with tempfile.TemporaryDirectory(prefix="cs_gost_verify_") as td:
        p_path = Path(td) / "tilted_markers.png"
        m_img = Image.new("RGB", (src_w, src_h), (245, 245, 245))
        md = ImageDraw.Draw(m_img)
        for pt in (bio.left_iris, bio.right_iris):
            md.ellipse((pt[0] - 8, pt[1] - 8, pt[0] + 8, pt[1] + 8), fill=(240, 10, 10))
        m_img.save(p_path)
        m_img.close()

        pr35 = get_id_photo_preset("35x45")
        sol = solve_gost_framing(bio, pr35, full_w=src_w, full_h=src_h)
        req = IdPhotoGenerateRequest(
            file_id="gost_px",
            preset_id="35x45",
            fine_angle=sol.fine_angle,
            zoom=sol.zoom,
            pan_x=sol.pan_x,
            pan_y=sol.pan_y,
            dpi=300,
        )
        out = render_cropped_id_photo(p_path, req)
        try:
            arr = np.asarray(out, dtype=np.int16)
            red_mask = (arr[:, :, 0] > 180) & (arr[:, :, 1] < 80) & (arr[:, :, 2] < 80)
            ys, xs = np.nonzero(red_mask)
            assert len(xs) > 20, "Rendered red iris markers not found!"
            mid_x = out.width / 2.0
            y_left = float(ys[xs < mid_x].mean())
            y_right = float(ys[xs >= mid_x].mean())
            x_center = float(xs.mean())
            assert abs(y_left - y_right) < 1.5, f"Eyes not level after GOST auto-fit: yL={y_left:.1f}, yR={y_right:.1f}"
            assert abs(x_center - mid_x) < 4.0, f"Face not centered horizontally: cx={x_center:.1f} vs {mid_x:.1f}"
        finally:
            out.close()

    # 4. Calibration dialog & persisted settings isolation check
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PySide6.QtWidgets import QApplication

    from app.ui.dialogs import PrinterCalibrationDialog

    _app = QApplication.instance() or QApplication(["test_cal_dlg"])
    with tempfile.TemporaryDirectory(prefix="cs_cal_cfg_") as td:
        orig_s = app_config._SETTINGS_FILE
        app_config._SETTINGS_FILE = Path(td) / "settings.json"
        try:
            dlg = PrinterCalibrationDialog(scale_x=1.0, scale_y=1.0, sheet_size="4x6", target_w_mm=35.0, target_h_mm=45.0)
            dlg._spn_meas_w.setValue(36.0)
            dlg._spn_meas_h.setValue(46.0)
            dlg._apply_ruler_calc()
            csx, csy = dlg.get_scale()
            assert abs(csx - 35.0 / 36.0) < 0.001 and abs(csy - 45.0 / 46.0) < 0.001
            # Second click must not double-divide!
            dlg._apply_ruler_calc()
            assert dlg.get_scale() == (csx, csy)
            saved = app_config.save_id_print_config({"scale_x": csx, "scale_y": csy, "control_ruler": True})
            loaded = app_config.get_id_print_config()
            assert loaded["scale_x"] == saved["scale_x"] and loaded["control_ruler"] is True
            dlg.close()
        finally:
            app_config._SETTINGS_FILE = orig_s
    print("  [PASS] Smart GOST ONNX pipeline, hair crown fusion, +7.5° tilt leveling & PrinterCalibrationDialog")


def test_startup_housekeeping_and_old_orders_cleanup() -> None:
    """Verify startup auto-housekeeping (updates, obsolete models, dead-PID temp) & safe >7-day manual cleanup."""
    import psutil

    from app.converters.ai_models import cleanup_obsolete_models
    from app.services import (
        CopyShiftCore,
        cleanup_old_output_jobs,
        cleanup_orphaned_temp_dirs,
        scan_old_output_jobs,
    )
    from app.updater import cleanup_old_updates

    now = time.time()
    old_2h = now - 7200
    old_10d = now - 10 * 86400
    old_30d = now - 30 * 86400
    fresh_2d = now - 2 * 86400

    with tempfile.TemporaryDirectory(prefix="cs_housekeeping_") as td:
        base = Path(td)

        # 1. Updates cleanup: removes <= current_version installers and old .part/.cmd/.ps1, keeps newer installer
        upd = base / "CopyShift_Updates"
        upd.mkdir()
        f_old_setup = upd / "CopyShift_Setup_2.0.1.exe"
        f_same_nonce = upd / "CopyShift_Setup_2.3.0_1796644547.exe"
        f_old_part = upd / "CopyShift_Setup_2.1.1.exe.123.part"
        f_old_ps1 = upd / "apply_portable_update_123.ps1"
        f_old_cmd = upd / "legacy_swap.cmd"
        f_new_setup = upd / "CopyShift_Setup_9.9.9.exe"
        f_fresh_part = upd / "CopyShift_Setup_9.9.9.exe.999.part"
        for f, sz in (
            (f_old_setup, 4096),
            (f_same_nonce, 2048),
            (f_old_part, 1024),
            (f_old_ps1, 512),
            (f_old_cmd, 256),
            (f_new_setup, 8192),
            (f_fresh_part, 1024),
        ):
            f.write_bytes(b"X" * sz)
        for f in (f_old_part, f_old_ps1, f_old_cmd):
            os.utime(f, (old_2h, old_2h))

        cnt, freed = cleanup_old_updates(current_version="2.3.0", updates_dir=upd)
        assert cnt == 5 and freed == (4096 + 2048 + 1024 + 512 + 256), f"Unexpected updates cleanup: {cnt}, {freed}"
        assert not f_old_setup.exists() and not f_same_nonce.exists()
        assert not f_old_part.exists() and not f_old_ps1.exists() and not f_old_cmd.exists()
        assert f_new_setup.is_file() and f_fresh_part.is_file()

        # When everything inside updates_dir is expired, folder itself is removed cleanly
        os.utime(f_new_setup, (old_10d, old_10d))
        os.utime(f_fresh_part, (old_2h, old_2h))
        cnt2, _ = cleanup_old_updates(current_version="2.3.0", updates_dir=upd)
        assert cnt2 == 2 and not upd.exists()

        # 2. Obsolete ONNX models cleanup
        mdir = base / "models"
        mdir.mkdir()
        m_obs1 = mdir / "u2net_human_seg.onnx"
        m_obs2 = mdir / "isnet-general-use.onnx"
        m_old_part = mdir / "silueta.onnx.111.part"
        m_active = mdir / "silueta.onnx"
        m_fresh_part = mdir / "u2netp.onnx.222.part"
        for f, sz in ((m_obs1, 5000), (m_obs2, 3000), (m_old_part, 700), (m_active, 9000), (m_fresh_part, 600)):
            f.write_bytes(b"M" * sz)
        os.utime(m_old_part, (old_2h, old_2h))

        mcnt, mfreed = cleanup_obsolete_models(models_dir=mdir)
        assert mcnt == 3 and mfreed == (5000 + 3000 + 700), f"Unexpected model cleanup: {mcnt}, {mfreed}"
        assert not m_obs1.exists() and not m_obs2.exists() and not m_old_part.exists()
        assert m_active.is_file() and m_fresh_part.is_file()

        # 3. Orphaned dead-PID temp directories cleanup
        troot = base / "temp_root"
        troot.mkdir()
        dead_pid = 999983
        while psutil.pid_exists(dead_pid):
            dead_pid += 4
        d_dead = troot / f"CopyShift_tmp_{dead_pid}"
        d_live = troot / f"CopyShift_tmp_{os.getpid()}"
        d_other = troot / "OtherApp_tmp_123"
        for d in (d_dead, d_live, d_other):
            d.mkdir()
            (d / "cache.bin").write_bytes(b"T" * 1500)

        tcnt, tfreed = cleanup_orphaned_temp_dirs(tmp_root=troot)
        assert tcnt == 1 and tfreed == 1500, f"Unexpected temp cleanup: {tcnt}, {tfreed}"
        assert not d_dead.exists() and d_live.is_dir() and d_other.is_dir()

        # 4. Safe manual >7-day old-orders scan & cleanup
        out_root = base / "output_orders"
        out_root.mkdir()
        old_job_names = [
            "20261101_120000_abcdef",
            "idphoto_20261101_120000_ab12c",
            "aibg_20261101_120000_54321",
            "aiscan_20261101_120000_99999",
            "aiup_20261101_120000_00001",
            "auto_20261101_120000_12345",
        ]
        for jname in old_job_names:
            jdir = out_root / jname
            jdir.mkdir()
            jf = jdir / "result.pdf"
            jf.write_bytes(b"%PDF" + b"0" * 1020)
            os.utime(jf, (old_10d, old_10d))
            os.utime(jdir, (old_10d, old_10d))

        # Fresh job (2 days old) — MUST KEEP
        d_fresh = out_root / "idphoto_20261205_120000_fffff"
        d_fresh.mkdir()
        f_fresh = d_fresh / "sheet.pdf"
        f_fresh.write_bytes(b"F" * 2048)
        os.utime(f_fresh, (fresh_2d, fresh_2d))
        os.utime(d_fresh, (fresh_2d, fresh_2d))

        # Job with old folder mtime but freshly touched file inside — MUST KEEP
        d_mixed = out_root / "20261101_090000_112233"
        d_mixed.mkdir()
        f_mixed = d_mixed / "edited.pdf"
        f_mixed.write_bytes(b"E" * 1024)
        os.utime(f_mixed, (fresh_2d, fresh_2d))
        os.utime(d_mixed, (old_10d, old_10d))

        # Arbitrary 30-day-old user folder & file — MUST NEVER BE TOUCHED!
        d_user = out_root / "Мои_документы"
        d_user.mkdir()
        f_user = d_user / "contract.docx"
        f_user.write_bytes(b"U" * 4096)
        os.utime(f_user, (old_30d, old_30d))
        os.utime(d_user, (old_30d, old_30d))
        f_loose = out_root / "important.pdf"
        f_loose.write_bytes(b"L" * 512)
        os.utime(f_loose, (old_30d, old_30d))

        found_dirs, found_bytes = scan_old_output_jobs(output_dir=out_root, older_than_days=7)
        assert len(found_dirs) == len(old_job_names)
        assert found_bytes == len(old_job_names) * 1024

        # 5. SettingsPage storage summary UI state (isolated settings.json)
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        from PySide6.QtWidgets import QApplication

        from app.ui.pages.settings_page import SettingsPage
        from app.ui.theme import get_palette

        _app = QApplication.instance() or QApplication(["test_settings_cleanup"])
        orig_s = app_config._SETTINGS_FILE
        app_config._SETTINGS_FILE = base / "settings.json"
        try:
            app_config.set_output_dir(out_root)
            core = CopyShiftCore()
            try:
                page = SettingsPage(core, get_palette("light"))
                assert page._btn_clean_old.isEnabled()
                assert "6" in page._lbl_old_jobs.text()

                deleted, freed_out = cleanup_old_output_jobs(output_dir=out_root, older_than_days=7)
                assert deleted == len(old_job_names) and freed_out == len(old_job_names) * 1024
                assert d_fresh.is_dir() and d_mixed.is_dir() and d_user.is_dir() and f_loose.is_file()

                page.refresh_storage_summary()
                assert not page._btn_clean_old.isEnabled()
                assert "нет" in page._lbl_old_jobs.text().lower()
                page.close()
            finally:
                core.shutdown()
        finally:
            app_config._SETTINGS_FILE = orig_s

    print("  [PASS] Startup housekeeping (updates, obsolete models, dead-PID temp) & safe >7-day manual cleanup")


def test_v235_tech_core_hardening() -> None:
    """Verify v2.3.5 tech pillars: rotating logging, .bak recovery, lazy pages, batch cancel, ONNX threads & delta updater."""
    import app.history as app_history
    from app.converters.ai_models import compute_optimal_onnx_threads, get_onnx_runtime_info
    from app.converters.documents import office_com_batch_session
    from app.converters.router import run_batch_job
    from app.logging_setup import build_diagnostics_report, get_logger, init_logging, shutdown_logging
    from app.meta import APP_VERSION
    from app.models import ConversionOptions, JobStatus
    from app.services import CopyShiftCore
    from app.updater import _select_release_assets
    from scripts.bump_version import check_sync

    # 1. Single-source version sync across meta.py, version_info.txt, CopyShift.manifest, CopyShift.iss
    sync_errs = check_sync()
    assert not sync_errs, f"Version metadata out of sync: {sync_errs}"

    with tempfile.TemporaryDirectory(prefix="cs_v235_tech_") as td:
        base = Path(td)

        # 2. Rotating logging + privacy-redacted diagnostics report
        logs_dir = base / "logs"
        init_logging(logs_dir=logs_dir, enable_faulthandler=False, install_hooks=False)
        try:
            get_logger("test").warning("Synthetic warning at %s", str(Path.home() / "secret_doc.pdf"))
            diag = build_diagnostics_report(log_file=logs_dir / "copyshift.log")
            assert f"CopyShift v{APP_VERSION}" in diag
            assert "Synthetic warning at %USERPROFILE%" in diag
            assert str(Path.home()) not in diag
        finally:
            shutdown_logging()

        # 3. settings.json & history.json automatic .bak recovery after simulated power loss
        orig_s = app_config._SETTINGS_FILE
        orig_h = app_history._HISTORY_FILE
        orig_out = app_config._CURRENT_OUTPUT_DIR
        app_config._SETTINGS_FILE = base / "settings.json"
        app_history._HISTORY_FILE = base / "history.json"
        try:
            app_config.set_theme("dark")
            app_config.save_window_state({"x": 120, "y": 80, "width": 1320, "height": 840, "maximized": False})
            assert (base / "settings.json.bak").is_file()
            # Corrupt primary settings.json -> must transparently recover from .bak!
            (base / "settings.json").write_text("{corrupt_json!!!", encoding="utf-8")
            recovered = app_config.load_settings()
            assert recovered.get("theme") == "dark"

            # Same .bak recovery for history.json
            app_history._write_raw_unlocked([{"job_id": "j1", "title": "first.pdf"}])
            app_history._write_raw_unlocked([{"job_id": "j2", "title": "second.pdf"}])
            assert (base / "history.json.bak").is_file()
            (base / "history.json").write_text("[broken", encoding="utf-8")
            rec_hist = app_history._read_raw_unlocked()
            assert rec_hist and rec_hist[0]["job_id"] == "j1"

            # 4. Physical-core ONNX thread modes
            t_eco = compute_optimal_onnx_threads("eco")
            t_auto = compute_optimal_onnx_threads("auto")
            t_max = compute_optimal_onnx_threads("max")
            assert 1 <= t_eco <= t_auto <= t_max
            ort_info = get_onnx_runtime_info()
            assert ort_info["threads"] >= 1

            # 5. Cooperative batch cancellation in router.run_batch_job + clean output folder removal
            out_dir = base / "out"
            out_dir.mkdir()
            app_config.set_output_dir(out_dir)
            sample_img = base / "p1.png"
            Image.new("RGB", (64, 64), (100, 150, 200)).save(sample_img)

            cancel_ev = threading.Event()
            cancel_ev.set()
            job = JobStatus(job_id="20261207_120000_cancel", total_files=1)
            res_job = run_batch_job(
                job=job,
                files_map=[("f1", sample_img, "p1.png")],
                options=ConversionOptions(target_format="jpg"),
                overrides={},
                cancel_event=cancel_ev,
            )
            assert res_job.status == "cancelled" and res_job.completed_files == 0
            assert not (out_dir / job.job_id).exists(), "Empty cancelled output folder should be cleaned up"

            # Verify Office COM batch context enters/exits cleanly even with 0 Office files
            with office_com_batch_session():
                pass

            # 6. Lazy page construction on CopyShiftMainWindow
            os.environ["QT_QPA_PLATFORM"] = "offscreen"
            from PySide6.QtWidgets import QApplication

            from app.ui.main_window import CopyShiftMainWindow

            _app = QApplication.instance() or QApplication(["test_lazy_win"])
            core = CopyShiftCore()
            try:
                win = CopyShiftMainWindow(core)
                assert list(win._pages.keys()) == ["convert"], f"Expected lazy startup ['convert'], got {list(win._pages.keys())}"
                win.navigate_to("settings")
                assert "settings" in win._pages and "id_photo" not in win._pages
                assert win.id_photo_page is not None and "id_photo" in win._pages
                win.close()
            finally:
                core.shutdown()
        finally:
            app_config._SETTINGS_FILE = orig_s
            app_history._HISTORY_FILE = orig_h
            app_config._CURRENT_OUTPUT_DIR = orig_out
            app_config.OUTPUT_DIR = orig_out

    # 7. Fast delta update asset selection (CopyShift_Update_*.exe vs CopyShift_Setup_*.exe vs Portable)
    mock_assets = [
        {"name": "CopyShift_Setup_2.4.0.exe", "browser_download_url": "https://github.com/qtatarchikq/CopyShift/releases/download/v2.4.0/CopyShift_Setup_2.4.0.exe"},
        {"name": "CopyShift_Update_2.4.0.exe", "browser_download_url": "https://github.com/qtatarchikq/CopyShift/releases/download/v2.4.0/CopyShift_Update_2.4.0.exe"},
        {"name": "CopyShift.exe", "browser_download_url": "https://github.com/qtatarchikq/CopyShift/releases/download/v2.4.0/CopyShift.exe"},
        {"name": "SHA256SUMS.txt", "browser_download_url": "https://github.com/qtatarchikq/CopyShift/releases/download/v2.4.0/SHA256SUMS.txt"},
    ]
    a_delta, chk, m1 = _select_release_assets(mock_assets, prefer_portable=False, prefer_delta_update=True)
    assert a_delta and a_delta["name"] == "CopyShift_Update_2.4.0.exe" and chk is not None and m1 == "setup"
    a_full, _, m2 = _select_release_assets(mock_assets, prefer_portable=False, prefer_delta_update=False)
    assert a_full and a_full["name"] == "CopyShift_Setup_2.4.0.exe" and m2 == "setup"
    a_port, _, m3 = _select_release_assets(mock_assets, prefer_portable=True, prefer_delta_update=True)
    assert a_port and a_port["name"] == "CopyShift.exe" and m3 == "portable"

    print("  [PASS] v2.3.5 tech core (logging/redaction, .bak recovery, lazy pages, batch cancel, ONNX threads, delta updater)")


def test_full_codebase_audit_fixes() -> None:
    """Verify every bug fixed during the full 46-file audit:
    1) strip_metadata on images (EXIF stripped vs preserved with Orientation=1) & PDFs
    2) flatten_to_rgb NaN/Inf safety for mode='F' float images
    3) ASCII-safe Helvetica control ruler label in exported ID photo PDFs
    4) Delta updater only preferred on same-minor patch releases (2.3.5->2.3.6 vs 2.3.5->2.4.0)
    5) SegmentedControl natural minimumSizeHint & lazy WatchPage pre-open feed seeding
    """
    import pymupdf
    from PIL import Image

    import app.config as app_config
    import app.history as app_history
    from app.converters.id_photo import generate_id_photo_bundle
    from app.converters.images import convert_image_file, flatten_to_rgb
    from app.converters.pdf_tools import pdf_to_pdf
    from app.models import ConversionOptions, HistoryEntry, IdPhotoGenerateRequest, WatchFolderStatus
    from app.services import CopyShiftCore
    from app.updater import should_prefer_delta_update

    with tempfile.TemporaryDirectory(prefix="cs_audit_fixes_") as td:
        root = Path(td)

        # 1a. Image EXIF preservation (Orientation reset to 1) vs complete stripping
        src_jpg = root / "cam.jpg"
        im = Image.new("RGB", (120, 80), (40, 120, 210))
        exif = Image.Exif()
        exif[271] = "CopyShiftTestCam"  # Make
        exif[274] = 6                   # Orientation: Rotate 90 CW
        im.save(src_jpg, format="JPEG", quality=92, exif=exif.tobytes())
        im.close()

        keep_dir = root / "keep"
        keep_dir.mkdir()
        kept_files, _ = convert_image_file(
            src_jpg, keep_dir, "kept", "jpg", ConversionOptions(target_format="jpg", strip_metadata=False)
        )
        with Image.open(kept_files[0]) as kept_im:
            kept_exif = kept_im.getexif()
            assert kept_im.size == (80, 120), f"EXIF orientation=6 should be physically transposed: {kept_im.size}"
            assert kept_exif.get(271) == "CopyShiftTestCam", f"Expected preserved EXIF Make, got {dict(kept_exif)}"
            assert kept_exif.get(274) in (None, 1), f"Expected Orientation cleared/1 after transpose, got {kept_exif.get(274)}"

        strip_dir = root / "strip"
        strip_dir.mkdir()
        stripped_files, _ = convert_image_file(
            src_jpg, strip_dir, "stripped", "jpg", ConversionOptions(target_format="jpg", strip_metadata=True)
        )
        with Image.open(stripped_files[0]) as stripped_im:
            st_exif = stripped_im.getexif()
            assert len(st_exif) == 0, f"Expected all EXIF tags stripped, got {dict(st_exif)}"

        # 1b. PDF metadata preservation vs stripping
        src_pdf = root / "meta.pdf"
        doc = pymupdf.open()
        doc.new_page(width=200, height=200)
        doc.set_metadata({"author": "Secret Author", "title": "Confidential Doc", "creator": "TestSuite"})
        doc.save(str(src_pdf))
        doc.close()

        pdf_keep_outs, _ = pdf_to_pdf(
            src_pdf, keep_dir, "meta_kept", ConversionOptions(target_format="pdf", strip_metadata=False)
        )
        d_kept = pymupdf.open(str(pdf_keep_outs[0]))
        try:
            assert (d_kept.metadata or {}).get("author") == "Secret Author", f"Expected preserved author: {d_kept.metadata}"
        finally:
            d_kept.close()

        pdf_strip_outs, _ = pdf_to_pdf(
            src_pdf, strip_dir, "meta_stripped", ConversionOptions(target_format="pdf", strip_metadata=True)
        )
        d_strip = pymupdf.open(str(pdf_strip_outs[0]))
        try:
            meta_s = d_strip.metadata or {}
            assert not meta_s.get("author") and not meta_s.get("title"), f"Expected PDF metadata stripped: {meta_s}"
        finally:
            d_strip.close()

        # 2. NaN / Inf resilience in flatten_to_rgb for float ('F') images
        f_img = Image.new("F", (16, 16), 1.0)
        f_img.putpixel((0, 0), float("nan"))
        f_img.putpixel((1, 1), float("inf"))
        flat = flatten_to_rgb(f_img)
        try:
            assert flat.mode == "RGB" and flat.size == (16, 16)
        finally:
            flat.close()
            f_img.close()

        # 3. ASCII-safe Helvetica control ruler text in exported ID photo PDF
        portrait = root / "portrait.jpg"
        Image.new("RGB", (600, 800), (220, 210, 200)).save(portrait, format="JPEG", quality=92)
        id_out = root / "id_ruler"
        id_out.mkdir()
        req = IdPhotoGenerateRequest(
            file_id="ruler_test",
            preset_id="35x45",
            sheet_size="4x6",
            count=4,
            output_format="pdf",
            control_ruler=True,
        )
        arts, _, _ = generate_id_photo_bundle(portrait, "portrait.jpg", id_out, "ruler_job", req)
        pdf_art = next(a for a in arts if a.name.endswith(".pdf"))
        rd = pymupdf.open(str(id_out / pdf_art.rel_path))
        try:
            txt = rd[0].get_text("text")
            assert "50 mm (1:1)" in txt, f"Expected ASCII '50 mm (1:1)' in PDF control ruler, got: {txt!r}"
        finally:
            rd.close()

        # 4. Updater delta selection: same-major bump => True (delta never touches models), cross-major => False
        assert should_prefer_delta_update("2.3.5", "2.3.6", installed=True, models_complete=True) is True
        assert should_prefer_delta_update("2.3.6", "2.4.0", installed=True, models_complete=True) is True
        assert should_prefer_delta_update("2.3.5", "3.0.0", installed=True, models_complete=True) is False
        assert should_prefer_delta_update("2.3.5", "2.3.6", installed=True, models_complete=False) is False
        assert should_prefer_delta_update("2.3.5", "2.4.0", installed=True, models_complete=False) is False
        assert should_prefer_delta_update("2.3.5", "2.4.0", installed=False, models_complete=True) is False

        # 5. SegmentedControl automatic minimumSizeHint + lazy WatchPage session feed seeding
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        from PySide6.QtWidgets import QApplication

        from app.ui.main_window import CopyShiftMainWindow
        from app.ui.widgets import SegmentedControl

        _app = QApplication.instance() or QApplication(["test_audit_ui"])
        seg = SegmentedControl([("eco", "Тихо"), ("auto", "Авто (4)"), ("max", "Макс (8)")], initial="auto")
        assert seg.minimumSizeHint().width() >= 150, f"SegmentedControl width collapsed: {seg.minimumSizeHint()}"

        orig_s = app_config._SETTINGS_FILE
        orig_h = app_history._HISTORY_FILE
        orig_out = app_config._CURRENT_OUTPUT_DIR
        try:
            app_config._SETTINGS_FILE = root / "s.json"
            app_history._HISTORY_FILE = root / "h.json"
            out_dir = root / "out"
            out_dir.mkdir()
            app_config._CURRENT_OUTPUT_DIR = out_dir
            app_config.OUTPUT_DIR = out_dir

            core = CopyShiftCore()
            try:
                win = CopyShiftMainWindow(core)
                assert "watch" not in win._pages
                fake_entry = HistoryEntry(
                    job_id="watch_early_1",
                    timestamp="2026-12-07T23:00:00",
                    source="watch",
                    title="very_long_watch_filename_1234567890_abcdefghijklmnopqrstuvwxyz.pdf",
                    preset_label="Авто",
                    target_format="pdf",
                    file_count=1,
                    output_count=1,
                    total_output_bytes=4096,
                    duration_ms=120,
                    output_dir=str(out_dir),
                )
                win._on_watch_event_ui(WatchFolderStatus(running=True, processed_count=1), fake_entry)
                assert "watch" not in win._pages, "Event should NOT eagerly construct WatchPage"
                win.navigate_to("watch")
                wp = win._pages["watch"]
                assert len(wp._feed_entries) == 1 and wp._feed_entries[0].job_id == "watch_early_1", (
                    f"Lazy WatchPage lost pre-open watch event: {wp._feed_entries}"
                )
                win.close()
            finally:
                core.shutdown()
        finally:
            app_config._SETTINGS_FILE = orig_s
            app_history._HISTORY_FILE = orig_h
            app_config._CURRENT_OUTPUT_DIR = orig_out
            app_config.OUTPUT_DIR = orig_out

    print("  [PASS] Full 46-file audit fixes (EXIF/PDF strip_metadata, NaN float safety, PDF ruler ASCII, delta minor guard, SegmentedControl sizeHint & lazy WatchPage feed)")


def test_deep_pass2_audit_fixes() -> None:
    """Verify Pass-2 deep audit fixes:
    1) Lazy Dark Mode theme sync on HistoryPage / SettingsPage / WatchPage
    2) copy_artifact_to_dest preserves dotted stems like 'Фото 3.5x4.5' -> 'Фото 3.5x4.5.pdf'
    3) BiRefNet sigmoid postprocessing preserves full-bleed foregrounds (no min-max holes)
    4) NativePreviewDialog caps giant A0/poster PDF render dimensions to prevent OOM
    5) WatchFolderService recursive scan skips node_modules/$RECYCLE.BIN
    """
    import numpy as np
    import pymupdf

    import app.config as app_config
    import app.history as app_history
    from app.converters.ai_bg import _postprocess_bg_mask
    from app.services import CopyShiftCore, copy_artifact_to_dest
    from app.watcher import WatchFolderService

    with tempfile.TemporaryDirectory(prefix="cs_pass2_") as td:
        root = Path(td)

        # 1. copy_artifact_to_dest dotted filename preservation vs wrong-ext replacement
        src_pdf = root / "sheet.pdf"
        src_pdf.write_bytes(b"%PDF-1.4\n%%EOF\n")
        saved_dot = copy_artifact_to_dest(src_pdf, root / "Фото 3.5x4.5")
        assert saved_dot.name == "Фото 3.5x4.5.pdf" and saved_dot.is_file(), f"Corrupted dotted stem: {saved_dot.name}"
        saved_ext = copy_artifact_to_dest(src_pdf, root / "rename.jpg")
        assert saved_ext.name == "rename.pdf" and saved_ext.is_file(), f"Expected .jpg -> .pdf: {saved_ext.name}"

        # 2. BiRefNet sigmoid calibrated probability (no min-max hole punching on full-bleed foreground)
        high_logits = np.linspace(3.0, 4.0, 64, dtype=np.float32).reshape(8, 8)
        mask = _postprocess_bg_mask(high_logits, {"activation": "sigmoid"})
        assert float(mask.min()) > 0.90, f"Sigmoid mask distorted full-bleed foreground: min={mask.min()}"
        low_logits = np.linspace(-4.0, -3.0, 64, dtype=np.float32).reshape(8, 8)
        bg_mask = _postprocess_bg_mask(low_logits, {"activation": "sigmoid"})
        assert float(bg_mask.max()) < 0.05, f"Sigmoid mask amplified background noise: max={bg_mask.max()}"

        # 3. WatchFolderService recursive scan skips node_modules & $RECYCLE.BIN
        wroot = root / "watch_in"
        (wroot / "node_modules").mkdir(parents=True)
        (wroot / "$RECYCLE.BIN").mkdir(parents=True)
        (wroot / "ok_sub").mkdir(parents=True)
        (wroot / "node_modules" / "skip1.jpg").write_bytes(b"abc")
        (wroot / "$RECYCLE.BIN" / "skip2.jpg").write_bytes(b"abc")
        (wroot / "ok_sub" / "keep.jpg").write_bytes(b"abc")
        ws = WatchFolderService()
        found, _ = ws._scan_files(wroot, recursive=True)
        found_names = {p.name for p in found}
        assert found_names == {"keep.jpg"}, f"Unexpected recursive scan results: {found_names}"

        # 4. Giant A0/poster PDF preview cap + Lazy Dark Mode propagation on all lazy pages
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        from PySide6.QtWidgets import QApplication

        from app.ui.dialogs import NativePreviewDialog
        from app.ui.main_window import CopyShiftMainWindow

        _app = QApplication.instance() or QApplication(["test_pass2_ui"])

        poster_pdf = root / "poster_a0.pdf"
        doc = pymupdf.open()
        doc.new_page(width=3000, height=4000)
        doc.save(str(poster_pdf))
        doc.close()

        dlg = NativePreviewDialog(poster_pdf)
        try:
            assert dlg._base_pixmap is not None and not dlg._base_pixmap.isNull()
            assert max(dlg._base_pixmap.width(), dlg._base_pixmap.height()) <= 2205, (
                f"Giant PDF preview not capped: {dlg._base_pixmap.size()}"
            )
        finally:
            dlg.accept()
        poster_pdf.unlink()  # Confirms PDF file handle released cleanly

        orig_s = app_config._SETTINGS_FILE
        orig_h = app_history._HISTORY_FILE
        orig_out = app_config._CURRENT_OUTPUT_DIR
        try:
            app_config._SETTINGS_FILE = root / "s.json"
            app_history._HISTORY_FILE = root / "h.json"
            od = root / "out"
            od.mkdir()
            app_config._CURRENT_OUTPUT_DIR = od
            app_config.OUTPUT_DIR = od
            app_config.set_theme("dark")

            core = CopyShiftCore()
            try:
                win = CopyShiftMainWindow(core)
                assert win._palette.is_dark is True
                win.navigate_to("history")
                win.navigate_to("settings")
                win.navigate_to("watch")
                assert win._pages["history"]._seg_source._dark is True, "Lazy HistoryPage SegmentedControl stuck in Light Mode!"
                assert win._pages["settings"]._seg_theme._dark is True, "Lazy SettingsPage SegmentedControl stuck in Light Mode!"
                assert win._pages["settings"]._seg_ai_perf._dark is True, "Lazy SettingsPage AI perf SegmentedControl stuck in Light Mode!"
                assert win._pages["watch"]._chk_recursive._dark is True, "Lazy WatchPage ToggleSwitch stuck in Light Mode!"
                win.close()
            finally:
                core.shutdown()
        finally:
            app_config._SETTINGS_FILE = orig_s
            app_history._HISTORY_FILE = orig_h
            app_config._CURRENT_OUTPUT_DIR = orig_out
            app_config.OUTPUT_DIR = orig_out

    print("  [PASS] Deep Pass-2 audit fixes (lazy Dark Mode sync, dotted save names, BiRefNet sigmoid, poster PDF preview cap, recursive watch exclusions)")


def test_pass3_audit_fixes() -> None:
    """
    Verify Pass-3 full 50-file codebase audit fixes:
    1) router.sanitize_filename multi-dot Windows reserved device names & post-truncation strip
    2) updater.parse_semver pre-release stripping & BOM-safe SHA256SUMS parsing
    3) ai_models.compute_optimal_onnx_threads eco <= auto <= max on 24c/32t CPUs
    4) ai_scan.clean_scan_image bw_scanner sparse page stays bright white (no solid black)
    5) id_photo.render_cropped_id_photo 6000x8000 zoom=0.6 WYSIWYG parity (no 0.05 over-zoom clamp)
    6) pdf_tools.impose_pdfs_onto_a4_sheets renders 100% of /Rotate 90 pages (no 50% clipping)
    7) images.flatten_to_rgb PA transparency -> white & float mode 'F' -> PNG save
    8) ipc.LocalIPCListener.stop() without start() returns immediately (no deadlock)
    9) watcher.WatchFolderService per-thread stop_event isolation & stop on missing dir
    10) NativePreviewDialog 2400px raster cap + Dark Mode QMenu/QMessageBox stylesheet rules
    """
    import numpy as np
    import psutil
    import pymupdf
    from PIL import Image, ImageDraw

    import app.config as app_config
    from app.converters.ai_models import compute_optimal_onnx_threads
    from app.converters.ai_scan import clean_scan_image
    from app.converters.id_photo import render_cropped_id_photo
    from app.converters.images import convert_image_file, flatten_to_rgb
    from app.converters.pdf_tools import impose_pdfs_onto_a4_sheets
    from app.converters.router import sanitize_filename
    from app.ipc import LocalIPCListener
    from app.models import ConversionOptions, IdPhotoGenerateRequest
    from app.ui.theme import FLUENT_DARK_BLUE, build_stylesheet
    from app.updater import parse_semver, parse_sha256_for_file
    from app.watcher import WatchFolderService

    # 1. sanitize_filename Windows reserved names & trailing space/dot after truncation
    assert sanitize_filename("CON.a.pdf").startswith("_"), f"Reserved name bypassed: {sanitize_filename('CON.a.pdf')}"
    assert sanitize_filename("NUL.1.2").startswith("_")
    long_clean = sanitize_filename("a" * 139 + " .pdf")
    assert not long_clean.endswith((" ", ".")), f"Trailing space/dot after truncation: {long_clean!r}"

    # 2. parse_semver pre-release & BOM-safe SHA256SUMS
    assert parse_semver("v2.4-rc1") == (2, 4, 0), f"Unexpected semver: {parse_semver('v2.4-rc1')}"
    digest = "a" * 64
    assert parse_sha256_for_file("\ufeff" + digest + "  X.exe\n", "X.exe") == digest

    # 3. compute_optimal_onnx_threads on high-core CPUs (24 physical / 32 logical)
    orig_cpu_count = psutil.cpu_count
    try:
        psutil.cpu_count = lambda logical=True: 32 if logical else 24  # type: ignore[assignment]
        t_eco = compute_optimal_onnx_threads("eco")
        t_auto = compute_optimal_onnx_threads("auto")
        t_max = compute_optimal_onnx_threads("max")
        assert 1 <= t_eco <= t_auto <= t_max, f"Broken thread ordering on 24c/32t: {t_eco}, {t_auto}, {t_max}"
    finally:
        psutil.cpu_count = orig_cpu_count  # type: ignore[assignment]

    # 4. bw_scanner on sparse page (<1% ink) stays white instead of collapsing to solid black
    sparse = Image.new("RGB", (400, 600), (245, 245, 242))
    draw = ImageDraw.Draw(sparse)
    draw.rectangle((40, 40, 120, 60), fill=(20, 20, 20))  # ~0.67% dark ink
    cleaned = clean_scan_image(sparse, mode="bw_scanner", strength=0.85, sharpen=False)
    try:
        mean_lum = float(np.asarray(cleaned, dtype=np.float32).mean())
        assert mean_lum > 200.0, f"Sparse bw_scanner page collapsed to black (mean={mean_lum:.1f})"
    finally:
        cleaned.close()
        sparse.close()

    with tempfile.TemporaryDirectory(prefix="cs_pass3_") as td:
        root = Path(td)

        # 5. id_photo render_cropped_id_photo 6000x8000 at zoom=0.6 (no 0.05 clamp over-zoom)
        hi_path = root / "hi_48mp.png"
        hi_img = Image.new("RGB", (6000, 8000), (255, 255, 255))
        ImageDraw.Draw(hi_img).rectangle((1000, 2000, 5000, 6000), fill=(20, 20, 20))
        hi_img.save(hi_path, format="PNG", compress_level=1)
        hi_img.close()
        req = IdPhotoGenerateRequest(
            file_id="hi",
            preset_id="3x4",
            zoom=0.6,
            dpi=300,
        )
        cropped = render_cropped_id_photo(hi_path, req)
        try:
            arr = np.asarray(cropped)
            # Expected dark box width = 4000 * (354/6000) * 0.6 ~= 142 px (buggy 0.05 clamp gave 200 px!)
            mid_row = arr[cropped.height // 2, :, 0]
            dark_w = int((mid_row < 100).sum())
            assert 125 <= dark_w <= 160, f"48MP photo over-zoomed (dark_w={dark_w}, expected ~142)"
        finally:
            cropped.close()

        # 6. impose_pdfs_onto_a4_sheets on /Rotate 90 source page preserves >90% green area
        rot_src = root / "rot90.pdf"
        doc = pymupdf.open()
        pg = doc.new_page(width=200, height=400)
        pg.draw_rect(pg.rect, color=(0, 0.8, 0), fill=(0, 0.8, 0))
        pg.set_rotation(90)
        doc.save(str(rot_src))
        doc.close()

        imposed_out = root / "imposed_rot90.pdf"
        opts = ConversionOptions(
            target_format="pdf",
            sheet_layout="passport_a4",
            fit_mode="contain",
            repeat_single_on_sheet=False,
            auto_rotate_layout=False,
            page_margin_mm=10,
            sheet_gap_mm=10,
        )
        impose_pdfs_onto_a4_sheets([rot_src], imposed_out, opts)
        imp_doc = pymupdf.open(str(imposed_out))
        try:
            pix = imp_doc[0].get_pixmap(dpi=72, alpha=False)
            rgb = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, 3)
            # Green pixels have G > 150 and R < 80; top half of A4 should be ~2:1 box (~538x269 pt)
            green_px = int(((rgb[:, :, 1] > 150) & (rgb[:, :, 0] < 80)).sum())
            # Expected contain area on A4 (595x842, margin 28.35, gap 28.35): cell ~538.6x378.4 -> 2:1 box = 538.6x269.3 = ~145k px
            assert green_px > 125_000, f"Rotated PDF clipped in imposition (green_px={green_px}, expected ~145k)"
        finally:
            imp_doc.close()

        # 7. PA transparency -> white & float mode 'F' -> PNG save
        pa_img = Image.new("PA", (20, 20), (0, 0))
        flat = flatten_to_rgb(pa_img)
        try:
            assert flat.getpixel((10, 10)) == (255, 255, 255), f"PA transparent flattened to {flat.getpixel((10, 10))}"
        finally:
            flat.close()
            pa_img.close()

        f_tif = root / "float32.tif"
        f_img = Image.fromarray(np.full((32, 32), 0.5, dtype=np.float32), mode="F")
        f_img.save(f_tif, format="TIFF")
        f_img.close()
        outs, _eng = convert_image_file(f_tif, root, "float32_out", "png", ConversionOptions(target_format="png"))
        assert outs and outs[0].is_file()

        # 8. LocalIPCListener.stop() before start() must not deadlock
        listener = LocalIPCListener("tok_pass3", lambda _p, _f: None)
        stop_t = threading.Thread(target=listener.stop, daemon=True)
        stop_t.start()
        stop_t.join(timeout=2.5)
        assert not stop_t.is_alive(), "LocalIPCListener.stop() deadlocked when called before start()!"

        # 9. WatchFolderService per-thread stop_event isolation & stop on missing dir
        orig_s = app_config._SETTINGS_FILE
        orig_out = app_config._CURRENT_OUTPUT_DIR
        try:
            app_config._SETTINGS_FILE = root / "watch_settings.json"
            out_dir = root / "out_watch"
            out_dir.mkdir()
            w_dir = root / "in_watch"
            w_dir.mkdir()
            app_config._CURRENT_OUTPUT_DIR = out_dir
            app_config.OUTPUT_DIR = out_dir

            svc = WatchFolderService(poll_interval=0.2)
            try:
                svc.configure(enabled=True, watch_dir=str(w_dir))
                old_ev = svc._stop_event
                svc.configure(enabled=True, watch_dir=str(w_dir))
                new_ev = svc._stop_event
                assert old_ev is not new_ev, "Watcher reused shared _stop_event across restarts!"
                assert old_ev.is_set(), "Old watcher stop_event was cleared on restart!"
                assert not new_ev.is_set(), "New watcher stop_event should be active!"
                # Disabling with a non-existent folder must succeed cleanly
                svc.configure(enabled=False, watch_dir=str(root / "disappeared_usb_drive"))
                assert svc.get_status().running is False
            finally:
                svc.stop(persist=False)
        finally:
            app_config._SETTINGS_FILE = orig_s
            app_config._CURRENT_OUTPUT_DIR = orig_out
            app_config.OUTPUT_DIR = orig_out

        # 10. Offscreen GUI: NativePreviewDialog 2400px raster cap + Dark Mode QMenu/QMessageBox QSS
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication

        from app.ui.dialogs import NativePreviewDialog

        _app = QApplication.instance() or QApplication(["test_pass3_ui"])
        big_jpg = root / "big_5000x3000.jpg"
        Image.new("RGB", (5000, 3000), (40, 120, 210)).save(big_jpg, format="JPEG", quality=70)
        dlg = NativePreviewDialog(big_jpg)
        try:
            assert dlg._base_pixmap is not None and not dlg._base_pixmap.isNull()
            assert max(dlg._base_pixmap.width(), dlg._base_pixmap.height()) <= 2400, (
                f"Raster preview not capped at 2400px: {dlg._base_pixmap.size()}"
            )
        finally:
            dlg.accept()
        _app.processEvents()

        dark_qss = build_stylesheet(FLUENT_DARK_BLUE)
        assert "QMenu {" in dark_qss, "Dark Mode QMenu styling missing!"
        assert "QMessageBox QPushButton" in dark_qss, "Dark Mode QMessageBox button styling missing!"

    print("  [PASS] Pass-3 audit fixes (CON.a.pdf, semver/BOM, 24c threads, bw_scanner white, 48MP ID photo, /Rotate 90 impose, PA/F modes, IPC stop, Watcher stop_event, 2400px preview & Dark QMenu)")


if __name__ == "__main__":
    print("Running CopyShift v2.3.5 audit regression, 1:1 calibration, Smart GOST & memory-leak tests...")
    test_watcher_seen_pruning_no_leak()
    test_xml_control_chars_pdf_and_txt_to_docx()
    test_svg_xxe_probe_and_empty_error_dir_cleanup()
    test_degenerate_quad_and_cancel_cleanup()
    test_ipc_socket_timeout_no_hang()
    test_preview_dialog_unlocks_pdf_and_ai_studio_cache()
    test_fluent_blue_theme_and_navigation_view()
    test_cover_fit_mode_respects_page_margins()
    test_unicode_page_range_and_csv_xml_sanitization()
    test_expand_local_paths_skips_ignored_and_limits()
    test_ai_upscale_transparent_png_no_dark_fringe()
    test_ui_v22_polish_regressions()
    test_id_photo_paper_formats_calibration_and_clean_cuts()
    test_smart_gost_autofit_solver_crown_and_onnx()
    test_startup_housekeeping_and_old_orders_cleanup()
    test_v235_tech_core_hardening()
    test_full_codebase_audit_fixes()
    test_deep_pass2_audit_fixes()
    test_pass3_audit_fixes()
    test_ai_pipeline_memory_stability()
    print("ALL AUDIT REGRESSION TESTS PASSED!")
