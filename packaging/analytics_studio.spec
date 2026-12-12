# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for Analytics Studio (macOS onedir .app bundle)."""

import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_data_files, collect_submodules

ROOT = Path(SPECPATH).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

datas = [
    (str(ROOT / "analytics_studio" / "qml"), "analytics_studio/qml"),
    *collect_data_files("babel"),
]
binaries = []
hiddenimports = [
    *collect_submodules("analytics_studio", filter=lambda name: "tests" not in name.split(".")),
    "babel",
    "babel.core",
    "babel.dates",
    "babel.numbers",
]

for pkg in ("duckdb", "pyarrow", "keyring", "xlrd", "pyodbc"):
    pkg_datas, pkg_binaries, pkg_hiddenimports = collect_all(pkg)
    datas.extend(pkg_datas)
    binaries.extend(pkg_binaries)
    hiddenimports.extend(pkg_hiddenimports)

a = Analysis(
    [str(ROOT / "packaging" / "launcher.py")],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "tests",
        "analytics_studio.m_engine.tests",
        "pyarrow.tests",
        "tkinter",
        "_tkinter",
    ],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Analytics Studio",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="Analytics Studio",
)

app = BUNDLE(
    coll,
    name="Analytics Studio.app",
    bundle_identifier="io.github.analyticsstudio.app",
    info_plist={
        "CFBundleShortVersionString": "0.1.0",
        "NSHighResolutionCapable": True,
        "LSMinimumSystemVersion": "12.0",
        "CFBundleDocumentTypes": [
            {
                "CFBundleTypeName": "Analytics Studio Project",
                "CFBundleTypeExtensions": ["npa"],
                "CFBundleTypeRole": "Editor",
            }
        ],
    },
)
