"""UX1.8: one light theme everywhere, independent of the macOS appearance, with tests that see it.

The offscreen report (tools/ui_screenshots.py, both palettes) must have no enabled text below 4.5:1 (3:1 large text),
the dark and light renders must match, and the main window's journey j08 must have no low-contrast text.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "tools"
sys.path.insert(0, str(TOOLS))
sys.path.insert(0, str(ROOT))

from PySide6.QtGui import QColor, QPalette  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402
from tests.hide_windows import restore_style_sheet  # noqa: F401  (autouse)

DARK_CLAUSE_AND_NAVIGATOR_TEXT = {
    "ConditionalColumnDialog": ("If", "Then", "Value", "Output", "Else If"),
    "FileImportPreviewDialog": ("Sales", "2 columns"),
}

MAX_RENDER_DIFF_PERCENT = 0.5


def _app() -> QApplication:
    return QApplication.instance() or QApplication(["Analytics Studio theme tests"])


def _run_screenshots(out: Path) -> dict:
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", PYTHONPATH=str(ROOT), PYTHONDONTWRITEBYTECODE="1")
    result = subprocess.run(
        [sys.executable, str(TOOLS / "ui_screenshots.py"), "--out", str(out), "--palettes", "dark,light"],
        cwd=ROOT, env=env, capture_output=True, text=True, timeout=900,
    )
    if result.returncode != 0:
        raise AssertionError(result.stdout + result.stderr)
    return json.loads((out / "report.json").read_text(encoding="utf-8"))


class MainAppliesThemeTests(unittest.TestCase):
    def test_main_applies_app_theme_right_after_the_application_exists(self) -> None:
        script = (
            "import json\n"
            "from unittest.mock import patch\n"
            "import analytics_studio.main as studio_main\n"
            "calls = []\n"
            "real_application = studio_main.QApplication\n"
            "class RecordingApplication(real_application):\n"
            "    def __init__(self, *args):\n"
            "        calls.append('application')\n"
            "        super().__init__(*args)\n"
            "def theme(app):\n"
            "    calls.append('theme')\n"
            "    assert isinstance(app, real_application)\n"
            "def fonts():\n"
            "    calls.append('fonts')\n"
            "with patch.object(studio_main, 'QApplication', RecordingApplication), \\\n"
            "        patch.object(studio_main, 'apply_app_theme', theme), \\\n"
            "        patch.object(studio_main, 'install_bundled_fonts', fonts):\n"
            "    app = studio_main.create_application(['Analytics Studio'])\n"
            "    assert isinstance(app, real_application)\n"
            "print(json.dumps(calls))\n"
        )
        env = dict(os.environ, QT_QPA_PLATFORM="offscreen", PYTHONPATH=str(ROOT), PYTHONDONTWRITEBYTECODE="1")
        result = subprocess.run(
            [sys.executable, "-c", script], cwd=ROOT, env=env, capture_output=True, text=True, timeout=300,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout.strip().splitlines()[-1]), ["application", "theme", "fonts"])


class ThemeTokenTests(unittest.TestCase):
    def setUp(self) -> None:
        self.app = _app()

    def tearDown(self) -> None:
        from analytics_studio.app_theme import apply_app_theme

        apply_app_theme(self.app)

    def test_palette_is_light_with_the_tokens(self) -> None:
        from analytics_studio.app_theme import LIGHT_TOKENS, apply_app_theme

        apply_app_theme(self.app)
        palette = self.app.palette()
        self.assertEqual(palette.color(QPalette.ColorRole.Window).name(), LIGHT_TOKENS["window"])
        self.assertEqual(palette.color(QPalette.ColorRole.WindowText).name(), LIGHT_TOKENS["text"])

    def test_light_palette_comes_back_when_the_system_turns_dark(self) -> None:
        from analytics_studio.app_theme import LIGHT_TOKENS, apply_app_theme

        apply_app_theme(self.app)
        dark = QPalette()
        dark.setColor(QPalette.ColorRole.Window, QColor("#1e1e1e"))
        dark.setColor(QPalette.ColorRole.WindowText, QColor("#e6e6e6"))
        self.app.setPalette(dark)
        self.app.processEvents()
        self.assertEqual(self.app.palette().color(QPalette.ColorRole.Window).name(), LIGHT_TOKENS["window"])


class TextContrastMeasureTests(unittest.TestCase):
    """The pixel measurement (analytics_studio.drive.contrast) must read the text, not its border or its padding."""

    def setUp(self) -> None:
        self.app = _app()

    def _rendered(self, text: str, colour: str, width: int, height: int, border: str | None = None, pixel_size: int = 0):
        from PySide6.QtCore import QRect, Qt
        from PySide6.QtGui import QColor, QFont, QFontMetrics, QImage, QPainter, QPen

        font = QFont("Arial", 14)
        if pixel_size:
            font.setPixelSize(pixel_size)
        image = QImage(width, height, QImage.Format.Format_ARGB32)
        image.fill(QColor("#ffffff"))
        box = QRect(20, 20, width - 40, height - 40)
        flags = int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        painter = QPainter(image)
        if border is not None:
            painter.setPen(QPen(QColor(border), 1))
            painter.drawRect(QRect(0, 0, width - 1, height - 1))
        painter.setFont(font)
        painter.setPen(QColor(colour))
        painter.drawText(box, flags, text)
        painter.end()
        ink = QFontMetrics(font).boundingRect(box, flags, text)
        return image, ink, box

    def test_faint_text_in_a_bordered_box_measures_below_the_threshold(self) -> None:
        from analytics_studio.drive.contrast import text_contrast_from_image

        image, ink, _ = self._rendered("Faint label", "#ccd4da", 260, 80, border="#6b6b6b")
        measured = text_contrast_from_image(image, ink, "Faint label")
        self.assertIsNotNone(measured)
        ratio, background, foreground = measured
        self.assertLess(ratio, 4.5)
        self.assertEqual(background, "#ffffff")

    def test_faint_text_with_a_border_inside_a_loose_box_still_measures_below_the_threshold(self) -> None:
        from analytics_studio.drive.contrast import text_contrast_from_image

        image, _, _ = self._rendered("Faint label", "#ccd4da", 260, 80, border="#6b6b6b")
        whole = image.rect()
        for rect in (whole, whole.adjusted(0, 0, -1, -1), whole.adjusted(-5, -5, 5, 5)):
            ratio, background, _ = text_contrast_from_image(image, rect, "Faint label")
            self.assertLess(ratio, 4.5, rect)
            self.assertEqual(background, "#ffffff")

    def test_thin_antialiased_text_measures_its_ink(self) -> None:
        from analytics_studio.drive.contrast import contrast_ratio, text_contrast_from_image

        true = contrast_ratio((0x25, 0x24, 0x23), (255, 255, 255))
        for pixel_size in (9, 10, 11, 12):
            image, ink, _ = self._rendered("Fill Up", "#252423", 80, 60, pixel_size=pixel_size)
            ratio, _, _ = text_contrast_from_image(image, ink, "Fill Up")
            self.assertGreaterEqual(ratio, 4.5, pixel_size)
            self.assertLessEqual(ratio, true + 0.01, pixel_size)

    def test_faint_text_never_measures_above_its_true_contrast(self) -> None:
        from analytics_studio.drive.contrast import contrast_ratio, text_contrast_from_image

        for colour in ("#ccd4da", "#a19f9d", "#8a8886", "#767676"):
            true = contrast_ratio(tuple(int(colour[i:i + 2], 16) for i in (1, 3, 5)), (255, 255, 255))
            for pixel_size in (9, 11, 14, 24):
                for text in ("Fill Up", "9", "Faint label"):
                    image, ink, box = self._rendered(text, colour, 260, 90, pixel_size=pixel_size)
                    for rect in (ink, box):
                        measured = text_contrast_from_image(image, rect, text)
                        if measured is None:
                            continue
                        self.assertLessEqual(measured[0], true + 0.5, (colour, pixel_size, text))

    def test_dark_antialiased_text_measures_at_least_the_threshold(self) -> None:
        from analytics_studio.drive.contrast import text_contrast_from_image

        image, ink, _ = self._rendered("Dark label", "#252423", 260, 80)
        ratio, _, foreground = text_contrast_from_image(image, ink, "Dark label")
        self.assertGreaterEqual(ratio, 4.5)
        self.assertEqual(foreground, "#252423")

    def test_text_box_far_larger_than_the_text_still_measures_the_ink(self) -> None:
        from analytics_studio.drive.contrast import text_contrast_from_image

        image, _, box = self._rendered("Hi", "#252423", 400, 200)
        ratio, _, foreground = text_contrast_from_image(image, box, "Hi")
        self.assertGreaterEqual(ratio, 4.5)
        self.assertEqual(foreground, "#252423")


class QmlTokenTests(unittest.TestCase):
    def test_qml_token_holder_matches_the_python_table(self) -> None:
        import re

        from analytics_studio.app_theme import LIGHT_TOKENS

        source = (ROOT / "analytics_studio" / "qml" / "ThemeTokens.qml").read_text(encoding="utf-8")
        for qml_name, token in (("text", "text"), ("textSecondary", "text_secondary"), ("tealText", "teal_text")):
            match = re.search(rf'readonly property color {qml_name}: "(#[0-9a-f]{{6}})"', source)
            self.assertIsNotNone(match, qml_name)
            self.assertEqual(match.group(1), LIGHT_TOKENS[token], qml_name)


class ReportTests(unittest.TestCase):
    report: dict
    _tmp: tempfile.TemporaryDirectory

    @classmethod
    def setUpClass(cls) -> None:
        _app()
        cls._tmp = tempfile.TemporaryDirectory()
        cls.out = Path(cls._tmp.name) / "shots"
        cls.report = _run_screenshots(cls.out)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def _enabled_low(self, palette: str, screen: str | None = None):
        for name, entry in self.report["screens"].items():
            if screen is not None and name != screen:
                continue
            checks = entry["palettes"].get(palette, {})
            if not isinstance(checks.get("low_contrast"), dict):
                continue
            for item in checks["low_contrast"]["enabled"]:
                yield name, item

    def test_every_dialog_readable_under_dark_and_light(self) -> None:
        for palette in ("dark", "light"):
            problems = [f"{name}: {item['class']} {item['text']!r} {item['ratio']}:1 (needs {item['required']})"
                        for name, item in self._enabled_low(palette)]
            self.assertEqual(problems, [], f"{palette} palette")

    def test_dark_and_light_renders_match(self) -> None:
        bad = {name: entry["dark_light_diff"] for name, entry in self.report["screens"].items()
               if not isinstance(entry["dark_light_diff"], float) or entry["dark_light_diff"] > MAX_RENDER_DIFF_PERCENT}
        self.assertEqual(bad, {})

    def test_navigator_and_clause_labels_are_readable_under_dark(self) -> None:
        for screen, texts in DARK_CLAUSE_AND_NAVIGATOR_TEXT.items():
            self.assertIn(screen, self.report["screens"])
            for name, item in self._enabled_low("dark", screen):
                for text in texts:
                    self.assertFalse(item["text"].startswith(text), f"{name}: {item}")


class JourneyTests(unittest.TestCase):
    def test_j08_views_and_ribbon_tabs_have_no_low_contrast_text(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(os.environ, QT_QPA_PLATFORM="offscreen", PYTHONPATH=str(ROOT), PYTHONDONTWRITEBYTECODE="1")
            result = subprocess.run(
                [sys.executable, str(TOOLS / "studio_journeys.py"), "--out", tmp, "--only", "j08",
                 "--palettes", "dark,light"],
                cwd=ROOT, env=env, capture_output=True, text=True, timeout=900,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
