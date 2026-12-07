# -*- mode: python ; coding: utf-8 -*-
"""
Optimized PyInstaller spec for CopyShift v2.0 (Pure Native PySide6 / Qt 6):
- Zero FastAPI / Uvicorn / WebView2 / .NET CLR bloat
- Strips unused PySide6 modules (Qml, Quick, Sql, Multimedia, Network, OpenGL, Pdf, translations)
  and unused PyMuPDF ONNX layout models (~45 MB)
- Keeps QtCore, QtGui, QtWidgets, QtSvg + qwindows/qoffscreen/qsvg/qjpeg/qico plugins + ONNX CPU runtime
- Builds BOTH:
  1) dist/CopyShift_Fast/CopyShift.exe  (instant startup — zero temp unpacking!)
  2) dist/CopyShift.exe                 (slim standalone single-file exe)
"""
from pathlib import Path
import sys
from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs

# Fail-fast guard: ensure version_info.txt, CopyShift.manifest, and CopyShift.iss match APP_VERSION
sys.path.insert(0, str(Path(".").resolve()))
from scripts.bump_version import check_sync as _check_version_sync
_ver_errs = _check_version_sync()
if _ver_errs:
    raise SystemExit("Version metadata out of sync: " + "; ".join(_ver_errs))

datas = [
    ("assets", "assets"),
]
datas += collect_data_files("docx")
datas += collect_data_files("pptx")
datas += collect_data_files("pillow_heif")

binaries = []
binaries += collect_dynamic_libs("pillow_heif")
binaries += collect_dynamic_libs("pymupdf")
binaries += collect_dynamic_libs("onnxruntime")

hiddenimports = [
    "pythoncom",
    "pywintypes",
    "win32com",
    "win32com.client",
    "win32api",
    "win32timezone",
    "pillow_heif",
    "mammoth",
    "markdown.extensions.tables",
    "markdown.extensions.fenced_code",
    "markdown.extensions.nl2br",
    "lxml.etree",
    "lxml._elementpath",
    "onnxruntime",
    "onnxruntime.capi.onnxruntime_pybind11_state",
    "PySide6.QtCore",
    "PySide6.QtGui",
    "PySide6.QtWidgets",
    "PySide6.QtSvg",
    "PySide6.QtPrintSupport",
]

excludes = [
    "fastapi",
    "starlette",
    "uvicorn",
    "webview",
    "pythonnet",
    "clr_loader",
    "bottle",
    "multipart",
    "python_multipart",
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
    "pythonwin",
    "win32ui",
    "gi",
    "gtk",
    "qtpy",
    "lxml.objectify",
    "lxml.isoschematron",
    "lxml.html",
    # Unused heavy PySide6 modules
    "PySide6.QtWebEngine",
    "PySide6.QtWebEngineCore",
    "PySide6.QtWebEngineWidgets",
    "PySide6.QtQml",
    "PySide6.QtQuick",
    "PySide6.QtQuickWidgets",
    "PySide6.QtQuickControls2",
    "PySide6.Qt3DCore",
    "PySide6.Qt3DRender",
    "PySide6.QtMultimedia",
    "PySide6.QtMultimediaWidgets",
    "PySide6.QtSql",
    "PySide6.QtNetwork",
    "PySide6.QtOpenGL",
    "PySide6.QtOpenGLWidgets",
    "PySide6.QtPdf",
    "PySide6.QtPdfWidgets",
    "PySide6.QtCharts",
    "PySide6.QtDataVisualization",
    "PySide6.QtTest",
    "PySide6.QtDBus",
    "PySide6.QtBluetooth",
    "PySide6.QtNfc",
    "PySide6.QtPositioning",
    "PySide6.QtSensors",
    "PySide6.QtSerialPort",
    "PySide6.QtTextToSpeech",
    "PySide6.QtWebChannel",
    "PySide6.QtWebSockets",
    "PySide6.QtDesigner",
    "PySide6.QtHelp",
    "PySide6.QtXml",
    "PySide6.QtStateMachine",
    "PySide6.QtSpatialAudio",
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

# Strip unused PyMuPDF ONNX models (~45 MB), C++ static libs, and unused Qt DLLs/plugins/translations
_DROP_SUBSTRINGS = (
    "layout/resources/onnx",
    "layout\\resources\\onnx",
    "layout/onnx",
    "layout\\onnx",
    "mupdf-devel",
    ".onnx",
    "mupdfcpp64.lib",
    "qt6qml",
    "qt6quick",
    "qt6pdf",
    "qt6network",
    "qt6sql",
    "qt6opengl",
    "qt6multimedia",
    "qt6virtualkeyboard",
    "qt6designer",
    "qt6help",
    "qt6dbus",
    "qt6shadertools",
    "opengl32sw.dll",
    "d3dcompiler_47.dll",
    "pyside6/translations",
    "pyside6\\translations",
    "plugins/qmltooling",
    "plugins\\qmltooling",
    "plugins/sqldrivers",
    "plugins\\sqldrivers",
    "plugins/networkinformation",
    "plugins\\networkinformation",
    "plugins/tls",
    "plugins\\tls",
    "plugins/multimedia",
    "plugins\\multimedia",
    "plugins/generic",
    "plugins\\generic",
    "plugins/platforminputcontexts",
    "plugins\\platforminputcontexts",
    "plugins/platforms/qminimal.dll",
    "plugins\\platforms\\qminimal.dll",
    "plugins/platforms/qdirect2d.dll",
    "plugins\\platforms\\qdirect2d.dll",
    "plugins/imageformats/qgif.dll",
    "plugins\\imageformats\\qgif.dll",
    "plugins/imageformats/qicns.dll",
    "plugins\\imageformats\\qicns.dll",
    "plugins/imageformats/qtga.dll",
    "plugins\\imageformats\\qtga.dll",
    "plugins/imageformats/qtiff.dll",
    "plugins\\imageformats\\qtiff.dll",
    "plugins/imageformats/qwbmp.dll",
    "plugins\\imageformats\\qwbmp.dll",
    "plugins/imageformats/qwebp.dll",
    "plugins\\imageformats\\qwebp.dll",
    "pythonwin/win32ui.pyd",
    "pythonwin\\win32ui.pyd",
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
