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
        import analytics_studio.main as studio_main

        calls: list[str] = []
        real_application = studio_main.QApplication

        class RecordingApplication(real_application):
            def __init__(self, *args) -> None:
                calls.append("application")
                super().__init__(*args)

        def theme(app) -> None:
            calls.append("theme")
            self.assertIsInstance(app, real_application)

        def fonts() -> None:
            calls.append("fonts")

        with patch.object(studio_main, "QApplication", RecordingApplication), \
                patch.object(studio_main, "apply_app_theme", theme), \
                patch.object(studio_main, "install_bundled_fonts", fonts):
            app = studio_main.create_application(["Analytics Studio"])
            self.assertIsInstance(app, real_application)
        self.assertEqual(calls, ["application", "theme", "fonts"])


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
