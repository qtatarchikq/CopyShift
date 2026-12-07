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
from app.converters.images import append_image_page_to_pdf, probe_image
from app.converters.pdf_tools import parse_page_range, pdf_to_docx, release_pdf_memory
from app.converters.router import run_batch_job
from app.ipc import LocalIPCListener, generate_ipc_token
from app.models import AiBgBatchOptions, AiUpscaleOptions, ConversionOptions, HistoryEntry, JobStatus, OutputArtifact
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


if __name__ == "__main__":
    print("Running CopyShift v2.2 audit regression, Fluent Blue & memory-leak tests...")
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
    test_ai_pipeline_memory_stability()
    print("ALL AUDIT REGRESSION TESTS PASSED!")
