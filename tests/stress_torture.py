"""
Brutal Stress, Concurrency, Fuzz, Security, and Endurance Torture Suite for CopyShift.
Runs against a real live local Uvicorn server to catch real HTTP/SSE/RAM/handle/COM/race issues.
"""
from __future__ import annotations

import gc
import io
import json
import os
import shutil
import socket
import tempfile
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Dict, List, Tuple

import docx
import openpyxl
import pptx
import psutil
import pymupdf
import uvicorn
from PIL import Image, ImageDraw

import app.history as app_history
from app.config import UPLOAD_DIR, get_output_dir
from app.main import _JOB_EVENTS, _JOBS, _UPLOADS, app

_NO_PROXY_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _wait_server(port: int, timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                return
        except OSError:
            time.sleep(0.05)
    raise RuntimeError("Server failed to start")


def _http_json(url: str, method: str = "GET", payload: Any = None, timeout: float = 30.0) -> Tuple[int, Any]:
    data = None
    headers = {}
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with _NO_PROXY_OPENER.open(req, timeout=timeout) as resp:
            raw = resp.read()
            try:
                return resp.status, json.loads(raw.decode("utf-8"))
            except Exception:
                return resp.status, raw
    except urllib.error.HTTPError as err:
        raw = err.read()
        try:
            return err.code, json.loads(raw.decode("utf-8"))
        except Exception:
            return err.code, raw.decode("utf-8", errors="replace")


def _http_upload(base: str, files: List[Tuple[str, bytes]], timeout: float = 60.0) -> Tuple[int, Any]:
    boundary = "----CopyShiftTortureBoundary987654321"
    body = io.BytesIO()
    for fname, content in files:
        body.write(f"--{boundary}\r\n".encode("utf-8"))
        body.write(f'Content-Disposition: form-data; name="files"; filename="{fname}"\r\n'.encode("utf-8"))
        body.write(b"Content-Type: application/octet-stream\r\n\r\n")
        body.write(content)
        body.write(b"\r\n")
    body.write(f"--{boundary}--\r\n".encode("utf-8"))

    req = urllib.request.Request(
        f"{base}/api/upload",
        data=body.getvalue(),
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
        method="POST",
    )
    try:
        with _NO_PROXY_OPENER.open(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        raw = err.read()
        try:
            return err.code, json.loads(raw.decode("utf-8"))
        except Exception:
            return err.code, raw.decode("utf-8", errors="replace")


def _wait_job(base: str, job_id: str, timeout: float = 90.0) -> Dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        code, data = _http_json(f"{base}/api/jobs/{job_id}")
        if code == 200 and data.get("status") in ("done", "error"):
            return data
        time.sleep(0.08)
    raise TimeoutError(f"Job {job_id} timed out after {timeout}s")


def _snapshot_external_procs() -> Dict[str, set[int]]:
    targets = ("WINWORD.EXE", "EXCEL.EXE", "POWERPNT.EXE", "chrome.exe", "msedge.exe")
    snap: Dict[str, set[int]] = {t: set() for t in targets}
    for proc in psutil.process_iter(["pid", "name"]):
        try:
            name = (proc.info["name"] or "").upper()
            for t in targets:
                if name == t.upper():
                    snap[t].add(proc.info["pid"])
        except Exception:
            pass
    return snap


def _make_jpg_bytes(w: int, h: int, color=(60, 120, 220), quality=82) -> bytes:
    img = Image.new("RGB", (w, h), color)
    d = ImageDraw.Draw(img)
    d.rectangle((w // 10, h // 10, w - w // 10, h - h // 10), fill=(245, 245, 245))
    d.line((0, 0, w, h), fill=(30, 30, 30), width=max(1, min(w, h) // 100))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=quality)
    img.close()
    return buf.getvalue()


def _make_pdf_bytes(pages: int, with_images: bool = True) -> bytes:
    doc = pymupdf.open()
    tiny_jpg = _make_jpg_bytes(400, 300, (40, 160, 110), quality=75) if with_images else None
    for i in range(pages):
        p = doc.new_page(width=595, height=842)
        p.insert_text((60, 72), f"Stress Test Page {i + 1} / {pages}", fontsize=16)
        if tiny_jpg and i % 3 == 0:
            p.insert_image(pymupdf.Rect(60, 110, 460, 410), stream=tiny_jpg)
    out = doc.tobytes()
    doc.close()
    return out


def _make_docx_bytes(title: str) -> bytes:
    d = docx.Document()
    d.add_heading(title, level=1)
    d.add_paragraph("Стресс-тест кириллицы, таблиц и параллельной конвертации CopyShift.")
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


def _make_xlsx_bytes() -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["Позиция", "Кол-во", "Сумма"])
    for i in range(1, 40):
        ws.append([f"Услуга печати #{i}", i, i * 25])
    buf = io.BytesIO()
    wb.save(buf)
    wb.close()
    return buf.getvalue()


def _make_pptx_bytes() -> bytes:
    prs = pptx.Presentation()
    for i in range(3):
        s = prs.slides.add_slide(prs.slide_layouts[1])
        s.shapes.title.text = f"Слайд стресс-теста {i + 1}"
        s.placeholders[1].text = "Параллельный экспорт презентации в PDF"
    buf = io.BytesIO()
    prs.save(buf)
    return buf.getvalue()


def main() -> None:
    orig_history_file = app_history._HISTORY_FILE
    torture_hist_dir = Path(tempfile.mkdtemp(prefix="copyshift_torture_hist_"))
    app_history._HISTORY_FILE = torture_hist_dir / "history.json"

    port = _find_free_port()
    base = f"http://127.0.0.1:{port}"
    proc_self = psutil.Process()

    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_config=None, access_log=False)
    server = uvicorn.Server(config)
    t_srv = threading.Thread(target=server.run, daemon=True)
    t_srv.start()
    _wait_server(port)

    # Isolate output cleanup list so we don't nuke user's real outputs
    created_jobs: List[str] = []
    issues: List[str] = []
    procs_before = _snapshot_external_procs()

    def _rec_issue(msg: str) -> None:
        print(f"  [ISSUE FOUND] {msg}")
        issues.append(msg)

    def _stats(tag: str) -> Tuple[float, int, int]:
        rss = proc_self.memory_info().rss / (1024 * 1024)
        handles = proc_self.num_handles() if hasattr(proc_self, "num_handles") else 0
        threads = proc_self.num_threads()
        print(f"  [METRICS {tag}] RAM={rss:.1f} MB | Handles={handles} | Threads={threads} | _JOBS={len(_JOBS)} | _EVENTS={len(_JOB_EVENTS)} | _UPLOADS={len(_UPLOADS)}")
        return rss, handles, threads

    try:
        print(f"=== CopyShift Torture Suite started on {base} ===")
        base_rss, base_handles, _ = _stats("BASELINE")

        # ------------------------------------------------------------------
        # SCENARIO 1: Heavy Burst Batch (60 x 6MP photos -> 4-on-A4 + JPG)
        # ------------------------------------------------------------------
        print("\n[1/10] Heavy Burst: 60 x 3000x2000 (6MP) photos -> 4-on-A4 PDF & WebP")
        sample_6mp = _make_jpg_bytes(3000, 2000, (37, 99, 235), quality=85)
        t0 = time.perf_counter()
        code, up = _http_upload(base, [(f"burst_{i:02d}.jpg", sample_6mp) for i in range(60)], timeout=90)
        assert code == 200 and len(up["uploaded"]) == 60, f"Burst upload failed: {code}"
        fids = [f["id"] for f in up["uploaded"]]
        print(f"  Uploaded 60x 6MP photos ({len(sample_6mp)*60/1e6:.1f} MB) + thumbnails in {time.perf_counter()-t0:.2f}s")

        # 60 photos -> 15 sheets of 4-on-A4 PDF with cut lines!
        t1 = time.perf_counter()
        code, job = _http_json(
            f"{base}/api/convert",
            "POST",
            {
                "file_ids": fids,
                "options": {
                    "target_format": "pdf",
                    "merge_to_single_pdf": True,
                    "sheet_layout": "grid_2x2_a4",
                    "cut_lines": True,
                    "dpi": 300,
                    "quality": 85,
                    "merged_filename": "Burst_60_Photos",
                },
            },
        )
        assert code == 200
        created_jobs.append(job["job_id"])
        done_job = _wait_job(base, job["job_id"], timeout=120)
        if done_job["status"] != "done" or not done_job.get("merged_output"):
            _rec_issue(f"60-photo 4-on-A4 failed: {done_job.get('error')}")
        else:
            code_p, info_p = _http_json(f"{base}/api/jobs/{job['job_id']}/pdf-info/{done_job['merged_output']['rel_path']}")
            print(f"  60 photos -> {info_p.get('pages')} A4 sheets ({done_job['merged_output']['size_bytes']/1e6:.2f} MB) in {time.perf_counter()-t1:.2f}s")
            assert info_p.get("pages") == 15

        _http_json(f"{base}/api/files", "DELETE")
        _stats("AFTER 60x6MP")

        # ------------------------------------------------------------------
        # SCENARIO 2: Giant 48 MP photo & 200 MP Decompression Bomb
        # ------------------------------------------------------------------
        print("\n[2/10] Giant 48 MP photo & 200 MP Decompression Bomb test")
        giant_48mp = _make_jpg_bytes(8000, 6000, (16, 185, 129), quality=75)
        code, up = _http_upload(base, [("giant_48mp.jpg", giant_48mp)])
        assert code == 200
        fid_48 = up["uploaded"][0]["id"]
        code, j48 = _http_json(
            f"{base}/api/convert",
            "POST",
            {"file_ids": [fid_48], "options": {"target_format": "pdf", "color_mode": "bw_scan", "page_size": "a4_auto"}},
        )
        created_jobs.append(j48["job_id"])
        r48 = _wait_job(base, j48["job_id"], timeout=60)
        if r48["status"] != "done":
            _rec_issue(f"48MP B&W A4 PDF failed: {r48}")
        else:
            print(f"  48MP -> B&W A4 PDF OK in {r48['total_duration_ms']} ms")

        # 200 MP decompression bomb PNG (15000 x 14000 solid color compresses to ~100KB PNG!)
        old_max = Image.MAX_IMAGE_PIXELS
        Image.MAX_IMAGE_PIXELS = None
        bomb_img = Image.new("L", (15000, 14000), 200)
        bomb_buf = io.BytesIO()
        bomb_img.save(bomb_buf, format="PNG")
        bomb_img.close()
        Image.MAX_IMAGE_PIXELS = old_max
        bomb_bytes = bomb_buf.getvalue()
        print(f"  Generated 210MP PNG bomb ({len(bomb_bytes)/1024:.1f} KB compressed)")

        code, up_b = _http_upload(base, [("bomb_210mp.png", bomb_bytes)])
        if code == 200 and up_b["uploaded"]:
            fid_b = up_b["uploaded"][0]["id"]
            code, jb = _http_json(
                f"{base}/api/convert",
                "POST",
                {"file_ids": [fid_b], "options": {"target_format": "jpg"}},
            )
            created_jobs.append(jb["job_id"])
            rb = _wait_job(base, jb["job_id"], timeout=60)
            err_txt = rb["results"][0].get("error") or ""
            print(f"  210MP bomb result: status={rb['results'][0]['status']}, err={err_txt[:110]}")
            if rb["results"][0]["status"] == "error" and "exceeds limit" in err_txt.lower():
                _rec_issue("210MP image produced raw English Pillow DecompressionBombError instead of clear Russian message/safe guard")
        _http_json(f"{base}/api/files", "DELETE")

        # ------------------------------------------------------------------
        # SCENARIO 3: 120-page PDF -> JPGs + ZIP + Compress + 20 Concurrent Previews
        # ------------------------------------------------------------------
        print("\n[3/10] Huge 120-page PDF -> Compress + 120 JPGs + ZIP + 20 parallel page previews")
        pdf120 = _make_pdf_bytes(120, with_images=True)
        code, up = _http_upload(base, [("big_120p.pdf", pdf120)])
        assert code == 200 and up["uploaded"][0]["page_count"] == 120
        fid_120 = up["uploaded"][0]["id"]

        # Compress 120 pages
        t0 = time.perf_counter()
        code, jc = _http_json(
            f"{base}/api/convert",
            "POST",
            {"file_ids": [fid_120], "options": {"target_format": "pdf", "pdf_compress": "medium"}},
        )
        created_jobs.append(jc["job_id"])
        rc = _wait_job(base, jc["job_id"], timeout=90)
        assert rc["status"] == "done"
        print(f"  120-page PDF compress: {len(pdf120)/1024:.0f} KB -> {rc['results'][0]['output_size']/1024:.0f} KB in {time.perf_counter()-t0:.2f}s")

        # 20 concurrent PDF page previews!
        t_pv = time.perf_counter()
        rel_120 = rc["results"][0]["outputs"][0]["rel_path"]
        with ThreadPoolExecutor(max_workers=10) as pool:
            futs = [
                pool.submit(_http_json, f"{base}/api/jobs/{jc['job_id']}/pdf-page/{i}/{rel_120}")
                for i in range(20)
            ]
            statuses = [f.result()[0] for f in futs]
        if any(s != 200 for s in statuses):
            _rec_issue(f"Concurrent PDF preview failed: {statuses}")
        else:
            print(f"  20 parallel PDF page previews: ALL 200 OK in {(time.perf_counter()-t_pv)*1000:.0f} ms")

        # 120 pages -> 120 JPGs + ZIP
        t0 = time.perf_counter()
        code, jj = _http_json(
            f"{base}/api/convert",
            "POST",
            {"file_ids": [fid_120], "options": {"target_format": "jpg", "dpi": 100, "quality": 80}},
        )
        created_jobs.append(jj["job_id"])
        rj = _wait_job(base, jj["job_id"], timeout=120)
        assert rj["status"] == "done" and len(rj["results"][0]["outputs"]) == 120 and rj.get("zip_url")
        print(f"  120-page PDF -> 120 JPGs + ZIP OK in {time.perf_counter()-t0:.2f}s")

        _http_json(f"{base}/api/files", "DELETE")
        _stats("AFTER 120p PDF")

        # ------------------------------------------------------------------
        # SCENARIO 4: 10 Simultaneous Concurrent Jobs Stampede + SSE Disconnects
        # ------------------------------------------------------------------
        print("\n[4/10] Stampede: 10 simultaneous jobs (Images + PDF + DOCX + XLSX + PPTX + CSV + MD) + abrupt SSE disconnects")
        mix_files = [
            ("st_img.jpg", _make_jpg_bytes(1200, 900)),
            ("st_pdf.pdf", _make_pdf_bytes(3, with_images=False)),
            ("st_doc.docx", _make_docx_bytes("Параллельный Word")),
            ("st_xls.xlsx", _make_xlsx_bytes()),
            ("st_ppt.pptx", _make_pptx_bytes()),
            ("st_csv.csv", "Колонка1;Колонка2\r\nЗначение;100\r\n".encode("cp1251")),
            ("st_md.md", "# Заголовок\nТекст стресс-теста\n".encode("utf-8")),
        ]
        code, up = _http_upload(base, mix_files)
        assert code == 200 and len(up["uploaded"]) == 7
        mix_ids = [f["id"] for f in up["uploaded"]]

        job_payloads = [
            {"file_ids": [mix_ids[0]], "options": {"target_format": "webp"}},
            {"file_ids": [mix_ids[1]], "options": {"target_format": "png", "dpi": 150}},
            {"file_ids": [mix_ids[2]], "options": {"target_format": "pdf"}},
            {"file_ids": [mix_ids[3]], "options": {"target_format": "pdf"}},
            {"file_ids": [mix_ids[4]], "options": {"target_format": "pdf"}},
            {"file_ids": [mix_ids[5]], "options": {"target_format": "xlsx"}},
            {"file_ids": [mix_ids[6]], "options": {"target_format": "docx"}},
            {"file_ids": [mix_ids[0], mix_ids[1]], "options": {"target_format": "pdf", "sheet_layout": "passport_a4", "merge_to_single_pdf": True}},
            {"file_ids": [mix_ids[0]], "options": {"target_format": "pdf", "sheet_layout": "grid_2x2_a4", "repeat_single_on_sheet": True, "cut_lines": True}},
            {"file_ids": [mix_ids[2], mix_ids[6]], "options": {"target_format": "pdf", "merge_to_single_pdf": True}},
        ]

        def _launch_and_sse(idx: int, pl: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
            c, j = _http_json(f"{base}/api/convert", "POST", pl)
            assert c == 200
            jid = j["job_id"]
            created_jobs.append(jid)
            # Half the clients open SSE and abruptly abort connection mid-stream!
            if idx % 2 == 0:
                try:
                    req = urllib.request.Request(f"{base}/api/jobs/{jid}/events")
                    with _NO_PROXY_OPENER.open(req, timeout=2.0) as resp:
                        resp.read(80)  # abruptly close socket mid-SSE!
                except Exception:
                    pass
            return idx, _wait_job(base, jid, timeout=120)

        t0 = time.perf_counter()
        with ThreadPoolExecutor(max_workers=10) as pool:
            futs = [pool.submit(_launch_and_sse, i, pl) for i, pl in enumerate(job_payloads)]
            stampede_results = [f.result() for f in as_completed(futs)]

        failed_stampede = [(i, r.get("error") or r["results"]) for i, r in stampede_results if r["status"] != "done"]
        if failed_stampede:
            _rec_issue(f"Stampede failures: {failed_stampede}")
        else:
            print(f"  All 10 concurrent jobs (incl. Word/Excel/PPT COM + SSE aborts) finished DONE in {time.perf_counter()-t0:.2f}s")
        _http_json(f"{base}/api/files", "DELETE")

        # ------------------------------------------------------------------
        # SCENARIO 5: Corrupted / Malformed / Evil Files Fuzzing
        # ------------------------------------------------------------------
        print("\n[5/10] Corrupted / Malformed / Evil Files Fuzzing")
        valid_jpg = _make_jpg_bytes(300, 200)
        evil_batch = [
            ("valid_anchor.jpg", valid_jpg),
            ("truncated.jpg", valid_jpg[:120]),
            ("fake_pdf.pdf", b"%PDF-1.7\nGARBAGE_CORRUPTED_BYTES_NOT_A_PDF"),
            ("fake_docx.docx", b"NOT_A_ZIP_AT_ALL_123456789"),
            ("fake_xlsx.xlsx", b"PK\x03\x04CORRUPT_ZIP_HEADER"),
            ("fake_pptx.pptx", b"RANDOM_BYTES_PPTX"),
            ("fake_heic.heic", b"\x00\x00\x00\x18ftypheicCORRUPT"),
            ("xxe_broken.svg", b'<?xml version="1.0"?><!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///C:/Windows/win.ini">]><svg>&xxe;</svg>'),
            ("zero_svg.svg", b'<svg xmlns="http://www.w3.org/2000/svg" width="0" height="0"></svg>'),
            ("empty_0b.jpg", b""),
            ("../../traversal.jpg", valid_jpg),
            ("📄 Паспорт🔥 #1 [финал] 100% (копия) " + ("а" * 170) + ".jpg", valid_jpg),
        ]
        code, up = _http_upload(base, evil_batch)
        if code != 200:
            _rec_issue(f"Evil batch upload crashed with HTTP {code}: {up}")
        else:
            print(f"  Evil upload handled cleanly: uploaded={len(up['uploaded'])}, skipped={len(up['skipped'])}")
            evil_ids = [f["id"] for f in up["uploaded"]]
            code, je = _http_json(
                f"{base}/api/convert",
                "POST",
                {"file_ids": evil_ids, "options": {"target_format": "pdf"}},
            )
            assert code == 200
            created_jobs.append(je["job_id"])
            re_job = _wait_job(base, je["job_id"], timeout=60)
            ok_names = [r["original_name"] for r in re_job["results"] if r["status"] == "done"]
            err_names = [(r["original_name"], r["error"]) for r in re_job["results"] if r["status"] == "error"]
            print(f"  Evil convert survived! Valid succeeded: {len(ok_names)}, Bad gracefully errored: {len(err_names)}")
            if "valid_anchor.jpg" not in ok_names:
                _rec_issue("Valid file inside evil batch failed to convert!")
            for n, e in err_names:
                print(f"    - {n}: {str(e)[:90]}")
        _http_json(f"{base}/api/files", "DELETE")

        # ------------------------------------------------------------------
        # SCENARIO 6: Security Path Traversal & Bad API Inputs Fuzzing
        # ------------------------------------------------------------------
        print("\n[6/10] API Security & Validation Fuzzing")
        sec_checks = [
            ("GET", f"{base}/api/jobs/../../etc/passwd/download/x", None, (403, 404)),
            ("GET", f"{base}/api/jobs/{created_jobs[0]}/download/../../../app/main.py", None, (400, 403, 404)),
            ("GET", f"{base}/api/jobs/{created_jobs[0]}/preview/..\\..\\app\\main.py", None, (400, 403, 404)),
            ("POST", f"{base}/api/jobs/..%2F..%2FWindows/open-folder", None, (403, 404)),
            ("POST", f"{base}/api/convert", {"file_ids": [], "options": {}}, (400, 422)),
            ("POST", f"{base}/api/convert", {"file_ids": ["nonexistent"], "options": {"quality": 999}}, (422,)),
            ("POST", f"{base}/api/convert", {"file_ids": ["nonexistent"], "options": {"dpi": 99999}}, (422,)),
            ("POST", f"{base}/api/convert", {"file_ids": ["nonexistent"], "options": {"rotation": 45}}, (422,)),
        ]
        for meth, url, pl, expected_codes in sec_checks:
            c, body = _http_json(url, meth, pl)
            if c not in expected_codes:
                _rec_issue(f"Security/validation unexpected {c} for {meth} {url}: {body}")
        print(f"  All {len(sec_checks)} security & validation checks returned safe error codes")

        # ------------------------------------------------------------------
        # SCENARIO 7: RACE CONDITION — Delete/Clear Queue WHILE Converting!
        # ------------------------------------------------------------------
        print("\n[7/10] Race Condition: DELETE /api/files WHILE conversion is actively running!")
        race_imgs = [(f"race_{i}.jpg", _make_jpg_bytes(2400, 1800)) for i in range(12)]
        code, up = _http_upload(base, race_imgs)
        race_ids = [f["id"] for f in up["uploaded"]]
        code, jrace = _http_json(
            f"{base}/api/convert",
            "POST",
            {"file_ids": race_ids, "options": {"target_format": "pdf", "color_mode": "bw_scan", "merge_to_single_pdf": True}},
        )
        created_jobs.append(jrace["job_id"])
        # Immediately wipe the upload queue mid-conversion!
        time.sleep(0.03)
        _http_json(f"{base}/api/files", "DELETE")
        rrace = _wait_job(base, jrace["job_id"], timeout=60)
        if rrace["failed_files"] > 0 or rrace["status"] != "done":
            _rec_issue(
                f"RACE BUG CONFIRMED: Clearing queue mid-conversion broke active job! "
                f"status={rrace['status']}, completed={rrace['completed_files']}/12, failed={rrace['failed_files']}"
            )
        else:
            print(f"  Mid-conversion queue clear survived cleanly: {rrace['completed_files']}/12 done")

        # ------------------------------------------------------------------
        # SCENARIO 8: Extreme Aspect Ratios & Exotic Image Modes (contain + cover)
        # ------------------------------------------------------------------
        print("\n[8/10] Extreme Aspects (1x1, 5000x20, 20x5000) & Exotic Modes (CMYK, 1-bit, GIF, P-alpha, I;16)")
        exotic: List[Tuple[str, bytes]] = []

        def _save_mem(im: Image.Image, fmt: str, **kw) -> bytes:
            b = io.BytesIO()
            im.save(b, format=fmt, **kw)
            im.close()
            return b.getvalue()

        exotic.append(("tiny_1x1.png", _save_mem(Image.new("RGB", (1, 1), (255, 0, 0)), "PNG")))
        exotic.append(("pano_5000x20.jpg", _save_mem(Image.new("RGB", (5000, 20), (30, 100, 200)), "JPEG")))
        exotic.append(("receipt_20x5000.png", _save_mem(Image.new("RGB", (20, 5000), (240, 240, 240)), "PNG")))
        exotic.append(("cmyk_print.jpg", _save_mem(Image.new("CMYK", (600, 400), (10, 80, 90, 0)), "JPEG")))
        exotic.append(("fax_1bit.tiff", _save_mem(Image.new("1", (600, 800), 1), "TIFF")))
        # Palette PNG with transparency
        p_img = Image.new("RGBA", (300, 300), (0, 0, 0, 0))
        ImageDraw.Draw(p_img).ellipse((30, 30, 270, 270), fill=(220, 40, 60, 255))
        p_quant = p_img.convert("P", palette=Image.Palette.ADAPTIVE)
        p_img.close()
        exotic.append(("palette_alpha.png", _save_mem(p_quant, "PNG", transparency=0)))
        # Multi-frame animated GIF
        f1 = Image.new("RGB", (200, 200), (255, 0, 0))
        f2 = Image.new("RGB", (200, 200), (0, 255, 0))
        gb = io.BytesIO()
        f1.save(gb, format="GIF", save_all=True, append_images=[f2], duration=100, loop=0)
        f1.close()
        f2.close()
        exotic.append(("animated.gif", gb.getvalue()))
        exotic.append(("scan_16bit.png", _save_mem(Image.new("I;16", (400, 300), 32000), "PNG")))

        code, up = _http_upload(base, exotic)
        assert code == 200 and len(up["uploaded"]) == len(exotic)
        ex_ids = [f["id"] for f in up["uploaded"]]

        for fit_mode in ("contain", "cover"):
            code, jex = _http_json(
                f"{base}/api/convert",
                "POST",
                {
                    "file_ids": ex_ids,
                    "options": {
                        "target_format": "pdf",
                        "merge_to_single_pdf": True,
                        "sheet_layout": "grid_2x2_a4",
                        "fit_mode": fit_mode,
                        "cut_lines": True,
                    },
                },
            )
            created_jobs.append(jex["job_id"])
            rex = _wait_job(base, jex["job_id"], timeout=60)
            if rex["status"] != "done" or rex["failed_files"] > 0:
                _rec_issue(f"Exotic images failed in 4-on-A4 ({fit_mode}): {rex['results']}")
            else:
                print(f"  All {len(exotic)} exotic images -> 4-on-A4 ({fit_mode}) OK in {rex['total_duration_ms']} ms")
        _http_json(f"{base}/api/files", "DELETE")

        # ------------------------------------------------------------------
        # SCENARIO 9: All-Day Shift Endurance (50 sequential HTTP jobs > MAX_JOBS_HISTORY)
        # ------------------------------------------------------------------
        print("\n[9/10] Endurance Shift: 50 consecutive upload -> convert -> download -> clear cycles")
        shift_jpg = _make_jpg_bytes(1600, 1200)
        rss_start, handles_start, _ = _stats("SHIFT START")
        t_shift = time.perf_counter()
        for cycle in range(50):
            c, up = _http_upload(base, [(f"shift_{cycle}.jpg", shift_jpg)])
            assert c == 200
            fid = up["uploaded"][0]["id"]
            c, j = _http_json(
                f"{base}/api/convert",
                "POST",
                {"file_ids": [fid], "options": {"target_format": "pdf", "color_mode": "bw_scan" if cycle % 2 else "original"}},
            )
            assert c == 200
            created_jobs.append(j["job_id"])
            rj = _wait_job(base, j["job_id"], timeout=30)
            assert rj["status"] == "done"
            # Download output to verify file serving
            dl_code, dl_bytes = _http_json(f"{base}{rj['results'][0]['outputs'][0]['download_url']}")
            assert dl_code == 200 and len(dl_bytes) > 500
            _http_json(f"{base}/api/files", "DELETE")
        gc.collect()
        rss_end, handles_end, _ = _stats("SHIFT END (50 cycles)")
        print(f"  50 full cycles completed in {time.perf_counter()-t_shift:.2f}s | RAM delta={rss_end - rss_start:+.1f} MB | Handles delta={handles_end - handles_start:+d}")
        if len(_JOBS) > 30:
            _rec_issue(f"_JOBS exceeded MAX_JOBS_HISTORY=30: len={len(_JOBS)}")
        if len(_JOB_EVENTS) > 0:
            _rec_issue(f"_JOB_EVENTS leaked entries: len={len(_JOB_EVENTS)}")
        if len(_UPLOADS) > 0:
            _rec_issue(f"_UPLOADS not empty: len={len(_UPLOADS)}")
        leftover_uploads = list(UPLOAD_DIR.iterdir()) if UPLOAD_DIR.is_dir() else []
        if leftover_uploads:
            _rec_issue(f"Leftover files in UPLOAD_DIR: {len(leftover_uploads)}")
        if (rss_end - rss_start) > 45.0:
            _rec_issue(f"Memory grew too much during 50-cycle endurance shift: +{rss_end - rss_start:.1f} MB")
        if (handles_end - handles_start) > 120:
            _rec_issue(f"OS handle leak detected during 50-cycle shift: +{handles_end - handles_start}")

        # ------------------------------------------------------------------
        # SCENARIO 10: Zombie Office/Chrome Process Audit
        # ------------------------------------------------------------------
        print("\n[10/10] External Zombie Process Audit (Word/Excel/PowerPoint/Chrome/Edge)")
        time.sleep(1.0)
        procs_after = _snapshot_external_procs()
        for pname, after_pids in procs_after.items():
            leaked = after_pids - procs_before[pname]
            if leaked:
                _rec_issue(f"Leaked external process {pname}: PIDs {sorted(leaked)}")
        print("  Zombie process audit complete.")

        print("\n========================================================")
        if issues:
            print(f"TORTURE SUITE FOUND {len(issues)} ISSUE(S):")
            for i, msg in enumerate(issues, 1):
                print(f"  {i}. {msg}")
            raise SystemExit(1)
        else:
            print("ALL 10 TORTURE SCENARIOS PASSED WITH ZERO ISSUES!")
        print("========================================================")
    finally:
        # Clean up all temporary job folders created during torture
        out_root = get_output_dir()
        for jid in created_jobs:
            shutil.rmtree(out_root / jid, ignore_errors=True)
        server.should_exit = True
        t_srv.join(timeout=3.0)
        app_history._HISTORY_FILE = orig_history_file
        shutil.rmtree(torture_hist_dir, ignore_errors=True)


if __name__ == "__main__":
    main()
