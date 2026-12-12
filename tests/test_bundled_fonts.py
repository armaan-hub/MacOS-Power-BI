"""Verify bundled Liberation Sans assets and non-macOS font substitution."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest
from PySide6.QtGui import QFont, QFontDatabase, QFontInfo, QFontMetricsF, QGuiApplication

from analytics_studio.fonts import install_bundled_fonts, prepare_fontconfig

FONTS_DIR = Path(__file__).resolve().parents[1] / "analytics_studio" / "qml" / "fonts"


def test_bundled_font_files_and_license_exist() -> None:
    assert (FONTS_DIR / "LiberationSans-Regular.ttf").is_file()
    assert (FONTS_DIR / "LiberationSans-Bold.ttf").is_file()
    assert (FONTS_DIR / "fonts.conf").is_file()
    license_text = (FONTS_DIR / "LICENSE").read_text(encoding="utf-8")
    assert "SIL Open Font License" in license_text


def test_chart_sans_serif_label_width_matches_macos() -> None:
    app = QGuiApplication.instance() or QGuiApplication(["bundled fonts test"])
    assert app is not None
    if sys.platform == "darwin":
        # macOS must stay untouched.
        assert "Liberation Sans" not in QFont.substitutes("sans-serif")
        return

    install_bundled_fonts()
    assert "Liberation Sans" in QFontDatabase.families()
    for family in ("sans-serif", "Arial"):
        font = QFont(family)
        font.setPixelSize(10)
        assert QFontInfo(font).family() == "Liberation Sans"
        assert QFontMetricsF(font).horizontalAdvance("53.3%") == pytest.approx(28.296875)
        assert QFontMetricsF(font).horizontalAdvance("77%") == pytest.approx(19.984375)


def test_prepare_fontconfig_is_noop_on_macos(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.delenv("FONTCONFIG_FILE", raising=False)
    prepare_fontconfig()
    assert "FONTCONFIG_FILE" not in os.environ
