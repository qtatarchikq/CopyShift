from __future__ import annotations

import csv
import gc
import html as html_lib
import io
import os
import re
import shutil
import subprocess
import tempfile
import threading
from pathlib import Path
from typing import List, Optional, Tuple

from app.config import EXCEL_INPUTS, POWERPOINT_INPUTS, TEXT_INPUTS, WORD_INPUTS
from app.converters.capabilities import detect_capabilities
from app.converters.pdf_tools import _get_pymupdf, pdf_to_images, pdf_to_pdf
from app.models import ConversionOptions

_OFFICE_COM_LOCK = threading.Lock()
_NO_WINDOW_FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
_XML_ILLEGAL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")


def _clean_xml_str(text: str) -> str:
    return _XML_ILLEGAL_RE.sub("", text)

PRINT_CSS = """
@page { size: A4; margin: 14mm; }
* { box-sizing: border-box; }
body {
  font-family: "Segoe UI", Arial, "Liberation Sans", sans-serif;
  font-size: 11pt;
  line-height: 1.48;
  color: #111827;
  margin: 0;
  padding: 0;
}
h1, h2, h3, h4 { color: #0f172a; margin-top: 1.1em; margin-bottom: 0.45em; }
p { margin: 0 0 0.65em 0; }
table {
  width: 100%;
  border-collapse: collapse;
  margin: 0.75em 0;
  font-size: 9.5pt;
}
th, td {
  border: 1px solid #cbd5e1;
  padding: 5px 8px;
  text-align: left;
  vertical-align: top;
  word-break: break-word;
}
th { background: #f1f5f9; font-weight: 600; }
pre, code {
  font-family: Consolas, "Cascadia Mono", monospace;
  background: #f8fafc;
  border-radius: 4px;
}
pre {
  padding: 10px 12px;
  white-space: pre-wrap;
  word-break: break-word;
  border: 1px solid #e2e8f0;
}
img { max-width: 100%; height: auto; }
.sheet-title {
  page-break-before: always;
  font-size: 13pt;
  font-weight: 700;
  margin: 0 0 8px 0;
}
.sheet-title:first-child { page-break-before: auto; }
.slide-card {
  border: 1px solid #cbd5e1;
  border-radius: 8px;
  padding: 20px 24px;
  margin-bottom: 18px;
  page-break-inside: avoid;
  background: #ffffff;
}
.slide-num {
  font-size: 9pt;
  color: #64748b;
  margin-bottom: 8px;
  text-transform: uppercase;
  letter-spacing: 0.05em;
}
"""


def _read_text_smart(path: Path) -> str:
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "utf-8", "cp1251", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _wrap_html(body: str, title: str = "Document") -> str:
    safe_title = html_lib.escape(title)
    return (
        f'<!DOCTYPE html><html lang="ru"><head><meta charset="utf-8">'
        f"<title>{safe_title}</title><style>{PRINT_CSS}</style></head>"
        f"<body>{body}</body></html>"
    )


def _html_to_pdf_chromium(html_content: str, out_pdf: Path, timeout_sec: int = 45) -> bool:
    caps = detect_capabilities()
    if not caps.chromium:
        return False

    with tempfile.TemporaryDirectory(prefix="copyshift_chrome_") as tmpdir:
        tmp_path = Path(tmpdir)
        html_file = tmp_path / "doc.html"
        profile_dir = tmp_path / "profile"
        html_file.write_text(html_content, encoding="utf-8")

        cmd = [
            caps.chromium,
            "--headless=new",
            "--disable-gpu",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-extensions",
            "--disable-background-networking",
            "--disable-sync",
            "--mute-audio",
            f"--user-data-dir={profile_dir}",
            "--no-pdf-header-footer",
            f"--print-to-pdf={out_pdf.resolve()}",
            html_file.resolve().as_uri(),
        ]
        try:
            proc = subprocess.run(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=timeout_sec,
                check=False,
                creationflags=_NO_WINDOW_FLAGS,
            )
            return proc.returncode == 0 and out_pdf.is_file() and out_pdf.stat().st_size > 200
        except Exception:
            return False


def _html_to_pdf_pymupdf(html_content: str, out_pdf: Path) -> bool:
    """Zero-dependency pure PyMuPDF Story renderer fallback."""
    writer = None
    try:
        pymupdf = _get_pymupdf()
        story = pymupdf.Story(html=html_content)
        writer = pymupdf.DocumentWriter(str(out_pdf))
        mediabox = pymupdf.paper_rect("a4")
        where = mediabox + (36, 36, -36, -36)
        more = True
        pages = 0
        while more and pages < 300:
            dev = writer.begin_page(mediabox)
            more, _ = story.place(where)
            story.draw(dev)
            writer.end_page()
            pages += 1
        writer.close()
        writer = None
        return out_pdf.is_file() and out_pdf.stat().st_size > 100
    except Exception:
        return False
    finally:
        if writer is not None:
            try:
                writer.close()
            except Exception:
                pass


def _render_html_to_pdf(html_content: str, out_pdf: Path) -> str:
    if _html_to_pdf_chromium(html_content, out_pdf):
        return "Edge/Chrome Headless PDF"
    if _html_to_pdf_pymupdf(html_content, out_pdf):
        return "PyMuPDF Story"
    raise RuntimeError("Не удалось отрендерить HTML в PDF.")


def _libreoffice_convert(src_path: Path, out_path: Path, target_ext: str, timeout_sec: int = 90) -> bool:
    caps = detect_capabilities()
    if not caps.libreoffice:
        return False

    with tempfile.TemporaryDirectory(prefix="copyshift_lo_") as tmpdir:
        tmp_root = Path(tmpdir)
        profile_uri = (tmp_root / "lo_profile").resolve().as_uri()
        lo_out_dir = tmp_root / "out"
        lo_out_dir.mkdir(parents=True, exist_ok=True)
        cmd = [
            caps.libreoffice,
            "--headless",
            "--nologo",
            "--nofirststartwizard",
            f"-env:UserInstallation={profile_uri}",
            "--convert-to",
            target_ext,
            "--outdir",
            str(lo_out_dir.resolve()),
            str(src_path.resolve()),
        ]
        try:
            proc = subprocess.run(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=timeout_sec,
                check=False,
                creationflags=_NO_WINDOW_FLAGS,
            )
            expected = lo_out_dir / f"{src_path.stem}.{target_ext}"
            if proc.returncode == 0 and expected.is_file() and expected.stat().st_size > 0:
                shutil.move(str(expected), str(out_path))
                return True
        except Exception:
            pass
    return False


def _ms_word_convert(src_path: Path, out_path: Path, target_ext: str) -> bool:
    caps = detect_capabilities()
    if not (caps.ms_word and caps.pywin32):
        return False

    import pythoncom
    import win32com.client

    with _OFFICE_COM_LOCK:
        pythoncom.CoInitialize()
        word_app = None
        doc = None
        try:
            word_app = win32com.client.DispatchEx("Word.Application")
            word_app.Visible = False
            word_app.DisplayAlerts = 0
            try:
                word_app.AutomationSecurity = 3  # msoAutomationSecurityForceDisable
            except Exception:
                pass
            doc = word_app.Documents.Open(
                str(src_path.resolve()),
                ConfirmConversions=False,
                ReadOnly=True,
                AddToRecentFiles=False,
                PasswordDocument="",
                Visible=False,
            )
            if target_ext == "pdf":
                # 17 = wdFormatPDF
                doc.ExportAsFixedFormat(
                    OutputFileName=str(out_path.resolve()),
                    ExportFormat=17,
                    OpenAfterExport=False,
                    OptimizeFor=0,  # Print quality
                )
            elif target_ext == "docx":
                # 16 = wdFormatXMLDocument
                doc.SaveAs2(str(out_path.resolve()), FileFormat=16)
            elif target_ext == "txt":
                # 7 = wdFormatUnicodeText
                doc.SaveAs2(str(out_path.resolve()), FileFormat=7)
            elif target_ext == "html":
                # 10 = wdFormatFilteredHTML
                doc.SaveAs2(str(out_path.resolve()), FileFormat=10)
            else:
                return False
            return out_path.is_file() and out_path.stat().st_size > 0
        except Exception:
            return False
        finally:
            try:
                if doc is not None:
                    doc.Close(False)
            except Exception:
                pass
            try:
                if word_app is not None:
                    word_app.Quit(False)
            except Exception:
                pass
            doc = None
            word_app = None
            gc.collect()
            pythoncom.CoUninitialize()


def _ms_excel_convert(src_path: Path, out_path: Path, target_ext: str, fit_width: bool = True) -> bool:
    caps = detect_capabilities()
    if not (caps.ms_excel and caps.pywin32):
        return False

    import pythoncom
    import win32com.client

    with _OFFICE_COM_LOCK:
        pythoncom.CoInitialize()
        excel_app = None
        wb = None
        try:
            excel_app = win32com.client.DispatchEx("Excel.Application")
            excel_app.Visible = False
            excel_app.DisplayAlerts = False
            excel_app.AskToUpdateLinks = False
            try:
                excel_app.AutomationSecurity = 3  # msoAutomationSecurityForceDisable
            except Exception:
                pass
            wb = excel_app.Workbooks.Open(
                str(src_path.resolve()),
                UpdateLinks=0,
                ReadOnly=True,
                Password="",
            )
            if target_ext == "pdf":
                if fit_width:
                    for sheet in wb.Worksheets:
                        try:
                            sheet.PageSetup.Zoom = False
                            sheet.PageSetup.FitToPagesWide = 1
                            sheet.PageSetup.FitToPagesTall = False
                        except Exception:
                            pass
                # 0 = xlTypePDF
                wb.ExportAsFixedFormat(0, str(out_path.resolve()))
            elif target_ext == "xlsx":
                # 51 = xlOpenXMLWorkbook
                wb.SaveAs(str(out_path.resolve()), FileFormat=51)
            elif target_ext == "csv":
                # 62 = xlCSVUTF8
                wb.SaveAs(str(out_path.resolve()), FileFormat=62)
            else:
                return False
            return out_path.is_file() and out_path.stat().st_size > 0
        except Exception:
            return False
        finally:
            try:
                if wb is not None:
                    wb.Close(False)
            except Exception:
                pass
            try:
                if excel_app is not None:
                    excel_app.Quit()
            except Exception:
                pass
            wb = None
            excel_app = None
            gc.collect()
            pythoncom.CoUninitialize()


def _ms_powerpoint_convert(src_path: Path, out_path: Path) -> bool:
    caps = detect_capabilities()
    if not (caps.ms_powerpoint and caps.pywin32):
        return False

    import pythoncom
    import win32com.client

    with _OFFICE_COM_LOCK:
        pythoncom.CoInitialize()
        ppt_app = None
        pres = None
        try:
            ppt_app = win32com.client.DispatchEx("PowerPoint.Application")
            try:
                ppt_app.AutomationSecurity = 3  # msoAutomationSecurityForceDisable
            except Exception:
                pass
            pres = ppt_app.Presentations.Open(
                str(src_path.resolve()),
                ReadOnly=True,
                Untitled=False,
                WithWindow=False,
            )
            # 32 = ppSaveAsPDF
            pres.SaveAs(str(out_path.resolve()), 32)
            return out_path.is_file() and out_path.stat().st_size > 0
        except Exception:
            return False
        finally:
            try:
                if pres is not None:
                    pres.Close()
            except Exception:
                pass
            try:
                if ppt_app is not None:
                    ppt_app.Quit()
            except Exception:
                pass
            pres = None
            ppt_app = None
            gc.collect()
            pythoncom.CoUninitialize()


def _docx_to_html_body(src_path: Path) -> str:
    import mammoth

    with src_path.open("rb") as f:
        result = mammoth.convert_to_html(f)
    return result.value


def _docx_to_txt(src_path: Path) -> str:
    import docx

    d = docx.Document(str(src_path))
    parts = [p.text for p in d.paragraphs]
    for table in d.tables:
        for row in table.rows:
            parts.append("\t".join(cell.text.strip() for cell in row.cells))
    return "\n".join(parts)


def _xlsx_to_html_body(src_path: Path) -> str:
    import openpyxl

    wb = openpyxl.load_workbook(str(src_path), read_only=True, data_only=True)
    sections: List[str] = []
    try:
        for sheet in wb.worksheets:
            html_rows = []
            for r_idx, row in enumerate(sheet.iter_rows(values_only=True)):
                tag = "th" if r_idx == 0 else "td"
                cells = "".join(
                    f"<{tag}>{html_lib.escape('' if val is None else str(val))}</{tag}>"
                    for val in row
                )
                html_rows.append(f"<tr>{cells}</tr>")
            if html_rows:
                sections.append(
                    f'<div class="sheet-title">{html_lib.escape(sheet.title)}</div>'
                    f"<table>{''.join(html_rows)}</table>"
                )
    finally:
        wb.close()
    return "".join(sections) or "<p>(Пустая таблица)</p>"


def _csv_read_rows(src_path: Path) -> List[List[str]]:
    text = _read_text_smart(src_path)
    if not text.strip():
        return []
    sample = text[:4096]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=";,\t|")
    except Exception:
        dialect = csv.excel
    reader = csv.reader(io.StringIO(text), dialect)
    return list(reader)


def _csv_to_html_body(src_path: Path) -> str:
    rows = _csv_read_rows(src_path)
    if not rows:
        return "<p>(Пустой CSV)</p>"
    html_rows = []
    for r_idx, row in enumerate(rows):
        tag = "th" if r_idx == 0 else "td"
        cells = "".join(f"<{tag}>{html_lib.escape(col)}</{tag}>" for col in row)
        html_rows.append(f"<tr>{cells}</tr>")
    return f"<table>{''.join(html_rows)}</table>"


def _pptx_to_html_body(src_path: Path) -> str:
    import pptx

    prs = pptx.Presentation(str(src_path))
    slides_html: List[str] = []
    for idx, slide in enumerate(prs.slides, start=1):
        blocks: List[str] = [f'<div class="slide-num">Слайд {idx}</div>']
        for shape in slide.shapes:
            if shape.has_text_frame:
                for p in shape.text_frame.paragraphs:
                    text = p.text.strip()
                    if text:
                        blocks.append(f"<p>{html_lib.escape(text)}</p>")
            if shape.has_table:
                tbl_rows = []
                for r_idx, row in enumerate(shape.table.rows):
                    tag = "th" if r_idx == 0 else "td"
                    cells = "".join(f"<{tag}>{html_lib.escape(c.text.strip())}</{tag}>" for c in row.cells)
                    tbl_rows.append(f"<tr>{cells}</tr>")
                blocks.append(f"<table>{''.join(tbl_rows)}</table>")
        slides_html.append(f'<section class="slide-card">{"".join(blocks)}</section>')
    return "".join(slides_html) or "<p>(Пустая презентация)</p>"


def _text_or_md_to_html(src_path: Path, ext: str) -> str:
    text = _read_text_smart(src_path)
    if ext in ("html", "htm"):
        return text
    if ext == "md":
        import markdown as md_lib

        body = md_lib.markdown(text, extensions=["tables", "fenced_code", "nl2br"])
        return _wrap_html(body, title=src_path.stem)
    body = f"<pre>{html_lib.escape(text)}</pre>"
    return _wrap_html(body, title=src_path.stem)


def _text_to_docx(src_path: Path, ext: str, out_path: Path) -> None:
    import docx

    text = _clean_xml_str(_read_text_smart(src_path))
    d = docx.Document()
    d.styles["Normal"].font.name = "Calibri"
    if ext == "md":
        for line in text.splitlines():
            stripped = line.strip()
            if stripped.startswith("### "):
                d.add_heading(stripped[4:], level=3)
            elif stripped.startswith("## "):
                d.add_heading(stripped[3:], level=2)
            elif stripped.startswith("# "):
                d.add_heading(stripped[2:], level=1)
            else:
                d.add_paragraph(line)
    else:
        for line in text.splitlines():
            d.add_paragraph(line)
    d.save(str(out_path))


def document_to_pdf(
    src_path: Path,
    out_pdf: Path,
    options: ConversionOptions,
) -> str:
    """Convert any supported Office/Text document into a PDF file. Returns engine name."""
    ext = src_path.suffix.lower().lstrip(".")

    # 1. Word documents
    if ext in WORD_INPUTS:
        if _ms_word_convert(src_path, out_pdf, "pdf"):
            return "Microsoft Word (COM)"
        if _libreoffice_convert(src_path, out_pdf, "pdf"):
            return "LibreOffice"
        if ext == "docx":
            html_str = _wrap_html(_docx_to_html_body(src_path), title=src_path.stem)
            eng = _render_html_to_pdf(html_str, out_pdf)
            return f"mammoth + {eng}"
        raise RuntimeError(
            f"Для конвертации .{ext} требуется Microsoft Word или LibreOffice."
        )

    # 2. Excel / CSV spreadsheets
    if ext in EXCEL_INPUTS:
        if ext in ("xlsx", "xls") and _ms_excel_convert(src_path, out_pdf, "pdf", fit_width=options.fit_excel_width):
            return "Microsoft Excel (COM)"
        if ext in ("xlsx", "xls") and _libreoffice_convert(src_path, out_pdf, "pdf"):
            return "LibreOffice Calc"
        if ext == "xlsx":
            html_str = _wrap_html(_xlsx_to_html_body(src_path), title=src_path.stem)
            eng = _render_html_to_pdf(html_str, out_pdf)
            return f"openpyxl + {eng}"
        if ext == "csv":
            html_str = _wrap_html(_csv_to_html_body(src_path), title=src_path.stem)
            eng = _render_html_to_pdf(html_str, out_pdf)
            return f"CSV + {eng}"
        raise RuntimeError("Для старого формата .xls требуется Microsoft Excel или LibreOffice.")

    # 3. PowerPoint presentations
    if ext in POWERPOINT_INPUTS:
        if _ms_powerpoint_convert(src_path, out_pdf):
            return "Microsoft PowerPoint (COM)"
        if _libreoffice_convert(src_path, out_pdf, "pdf"):
            return "LibreOffice Impress"
        if ext == "pptx":
            html_str = _wrap_html(_pptx_to_html_body(src_path), title=src_path.stem)
            eng = _render_html_to_pdf(html_str, out_pdf)
            return f"python-pptx + {eng}"
        raise RuntimeError("Для старого формата .ppt требуется PowerPoint или LibreOffice.")

    # 4. Text / Markdown / HTML
    if ext in TEXT_INPUTS:
        html_str = _text_or_md_to_html(src_path, ext)
        return _render_html_to_pdf(html_str, out_pdf)

    raise ValueError(f"Неподдерживаемый формат документа: .{ext}")


def convert_document_file(
    src_path: Path,
    out_dir: Path,
    stem: str,
    target_format: str,
    options: ConversionOptions,
) -> Tuple[List[Path], str]:
    """Convert Word/Excel/PowerPoint/Text/HTML/MD files to target_format."""
    src_ext = src_path.suffix.lower().lstrip(".")
    fmt = target_format.lower().lstrip(".")
    if fmt == "jpeg":
        fmt = "jpg"

    # Direct PDF or PDF-derived image targets
    if fmt == "pdf":
        need_pdf_post = (
            options.color_mode != "original"
            or options.pdf_compress != "none"
            or options.rotation != 0
            or bool(options.page_range.strip())
            or options.split_pdf_pages
        )
        if need_pdf_post:
            with tempfile.TemporaryDirectory(prefix="copyshift_docpdf_") as tmpdir:
                raw_pdf = Path(tmpdir) / f"{stem}_raw.pdf"
                engine = document_to_pdf(src_path, raw_pdf, options)
                outs, post_eng = pdf_to_pdf(raw_pdf, out_dir, stem, options)
                return outs, f"{engine} → {post_eng}"
        out_pdf = out_dir / f"{stem}.pdf"
        engine = document_to_pdf(src_path, out_pdf, options)
        return [out_pdf], engine

    if fmt in ("jpg", "png", "webp", "tiff"):
        with tempfile.TemporaryDirectory(prefix="copyshift_docimg_") as tmpdir:
            raw_pdf = Path(tmpdir) / f"{stem}.pdf"
            engine = document_to_pdf(src_path, raw_pdf, options)
            outs, img_eng = pdf_to_images(raw_pdf, out_dir, stem, fmt, options)
            return outs, f"{engine} → {img_eng}"

    # Word conversions
    if src_ext in WORD_INPUTS:
        if fmt == "docx":
            out_path = out_dir / f"{stem}.docx"
            if src_ext == "docx":
                shutil.copy2(src_path, out_path)
                return [out_path], "Direct Copy"
            if _ms_word_convert(src_path, out_path, "docx"):
                return [out_path], "Microsoft Word (COM)"
            if _libreoffice_convert(src_path, out_path, "docx"):
                return [out_path], "LibreOffice"
            raise RuntimeError(f"Не удалось перевести .{src_ext} в .docx.")
        if fmt == "html":
            out_path = out_dir / f"{stem}.html"
            if src_ext == "docx":
                out_path.write_text(_wrap_html(_docx_to_html_body(src_path), stem), encoding="utf-8")
                return [out_path], "mammoth"
            if _ms_word_convert(src_path, out_path, "html"):
                return [out_path], "Microsoft Word (COM)"
            if _libreoffice_convert(src_path, out_path, "html"):
                return [out_path], "LibreOffice"
            raise RuntimeError(f"Не удалось перевести .{src_ext} в HTML.")
        if fmt == "txt":
            out_path = out_dir / f"{stem}.txt"
            if src_ext == "docx":
                out_path.write_text(_docx_to_txt(src_path), encoding="utf-8")
                return [out_path], "python-docx"
            if _ms_word_convert(src_path, out_path, "txt"):
                return [out_path], "Microsoft Word (COM)"
            if _libreoffice_convert(src_path, out_path, "txt"):
                return [out_path], "LibreOffice"
            raise RuntimeError(f"Не удалось перевести .{src_ext} в TXT.")

    # Excel / CSV conversions
    if src_ext in EXCEL_INPUTS:
        if fmt == "csv":
            out_path = out_dir / f"{stem}.csv"
            if src_ext == "csv":
                # Normalize to UTF-8 with BOM so Excel opens Russian characters cleanly!
                out_path.write_text(_read_text_smart(src_path), encoding="utf-8-sig")
                return [out_path], "CSV UTF-8 BOM"
            if src_ext == "xlsx":
                import openpyxl

                wb = openpyxl.load_workbook(str(src_path), read_only=True, data_only=True)
                try:
                    sheet = wb.active or (wb.worksheets[0] if wb.worksheets else None)
                    if sheet is None:
                        raise ValueError("В Excel-файле нет ни одного листа.")
                    with out_path.open("w", encoding="utf-8-sig", newline="") as f:
                        writer = csv.writer(f, delimiter=";")
                        for row in sheet.iter_rows(values_only=True):
                            writer.writerow(["" if v is None else v for v in row])
                finally:
                    wb.close()
                return [out_path], "openpyxl (CSV UTF-8)"
            if _ms_excel_convert(src_path, out_path, "csv"):
                return [out_path], "Microsoft Excel (COM)"
            raise RuntimeError("Не удалось экспортировать в CSV.")

        if fmt == "xlsx":
            out_path = out_dir / f"{stem}.xlsx"
            if src_ext == "csv":
                import openpyxl

                wb = openpyxl.Workbook()
                try:
                    ws = wb.active
                    ws.title = "Данные"
                    for row in _csv_read_rows(src_path):
                        ws.append([_clean_xml_str(c) for c in row])
                    wb.save(str(out_path))
                finally:
                    wb.close()
                return [out_path], "openpyxl"
            if src_ext == "xlsx":
                shutil.copy2(src_path, out_path)
                return [out_path], "Direct Copy"
            if _ms_excel_convert(src_path, out_path, "xlsx"):
                return [out_path], "Microsoft Excel (COM)"
            if _libreoffice_convert(src_path, out_path, "xlsx"):
                return [out_path], "LibreOffice Calc"
            raise RuntimeError("Не удалось конвертировать в XLSX.")

        if fmt == "html":
            out_path = out_dir / f"{stem}.html"
            if src_ext == "csv":
                body = _csv_to_html_body(src_path)
            elif src_ext == "xlsx":
                body = _xlsx_to_html_body(src_path)
            else:
                with tempfile.TemporaryDirectory(prefix="copyshift_xls_html_") as tmpdir:
                    tmp_xlsx = Path(tmpdir) / f"{stem}.xlsx"
                    if _ms_excel_convert(src_path, tmp_xlsx, "xlsx") or _libreoffice_convert(src_path, tmp_xlsx, "xlsx"):
                        body = _xlsx_to_html_body(tmp_xlsx)
                    else:
                        raise RuntimeError("Для конвертации старого .xls в HTML требуется Microsoft Excel или LibreOffice.")
            out_path.write_text(_wrap_html(body, stem), encoding="utf-8")
            return [out_path], "HTML Table Export"

    # Text / Markdown / HTML conversions
    if src_ext in TEXT_INPUTS:
        if fmt == "html":
            out_path = out_dir / f"{stem}.html"
            out_path.write_text(_text_or_md_to_html(src_path, src_ext), encoding="utf-8")
            return [out_path], "Markdown/HTML"
        if fmt == "txt":
            out_path = out_dir / f"{stem}.txt"
            out_path.write_text(_read_text_smart(src_path), encoding="utf-8")
            return [out_path], "UTF-8 Text"
        if fmt == "docx":
            out_path = out_dir / f"{stem}.docx"
            _text_to_docx(src_path, src_ext, out_path)
            return [out_path], "python-docx"

    raise ValueError(f"Конвертация из .{src_ext} в .{fmt} не поддерживается.")
