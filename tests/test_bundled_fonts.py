"""Verify bundled Liberation Sans assets and Linux-only font substitution."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest
from PySide6.QtGui import QFont, QFontDatabase, QFontInfo, QFontMetricsF, QGuiApplication
from PySide6.QtWidgets import QApplication

import analytics_studio.fonts as fonts_module
from analytics_studio.fonts import install_bundled_fonts, prepare_fontconfig

FONTS_DIR = Path(__file__).resolve().parents[1] / "analytics_studio" / "qml" / "fonts"


def test_bundled_font_files_and_license_exist() -> None:
    assert (FONTS_DIR / "LiberationSans-Regular.ttf").is_file()
    assert (FONTS_DIR / "LiberationSans-Bold.ttf").is_file()
    assert (FONTS_DIR / "fonts.conf").is_file()
    license_text = (FONTS_DIR / "LICENSE").read_text(encoding="utf-8")
    assert "SIL Open Font License" in license_text


def test_chart_sans_serif_label_width_matches_macos() -> None:
    app = QGuiApplication.instance() or QApplication(["bundled fonts test"])
    assert app is not None
    if not sys.platform.startswith("linux"):
        # Non-Linux platforms must stay untouched.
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


@pytest.mark.parametrize("platform", ["win32", "darwin"])
def test_install_bundled_fonts_is_noop_off_linux(
    monkeypatch: pytest.MonkeyPatch,
    platform: str,
) -> None:
    app = QGuiApplication.instance() or QApplication(["bundled fonts test"])
    assert app is not None

    registered: list[str] = []
    substituted: list[tuple[str, str]] = []
    monkeypatch.setattr(
        QFontDatabase,
        "addApplicationFont",
        staticmethod(lambda path: registered.append(path) or -1),
    )
    monkeypatch.setattr(
        QFont,
        "insertSubstitution",
        staticmethod(lambda target, family: substituted.append((target, family))),
    )
    monkeypatch.setattr(fonts_module, "_installed_for_app_id", None)
    monkeypatch.setattr(sys, "platform", platform)
    monkeypatch.delenv("FONTCONFIG_FILE", raising=False)

    families_before = list(QFontDatabase.families())
    substitutes_before = {
        family: list(QFont.substitutes(family))
        for family in ("sans-serif", "Sans Serif", "Arial")
    }

    prepare_fontconfig()
    install_bundled_fonts()

    assert "FONTCONFIG_FILE" not in os.environ
    assert registered == []
    assert substituted == []
    assert fonts_module._installed_for_app_id is None
    assert list(QFontDatabase.families()) == families_before
    for family, before in substitutes_before.items():
        assert list(QFont.substitutes(family)) == before
