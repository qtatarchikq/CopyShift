"""Native CopyShiftCore Stress, Concurrency, Fuzz, and Endurance Torture Suite for CopyShift v2.0."""
from __future__ import annotations

import gc
import os
import shutil
import tempfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Dict, List

import docx
import openpyxl
import psutil
import pymupdf
from _isolation import isolate_settings
from PIL import Image, ImageDraw

import app.config as app_config
import app.history as app_history

isolate_settings()
from app.models import ConversionOptions, IdPhotoGenerateRequest
from app.services import THUMBS_DIR, CopyShiftCore


def _rss_mb() -> float:
    return psutil.Process(os.getpid()).memory_info().rss / (1024 * 1024)


def _make_fixtures(root: Path) -> Dict[str, Path]:
    fx: Dict[str, Path] = {}
    img = Image.new("RGB", (1000, 1400), (220, 225, 232))
    d = ImageDraw.Draw(img)
    d.ellipse((300, 220, 700, 720), fill=(235, 195, 165))
    d.rectangle((140, 820, 860, 1380), fill=(35, 50, 80))
    p_jpg = root / "portrait.jpg"
    img.save(p_jpg, format="JPEG", quality=92)
    img.close()
    fx["jpg"] = p_jpg

    p_png = root / "logo.png"
    rgba = Image.new("RGBA", (600, 400), (0, 0, 0, 0))
    ImageDraw.Draw(rgba).rectangle((40, 40, 560, 360), fill=(37, 99, 235, 220))
    rgba.save(p_png, format="PNG")
    rgba.close()
    fx["png"] = p_png

    p_pdf = root / "doc.pdf"
    pdf = pymupdf.open()
    for i in range(3):
        pg = pdf.new_page(width=595, height=842)
        pg.insert_text((72, 100), f"CopyShift Stress Page {i + 1}", fontsize=16)
    pdf.save(str(p_pdf))
    pdf.close()
    fx["pdf"] = p_pdf

    p_docx = root / "note.docx"
    wd = docx.Document()
    wd.add_heading("Стресс-тест CopyShift v2.0", level=1)
    wd.add_paragraph("Проверка многопоточной и циклической конвертации.")
    wd.save(str(p_docx))
    fx["docx"] = p_docx

    p_xlsx = root / "table.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["Позиция", "Кол-во", "Сумма"])
    ws.append(["Печать A4", 10, 150])
    wb.save(p_xlsx)
    fx["xlsx"] = p_xlsx

    p_corrupt = root / "corrupt.jpg"
    p_corrupt.write_bytes(b"\xff\xd8\xff\xe0not_a_real_jpeg_payload_0000")
    fx["corrupt_jpg"] = p_corrupt

    p_corrupt_pdf = root / "broken.pdf"
    p_corrupt_pdf.write_bytes(b"%PDF-1.4\nbroken_stream")
    fx["corrupt_pdf"] = p_corrupt_pdf
    return fx


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    tmp = Path(tempfile.mkdtemp(prefix="copyshift_v2_torture_"))
    orig_settings = app_config._SETTINGS_FILE
    orig_out = app_config.get_output_dir()
    orig_hist = app_history._HISTORY_FILE

    issues: List[str] = []
    try:
        app_config._SETTINGS_FILE = tmp / "settings.json"
        app_history._HISTORY_FILE = tmp / "history.json"
        out_root = tmp / "output"
        app_config.set_output_dir(out_root)
        fx = _make_fixtures(tmp)

        core = CopyShiftCore()
        try:
            # 1. Corrupt & fuzz resilience
            added, _ = core.ingest_paths([fx["corrupt_jpg"], fx["corrupt_pdf"]])
            job, _ = core.run_conversion(added, ConversionOptions(target_format="pdf"))
            if job.failed_files != 2:
                issues.append(f"Corrupt files should fail gracefully, got {job.failed_files}")
            core.clear_queue()
            print("  [1/5] Corrupt file fuzz resilience: OK")

            # 2. Mixed batch merge (PNG + JPG + PDF + DOCX + XLSX -> 1 PDF)
            added, _ = core.ingest_paths([fx["png"], fx["jpg"], fx["pdf"], fx["docx"], fx["xlsx"]])
            job, entry = core.run_conversion(
                added,
                ConversionOptions(target_format="pdf", merge_to_single_pdf=True, merged_filename="Mixed_Batch"),
                preset_label="Смешанный пакет",
            )
            if job.status != "done" or not job.merged_output or entry is None:
                issues.append(f"Mixed batch failed: {job.error}")
            core.clear_queue()
            print("  [2/5] Mixed multi-format merge to single PDF: OK")

            # 3. Concurrent batch conversion stress (6 simultaneous jobs)
            def _worker(idx: int) -> bool:
                c = CopyShiftCore()
                try:
                    files, _ = c.ingest_paths([fx["png"], fx["pdf"]])
                    j, _ = c.run_conversion(files, ConversionOptions(target_format="jpg", dpi=150))
                    return j.status == "done" and j.completed_files == 2
                finally:
                    c.shutdown()

            with ThreadPoolExecutor(max_workers=6) as pool:
                futs = [pool.submit(_worker, i) for i in range(6)]
                results = [f.result() for f in as_completed(futs)]
            if not all(results):
                issues.append("Concurrent conversion stress had failures")
            print("  [3/5] 6-way concurrent conversion stress: OK")

            # 4. ID Photo Studio rapid bundle generation stress
            for preset_id, sheet, cnt in (("3x4", "10x15", 8), ("35x45", "10x15", 6), ("4x6", "a4", 8), ("5x5", "a4", 4)):
                res = core.generate_id_photo(
                    fx["jpg"],
                    IdPhotoGenerateRequest(
                        file_id="stress",
                        preset_id=preset_id,  # type: ignore[arg-type]
                        sheet_size=sheet,  # type: ignore[arg-type]
                        count=cnt,  # type: ignore[arg-type]
                        output_format="both",
                        include_single_digital=True,
                    ),
                )
                if len(res.outputs) != 3:
                    issues.append(f"ID Photo {preset_id} expected 3 outputs, got {len(res.outputs)}")
            print("  [4/5] ID Photo Studio 4-preset millimeter bundle stress: OK")

            # 5. 40-cycle RAM endurance test
            gc.collect()
            ram_start = _rss_mb()
            for i in range(40):
                files, _ = core.ingest_paths([fx["jpg"], fx["pdf"]])
                j, _ = core.run_conversion(files, ConversionOptions(target_format="pdf", dpi=150))
                if j.status != "done":
                    issues.append(f"Endurance cycle {i} failed")
                    break
                shutil.rmtree(Path(j.output_dir), ignore_errors=True)
                core.clear_queue()
            gc.collect()
            ram_end = _rss_mb()
            delta = ram_end - ram_start
            print(f"  [5/5] 40-cycle RAM endurance: start={ram_start:.1f} MB -> end={ram_end:.1f} MB (delta={delta:+.1f} MB)")
            if delta > 80.0:
                issues.append(f"Excessive RAM growth: +{delta:.1f} MB")
        finally:
            core.shutdown()

        leftover_thumbs = list(THUMBS_DIR.glob("*")) if THUMBS_DIR.is_dir() else []
        if leftover_thumbs:
            issues.append(f"Leftover thumbnails after shutdown: {len(leftover_thumbs)}")

        if issues:
            print("\nTORTURE SUITE FOUND ISSUES:")
            for it in issues:
                print(f"  - {it}")
            raise SystemExit(1)

        print("\nALL 5 NATIVE STRESS & TORTURE TESTS PASSED (0 ISSUES)!")
    finally:
        app_config._SETTINGS_FILE = orig_settings
        app_config._CURRENT_OUTPUT_DIR = orig_out
        app_config.OUTPUT_DIR = orig_out
        app_history._HISTORY_FILE = orig_hist
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    import sys

    main()
