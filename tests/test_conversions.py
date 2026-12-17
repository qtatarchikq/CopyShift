"""End-to-end verification tests for CopyShift conversion pipelines."""
from __future__ import annotations

import io
import json
import os
import shutil
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import docx
import openpyxl
import pptx
import psutil
import pymupdf
from _isolation import isolate_settings
from PIL import Image, ImageChops, ImageDraw, ImageOps, ImageStat

import app.config as app_config
import app.converters.ai_bg as ai_bg

isolate_settings()
import app.history as app_history
from app.converters.capabilities import detect_capabilities, ensure_heif_registered
from app.converters.documents import convert_document_file
from app.converters.id_photo import compute_id_sheet_layout
from app.converters.images import MM_TO_PT, convert_image_file, create_image_thumbnail, flatten_to_rgb, load_image
from app.converters.pdf_tools import convert_pdf_file, parse_page_range, release_pdf_memory
from app.converters.router import convert_single_file, run_batch_job, sanitize_filename
from app.ipc import LocalIPCListener, SingleInstanceGuard, forward_to_running_instance, generate_ipc_token
from app.meta import APP_AUTHOR, APP_VERSION
from app.models import ConversionOptions, FileConversionResult, IdPhotoGenerateRequest, JobStatus, OutputArtifact, UpdateStatus
from app.services import CopyShiftCore, expand_local_paths, ingest_probe_workers, resolve_job_dir
from app.updater import (
    GitHubUpdaterService,
    _build_portable_swap_script,
    _select_installer_asset,
    _select_release_assets,
    build_clean_child_env,
    build_setup_install_args,
    is_dir_writable,
    is_installed_app,
    is_newer_version,
    is_portable_single_exe,
    is_trusted_github_url,
    parse_semver,
    parse_sha256_for_file,
)
from app.watcher import WatchFolderService, validate_watch_directory


def _make_fixtures(root: Path) -> dict[str, Path]:
    fixtures: dict[str, Path] = {}

    # 1. RGBA PNG photo/logo
    png_path = root / "логотип_прозрачный.png"
    img = Image.new("RGBA", (800, 600), (255, 255, 255, 0))
    draw = ImageDraw.Draw(img)
    draw.rectangle((40, 40, 760, 560), fill=(37, 99, 235, 230))
    draw.ellipse((240, 140, 560, 460), fill=(255, 255, 255, 255))
    img.save(png_path, format="PNG")
    fixtures["png"] = png_path

    # 2. Phone scan JPG with dim gray paper background (tests B&W scan enhancer)
    scan_path = root / "скан_паспорта.jpg"
    scan = Image.new("RGB", (1000, 1400), (195, 195, 190))
    sdraw = ImageDraw.Draw(scan)
    for y in range(120, 1250, 70):
        sdraw.rectangle((100, y, 880, y + 18), fill=(35, 35, 40))
    scan.save(scan_path, format="JPEG", quality=92)
    fixtures["jpg"] = scan_path

    # 3. HEIC photo (iPhone simulation)
    if ensure_heif_registered():
        heic_path = root / "IMG_iPhone.heic"
        heic_img = Image.new("RGB", (1200, 900), (240, 245, 255))
        ImageDraw.Draw(heic_img).rectangle((100, 100, 1100, 800), fill=(16, 185, 129))
        heic_img.save(heic_path, format="HEIF", quality=85)
        fixtures["heic"] = heic_path

    # 4. SVG vector icon
    svg_path = root / "печать_вектор.svg"
    svg_path.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="300" height="200">'
        '<rect width="300" height="200" rx="20" fill="#2563eb"/>'
        '<circle cx="150" cy="100" r="60" fill="#ffffff"/>'
        "</svg>",
        encoding="utf-8",
    )
    fixtures["svg"] = svg_path

    # 5. Multi-page PDF with embedded image + Cyrillic text
    pdf_path = root / "договор_2стр.pdf"
    pdoc = pymupdf.open()
    for i in range(2):
        page = pdoc.new_page(width=595, height=842)
        page.insert_text((72, 90), f"CopyShift Test Document - Page {i + 1}", fontsize=18)
        buf = io.BytesIO()
        scan.resize((500, 700)).save(buf, format="JPEG", quality=95)
        page.insert_image(pymupdf.Rect(72, 130, 520, 740), stream=buf.getvalue())
    pdoc.save(str(pdf_path))
    pdoc.close()
    fixtures["pdf"] = pdf_path

    # 6. Word DOCX with Russian Cyrillic text & table
    docx_path = root / "заявление.docx"
    wdoc = docx.Document()
    wdoc.add_heading("Заявление на печать документов", level=1)
    wdoc.add_paragraph("Проверка кириллицы, форматирования и таблиц для копицентра CopyShift.")
    tbl = wdoc.add_table(rows=2, cols=2)
    tbl.cell(0, 0).text = "Услуга"
    tbl.cell(0, 1).text = "Цена"
    tbl.cell(1, 0).text = "Печать A4 Ч/Б"
    tbl.cell(1, 1).text = "15 ₽"
    wdoc.save(str(docx_path))
    fixtures["docx"] = docx_path

    # 7. Excel XLSX with Russian data
    xlsx_path = root / "прайс_копицентр.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Прайс"
    ws.append(["Наименование", "Формат", "Цена (руб)"])
    ws.append(["Цветная печать", "A4", 45])
    ws.append(["Ламинация", "A4", 80])
    wb.save(str(xlsx_path))
    fixtures["xlsx"] = xlsx_path

    # 8. CP1251 CSV with semicolon delimiter (1C/Russian Excel style)
    csv_path = root / "выгрузка_1с.csv"
    csv_path.write_bytes("Товар;Количество;Сумма\r\nБумага A4;5;2500\r\nТонер;1;1800\r\n".encode("cp1251"))
    fixtures["csv"] = csv_path

    # 9. PowerPoint PPTX
    pptx_path = root / "презентация.pptx"
    prs = pptx.Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[1])
    slide.shapes.title.text = "Копицентр CopyShift"
    slide.placeholders[1].text = "Быстрая конвертация презентаций в PDF и картинки"
    prs.save(str(pptx_path))
    fixtures["pptx"] = pptx_path

    # 10. Markdown
    md_path = root / "памятка.md"
    md_path.write_text("# Памятка копицентра\n\n- Быстрый перевод **HEIC → JPG**\n- Склейка в **A4 PDF**\n", encoding="utf-8")
    fixtures["md"] = md_path

    return fixtures


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    caps = detect_capabilities()
    print("=== Detected Capabilities ===")
    for k, v in caps.to_public_dict().items():
        print(f"  {k}: {v}")

    tmp = Path(tempfile.mkdtemp(prefix="copyshift_test_"))
    out = tmp / "out"
    out.mkdir()
    try:
        fx = _make_fixtures(tmp)
        print(f"\nCreated {len(fx)} test fixtures in {tmp}")

        # Test 1: PNG -> JPG (white background), WebP, ICO, A4 PDF
        for fmt in ("jpg", "webp", "ico", "pdf"):
            outs, eng = convert_image_file(fx["png"], out, f"png_to_{fmt}", fmt, ConversionOptions(target_format=fmt))
            assert outs and outs[0].stat().st_size > 100
            print(f"  [OK] PNG -> {fmt.upper():4s} ({outs[0].stat().st_size:>7d} B) via {eng}")

        # Test 2: iPhone HEIC -> JPG & B&W scan PDF
        if "heic" in fx:
            outs, eng = convert_image_file(fx["heic"], out, "heic_to_jpg", "jpg", ConversionOptions(target_format="jpg", quality=94))
            assert outs and outs[0].stat().st_size > 1000
            print(f"  [OK] HEIC -> JPG ({outs[0].stat().st_size:>7d} B) via {eng}")

        # Test 3: Scan JPG -> B&W Scan A4 PDF
        bw_opts = ConversionOptions(target_format="pdf", color_mode="bw_scan", page_size="a4_auto", dpi=300)
        outs, eng = convert_image_file(fx["jpg"], out, "scan_bw", "pdf", bw_opts)
        assert outs and outs[0].stat().st_size > 1000
        print(f"  [OK] Scan JPG -> B&W A4 PDF ({outs[0].stat().st_size:>7d} B) via {eng}")

        # Test 4: SVG -> PNG 300 DPI & PDF
        outs, eng = convert_image_file(fx["svg"], out, "svg_png", "png", ConversionOptions(target_format="png", dpi=300))
        assert outs and outs[0].stat().st_size > 500
        print(f"  [OK] SVG -> PNG ({outs[0].stat().st_size:>7d} B) via {eng}")

        # Test 5: PDF -> JPG (300 DPI), PDF compress (medium), PDF -> DOCX, PDF -> TXT
        outs, eng = convert_pdf_file(fx["pdf"], out, "pdf_imgs", "jpg", ConversionOptions(target_format="jpg", dpi=150))
        assert len(outs) == 2
        print(f"  [OK] PDF -> JPG x{len(outs)} ({sum(p.stat().st_size for p in outs):>7d} B) via {eng}")

        orig_pdf_sz = fx["pdf"].stat().st_size
        outs, eng = convert_pdf_file(fx["pdf"], out, "pdf_comp", "pdf", ConversionOptions(target_format="pdf", pdf_compress="medium"))
        comp_sz = outs[0].stat().st_size
        print(f"  [OK] PDF Compress: {orig_pdf_sz} B -> {comp_sz} B via {eng}")

        outs, eng = convert_pdf_file(fx["pdf"], out, "pdf_word", "docx", ConversionOptions(target_format="docx"))
        assert outs and outs[0].stat().st_size > 2000
        print(f"  [OK] PDF -> DOCX ({outs[0].stat().st_size:>7d} B) via {eng}")

        outs, eng = convert_pdf_file(fx["pdf"], out, "pdf_txt", "txt", ConversionOptions(target_format="txt"))
        assert "CopyShift Test Document" in outs[0].read_text(encoding="utf-8")
        print(f"  [OK] PDF -> TXT ({outs[0].stat().st_size:>7d} B) via {eng}")

        # Test 5b: Multi-page PDF -> PNG/JPG keeps every page in order (parallel page pipeline)
        multi_pdf = tmp / "многостраничный.pdf"
        with pymupdf.open() as src_doc:
            for page_no in range(7):
                page = src_doc.new_page(width=595, height=842)
                page.insert_text((60, 90), f"Страница {page_no + 1}", fontsize=28)
                page.insert_text((60, 130), "CopyShift multi-page pipeline check", fontsize=12)
            src_doc.save(str(multi_pdf))

        outs, eng = convert_pdf_file(multi_pdf, out, "multi_png", "png", ConversionOptions(target_format="png", dpi=150))
        assert [p.name for p in outs] == [f"multi_png_p{i:02d}.png" for i in range(1, 8)], [p.name for p in outs]
        page_sizes = []
        for p in outs:
            assert p.stat().st_size > 500
            with Image.open(p) as im:
                page_sizes.append(im.size)
        assert len(set(page_sizes)) == 1 and page_sizes[0][0] > 500
        print(f"  [OK] 7-page PDF -> PNG x{len(outs)} ({sum(p.stat().st_size for p in outs):>7d} B, order kept) via {eng}")

        outs, eng = convert_pdf_file(multi_pdf, out, "multi_jpg", "jpg", ConversionOptions(target_format="jpg", dpi=150))
        assert len(outs) == 7, f"expected 7 JPG pages, got {len(outs)}"
        print(f"  [OK] 7-page PDF -> JPG x{len(outs)} via {eng}")

        outs, eng = convert_pdf_file(
            multi_pdf, out, "multi_range", "png", ConversionOptions(target_format="png", dpi=150, page_range="2-3")
        )
        assert [p.name for p in outs] == ["multi_range_p02.png", "multi_range_p03.png"], [p.name for p in outs]
        print(f"  [OK] Page range 2-3 -> PNG x{len(outs)} ({', '.join(p.name for p in outs)})")

        # Three documents encoded at once (the router runs files in parallel) must not mix pages
        parallel_dir = out / "parallel_pages"
        parallel_dir.mkdir(exist_ok=True)

        def _pdf_to_png(stem: str):
            return convert_pdf_file(
                multi_pdf, parallel_dir, stem, "png", ConversionOptions(target_format="png", dpi=120)
            )

        with ThreadPoolExecutor(max_workers=3) as pool:
            concurrent_results = list(pool.map(_pdf_to_png, ["par0", "par1", "par2"]))
        assert all(len(res_outs) == 7 for res_outs, _ in concurrent_results)
        assert all(res_outs[0].name.endswith("_p01.png") for res_outs, _ in concurrent_results)
        print(f"  [OK] 3 PDFs × 7 pages converted concurrently ({sum(len(o) for o, _ in concurrent_results)} files)")

        # Test 5c: DOCX -> JPG produces one file per page (Word COM when installed)
        if caps.ms_word:
            multi_docx = tmp / "печать_многостраничная.docx"
            wdoc_multi = docx.Document()
            for page_no in range(3):
                wdoc_multi.add_heading(f"Часть {page_no + 1}", level=1)
                wdoc_multi.add_paragraph("Проверка многостраничной конвертации CopyShift в JPG. " * 30)
                if page_no < 2:
                    wdoc_multi.add_page_break()
            wdoc_multi.save(str(multi_docx))
            t0 = time.perf_counter()
            outs, eng = convert_document_file(
                multi_docx, out, "multi_docx_jpg", "jpg", ConversionOptions(target_format="jpg", dpi=120)
            )
            docx_ms = int((time.perf_counter() - t0) * 1000)
            assert len(outs) >= 3, f"DOCX -> JPG must keep every page, got {len(outs)}: {outs}"
            assert len({p.name for p in outs}) == len(outs)
            assert all(p.stat().st_size > 500 for p in outs)
            print(f"  [OK] DOCX -> JPG x{len(outs)} ({docx_ms:>4d} ms) via {eng}")
        else:
            print("  [SKIP] DOCX -> JPG multi-page check (Microsoft Word/COM not available)")

        # Test 5f: JPEG previews decode through libjpeg draft scaling (fast, quality kept)
        big_jpeg = tmp / "фото_превью_12мп.jpg"
        base = Image.linear_gradient("L").resize((4000, 3000))
        noisy = Image.merge("RGB", (base, ImageOps.invert(base), Image.effect_noise((4000, 3000), 24)))
        try:
            noisy.save(big_jpeg, format="JPEG", quality=88)
        finally:
            noisy.close()
            base.close()

        thumb_fast = tmp / "draft_thumb.jpg"
        thumb_ref = tmp / "draft_thumb_ref.jpg"
        t0 = time.perf_counter()
        assert create_image_thumbnail(big_jpeg, thumb_fast, max_size=240)
        fast_ms = (time.perf_counter() - t0) * 1000

        # Reference thumbnail via a full-resolution decode and the same LANCZOS resize.
        ref_img = load_image(big_jpeg, dpi=150)
        try:
            ref_rgb = flatten_to_rgb(ref_img)
            try:
                ref_rgb.thumbnail((240, 240), Image.Resampling.LANCZOS)
                ref_rgb.save(thumb_ref, format="JPEG", quality=82, optimize=True)
            finally:
                if ref_rgb is not ref_img:
                    ref_rgb.close()
        finally:
            ref_img.close()

        with Image.open(thumb_fast) as fast_thumb, Image.open(thumb_ref) as ref_thumb:
            assert max(fast_thumb.size) <= 240, fast_thumb.size
            assert abs(fast_thumb.size[0] - ref_thumb.size[0]) <= 1
            assert abs(fast_thumb.size[1] - ref_thumb.size[1]) <= 1
            diff = ImageStat.Stat(ImageChops.difference(fast_thumb.convert("RGB"), ref_thumb.convert("RGB"))).mean
            mean_diff = sum(diff) / 3.0
        assert mean_diff < 6.0, f"draft thumbnail drifted from reference: {mean_diff:.2f}"

        # Draft decode must return a smaller raster that still covers the requested side.
        with load_image(big_jpeg, dpi=150, max_side=800) as preview:
            assert max(preview.size) >= 800
            assert preview.size != (4000, 3000), f"draft did not reduce decode: {preview.size}"

        # EXIF orientation is applied after draft scaling.
        rotated_jpeg = tmp / "фото_превью_поворот.jpg"
        exif = Image.Exif()
        exif[274] = 6
        plain = Image.new("RGB", (1200, 800), "white")
        try:
            plain.save(rotated_jpeg, format="JPEG", exif=exif.tobytes())
        finally:
            plain.close()
        with load_image(rotated_jpeg, dpi=150, max_side=600) as oriented:
            assert oriented.size[1] > oriented.size[0], f"EXIF orientation lost with draft: {oriented.size}"
        print(f"  [OK] JPEG 12 MP preview via draft ({fast_ms:>5.1f} ms, quality Δ={mean_diff:.2f}, EXIF kept)")

        # Test 5d: per-page progress callback (drives the UI progress bar)
        page_events: list[tuple[int, int]] = []
        outs, eng = convert_pdf_file(
            multi_pdf,
            out,
            "progress_png",
            "png",
            ConversionOptions(target_format="png", dpi=120),
            on_page=lambda done, total: page_events.append((done, total)),
        )
        assert len(page_events) == 7, page_events
        assert page_events[-1] == (7, 7), page_events
        assert [done for done, _ in page_events] == list(range(1, 8)), page_events

        router_events: list[tuple[int, int]] = []
        router_outs, _ = convert_single_file(
            multi_pdf,
            multi_pdf.name,
            out,
            "progress_router",
            ConversionOptions(target_format="png", dpi=120),
            on_page=lambda done, total: router_events.append((done, total)),
        )
        assert len(router_events) == 7 and router_events[-1] == (7, 7), router_events
        assert len(router_outs) == 7
        print(
            f"  [OK] Page progress callbacks: {len(page_events)} direct page calls + "
            f"{len(router_events)} through the router"
        )

        # Test 5e: repeated conversions must not grow RSS (no leaks in the page pipeline)
        release_pdf_memory()
        proc = psutil.Process()
        rss_samples: list[float] = []
        for iter_no in range(6):
            convert_pdf_file(
                multi_pdf, out, f"rss_{iter_no}", "png", ConversionOptions(target_format="png", dpi=120)
            )
            release_pdf_memory()
            rss_samples.append(proc.memory_info().rss / (1024 * 1024))
        rss_growth = max(rss_samples[2:]) - rss_samples[1]
        assert rss_growth < 25.0, (
            f"RSS grew {rss_growth:.1f} MB over 6 repeated PDF->PNG runs, possible leak: "
            f"{[round(v, 1) for v in rss_samples]}"
        )
        print(
            f"  [OK] RSS stable over 6 PDF->PNG runs "
            f"({', '.join(f'{v:.1f}' for v in rss_samples)} MB, +{rss_growth:.1f} MB)"
        )

        # Test 6: Office docs -> PDF + CSV <-> XLSX + MD -> PDF/DOCX
        for key in ("docx", "xlsx", "pptx", "csv", "md"):
            t0 = time.perf_counter()
            outs, eng = convert_document_file(fx[key], out, f"{key}_to_pdf", "pdf", ConversionOptions(target_format="pdf"))
            ms = int((time.perf_counter() - t0) * 1000)
            assert outs and outs[0].stat().st_size > 500
            with pymupdf.open(str(outs[0])) as check_doc:
                assert len(check_doc) >= 1
            print(f"  [OK] {key.upper():4s} -> PDF ({outs[0].stat().st_size:>7d} B, {ms:>4d} ms) via {eng}")

        outs, eng = convert_document_file(fx["csv"], out, "csv_to_xlsx", "xlsx", ConversionOptions(target_format="xlsx"))
        assert outs and outs[0].stat().st_size > 2000
        print(f"  [OK] CP1251 CSV -> XLSX ({outs[0].stat().st_size:>7d} B) via {eng}")

        outs, eng = convert_document_file(fx["xlsx"], out, "xlsx_to_csv", "csv", ConversionOptions(target_format="csv"))
        assert "Цветная печать" in outs[0].read_text(encoding="utf-8-sig")
        print(f"  [OK] XLSX -> CSV UTF-8 BOM ({outs[0].stat().st_size:>7d} B) via {eng}")

        # Test 7: Mixed Batch Merge (DOCX + PNG + PDF + MD -> 1 Unified A4 PDF!)
        job = JobStatus(job_id="test_mixed_merge")
        batch_files = [
            ("f1", fx["docx"], fx["docx"].name),
            ("f2", fx["png"], fx["png"].name),
            ("f3", fx["pdf"], fx["pdf"].name),
            ("f4", fx["md"], fx["md"].name),
        ]
        merge_opts = ConversionOptions(
            target_format="pdf",
            merge_to_single_pdf=True,
            merged_filename="Сводный_заказ_клиента",
            page_size="a4_auto",
        )
        run_batch_job(job, batch_files, merge_opts, {})
        assert job.status == "done" and job.merged_output is not None
        merged_file = Path(job.output_dir) / job.merged_output.name
        with pymupdf.open(str(merged_file)) as mdoc:
            pages = len(mdoc)
        assert pages >= 5
        print(f"  [OK] Mixed Merge (DOCX+PNG+PDF+MD) -> {merged_file.name} ({pages} pages, {merged_file.stat().st_size} B, {job.total_duration_ms} ms)")

        # Cleanup test job output from real output dir
        shutil.rmtree(Path(job.output_dir), ignore_errors=True)

        # Test 8: Passport 2 spreads onto 1 portrait A4 sheet (with 1 sideways spread auto-rotated!)
        job_pass = JobStatus(job_id="test_passport_a4")
        pass_opts = ConversionOptions(
            target_format="pdf",
            merge_to_single_pdf=True,
            sheet_layout="passport_a4",
            page_size="a4_portrait",
            page_margin_mm=8,
            sheet_gap_mm=10,
            color_mode="bw_scan",
            auto_rotate_layout=True,
            cut_lines=True,
            merged_filename="Паспорт_A4_тест",
        )
        run_batch_job(
            job_pass,
            [("p1", fx["png"], fx["png"].name), ("p2", fx["jpg"], fx["jpg"].name)],
            pass_opts,
            {},
        )
        assert job_pass.status == "done" and job_pass.merged_output is not None
        pass_pdf = Path(job_pass.output_dir) / job_pass.merged_output.name
        with pymupdf.open(str(pass_pdf)) as pdoc:
            assert len(pdoc) == 1
            r = pdoc[0].rect
            assert 590 <= r.width <= 600 and 838 <= r.height <= 846
        print(f"  [OK] Passport 2-on-1 A4 -> {pass_pdf.name} (1 A4 page, {pass_pdf.stat().st_size} B)")
        shutil.rmtree(Path(job_pass.output_dir), ignore_errors=True)

        # Test 9: 4 photos on A4 (repeat 1 photo to fill 4 slots + dashed cut lines)
        job_4up_single = JobStatus(job_id="test_4up_repeat")
        four_opts = ConversionOptions(
            target_format="pdf",
            merge_to_single_pdf=True,
            sheet_layout="grid_2x2_a4",
            page_size="a4_portrait",
            page_margin_mm=6,
            sheet_gap_mm=6,
            cut_lines=True,
            auto_rotate_layout=True,
            repeat_single_on_sheet=True,
            merged_filename="Фото_4_на_A4_повтор",
        )
        run_batch_job(job_4up_single, [("f1", fx["png"], fx["png"].name)], four_opts, {})
        assert job_4up_single.status == "done" and job_4up_single.merged_output is not None
        four_pdf = Path(job_4up_single.output_dir) / job_4up_single.merged_output.name
        with pymupdf.open(str(four_pdf)) as fdoc:
            assert len(fdoc) == 1
        print(f"  [OK] 4-up A4 (1 photo repeated x4 + cut lines) -> {four_pdf.name} (1 A4 page, {four_pdf.stat().st_size} B)")

        # Test 9b: target file size (target_kb) — JPEG / WebP / PDF->JPG stay under the cap
        big_png = tmp / "target_kb_source.png"
        Image.effect_mandelbrot((4000, 3000), (-2.0, -1.2, 1.0, 1.2), 80).convert("RGB").save(big_png)
        kb_out = tmp / "target_kb_out"
        kb_out.mkdir(exist_ok=True)
        kb_paths, _ = convert_image_file(
            big_png, kb_out, "target_200", "jpg", ConversionOptions(target_format="jpg", target_kb=200)
        )
        assert kb_paths[0].stat().st_size <= 200 * 1024, kb_paths[0].stat().st_size
        webp_paths, _ = convert_image_file(
            big_png, kb_out, "target_webp", "webp", ConversionOptions(target_format="webp", target_kb=150)
        )
        assert webp_paths[0].stat().st_size <= 150 * 1024, webp_paths[0].stat().st_size
        kb_pdf = tmp / "target_kb.pdf"
        with pymupdf.open() as pdoc:
            page = pdoc.new_page(width=595, height=842)
            page.insert_image(pymupdf.Rect(0, 0, 595, 842), filename=str(big_png))
            pdoc.save(str(kb_pdf))
        pdf_kb_paths, _ = convert_pdf_file(
            kb_pdf, kb_out, "target_pdf", "jpg", ConversionOptions(target_format="jpg", target_kb=150)
        )
        assert pdf_kb_paths[0].stat().st_size <= 150 * 1024, pdf_kb_paths[0].stat().st_size
        print(
            f"  [OK] target_kb: JPG<=200KB ({kb_paths[0].stat().st_size} B), "
            f"WebP<=150KB ({webp_paths[0].stat().st_size} B), PDF->JPG<=150KB ({pdf_kb_paths[0].stat().st_size} B)"
        )
        shutil.rmtree(Path(job_4up_single.output_dir), ignore_errors=True)

        # Test 10: 4 photos on A4 with 5 images -> 2 A4 pages
        job_4up_multi = JobStatus(job_id="test_4up_multi")
        run_batch_job(
            job_4up_multi,
            [(f"m{i}", fx["png"], f"photo_{i}.png") for i in range(5)],
            four_opts,
            {},
        )
        assert job_4up_multi.status == "done" and job_4up_multi.merged_output is not None
        multi_pdf = Path(job_4up_multi.output_dir) / job_4up_multi.merged_output.name
        with pymupdf.open(str(multi_pdf)) as mdoc:
            assert len(mdoc) == 2
        print(f"  [OK] 4-up A4 (5 photos -> 2 A4 pages) -> {multi_pdf.name} ({multi_pdf.stat().st_size} B)")
        shutil.rmtree(Path(job_4up_multi.output_dir), ignore_errors=True)

        # Test 11: Memory leak stress test (20 repeated B&W + PDF imposition cycles)
        proc = psutil.Process()
        release_pdf_memory()
        rss_before = proc.memory_info().rss / (1024 * 1024)
        for i in range(20):
            outs, _ = convert_image_file(fx["jpg"], out, f"mem_{i}", "pdf", bw_opts)
            for p in outs:
                p.unlink(missing_ok=True)
        release_pdf_memory()
        rss_after = proc.memory_info().rss / (1024 * 1024)
        rss_delta = rss_after - rss_before
        print(f"  [OK] Memory stress (20x B&W A4 PDF): {rss_before:.1f} MB -> {rss_after:.1f} MB (delta {rss_delta:+.1f} MB)")
        assert rss_delta < 35.0, f"Unexpected RSS growth: {rss_delta:.1f} MB"

        # Test 12: Windows reserved filenames & special characters URL encoding
        assert sanitize_filename("CON.pdf") == "_CON.pdf"
        assert sanitize_filename("aux") == "_aux"
        special_png = tmp / "Счёт #2 100% + копия.png"
        shutil.copy2(fx["png"], special_png)
        job_sp = JobStatus(job_id="test_special_chars")
        run_batch_job(job_sp, [("s1", special_png, "Счёт #2 100%? + копия.png")], ConversionOptions(target_format="jpg"), {})
        assert job_sp.status == "done" and job_sp.results[0].outputs
        dl_url = job_sp.results[0].outputs[0].download_url
        # Desktop app: download_url is a relative file name, never a server URL.
        assert dl_url == job_sp.results[0].outputs[0].rel_path and not dl_url.startswith(("/", "\\"))
        assert "/api/" not in dl_url
        print(f"  [OK] Special filename uses a relative artifact path: {dl_url}")
        shutil.rmtree(Path(job_sp.output_dir), ignore_errors=True)

        # Test 13: 16-bit grayscale PNG (mode I;16) does NOT clip to solid white
        img16_path = tmp / "scan_16bit.png"
        im16 = Image.new("I;16", (200, 200), 16384)  # ~25% gray (64/255)
        im16.save(img16_path, format="PNG")
        outs, _ = convert_image_file(img16_path, out, "scan16_jpg", "jpg", ConversionOptions(target_format="jpg"))
        with Image.open(outs[0]) as check16:
            px = check16.getpixel((100, 100))
            assert 40 <= px[0] <= 90, f"16-bit image clipped improperly: {px}"
        print(f"  [OK] 16-bit PNG -> JPG preserved tonal value: RGB={px}")

        # Test 14: Password-protected PDF & invalid page range give clean Russian errors
        enc_pdf = tmp / "secret.pdf"
        ep = pymupdf.open()
        ep.new_page().insert_text((72, 72), "Secret")
        ep.save(str(enc_pdf), encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="1234", owner_pw="5678")
        ep.close()
        try:
            convert_pdf_file(enc_pdf, out, "enc_out", "jpg", ConversionOptions(target_format="jpg"))
            raise AssertionError("Encrypted PDF should have raised ValueError")
        except ValueError as exc:
            assert "паролем" in str(exc).lower()
            print(f"  [OK] Password-protected PDF message: {exc}")

        try:
            parse_page_range("1-3, абв", 5)
            raise AssertionError("Bad range should have raised ValueError")
        except ValueError as exc:
            assert "неверный формат" in str(exc).lower()
            print(f"  [OK] Invalid page range message: {exc}")

        # Test 15: FastAPI endpoints mixed upload (valid + unsupported + empty) & CLI ingest
        # Test 15: Native CopyShiftCore zero-copy ingest + skip + reorder + queue cleanup
        assert APP_AUTHOR == "qtatarchikq" and APP_VERSION.startswith("2.")
        junk_file = tmp / "junk.xyz"
        junk_file.write_bytes(b"1234")
        core = CopyShiftCore()
        try:
            added, skipped = core.ingest_paths([fx["png"], fx["jpg"], junk_file, tmp / "missing.jpg"])
            assert len(added) == 2 and skipped == 2
            assert len(core.get_queue()) == 2
            ids_orig = [q.id for q in core.get_queue()]
            core.reorder_queue(list(reversed(ids_orig)))
            assert [q.id for q in core.get_queue()] == list(reversed(ids_orig))
            assert core.remove_file(ids_orig[0]) is True
            assert len(core.get_queue()) == 1
            core.clear_queue()
            assert len(core.get_queue()) == 0
        finally:
            core.shutdown()
        print("  [OK] Native CopyShiftCore zero-copy ingest, skip, reorder & cleanup verified")

        # Test 15b: large batch ingest probes previews in parallel but keeps the drop order
        batch_dir = tmp / "batch_ingest"
        batch_dir.mkdir(exist_ok=True)
        for idx in range(60):
            name = f"batch_{idx:03d}.{'png' if idx % 2 else 'jpg'}"
            Image.new("RGB", (640, 480), (idx * 4 % 255, 120, 200)).save(batch_dir / name)
        core_batch = CopyShiftCore()
        try:
            t_batch = time.perf_counter()
            batch_added, batch_skipped = core_batch.ingest_paths([batch_dir])
            batch_ms = int((time.perf_counter() - t_batch) * 1000)
            expected_order, _ = expand_local_paths([batch_dir])
            assert batch_skipped == 0 and len(batch_added) == 60, (len(batch_added), batch_skipped)
            assert [q.path for q in batch_added] == expected_order, "parallel ingest must keep the drop order"
            assert [q.path for q in core_batch.get_queue()] == expected_order
            assert all(q.thumb_path is not None and q.thumb_path.is_file() for q in batch_added)
            assert ingest_probe_workers(1) == 1 and ingest_probe_workers(60) >= 2
            print(
                f"  [OK] Parallel ingest of {len(batch_added)} files in {batch_ms:>4d} ms, "
                f"order kept, thumbnails: {sum(1 for q in batch_added if q.thumb_path)}"
            )
        finally:
            core_batch.shutdown()

        # Test 16: Atomic settings.json + Custom Presets CRUD + Theme persistence + Zero-HTTP JSON-TCP IPC
        orig_settings_file = app_config._SETTINGS_FILE
        orig_out_dir = app_config.get_output_dir()
        orig_history_file = app_history._HISTORY_FILE
        try:
            app_config._SETTINGS_FILE = tmp / "test_settings.json"
            app_history._HISTORY_FILE = tmp / "test_history.json"

            # Theme persistence
            assert app_config.get_theme() == "light"
            assert app_config.set_theme("dark") == "dark"
            assert app_config.get_theme() == "dark"
            assert app_config.set_theme("light") == "light"

            # Create custom preset
            created = app_config.add_custom_preset(
                {
                    "id": "custom_unit_01",
                    "name": "Тест Договор Ч/Б",
                    "description": "PDF · Ч/Б скан · 300 DPI",
                    "icon": "custom",
                    "settings": ConversionOptions(target_format="pdf", color_mode="bw_scan", dpi=300).model_dump(),
                }
            )
            created_id = created["id"]
            assert created_id == "custom_unit_01"

            # Changing output_dir must NOT wipe custom_presets!
            alt_out = tmp / "alt_output"
            app_config.set_output_dir(alt_out)
            assert any(p["id"] == created_id for p in app_config.get_custom_presets())
            assert app_config.delete_custom_preset("passport_a4") is False
            assert app_config.delete_custom_preset(created_id) is True
            assert not any(p["id"] == created_id for p in app_config.get_custom_presets())

            # Zero-HTTP LocalIPCListener + forward_to_running_instance + recursive folder expand
            received_ipc: list[tuple[list[Path], bool]] = []
            tok = generate_ipc_token()
            ipc_srv = LocalIPCListener(
                token=tok,
                on_ingest=lambda paths, focus: received_ipc.append((paths, focus)),
            )
            ipc_port = ipc_srv.start()
            try:
                folder_drop = tmp / "client_folder"
                (folder_drop / "sub").mkdir(parents=True)
                shutil.copy2(fx["png"], folder_drop / "a.png")
                shutil.copy2(fx["jpg"], folder_drop / "sub" / "b.jpg")
                (folder_drop / "ignore.xyz").write_text("nope", encoding="utf-8")
                (folder_drop / ".hidden.png").write_bytes(fx["png"].read_bytes())

                # Wrong token must fail cleanly
                bad_state = tmp / "bad_inst.json"
                bad_state.write_text(
                    json.dumps({"pid": os.getpid(), "port": ipc_port, "token": "wrong_token"}),
                    encoding="utf-8",
                )
                assert forward_to_running_instance([folder_drop], focus=True, timeout=0.4, state_file=bad_state) is False
                assert received_ipc == []

                # Valid token forwards folder + focus
                good_state = tmp / "good_inst.json"
                good_state.write_text(
                    json.dumps({"pid": os.getpid(), "port": ipc_port, "token": tok}),
                    encoding="utf-8",
                )
                assert forward_to_running_instance([folder_drop], focus=True, timeout=2.0, state_file=good_state) is True
                assert len(received_ipc) == 1 and received_ipc[0][1] is True
                expanded, exp_skipped = expand_local_paths(received_ipc[0][0])
                assert len(expanded) == 2 and exp_skipped == 1
            finally:
                ipc_srv.stop()
            print("  [OK] Atomic settings.json + Theme + Custom Presets CRUD + Zero-HTTP JSON-TCP IPC verified")

            # Test 17: Single-Instance Named Mutex behavior
            test_mutex = f"Local\\CopyShift_UnitTest_{int(time.time() * 1000)}"
            g1 = SingleInstanceGuard(mutex_name=test_mutex, state_file=tmp / "inst.json")
            g2 = SingleInstanceGuard(mutex_name=test_mutex, state_file=tmp / "inst.json")
            try:
                assert g1.acquire() is True
                assert g2.acquire() is False
                g1.release()
                assert g2.acquire() is True
            finally:
                g1.release()
                g2.release()
            print("  [OK] Single-Instance Named Mutex lock/handoff verified")

            # Test 18: Shift History persistence + restart _resolve_job_dir + missing file flag
            hist_out = tmp / "hist_output"
            app_config.set_output_dir(hist_out)
            h_job = JobStatus(job_id="hist_test_001")
            run_batch_job(h_job, [("h1", fx["png"], fx["png"].name)], ConversionOptions(target_format="jpg"), {})
            entry = app_history.record_job_history(h_job, source="manual", preset_label="Тест JPG")
            assert entry is not None and entry.folder_exists and entry.primary_exists
            # resolve_job_dir must find the folder via history across restarts
            resolved_dir = resolve_job_dir("hist_test_001")
            assert resolved_dir == Path(h_job.output_dir).resolve()
            # Simulate operator deleting output folder -> history flags gracefully update
            shutil.rmtree(Path(h_job.output_dir), ignore_errors=True)
            listed_hist = app_history.list_history()
            assert listed_hist and listed_hist[0].job_id == "hist_test_001"
            assert listed_hist[0].folder_exists is False and listed_hist[0].primary_exists is False
            assert app_history.delete_history_entry("hist_test_001") is True
            assert len(app_history.list_history()) == 0
            print("  [OK] Shift History persistence, restart path resolution & missing-file detection verified")

            # Test 19: Watch Folder anti-loop, pre-existing snapshot, temp ignore & auto-conversion
            watch_in = tmp / "watch_inbox"
            watch_out = tmp / "watch_outbox"
            watch_in.mkdir()
            watch_out.mkdir()
            app_config.set_output_dir(watch_out)

            # Anti-loop validation
            _, err_same = validate_watch_directory(str(watch_out), output_dir=watch_out)
            assert err_same is not None
            _, err_parent = validate_watch_directory(str(tmp), output_dir=watch_out)
            assert err_parent is not None
            sub_out = watch_out / "nested"
            sub_out.mkdir()
            _, err_child = validate_watch_directory(str(sub_out), output_dir=watch_out)
            assert err_child is not None

            # Pre-existing file must NOT be touched when watch starts
            shutil.copy2(fx["png"], watch_in / "already_here.png")
            watch_events = []
            svc = WatchFolderService(poll_interval=0.1, on_status_change=lambda st, ent: watch_events.append((st, ent)))
            try:
                st = svc.configure(
                    enabled=True,
                    watch_dir=str(watch_in),
                    preset_id="heic_to_jpg",
                    auto_start=False,
                    recursive=False,
                )
                assert st.running is True
                time.sleep(0.35)
                assert svc.get_status().processed_count == 0

                # Temp download file must be ignored
                (watch_in / "in_progress.crdownload").write_bytes(b"partial")
                # Drop a new real image -> should stabilize across 2 ticks & convert automatically
                shutil.copy2(fx["png"], watch_in / "fresh_client.png")

                deadline = time.monotonic() + 5.0
                while time.monotonic() < deadline and svc.get_status().processed_count < 1:
                    time.sleep(0.1)

                final_st = svc.get_status()
                assert final_st.processed_count == 1, f"Watch folder did not convert new file: {final_st}"
                assert final_st.last_file == "fresh_client.png"
                assert (watch_in / "fresh_client.png").is_file()  # Original untouched!
                hist_after_watch = app_history.list_history()
                assert hist_after_watch and hist_after_watch[0].source == "watch"
                assert hist_after_watch[0].primary_exists is True
            finally:
                svc.stop(persist=False)
            print("  [OK] Watch Folder anti-loop, snapshot isolation, stability check & auto-convert verified")

            # Test 20: GitHub Auto-Updater semver, URL security, setup/portable selector, clean env, restart args & script
            assert parse_semver("v2.0.1") == (2, 0, 1)
            assert is_newer_version("v2.0.1", "2.0.0") is True
            assert is_newer_version("2.0.0", "2.0.0") is False
            assert is_newer_version("1.9.9", "2.0.0") is False
            assert is_trusted_github_url("https://github.com/qtatarchikq/CopyShift/releases/download/v2.0.1/CopyShift_Setup_2.0.1.exe") is True
            assert is_trusted_github_url("https://objects.githubusercontent.com/abc/setup.exe") is True
            assert is_trusted_github_url("http://github.com/qtatarchikq/CopyShift/x.exe") is False
            assert is_trusted_github_url("https://evil.example.com/CopyShift_Setup_2.0.1.exe") is False

            rel_assets = [
                {"name": "CopyShift.exe", "browser_download_url": "https://github.com/qtatarchikq/CopyShift/releases/download/v2.0.1/CopyShift.exe"},
                {"name": "CopyShift_Setup_2.0.1.exe", "browser_download_url": "https://github.com/qtatarchikq/CopyShift/releases/download/v2.0.1/CopyShift_Setup_2.0.1.exe"},
                {"name": "SHA256SUMS.txt", "browser_download_url": "https://github.com/qtatarchikq/CopyShift/releases/download/v2.0.1/SHA256SUMS.txt"},
            ]
            picked, chk = _select_installer_asset(rel_assets)
            assert picked and picked["name"] == "CopyShift_Setup_2.0.1.exe"
            assert chk and chk["name"] == "SHA256SUMS.txt"

            port_asset, _, port_mode = _select_release_assets(rel_assets, prefer_portable=True)
            assert port_asset and port_asset["name"] == "CopyShift.exe" and port_mode == "portable"
            setup_asset, _, setup_mode = _select_release_assets(rel_assets, prefer_portable=False)
            assert setup_asset and setup_asset["name"] == "CopyShift_Setup_2.0.1.exe" and setup_mode == "setup"

            fake_inst_dir = tmp / "fake_installed"
            (fake_inst_dir / "_internal").mkdir(parents=True)
            assert is_installed_app(app_dir=fake_inst_dir, frozen=True) is True
            assert is_portable_single_exe(app_dir=fake_inst_dir, frozen=True) is False
            fake_port_dir = tmp / "fake_portable"
            fake_port_dir.mkdir()
            assert is_installed_app(app_dir=fake_port_dir, frozen=True) is False
            assert is_portable_single_exe(app_dir=fake_port_dir, frozen=True) is True

            clean_env = build_clean_child_env({"PATH": r"C:\Windows", "_MEIPASS2": "x", "QT_PLUGIN_PATH": "y", "KEEP": "1"})
            assert "_MEIPASS2" not in clean_env and "QT_PLUGIN_PATH" not in clean_env and clean_env["KEEP"] == "1"

            setup_args = build_setup_install_args(tmp / "Setup.exe", install_dir=fake_inst_dir)
            assert "/VERYSILENT" in setup_args and "/SILENT" not in setup_args and "/AUTORESTART=1" in setup_args
            assert "/RESTARTAPPLICATIONS" not in setup_args  # one relaunch only, via [Run] --after-update
            assert f"/DIR={fake_inst_dir}" in setup_args

            assert is_dir_writable(fake_inst_dir) is True
            assert is_dir_writable(tmp / "missing_dir") is False

            idle_svc = GitHubUpdaterService(current_version="2.4.0")
            assert idle_svc.cancel_download().status == "idle"  # no in-flight download, nothing to cancel

            ps_swap = _build_portable_swap_script(12345, tmp / "new.exe", tmp / "Папка" / "CopyShift.exe")
            assert "--after-update" in ps_swap and "Папка" in ps_swap

            # Verify Inno Setup script contains clean _internal wipe & silent auto-restart hook
            iss_text = (Path(__file__).resolve().parent.parent / "installer" / "CopyShift.iss").read_text(encoding="utf-8")
            assert "[InstallDelete]" in iss_text and "{app}\\_internal" in iss_text
            assert "ShouldAutoRestart" in iss_text and "--after-update" in iss_text and "skipifnotsilent" in iss_text

            # Verify no lock deadlock if on_status_change calls svc.get_status() re-entrantly
            reentrant_calls = []
            upd_svc = GitHubUpdaterService(current_version="2.0.0")
            upd_svc.set_callbacks(on_status_change=lambda st: reentrant_calls.append(upd_svc.get_status().status))
            upd_svc.set_check_on_start(False)
            assert reentrant_calls and reentrant_calls[-1] == "idle"

            fake_hash = "a" * 64
            assert parse_sha256_for_file(f"{fake_hash}  CopyShift_Setup_2.0.1.exe\n", "CopyShift_Setup_2.0.1.exe") == fake_hash
            app_config.save_update_prefs(False)
            assert app_config.get_update_prefs()["check_on_start"] is False
            app_config.save_update_prefs(True)
            assert app_config.get_update_prefs()["check_on_start"] is True
            print("  [OK] GitHub Auto-Updater semver, setup/portable selector, clean env, Inno auto-restart & lock safety verified")

            # Test 21: ID Photo Studio exact millimeter sheet layout, affine crop, corner fade & API
            l_3x4_8 = compute_id_sheet_layout(30.0, 40.0, "10x15", 8, 2.0)
            assert (l_3x4_8.sheet_w_mm, l_3x4_8.sheet_h_mm, l_3x4_8.cols, l_3x4_8.rows) == (150.0, 100.0, 4, 2)
            l_35x45_6 = compute_id_sheet_layout(35.0, 45.0, "10x15", 6, 2.0)
            assert (l_35x45_6.sheet_w_mm, l_35x45_6.sheet_h_mm, l_35x45_6.cols, l_35x45_6.rows) == (100.0, 150.0, 2, 3)
            l_4x6_4 = compute_id_sheet_layout(40.0, 60.0, "10x15", 4, 2.0)
            assert (l_4x6_4.sheet_w_mm, l_4x6_4.sheet_h_mm, l_4x6_4.cols, l_4x6_4.rows) == (100.0, 150.0, 2, 2)
            try:
                compute_id_sheet_layout(40.0, 60.0, "10x15", 8, 2.0)
                raise AssertionError("4x6 x8 must not fit on 10x15 without shrinking")
            except ValueError as exc:
                assert "A4" in str(exc)
            l_4x6_a4 = compute_id_sheet_layout(40.0, 60.0, "a4", 8, 2.0)
            assert (l_4x6_a4.sheet_w_mm, l_4x6_a4.sheet_h_mm, l_4x6_a4.cols, l_4x6_a4.rows) == (210.0, 297.0, 4, 2)

            # Synthetic portrait image (dark jacket + face oval on colored background)
            portrait_path = tmp / "client_portrait.jpg"
            pimg = Image.new("RGB", (900, 1200), (140, 175, 195))
            pdraw = ImageDraw.Draw(pimg)
            pdraw.ellipse((270, 180, 630, 640), fill=(235, 195, 165))
            pdraw.ellipse((355, 355, 395, 385), fill=(40, 45, 55))
            pdraw.ellipse((505, 355, 545, 385), fill=(40, 45, 55))
            pdraw.polygon([(140, 1200), (240, 740), (660, 740), (760, 1200)], fill=(30, 45, 70))
            pimg.save(portrait_path, format="JPEG", quality=95)
            pimg.close()

            id_out_dir = tmp / "id_photo_out"
            app_config.set_output_dir(id_out_dir)

            id_core = CopyShiftCore()
            try:
                resp = id_core.generate_id_photo(
                    src_path=portrait_path,
                    req=IdPhotoGenerateRequest(
                        file_id="studio",
                        preset_id="35x45",
                        zoom=1.35,
                        fine_angle=4.5,
                        pan_x=0.05,
                        pan_y=-0.04,
                        brightness=1.06,
                        contrast=1.08,
                        corner_cut="right",
                        sheet_size="10x15",
                        count=6,
                        gap_mm=2.0,
                        cut_lines=True,
                        cut_style="corners",
                        output_format="both",
                        dpi=300,
                        include_single_digital=True,
                    ),
                )
                assert len(resp.outputs) == 3  # PDF + JPG + single digital JPG
                assert resp.zip_path is not None and resp.zip_path.is_file()
                pdf_file = resp.output_dir / resp.outputs[0].rel_path
                jpg_file = resp.output_dir / resp.outputs[1].rel_path
                single_file = resp.output_dir / resp.outputs[2].rel_path

                # Verify exact millimeter PDF dimensions (100 x 150 mm portrait 2x3 in points)
                with pymupdf.open(str(pdf_file)) as doc:
                    assert len(doc) == 1
                    r = doc[0].rect
                    assert abs(r.width - 100.0 * MM_TO_PT) < 1.0
                    assert abs(r.height - 150.0 * MM_TO_PT) < 1.0

                # Verify exact 300 DPI JPG sheet pixels (~1181 x 1772) and DPI metadata
                with Image.open(jpg_file) as jim:
                    assert abs(jim.width - round(100.0 * 300 / 25.4)) <= 2
                    assert abs(jim.height - round(150.0 * 300 / 25.4)) <= 2
                    dpi_meta = jim.info.get("dpi")
                    assert dpi_meta and round(dpi_meta[0]) == 300

                # Verify bottom-right corner fade is clean white on single digital photo
                with Image.open(single_file) as sim:
                    assert abs(sim.width - round(35.0 * 300 / 25.4)) <= 2
                    assert abs(sim.height - round(45.0 * 300 / 25.4)) <= 2
                    br_px = sim.getpixel((sim.width - 3, sim.height - 3))
                    assert min(br_px) >= 245, f"Expected white corner fade, got {br_px}"

                # Verify shift history recorded the ID photo order
                hlist = app_history.list_history()
                assert hlist and hlist[0].job_id == resp.job_id and "3.5×4.5" in hlist[0].preset_label
            finally:
                id_core.shutdown()
            print("  [OK] ID Photo Studio exact mm PDF (100x150) + 300 DPI JPG + white corner fade + single photo + history verified")

            # Test 22: ONNX AI background remover status, URL allowlist & compositing
            assert ai_bg.is_onnx_available() is True
            assert ai_bg._is_trusted_model_url(ai_bg.AI_BG_MODELS["silueta"]["url"]) is True
            assert ai_bg._is_trusted_model_url("http://evil.example/model.onnx") is False
            dummy_rgba = Image.new("RGBA", (64, 64), (20, 40, 60, 0))
            ImageDraw.Draw(dummy_rgba).rectangle((16, 16, 48, 48), fill=(220, 180, 150, 255))
            comp = ai_bg.composite_on_background(dummy_rgba, "#E2F0FF")
            try:
                assert comp.getpixel((2, 2)) == (226, 240, 255)
                assert comp.getpixel((32, 32)) == (220, 180, 150)
            finally:
                comp.close()
                dummy_rgba.close()
            print("  [OK] ONNX AI background remover runtime check, URL security & RGBA compositing verified")

            # Test 23: Native PySide6 UI offscreen smoke test (all 8 tabs, themes, preset & ID photo canvas)
            os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
            from PySide6.QtWidgets import QApplication

            from app.ui.main_window import CopyShiftMainWindow

            ui_core = CopyShiftCore()
            qt_app = QApplication.instance() or QApplication(["CopyShiftTest"])
            win = CopyShiftMainWindow(ui_core)
            try:
                for tab_id in ("convert", "id_photo", "watch", "history", "ai_tools", "print_layouts", "help", "settings"):
                    win.navigate_to(tab_id)
                win.navigate_to("help")
                win.help_page._filter_sections("паспорт")
                assert sum(1 for _, card, _ in win.help_page._cards if not card.isHidden()) >= 2
                win.help_page._filter_sections("")
                assert sum(1 for _, card, _ in win.help_page._cards if not card.isHidden()) == 6
                win.toggle_theme()
                win.toggle_theme()
                win.navigate_to("convert")
                win.convert_page._apply_preset(app_config.COPY_CENTER_PRESETS[0])
                assert win.convert_page.build_options().sheet_layout == "passport_a4"

                # Multi-page results must be surfaced in full on the result card, not only page 1
                multi_out_dir = out / "ui_multi_out"
                multi_out_dir.mkdir(exist_ok=True)
                multi_artifacts = []
                for page_no in range(1, 4):
                    fpath = multi_out_dir / f"документ_p{page_no:02d}.jpg"
                    Image.new("RGB", (120, 90), (200, 150, 100)).save(fpath, "JPEG")
                    multi_artifacts.append(
                        OutputArtifact(
                            name=fpath.name,
                            rel_path=fpath.name,
                            size_bytes=fpath.stat().st_size,
                            ext="jpg",
                            download_url=fpath.name,
                        )
                    )
                ui_job = JobStatus(
                    job_id="ui_multi",
                    status="done",
                    output_dir=str(multi_out_dir),
                    total_files=1,
                    completed_files=1,
                    results=[
                        FileConversionResult(
                            file_id="f1",
                            original_name="документ.docx",
                            status="done",
                            target_format="jpg",
                            outputs=multi_artifacts,
                        )
                    ],
                )
                win.convert_page._last_job = ui_job
                listed = win.convert_page._get_last_artifacts()
                assert [p.name for p in listed] == [a.name for a in multi_artifacts], [p.name for p in listed]
                win.convert_page._on_job_finished(ui_job, None)
                assert "ещё 2" in win.convert_page._res_title.text()
                assert "3" in win.convert_page._res_badge.text()
                assert "документ_p02.jpg" in win.convert_page._res_title.toolTip()

                # Preview dialog must page through every artifact (prev/next), not just the first
                from app.ui.dialogs import NativePreviewDialog

                dlg = NativePreviewDialog(multi_artifacts[0].rel_path and (multi_out_dir / multi_artifacts[0].name), parent=win, files=[multi_out_dir / a.name for a in multi_artifacts])
                assert dlg._file_index == 0 and len(dlg._files) == 3
                assert dlg._page_lbl.text() == "1 / 3"
                dlg._go_forward()
                assert dlg._file_index == 1 and dlg._path.name == "документ_p02.jpg"
                assert dlg._page_lbl.text() == "2 / 3"
                assert dlg._next_btn.isEnabled() is True and dlg._prev_btn.isEnabled() is True
                dlg._go_file(99)
                assert dlg._file_index == 2 and not dlg._next_btn.isEnabled()
                dlg.close()
                win.convert_page._last_job = None
                print("  [OK] Result card exposes all per-page artifacts + preview dialog pages through them")
                win.navigate_to("id_photo")
                win.id_photo_page.load_photo(portrait_path)
                assert win.id_photo_page._canvas.effective_dpi() >= 250

                # Verify SettingsPage handles every UpdateStatus transition cleanly (incl. error retry & release notes)
                win.navigate_to("settings")
                sp = win.settings_page
                sp.sync_update_status(UpdateStatus(status="checking", message="Проверяем…"))
                assert sp._btn_check_upd.isEnabled() is False
                sp.sync_update_status(
                    UpdateStatus(
                        status="available",
                        latest_version="2.1.0",
                        update_available=True,
                        can_auto_install=True,
                        asset_size=65 * 1024 * 1024,
                        release_notes="- Исправлен автоперезапуск\n- Новый Light Pro дизайн",
                        message="Доступна v2.1.0!",
                    )
                )
                assert sp._btn_install_upd.isHidden() is False and sp._upd_notes_box.isHidden() is False
                sp.sync_update_status(
                    UpdateStatus(
                        status="downloading",
                        latest_version="2.1.0",
                        update_available=True,
                        downloaded_bytes=20 * 1024 * 1024,
                        total_bytes=65 * 1024 * 1024,
                        progress_pct=31,
                    )
                )
                assert sp._upd_progress.value() == 31 and sp._upd_progress_lbl.isHidden() is False
                sp.sync_update_status(
                    UpdateStatus(
                        status="error",
                        latest_version="2.1.0",
                        update_available=True,
                        can_auto_install=True,
                        message="Сбой сети",
                    )
                )
                assert sp._btn_install_upd.isHidden() is False and "Повторить" in sp._btn_install_upd.text()
                sp.sync_update_status(UpdateStatus(status="up_to_date", message="Актуально", checked_at="21:35"))
                assert sp._btn_install_upd.isHidden() is True and sp._btn_check_upd.isEnabled() is True
                qt_app.processEvents()
            finally:
                win.close()
                ui_core.shutdown()
            print("  [OK] Native PySide6 UI offscreen test (all 8 tabs, themes, preset & ID photo canvas) verified")
        finally:
            app_config._SETTINGS_FILE = orig_settings_file
            app_config._CURRENT_OUTPUT_DIR = orig_out_dir
            app_config.OUTPUT_DIR = orig_out_dir
            app_history._HISTORY_FILE = orig_history_file

        print("\nALL CONVERSION TESTS PASSED!")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
