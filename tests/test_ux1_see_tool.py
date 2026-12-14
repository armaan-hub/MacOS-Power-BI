"""UX1.1: the see tool renders dialogs under dark and light palettes, and its contrast helpers are exact."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "tools"
sys.path.insert(0, str(TOOLS))

from PySide6.QtCore import QRect  # noqa: E402
from PySide6.QtGui import QColor, QImage, QPainter  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from ui_contrast import contrast_ratio, text_contrast_from_image  # noqa: E402

SIX_CHECKS = {"low_contrast", "clipped_text", "disabled_without_reason", "missing_icon", "tab_order", "default_button"}


def _app() -> QApplication:
    return QApplication.instance() or QApplication(["Analytics Studio see-tool tests"])


class ContrastMathTests(unittest.TestCase):
    def test_black_on_white_is_21(self) -> None:
        self.assertAlmostEqual(contrast_ratio((0, 0, 0), (255, 255, 255)), 21, delta=1e-6)

    def test_grey_119_on_white_is_about_4_48(self) -> None:
        self.assertAlmostEqual(contrast_ratio((119, 119, 119), (255, 255, 255)), 4.48, delta=0.01)

    def test_ratio_is_symmetric(self) -> None:
        self.assertAlmostEqual(contrast_ratio((10, 20, 30), (200, 210, 220)),
                               contrast_ratio((200, 210, 220), (10, 20, 30)), delta=1e-9)


class PixelContrastTests(unittest.TestCase):
    def setUp(self) -> None:
        _app()

    def test_dark_blue_text_on_near_black_is_low_contrast(self) -> None:
        image = QImage(200, 100, QImage.Format.Format_RGB32)
        image.fill(QColor(10, 10, 20))
        painter = QPainter(image)
        painter.fillRect(QRect(20, 20, 80, 30), QColor(0, 0, 128))
        painter.end()
        ratio, bg, fg = text_contrast_from_image(image, QRect(0, 0, 200, 100), "Label")
        self.assertLess(ratio, 2)
        self.assertEqual((bg, fg), ("#0a0a14", "#000080"))

    def test_black_on_white_is_above_15(self) -> None:
        image = QImage(200, 100, QImage.Format.Format_RGB32)
        image.fill(QColor(255, 255, 255))
        painter = QPainter(image)
        painter.fillRect(QRect(20, 20, 80, 30), QColor(0, 0, 0))
        painter.end()
        ratio, _bg, _fg = text_contrast_from_image(image, QRect(0, 0, 200, 100), "Label")
        self.assertGreater(ratio, 15)

    def test_empty_text_or_empty_rect_is_none(self) -> None:
        image = QImage(50, 50, QImage.Format.Format_RGB32)
        image.fill(QColor(255, 255, 255))
        self.assertIsNone(text_contrast_from_image(image, QRect(0, 0, 50, 50), "   "))
        self.assertIsNone(text_contrast_from_image(image, QRect(100, 100, 10, 10), "x"))


class ToolRunTests(unittest.TestCase):
    def test_two_dialogs_render_under_both_palettes_with_a_complete_report(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "shots"
            env = dict(os.environ, QT_QPA_PLATFORM="offscreen", PYTHONPATH=str(ROOT), PYTHONDONTWRITEBYTECODE="1")
            result = subprocess.run(
                [sys.executable, str(TOOLS / "ui_screenshots.py"), "--out", str(out),
                 "--only", "CustomColumnDialog,FileImportPreviewDialog", "--palettes", "dark,light"],
                cwd=ROOT, env=env, capture_output=True, text=True, timeout=300,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            names = ("CustomColumnDialog", "FileImportPreviewDialog")
            for palette in ("dark", "light"):
                for name in names:
                    png = out / palette / f"{name}.png"
                    self.assertTrue(png.exists() and png.stat().st_size > 0, png)
            report = json.loads((out / "report.json").read_text(encoding="utf-8"))
            self.assertEqual(set(report["screens"]), set(names))
            for name in names:
                for palette in ("dark", "light"):
                    self.assertTrue(SIX_CHECKS <= set(report["screens"][name]["palettes"][palette]), name)


class DiscoveryTests(unittest.TestCase):
    def test_every_analytics_studio_dialog_is_in_factory_or_skipped(self) -> None:
        _app()
        from ui_screenshots import FACTORY, SKIPPED, discover_dialog_classes

        found = discover_dialog_classes()
        self.assertGreaterEqual(len(found), 30)
        self.assertEqual(sorted(set(found) - set(FACTORY) - set(SKIPPED)), [])


if __name__ == "__main__":
    unittest.main()
