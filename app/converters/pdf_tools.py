from __future__ import annotations

import gc
import io
import math
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple, cast

from PIL import Image

from app.converters._constants import XML_ILLEGAL_RE
from app.converters.images import (
    MM_TO_PT,
    enhance_bw_scan,
    flatten_to_rgb,
    save_with_target_size,
)
from app.models import ConversionOptions

_MUPDF_CONFIGURED = False
_MUPDF_STORE_MAX_BYTES = 64 * 1024 * 1024
_MUPDF_STORE_SHRINK_PERCENT = 100
_RENDER_MAX_PIXELS = 64_000_000.0
_JPEG_THUMB_QUALITY = 82
_PNG_COMPRESS_LEVEL = 6
# PDF compression profile thresholds (see _compress_pdf_document)
_COMPRESS_MAX_DPI = {"medium": 150, "strong": 110}
_COMPRESS_JPEG_QUALITY = {"medium": 74, "strong": 56}
_COMPRESS_MIN_IMAGE_BYTES = 24_000
_COMPRESS_MAX_IMAGE_SIDE_IN = 11.7  # ≈ A4 short side, inches
_COMPRESS_REPLACE_RATIO = 0.92
# Grayscale re-render profile for pdf_to_pdf
_BW_RENDER_DPI_MEDIUM = 200
_BW_RENDER_DPI_FALLBACK = 300
_BW_RENDER_DPI_STRONG = 140
_BW_JPEG_Q_CAP_MEDIUM = 75
_BW_JPEG_Q_CAP_STRONG = 58

# Rendering a page is memory-hungry (A4@300 DPI ≈ 26 MB per bitmap), so the number
# of pages encoded at the same time is capped process-wide even when several files
# are converted in parallel by the router.
_PAGE_SLOTS = threading.BoundedSemaphore(max(2, min(8, (os.cpu_count() or 4) // 2)))


def _get_pymupdf():
    """Lazy-import PyMuPDF and cap its internal C-heap store to avoid RAM hoarding."""
    global _MUPDF_CONFIGURED
    import pymupdf

    if not _MUPDF_CONFIGURED:
        _MUPDF_CONFIGURED = True
        try:
            # Cap MuPDF internal decoded image cache at 64 MB instead of 256 MB default.
            # In PyMuPDF >= 2.0 store_maxsize is a read-only staticmethod getter, so this
            # assignment is a harmless no-op kept for compatibility with older PyMuPDF.
            pymupdf.TOOLS.store_maxsize = _MUPDF_STORE_MAX_BYTES  # pyright: ignore[reportAttributeAccessIssue]
        except Exception:
            pass
    return pymupdf


def release_pdf_memory() -> None:
    """Flush MuPDF internal C-heap store and Python cyclic garbage back to the OS."""
    if _MUPDF_CONFIGURED:
        try:
            import pymupdf
            pymupdf.TOOLS.store_shrink(_MUPDF_STORE_SHRINK_PERCENT)
        except Exception:
            pass
    gc.collect()


def _strip_pdf_metadata(doc: Any) -> None:
    """Clear standard Info dictionary and XMP XML metadata from a PyMuPDF document."""
    try:
        doc.set_metadata({})
    except Exception:
        pass
    try:
        doc.del_xml_metadata()
    except Exception:
        pass


def _open_pdf_checked(src_path: Path):
    """Open a PDF via PyMuPDF and raise a clear Russian error if encrypted or empty."""
    pymupdf = _get_pymupdf()
    doc = pymupdf.open(str(src_path))
    if doc.needs_pass:
        doc.close()
        raise ValueError("PDF защищён паролем — сначала снимите пароль с документа.")
    if len(doc) == 0:
        doc.close()
        raise ValueError("PDF-файл не содержит страниц.")
    return doc


def probe_pdf(src_path: Path) -> Tuple[Optional[int], Optional[int], Optional[int]]:
    """Return (page_count, first_page_w_pt, first_page_h_pt)."""
    try:
        pymupdf = _get_pymupdf()
        doc = pymupdf.open(str(src_path))
        try:
            if doc.needs_pass:
                return 0, None, None
            pages = len(doc)
            if pages > 0:
                rect = doc[0].rect
                return pages, int(round(rect.width)), int(round(rect.height))
            return 0, None, None
        finally:
            doc.close()
    except Exception:
        return None, None, None


def create_pdf_thumbnail(src_path: Path, thumb_path: Path, max_size: int = 240) -> bool:
    try:
        pymupdf = _get_pymupdf()
        doc = pymupdf.open(str(src_path))
        try:
            if doc.needs_pass or len(doc) == 0:
                return False
            page = doc[0]
            rect = page.rect
            scale = min(max_size / max(1.0, rect.width), max_size / max(1.0, rect.height))
            scale = max(0.01, min(scale, 2.0))
            pix = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False)
            img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
            del pix
            try:
                img.save(thumb_path, format="JPEG", quality=_JPEG_THUMB_QUALITY, optimize=True)
            finally:
                img.close()
            return True
        finally:
            doc.close()
    except Exception:
        return False


def parse_page_range(spec: str, total_pages: int) -> List[int]:
    spec = (spec or "").strip().replace("\u2013", "-").replace("\u2014", "-")
    if not spec:
        return list(range(total_pages))

    indices: List[int] = []
    seen = set()
    for part in spec.replace(";", ",").split(","):
        part = part.strip()
        if not part:
            continue
        try:
            if "-" in part:
                start_s, end_s = part.split("-", 1)
                start = int(start_s.strip()) if start_s.strip() else 1
                end = int(end_s.strip()) if end_s.strip() else total_pages
                if start < 1 or end < 1:
                    raise ValueError("negative")
                if start > end:
                    start, end = end, start
                for p in range(max(1, start), min(total_pages, end) + 1):
                    idx = p - 1
                    if idx not in seen:
                        seen.add(idx)
                        indices.append(idx)
            else:
                p = int(part)
                if p < 1:
                    raise ValueError("negative")
                if 1 <= p <= total_pages:
                    idx = p - 1
                    if idx not in seen:
                        seen.add(idx)
                        indices.append(idx)
        except ValueError as exc:
            raise ValueError(
                f"Неверный формат диапазона страниц: '{part}'. Пример: 1-3, 5, 8-"
            ) from exc

    if not indices:
        raise ValueError(f"Диапазон страниц '{spec}' не соответствует документу ({total_pages} стр.).")
    return indices


def _render_page_to_pil(page, dpi: int, color_mode: str, rotation: int) -> Image.Image:
    pymupdf = _get_pymupdf()
    rect = page.rect
    pw, ph = max(1.0, float(rect.width)), max(1.0, float(rect.height))
    # Cap rendered pixel area at 64 MP so A4@600DPI & A3@300DPI stay full-res while A0 posters never OOM
    max_scale = (_RENDER_MAX_PIXELS / (pw * ph)) ** 0.5
    scale = min(dpi / 72.0, max_scale)
    mat = pymupdf.Matrix(scale, scale)
    if color_mode == "grayscale":
        pix = page.get_pixmap(matrix=mat, colorspace=pymupdf.csGRAY, alpha=False)
        img = Image.frombytes("L", (pix.width, pix.height), pix.samples)
    else:
        pix = page.get_pixmap(matrix=mat, alpha=False)
        img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
    del pix

    if rotation in (90, 180, 270):
        rot = img.rotate(-rotation, expand=True)
        img.close()
        img = rot
    if color_mode == "bw_scan":
        bw = enhance_bw_scan(img)
        img.close()
        img = bw
    return img


def _page_encode_workers(total: int) -> int:
    """How many pages of one document to render/encode concurrently."""
    if total < 2:
        return 1
    cpu = os.cpu_count() or 4
    return max(1, min(total, 8, max(2, cpu // 2)))


def _page_num_pad(total_pages: int) -> int:
    """Digits needed for 1-based page numbering, at least 2."""
    return max(2, len(str(total_pages)))


def _save_pdf_document(doc: Any, out_path: Path, options: ConversionOptions) -> bool:
    """Save ``doc`` applying the requested compression level; True when compression ran."""
    if options.pdf_compress != "none":
        _compress_pdf_document(doc, out_path, options.pdf_compress)
        return True
    doc.save(str(out_path), garbage=4, deflate=True)
    return False


def _save_rendered_page(
    img: Image.Image,
    out_path: Path,
    fmt: str,
    options: ConversionOptions,
    dpi_tuple: Tuple[int, int],
) -> None:
    """Encode one rendered page to disk using the per-format settings."""
    save_img: Optional[Image.Image] = None
    try:
        if fmt == "jpg":
            save_img = img if img.mode == "L" else flatten_to_rgb(img)
            jpg_kwargs: Dict[str, Any] = {
                "format": "JPEG",
                "quality": options.quality,
                "optimize": True,
                "progressive": False,
                "dpi": dpi_tuple,
            }
            if options.quality >= 90 and save_img.mode == "RGB":
                jpg_kwargs["subsampling"] = 0
            if options.target_kb > 0:
                save_with_target_size(save_img, out_path, "jpg", options.target_kb, jpg_kwargs)
            else:
                save_img.save(out_path, **jpg_kwargs)
        elif fmt == "png":
            # ``optimize=True`` is a brute-force filter search: ~4-5x slower for the
            # same output size, so rely on the zlib level alone.
            img.save(out_path, format="PNG", optimize=False, compress_level=_PNG_COMPRESS_LEVEL, dpi=dpi_tuple)
        elif fmt == "webp":
            webp_kwargs: Dict[str, Any] = {
                "format": "WEBP",
                "quality": options.quality,
                "method": 3,
                "lossless": (options.quality == 100),
            }
            if options.target_kb > 0:
                webp_kwargs["lossless"] = False
                save_with_target_size(img, out_path, "webp", options.target_kb, webp_kwargs)
            else:
                img.save(out_path, **webp_kwargs)
        elif fmt == "tiff":
            img.save(out_path, format="TIFF", compression="tiff_deflate", dpi=dpi_tuple)
        else:
            raise ValueError(f"Неподдерживаемый формат вывода для PDF: {fmt}")
    finally:
        if save_img is not None and save_img is not img:
            save_img.close()


def _render_page_chunk(
    chunk: List[Tuple[int, Path]],
    src_path: Path,
    fmt: str,
    options: ConversionOptions,
    dpi_tuple: Tuple[int, int],
    shared_doc: Any = None,
    report_page: Optional[Callable[[], None]] = None,
) -> None:
    """Render and encode ``(page_index, out_path)`` pairs, reusing an open document when given."""
    doc = shared_doc if shared_doc is not None else _get_pymupdf().open(str(src_path))
    try:
        for idx, out_path in chunk:
            with _PAGE_SLOTS:
                img = _render_page_to_pil(doc[idx], options.dpi, options.color_mode, options.rotation)
                try:
                    _save_rendered_page(img, out_path, fmt, options, dpi_tuple)
                finally:
                    img.close()
            if report_page is not None:
                report_page()
    finally:
        if shared_doc is None:
            doc.close()


def _render_pages(
    src_path: Path,
    entries: List[Tuple[int, Path]],
    fmt: str,
    options: ConversionOptions,
    dpi_tuple: Tuple[int, int],
    workers: int,
    shared_doc: Any = None,
    on_page: Optional[Callable[[int, int], None]] = None,
) -> None:
    """Render pages serially or spread across threads; output files keep their page order."""
    total = len(entries)
    report_page: Optional[Callable[[], None]] = None
    if on_page is not None:
        counter = {"done": 0}
        counter_lock = threading.Lock()

        def _report_page() -> None:
            with counter_lock:
                counter["done"] += 1
                done_now = counter["done"]
            on_page(done_now, total)

        report_page = _report_page

    if workers <= 1 or total < 2:
        _render_page_chunk(
            entries, src_path, fmt, options, dpi_tuple, shared_doc=shared_doc, report_page=report_page
        )
        return
    chunks = [entries[i::workers] for i in range(workers)]
    chunks = [c for c in chunks if c]
    with ThreadPoolExecutor(max_workers=len(chunks), thread_name_prefix="copyshift-pdfpage") as pool:
        futures = [
            pool.submit(_render_page_chunk, chunk, src_path, fmt, options, dpi_tuple, None, report_page)
            for chunk in chunks
        ]
        for fut in futures:
            fut.result()


def pdf_to_images(
    src_path: Path,
    out_dir: Path,
    stem: str,
    target_format: str,
    options: ConversionOptions,
    on_page: Optional[Callable[[int, int], None]] = None,
) -> Tuple[List[Path], str]:
    fmt = target_format.lower().lstrip(".")
    if fmt == "jpeg":
        fmt = "jpg"

    doc = _open_pdf_checked(src_path)
    outputs: List[Path] = []
    dpi_tuple = (options.dpi, options.dpi)

    try:
        indices = parse_page_range(options.page_range, len(doc))
        total = len(indices)

        if fmt == "tiff" and options.multipage_tiff and total > 1:
            frames: List[Image.Image] = []
            try:
                for done, idx in enumerate(indices, start=1):
                    frames.append(_render_page_to_pil(doc[idx], options.dpi, options.color_mode, options.rotation))
                    if on_page is not None:
                        on_page(done, total)
                out_path = out_dir / f"{stem}.tiff"
                frames[0].save(
                    out_path,
                    format="TIFF",
                    save_all=True,
                    append_images=frames[1:],
                    compression="tiff_deflate",
                    dpi=dpi_tuple,
                )
                return [out_path], "PyMuPDF (Multi-TIFF)"
            finally:
                for f in frames:
                    f.close()

        pad = _page_num_pad(len(doc))
        total = len(indices)
        out_paths: List[Path] = [
            out_dir / f"{stem}{f'_p{idx + 1:0{pad}d}' if total > 1 else ''}.{fmt}" for idx in indices
        ]
        _render_pages(
            src_path,
            list(zip(indices, out_paths)),
            fmt,
            options,
            dpi_tuple,
            _page_encode_workers(total),
            shared_doc=doc,
            on_page=on_page,
        )
        outputs.extend(out_paths)
    finally:
        doc.close()

    return outputs, f"PyMuPDF ({options.dpi} DPI)"


def _compress_pdf_document(src_doc, out_path: Path, level: str) -> None:
    if level == "light":
        try:
            src_doc.subset_fonts()
        except Exception:
            pass
        src_doc.save(str(out_path), garbage=4, deflate=True, clean=True)
        return

    max_dpi = _COMPRESS_MAX_DPI.get(level, _COMPRESS_MAX_DPI["strong"])
    jpeg_q = _COMPRESS_JPEG_QUALITY.get(level, _COMPRESS_JPEG_QUALITY["strong"])

    processed_xrefs = set()
    for page in src_doc:
        for img_info in page.get_images(full=True):
            xref = img_info[0]
            if xref in processed_xrefs:
                continue
            processed_xrefs.add(xref)
            try:
                base = src_doc.extract_image(xref)
                if not base or not base.get("image"):
                    continue
                if base.get("smask", 0) != 0:
                    continue
                orig_bytes = base["image"]
                if len(orig_bytes) < _COMPRESS_MIN_IMAGE_BYTES:
                    continue
                with Image.open(io.BytesIO(orig_bytes)) as pil_img:
                    pil_img.load()
                    w, h = pil_img.size
                    max_side = int(max_dpi * _COMPRESS_MAX_IMAGE_SIDE_IN)
                    if max(w, h) > max_side:
                        pil_img.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
                    enc_img = pil_img if pil_img.mode in ("RGB", "L") else flatten_to_rgb(pil_img)
                    buf = io.BytesIO()
                    try:
                        enc_img.save(buf, format="JPEG", quality=jpeg_q, optimize=True)
                        new_bytes = buf.getvalue()
                    finally:
                        buf.close()
                        if enc_img is not pil_img:
                            enc_img.close()
                    if len(new_bytes) < len(orig_bytes) * _COMPRESS_REPLACE_RATIO:
                        page.replace_image(xref, stream=new_bytes)
            except Exception:
                continue

    try:
        src_doc.subset_fonts()
    except Exception:
        pass
    src_doc.save(str(out_path), garbage=4, deflate=True, clean=True)


def pdf_to_pdf(
    src_path: Path,
    out_dir: Path,
    stem: str,
    options: ConversionOptions,
) -> Tuple[List[Path], str]:
    pymupdf = _get_pymupdf()
    src_doc = _open_pdf_checked(src_path)
    outputs: List[Path] = []

    try:
        indices = parse_page_range(options.page_range, len(src_doc))

        if options.color_mode in ("grayscale", "bw_scan"):
            render_dpi = min(
                options.dpi,
                _BW_RENDER_DPI_MEDIUM if options.pdf_compress == "medium" else _BW_RENDER_DPI_FALLBACK,
            )
            if options.pdf_compress == "strong":
                render_dpi = _BW_RENDER_DPI_STRONG

            def _build_bw_doc(page_list: List[int], target_file: Path) -> None:
                out_doc = pymupdf.open()
                try:
                    for idx in page_list:
                        page = src_doc[idx]
                        rect = page.rect
                        img = _render_page_to_pil(page, render_dpi, options.color_mode, options.rotation)
                        buf = io.BytesIO()
                        try:
                            pw, ph = (rect.height, rect.width) if options.rotation in (90, 270) else (rect.width, rect.height)
                            new_page = out_doc.new_page(width=pw, height=ph)
                            q = options.quality
                            if options.pdf_compress == "medium":
                                q = min(q, _BW_JPEG_Q_CAP_MEDIUM)
                            elif options.pdf_compress == "strong":
                                q = min(q, _BW_JPEG_Q_CAP_STRONG)
                            img.save(buf, format="JPEG", quality=q, optimize=True, progressive=False)
                            new_page.insert_image(pymupdf.Rect(0, 0, pw, ph), stream=buf.getvalue())
                        finally:
                            buf.close()
                            img.close()
                    if options.strip_metadata:
                        _strip_pdf_metadata(out_doc)
                    out_doc.save(str(target_file), garbage=4, deflate=True)
                finally:
                    out_doc.close()

            if options.split_pdf_pages and len(indices) > 1:
                pad = _page_num_pad(len(src_doc))
                for idx in indices:
                    out_path = out_dir / f"{stem}_p{idx + 1:0{pad}d}.pdf"
                    _build_bw_doc([idx], out_path)
                    outputs.append(out_path)
            else:
                out_path = out_dir / f"{stem}.pdf"
                _build_bw_doc(indices, out_path)
                outputs.append(out_path)

            return outputs, f"PyMuPDF (Ч/Б {render_dpi} DPI)"

        if options.split_pdf_pages and len(indices) > 1:
            pad = _page_num_pad(len(src_doc))
            for idx in indices:
                out_doc = pymupdf.open()
                try:
                    out_doc.insert_pdf(src_doc, from_page=idx, to_page=idx)
                    if options.rotation in (90, 180, 270):
                        out_doc[0].set_rotation((out_doc[0].rotation + options.rotation) % 360)
                    if options.strip_metadata:
                        _strip_pdf_metadata(out_doc)
                    out_path = out_dir / f"{stem}_p{idx + 1:0{pad}d}.pdf"
                    _save_pdf_document(out_doc, out_path, options)
                    outputs.append(out_path)
                finally:
                    out_doc.close()
            return outputs, "PyMuPDF (Split)"

        out_doc = pymupdf.open()
        try:
            for idx in indices:
                out_doc.insert_pdf(src_doc, from_page=idx, to_page=idx)
                if options.rotation in (90, 180, 270):
                    p = out_doc[-1]
                    p.set_rotation((p.rotation + options.rotation) % 360)

            if options.strip_metadata:
                _strip_pdf_metadata(out_doc)
            elif src_doc.metadata:
                try:
                    out_doc.set_metadata(src_doc.metadata)
                except Exception:
                    pass
            out_path = out_dir / f"{stem}.pdf"
            if _save_pdf_document(out_doc, out_path, options):
                engine = f"PyMuPDF (Сжатие: {options.pdf_compress})"
            else:
                engine = "PyMuPDF"
            outputs.append(out_path)
        finally:
            out_doc.close()

        return outputs, engine
    finally:
        src_doc.close()


def pdf_to_txt(
    src_path: Path,
    out_dir: Path,
    stem: str,
    options: ConversionOptions,
) -> Tuple[List[Path], str]:
    if options.use_deepseek_ocr:
        from app.ai_deepseek import ocr_file_to_output
        from app.settings_store import get_deepseek_config

        rich = bool(get_deepseek_config().get("ocr_rich_layout", True))
        return ocr_file_to_output(src_path, out_dir, stem, target_format="txt", rich_layout=rich)

    doc = _open_pdf_checked(src_path)
    try:
        indices = parse_page_range(options.page_range, len(doc))
        parts: List[str] = []
        for idx in indices:
            # With an explicit "text" argument PyMuPDF always returns str.
            text = cast(str, doc[idx].get_text("text")).strip()
            parts.append(f"--- Страница {idx + 1} ---\n{text}" if len(indices) > 1 else text)
        out_path = out_dir / f"{stem}.txt"
        out_path.write_text("\n\n".join(parts), encoding="utf-8")
        return [out_path], "PyMuPDF (Text)"
    finally:
        doc.close()


def pdf_to_docx(
    src_path: Path,
    out_dir: Path,
    stem: str,
    options: ConversionOptions,
) -> Tuple[List[Path], str]:
    if options.use_deepseek_ocr:
        from app.ai_deepseek import ocr_file_to_output
        from app.settings_store import get_deepseek_config

        rich = bool(get_deepseek_config().get("ocr_rich_layout", True))
        return ocr_file_to_output(src_path, out_dir, stem, target_format="docx", rich_layout=rich)

    import docx
    from docx.shared import Inches, Pt

    pdf_doc = _open_pdf_checked(src_path)
    word_doc = docx.Document()

    # BaseStyle.font exists at runtime, but pyright cannot infer it from the
    # unannotated property in the py.typed python-docx package.
    normal_style = cast(Any, word_doc.styles["Normal"])
    normal_style.font.name = "Calibri"
    normal_style.font.size = Pt(11)

    try:
        indices = parse_page_range(options.page_range, len(pdf_doc))
        for page_pos, idx in enumerate(indices):
            if page_pos > 0:
                word_doc.add_page_break()
            page = pdf_doc[idx]
            # With an explicit "dict" argument PyMuPDF always returns a dict.
            page_dict = cast(dict[str, Any], page.get_text("dict"))
            blocks = sorted(
                page_dict.get("blocks", []),
                key=lambda b: (round(float((b.get("bbox") or (0, 0, 0, 0))[1]), 1), float((b.get("bbox") or (0, 0, 0, 0))[0])),
            )

            has_content = False
            for block in blocks:
                btype = block.get("type")
                if btype == 0:
                    para = None
                    for line_idx, line in enumerate(block.get("lines", [])):
                        line_spans = []
                        for span in line.get("spans", []):
                            txt = XML_ILLEGAL_RE.sub("", span.get("text", ""))
                            if txt:
                                line_spans.append((txt, span))
                        if not line_spans:
                            continue
                        if para is None:
                            para = word_doc.add_paragraph()
                            para.paragraph_format.space_after = Pt(4)
                        elif line_idx > 0:
                            para.add_run("\n")
                        for txt, span in line_spans:
                            has_content = True
                            run = para.add_run(txt)
                            raw_size = span.get("size", 11)
                            size = float(raw_size) if isinstance(raw_size, (int, float)) and math.isfinite(raw_size) else 11.0
                            run.font.size = Pt(max(7, min(36, round(size, 1))))
                            flags = span.get("flags", 0)
                            if flags & 16:
                                run.bold = True
                            if flags & 2:
                                run.italic = True
                elif btype == 1:
                    img_bytes = block.get("image")
                    if img_bytes:
                        try:
                            with Image.open(io.BytesIO(img_bytes)) as im:
                                im.load()
                                rgb = flatten_to_rgb(im)
                                out_buf = io.BytesIO()
                                try:
                                    rgb.save(out_buf, format="PNG")
                                    out_buf.seek(0)
                                    bbox = block.get("bbox") or (0.0, 0.0, 446.0, 0.0)
                                    width_in = min(6.2, max(0.8, (float(bbox[2]) - float(bbox[0])) / 72.0))
                                    word_doc.add_picture(out_buf, width=Inches(width_in))
                                    has_content = True
                                finally:
                                    out_buf.close()
                                    if rgb is not im:
                                        rgb.close()
                        except Exception:
                            pass

            if not has_content:
                pil_img = _render_page_to_pil(page, min(options.dpi, 200), options.color_mode, options.rotation)
                rgb = flatten_to_rgb(pil_img)
                buf = io.BytesIO()
                try:
                    rgb.save(buf, format="JPEG", quality=88)
                    buf.seek(0)
                    word_doc.add_picture(buf, width=Inches(6.2))
                finally:
                    buf.close()
                    if rgb is not pil_img:
                        rgb.close()
                    pil_img.close()

        out_path = out_dir / f"{stem}.docx"
        word_doc.save(str(out_path))
        return [out_path], "PyMuPDF + python-docx"
    finally:
        pdf_doc.close()


SHEET_LAYOUT_GRIDS = {
    "passport_a4": (1, 2),
    "grid_2x2_a4": (2, 2),
    "grid_2x3_a4": (2, 3),
}


def impose_pdfs_onto_a4_sheets(
    pdf_paths: List[Path],
    out_path: Path,
    options: ConversionOptions,
) -> Path:
    pymupdf = _get_pymupdf()
    cols, rows = SHEET_LAYOUT_GRIDS.get(options.sheet_layout, (2, 2))
    slots_per_sheet = cols * rows

    if options.sheet_layout == "grid_2x2_a4" and options.page_size == "a4_landscape":
        sheet_w_mm, sheet_h_mm = 297.0, 210.0
    else:
        sheet_w_mm, sheet_h_mm = 210.0, 297.0

    sheet_w = sheet_w_mm * MM_TO_PT
    sheet_h = sheet_h_mm * MM_TO_PT
    margin_pt = max(0.0, options.page_margin_mm * MM_TO_PT)
    gap_pt = max(0.0, options.sheet_gap_mm * MM_TO_PT)

    avail_w = max(20.0, sheet_w - 2 * margin_pt - (cols - 1) * gap_pt)
    avail_h = max(20.0, sheet_h - 2 * margin_pt - (rows - 1) * gap_pt)
    cell_w = avail_w / cols
    cell_h = avail_h / rows

    combined = pymupdf.open()
    merged = pymupdf.open()
    try:
        # Stream-copy into one in-memory document so Windows 512-FD limit is never hit on large batches
        for p in pdf_paths:
            sub = _open_pdf_checked(p)
            try:
                if len(sub) > 0:
                    combined.insert_pdf(sub)
            finally:
                sub.close()

        # Normalize rotated source pages (/Rotate 90/180/270) so show_pdf_page never clips half the page
        for pno in range(len(combined)):
            src_page = combined[pno]
            if src_page.rotation != 0:
                src_page.remove_rotation()

        page_refs = [(combined, page_idx) for page_idx in range(len(combined))]

        if not page_refs:
            raise ValueError("Нет страниц для раскладки на лист A4.")

        if len(page_refs) == 1 and options.repeat_single_on_sheet and slots_per_sheet > 1:
            page_refs = page_refs * slots_per_sheet

        for sheet_start in range(0, len(page_refs), slots_per_sheet):
            chunk = page_refs[sheet_start : sheet_start + slots_per_sheet]
            sheet = merged.new_page(width=sheet_w, height=sheet_h)

            for slot_idx, (src_doc, src_pno) in enumerate(chunk):
                r = slot_idx // cols
                c = slot_idx % cols

                cx0 = margin_pt + c * (cell_w + gap_pt)
                cy0 = margin_pt + r * (cell_h + gap_pt)
                cell_rect = pymupdf.Rect(cx0, cy0, cx0 + cell_w, cy0 + cell_h)

                src_rect = src_doc[src_pno].rect
                sw, sh = max(1.0, src_rect.width), max(1.0, src_rect.height)

                rotate = 0
                if options.auto_rotate_layout:
                    cell_landscape = cell_w > cell_h * 1.04
                    cell_portrait = cell_h > cell_w * 1.04
                    src_landscape = sw > sh * 1.04
                    src_portrait = sh > sw * 1.04
                    if (cell_landscape and src_portrait) or (cell_portrait and src_landscape):
                        rotate = 90

                eff_w, eff_h = (sh, sw) if rotate in (90, 270) else (sw, sh)
                src_ratio = eff_w / eff_h
                cell_ratio = cell_w / cell_h

                if options.fit_mode == "cover":
                    if src_ratio > cell_ratio:
                        keep_frac = cell_ratio / src_ratio
                        if rotate in (90, 270):
                            crop_h = sh * keep_frac
                            y_off = (sh - crop_h) / 2.0
                            clip_rect = pymupdf.Rect(src_rect.x0, src_rect.y0 + y_off, src_rect.x1, src_rect.y0 + y_off + crop_h)
                        else:
                            crop_w = sw * keep_frac
                            x_off = (sw - crop_w) / 2.0
                            clip_rect = pymupdf.Rect(src_rect.x0 + x_off, src_rect.y0, src_rect.x0 + x_off + crop_w, src_rect.y1)
                    else:
                        keep_frac = src_ratio / cell_ratio
                        if rotate in (90, 270):
                            crop_w = sw * keep_frac
                            x_off = (sw - crop_w) / 2.0
                            clip_rect = pymupdf.Rect(src_rect.x0 + x_off, src_rect.y0, src_rect.x0 + x_off + crop_w, src_rect.y1)
                        else:
                            crop_h = sh * keep_frac
                            y_off = (sh - crop_h) / 2.0
                            clip_rect = pymupdf.Rect(src_rect.x0, src_rect.y0 + y_off, src_rect.x1, src_rect.y0 + y_off + crop_h)

                    sheet.show_pdf_page(cell_rect, src_doc, src_pno, rotate=rotate, clip=clip_rect, keep_proportion=True)
                else:
                    if src_ratio > cell_ratio:
                        draw_w = cell_w
                        draw_h = cell_w / src_ratio
                    else:
                        draw_h = cell_h
                        draw_w = cell_h * src_ratio
                    dx0 = cx0 + (cell_w - draw_w) / 2.0
                    dy0 = cy0 + (cell_h - draw_h) / 2.0
                    draw_rect = pymupdf.Rect(dx0, dy0, dx0 + draw_w, dy0 + draw_h)
                    sheet.show_pdf_page(draw_rect, src_doc, src_pno, rotate=rotate, keep_proportion=True)

            if options.cut_lines:
                shape = sheet.new_shape()
                line_color = (0.58, 0.64, 0.72)
                pad_ext = min(margin_pt * 0.55, 10.0)
                gx0 = max(4.0, margin_pt - pad_ext)
                gx1 = min(sheet_w - 4.0, sheet_w - margin_pt + pad_ext)
                gy0 = max(4.0, margin_pt - pad_ext)
                gy1 = min(sheet_h - 4.0, sheet_h - margin_pt + pad_ext)

                for c in range(1, cols):
                    vx = margin_pt + c * cell_w + (c - 0.5) * gap_pt
                    shape.draw_line(pymupdf.Point(vx, gy0), pymupdf.Point(vx, gy1))
                for r in range(1, rows):
                    hy = margin_pt + r * cell_h + (r - 0.5) * gap_pt
                    shape.draw_line(pymupdf.Point(gx0, hy), pymupdf.Point(gx1, hy))

                shape.finish(color=line_color, width=0.55, dashes="[4 4] 0")
                shape.commit()

        if options.strip_metadata:
            _strip_pdf_metadata(merged)
        _save_pdf_document(merged, out_path, options)
    finally:
        merged.close()
        combined.close()
    return out_path


def merge_pdf_files(
    pdf_paths: List[Path],
    out_path: Path,
    options: ConversionOptions,
) -> Path:
    if options.sheet_layout != "single":
        return impose_pdfs_onto_a4_sheets(pdf_paths, out_path, options)

    pymupdf = _get_pymupdf()
    merged = pymupdf.open()
    try:
        for p in pdf_paths:
            sub = _open_pdf_checked(p)
            try:
                merged.insert_pdf(sub)
            finally:
                sub.close()

        if options.strip_metadata:
            _strip_pdf_metadata(merged)
        _save_pdf_document(merged, out_path, options)
    finally:
        merged.close()
    return out_path


def convert_pdf_file(
    src_path: Path,
    out_dir: Path,
    stem: str,
    target_format: str,
    options: ConversionOptions,
    on_page: Optional[Callable[[int, int], None]] = None,
) -> Tuple[List[Path], str]:
    fmt = target_format.lower().lstrip(".")
    if fmt in ("jpg", "jpeg", "png", "webp", "tiff"):
        return pdf_to_images(src_path, out_dir, stem, fmt, options, on_page=on_page)
    if fmt == "pdf":
        return pdf_to_pdf(src_path, out_dir, stem, options)
    if fmt == "txt":
        return pdf_to_txt(src_path, out_dir, stem, options)
    if fmt == "docx":
        return pdf_to_docx(src_path, out_dir, stem, options)
    raise ValueError(f"Неподдерживаемый целевой формат для PDF: {target_format}")
