# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller specification for RecoverX (macOS .app bundle & Windows folder app)."""

import os
import shutil
import sys
from pathlib import Path

SPEC_DIR = Path(SPECPATH).resolve()
ROOT_DIR = SPEC_DIR.parent
ASSETS_DIR = SPEC_DIR / "assets"

datas = [
    (str(ASSETS_DIR / "RecoverX.png"), "assets"),
    (str(SPEC_DIR / "THIRD_PARTY_LICENSES.txt"), "licenses"),
]
binaries = []

if sys.platform == "darwin":
    for tool in ("photorec", "testdisk"):
        found = shutil.which(tool) or (f"/opt/homebrew/bin/{tool}" if os.path.isfile(f"/opt/homebrew/bin/{tool}") else None)
        if found and os.path.isfile(found):
            binaries.append((found, "bin"))
    for copying in ("/opt/homebrew/opt/testdisk/COPYING", "/usr/local/opt/testdisk/COPYING"):
        if os.path.isfile(copying):
            datas.append((copying, "licenses"))
            break
elif sys.platform == "win32":
    win_bin = SPEC_DIR / "bin"
    if win_bin.is_dir():
        for exe in win_bin.glob("*.exe"):
            binaries.append((str(exe), "bin"))
        for dll in win_bin.glob("*.dll"):
            binaries.append((str(dll), "bin"))
        for copying in win_bin.glob("COPYING*"):
            datas.append((str(copying), "licenses"))

excludes = [
    "PySide6.QtWebEngineCore",
    "PySide6.QtWebEngineWidgets",
    "PySide6.Qt3DCore",
    "PySide6.Qt3DRender",
    "PySide6.QtQuick",
    "PySide6.QtQml",
    "PySide6.QtMultimedia",
    "PySide6.QtSql",
    "PySide6.QtPdf",
    "PySide6.QtCharts",
    "PySide6.QtDesigner",
    "tkinter",
]

a = Analysis(
    [str(SPEC_DIR / "launcher.py")],
    pathex=[str(ROOT_DIR)],
    binaries=binaries,
    datas=datas,
    hiddenimports=["PIL.ImageOps", "PIL.ExifTags", "PIL.TiffImagePlugin"],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="RecoverX",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    icon=str(ASSETS_DIR / ("RecoverX.icns" if sys.platform == "darwin" else "RecoverX.ico")),
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="RecoverX",
)

if sys.platform == "darwin":
    app = BUNDLE(
        coll,
        name="RecoverX.app",
        icon=str(ASSETS_DIR / "RecoverX.icns"),
        bundle_identifier="com.recoverx.app",
        info_plist={
            "CFBundleName": "RecoverX",
            "CFBundleDisplayName": "RecoverX",
            "CFBundleIdentifier": "com.recoverx.app",
            "CFBundleShortVersionString": "1.0.0",
            "CFBundleVersion": "1.0.0",
            "LSMinimumSystemVersion": "12.0",
            "NSHighResolutionCapable": True,
        },
    )
