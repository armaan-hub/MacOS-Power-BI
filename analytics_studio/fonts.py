"""Load bundled Liberation Sans on Linux so chart label metrics match macOS."""

from __future__ import annotations

import os
import sys
from pathlib import Path

_FONTS_DIR = Path(__file__).resolve().parent / "qml" / "fonts"
_FONTCONFIG_FILE = _FONTS_DIR / "fonts.conf"
_FONT_FILES = ("LiberationSans-Regular.ttf", "LiberationSans-Bold.ttf")
_SUBSTITUTION_TARGETS = ("sans-serif", "Sans Serif", "Arial")
_BUNDLED_FAMILY = "Liberation Sans"

_installed_for_app_id: int | None = None


def prepare_fontconfig() -> None:
    """Point fontconfig to the bundled alias rules on Linux before QGuiApplication starts."""
    if sys.platform.startswith("linux") and _FONTCONFIG_FILE.is_file():
        os.environ.setdefault("FONTCONFIG_FILE", str(_FONTCONFIG_FILE))


def install_bundled_fonts() -> None:
    """Register bundled Liberation Sans and map sans-serif / Arial to it on Linux.

    Requires an active QGuiApplication (or QApplication). On non-Linux platforms
    this is a no-op so native font resolution and label measurements remain unchanged.
    """
    global _installed_for_app_id
    if not sys.platform.startswith("linux"):
        return

    from PySide6.QtGui import QFont, QFontDatabase, QGuiApplication

    app = QGuiApplication.instance()
    if app is None:
        return
    app_id = id(app)
    if _installed_for_app_id == app_id and _BUNDLED_FAMILY in QFontDatabase.families():
        return

    loaded = False
    for filename in _FONT_FILES:
        font_path = _FONTS_DIR / filename
        if font_path.is_file() and QFontDatabase.addApplicationFont(str(font_path)) != -1:
            loaded = True

    if loaded or _BUNDLED_FAMILY in QFontDatabase.families():
        for family in _SUBSTITUTION_TARGETS:
            if _BUNDLED_FAMILY not in QFont.substitutes(family):
                QFont.insertSubstitution(family, _BUNDLED_FAMILY)
        _installed_for_app_id = app_id
