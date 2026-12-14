# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for Analytics Studio (macOS .app bundle and Linux onedir)."""

import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_data_files, collect_submodules

IS_MACOS = sys.platform == "darwin"
EXE_NAME = "Analytics Studio" if IS_MACOS else "analytics-studio"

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
    "PySide6.QtTest",
    "PySide6.QtNetwork",
]

def _is_test_entry(value):
    return "tests" in value or "_cpp_tests" in value


for pkg in ("duckdb", "pyarrow", "keyring", "xlrd", "pyodbc"):
    pkg_datas, pkg_binaries, pkg_hiddenimports = collect_all(pkg)
    if pkg == "pyarrow":
        pkg_datas = [
            item for item in pkg_datas
            if not _is_test_entry(item[0].rsplit("pyarrow", 1)[-1]) and not _is_test_entry(item[1])
        ]
        pkg_binaries = [
            item for item in pkg_binaries
            if not _is_test_entry(item[0].rsplit("pyarrow", 1)[-1]) and not _is_test_entry(item[1])
        ]
        pkg_hiddenimports = [
            name for name in pkg_hiddenimports
            if not _is_test_entry(name)
        ]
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
        "pyarrow._pyarrow_cpp_tests",
        "tkinter",
        "_tkinter",
    ],
    noarchive=False,
)

# PyInstaller's built-in hook-pyarrow also calls collect_data_files('pyarrow')
# without excluding pyarrow/tests or _pyarrow_cpp_tests; strip them from Analysis outputs.
a.datas[:] = [
    entry for entry in a.datas
    if not (entry[0].startswith("pyarrow/") and _is_test_entry(entry[0]))
]
a.binaries[:] = [
    entry for entry in a.binaries
    if not (entry[0].startswith("pyarrow/") and _is_test_entry(entry[0]))
]

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name=EXE_NAME,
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

if IS_MACOS:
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
