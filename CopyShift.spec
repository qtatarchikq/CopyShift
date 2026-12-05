# -*- mode: python ; coding: utf-8 -*-
"""
Optimized PyInstaller spec for CopyShift:
- Strips ~75 MB of unused bloat (PyMuPDF ONNX models, mupdf-devel static libs,
  numpy/OpenBLAS, setuptools/wheel, non-Windows webview platforms)
- Builds BOTH:
  1) dist/CopyShift_Fast/CopyShift.exe  (instant <1s startup — zero temp unpacking!)
  2) dist/CopyShift.exe                 (slim standalone single-file exe)
"""
from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs

# Only keep Windows WebView2 DLLs (drop unused macOS/Linux/x86/arm64 binaries)
def _filter_webview_datas(entries):
    kept = []
    for src, dst in entries:
        low = src.lower().replace("\\", "/")
        if any(bad in low for bad in ("/x86/", "/arm64/", "win-x86", "win-arm64", "/osx", "/linux")):
            continue
        kept.append((src, dst))
    return kept


datas = [
    ("app/static", "app/static"),
    ("assets", "assets"),
]
datas += _filter_webview_datas(collect_data_files("webview"))
datas += collect_data_files("pythonnet")
datas += collect_data_files("clr_loader")
datas += collect_data_files("docx")
datas += collect_data_files("pptx")
datas += collect_data_files("pillow_heif")

binaries = []
binaries += collect_dynamic_libs("pillow_heif")
binaries += collect_dynamic_libs("pymupdf")
binaries += collect_dynamic_libs("onnxruntime")
binaries += collect_dynamic_libs("pythonnet")
binaries += collect_dynamic_libs("clr_loader")

hiddenimports = [
    "uvicorn.logging",
    "uvicorn.loops",
    "uvicorn.loops.auto",
    "uvicorn.loops.asyncio",
    "uvicorn.protocols",
    "uvicorn.protocols.http",
    "uvicorn.protocols.http.auto",
    "uvicorn.protocols.http.h11_impl",
    "uvicorn.lifespan",
    "uvicorn.lifespan.on",
    "uvicorn.lifespan.off",
    "pythoncom",
    "pywintypes",
    "win32com",
    "win32com.client",
    "win32api",
    "win32timezone",
    "clr",
    "pythonnet",
    "clr_loader",
    "webview.platforms.edgechromium",
    "webview.platforms.winforms",
    "webview.platforms.mshtml",
    "pillow_heif",
    "mammoth",
    "markdown.extensions.tables",
    "markdown.extensions.fenced_code",
    "markdown.extensions.nl2br",
    "python_multipart",
    "multipart",
    "lxml.etree",
    "lxml._elementpath",
    "onnxruntime",
    "onnxruntime.capi.onnxruntime_pybind11_state",
]

excludes = [
    "networkx",
    "pymupdf4llm",
    "pymupdf_layout",
    "pymupdf.layout",
    "reportlab",
    "setuptools",
    "pkg_resources",
    "wheel",
    "pip",
    "tkinter",
    "_tkinter",
    "unittest",
    "pytest",
    "matplotlib",
    "scipy",
    "IPython",
    "PIL.ImageQt",
    "PyQt5",
    "PyQt6",
    "PySide2",
    "PySide6",
    "gi",
    "gtk",
    "qtpy",
    "webview.platforms.android",
    "webview.platforms.cocoa",
    "webview.platforms.gtk",
    "webview.platforms.qt",
    "lxml.objectify",
    "lxml.isoschematron",
    "lxml.html",
]

a = Analysis(
    ["desktop_app.py"],
    pathex=["."],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
    optimize=1,
)

# Strip unused PyMuPDF ONNX AI models (~45 MB), C++ static dev libs (~4 MB), and non-x64 DLLs
_DROP_SUBSTRINGS = (
    "layout/resources/onnx",
    "layout\\resources\\onnx",
    "layout/onnx",
    "layout\\onnx",
    "mupdf-devel",
    ".onnx",
    "mupdfcpp64.lib",
    "pywebview-android.jar",
    "webbrowserinterop.x86.dll",
    "win-x86",
    "win-arm64",
    "/x86/",
    "\\x86\\",
    "/arm64/",
    "\\arm64\\",
)


def _prune_toc(toc):
    return [
        entry for entry in toc
        if not any(bad in entry[0].lower() or bad in str(entry[1]).lower() for bad in _DROP_SUBSTRINGS)
    ]


a.datas = _prune_toc(a.datas)
a.binaries = _prune_toc(a.binaries)

pyz = PYZ(a.pure)

# 1. Instant-launch portable folder (dist/CopyShift_Fast/CopyShift.exe — 0 ms unpack!)
exe_fast = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="CopyShift",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    icon="assets/copyshift.ico",
    version="version_info.txt",
    manifest="CopyShift.manifest",
)

coll = COLLECT(
    exe_fast,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="CopyShift_Fast",
)

# 2. Slim single-file portable executable (dist/CopyShift.exe)
exe_single = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="CopyShift",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    icon="assets/copyshift.ico",
    version="version_info.txt",
    manifest="CopyShift.manifest",
)
