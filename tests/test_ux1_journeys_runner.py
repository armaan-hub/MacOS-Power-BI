"""UX1.5: the journey runner's rules, without starting the app: the pixel diff (identical, one square, size change), the
expect-fail rule (XFAIL when a marked step fails, XPASS when it passes), --accept with --gate refused, and the baseline
size cap. The full journeys run in the gate, not here.
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

import numpy as np  # noqa: E402

from analytics_studio.drive import pixels  # noqa: E402
import studio_journeys  # noqa: E402

BASELINES = ROOT / "tests" / "journey_baselines"
BASELINE_TOTAL_CAP = 4 * 1024 * 1024
BASELINE_WIDTH_CAP = 480


class _FakeRunner:
    def __init__(self, out: Path) -> None:
        self.out = out
        self.accept = False
        self.baselines_written: list = []
        self.controller_calls: list = []

    def log(self, text: str) -> None:
        pass


class PixelDiffTest(unittest.TestCase):
    def test_identical_images_differ_by_zero(self) -> None:
        image = np.full((60, 80, 3), 200, dtype=np.uint8)
        self.assertEqual(pixels.diff_fraction(image, image.copy()), 0.0)

    def test_one_red_square_gives_its_exact_share(self) -> None:
        old = np.full((100, 100, 3), 255, dtype=np.uint8)
        new = old.copy()
        new[10:20, 10:20] = (255, 0, 0)
        self.assertEqual(pixels.diff_fraction(old, new), 100 / 10000)

    def test_small_channel_noise_below_threshold_is_not_a_difference(self) -> None:
        old = np.full((10, 10, 3), 100, dtype=np.uint8)
        new = old.copy()
        new[0, 0] = (100 + pixels.DIFF_CHANNEL_THRESHOLD, 100, 100)
        self.assertEqual(pixels.diff_fraction(old, new), 0.0)

    def test_size_change_is_a_full_difference(self) -> None:
        old = np.zeros((10, 10, 3), dtype=np.uint8)
        new = np.zeros((10, 12, 3), dtype=np.uint8)
        self.assertEqual(pixels.diff_fraction(old, new), 1.0)
        self.assertFalse(studio_journeys.pixel_verdict(1.0, size_same=False))

    def test_verdict_threshold_is_half_a_percent(self) -> None:
        self.assertTrue(studio_journeys.pixel_verdict(0.005, size_same=True))
        self.assertFalse(studio_journeys.pixel_verdict(0.0051, size_same=True))

    def test_overlay_paints_changed_pixels_red_on_grey(self) -> None:
        old = np.zeros((4, 4, 3), dtype=np.uint8)
        new = old.copy()
        new[1, 1] = (255, 255, 255)
        mask = pixels.diff_mask(old, new)
        overlay = pixels.diff_overlay(new, mask)
        self.assertEqual(tuple(overlay[1, 1]), (255, 0, 0))
        self.assertEqual(overlay[0, 0, 0], overlay[0, 0, 1])


class ExpectFailRuleTest(unittest.TestCase):
    def test_status_table(self) -> None:
        self.assertEqual(studio_journeys.step_status(marked=False, passed=True), "PASS")
        self.assertEqual(studio_journeys.step_status(marked=False, passed=False), "FAIL")
        self.assertEqual(studio_journeys.step_status(marked=True, passed=False), "XFAIL")
        self.assertEqual(studio_journeys.step_status(marked=True, passed=True), "XPASS")

    def test_passing_marked_step_is_an_xpass_with_the_fix_text(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ctx = studio_journeys.Ctx(_FakeRunner(Path(tmp)), "jt", "dark", driver=None, data=Path(tmp))
            ctx.expect_fail("navigator_three_ticked", "first tick fails", fixed_by="UX1.9")
            with ctx.step("navigator_three_ticked"):
                pass
            row = ctx.results[-1]
            self.assertEqual(row["status"], "XPASS")
            self.assertEqual(row["detail"], "remove the expect_fail mark of navigator_three_ticked (fixed by UX1.9)")

    def test_failing_marked_step_is_an_xfail_and_keeps_the_reason(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ctx = studio_journeys.Ctx(_FakeRunner(Path(tmp)), "jt", "dark", driver=None, data=Path(tmp))
            ctx.expect_fail("bad", "known defect", fixed_by="UX1.10")
            with ctx.step("bad"):
                raise AssertionError("still broken")
            row = ctx.results[-1]
            self.assertEqual(row["status"], "XFAIL")
            self.assertIn("known defect", row["detail"])
            self.assertIn("UX1.10", row["detail"])

    def test_mark_applies_only_to_listed_palettes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ctx = studio_journeys.Ctx(_FakeRunner(Path(tmp)), "jt", "light", driver=None, data=Path(tmp))
            ctx.expect_fail("contrast", "dark only", fixed_by="UX1.8", palettes=("dark",))
            with ctx.step("contrast"):
                pass
            self.assertEqual(ctx.results[-1]["status"], "PASS")

    def test_skip_is_a_note_not_a_pass(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ctx = studio_journeys.Ctx(_FakeRunner(Path(tmp)), "jt", "dark", driver=None, data=Path(tmp))
            with ctx.step("needs_input"):
                ctx.skip("the dialog needs a value")
            self.assertEqual(ctx.results[-1]["status"], "NOTE")

    def test_step_names_are_unique_within_a_journey(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ctx = studio_journeys.Ctx(_FakeRunner(Path(tmp)), "jt", "dark", driver=None, data=Path(tmp))
            with ctx.step("same"):
                pass
            with self.assertRaises(ValueError):
                with ctx.step("same"):
                    pass


class RunnerArgumentsTest(unittest.TestCase):
    def test_accept_with_gate_is_refused_before_any_app_starts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(studio_journeys.main(["--accept", "--gate", "--out", tmp]), 2)

    def test_run_folder_inside_the_repository_is_refused(self) -> None:
        self.assertEqual(studio_journeys.main(["--out", str(ROOT / "journeys_out")]), 2)

    def test_gate_plan_is_dark_for_all_and_light_for_six(self) -> None:
        args = studio_journeys.parse_args(["--gate", "--out", "x"])
        jobs = studio_journeys.plan(args)
        light = sorted({journey.split("_")[0] for journey, palette in jobs if palette == "light"})
        # UX4.4: j02, j06, j07 added to the light gate (a gate-coverage choice, not a Power BI answer)
        self.assertEqual(light, ["j01", "j02", "j04", "j05", "j06", "j07"])
        self.assertEqual(len([job for job in jobs if job[1] == "dark"]), len(studio_journeys.JOURNEYS))


BLUE = (0, 120, 212)
ORANGE = (237, 125, 49)
GREEN = (112, 173, 71)
WHITE = (255, 255, 255)
GREY = (200, 200, 200)
TINT_OF_BLUE = (128, 188, 234)


def _card(*blocks) -> np.ndarray:
    """A white 160 x 120 card with solid blocks (x, y, w, h, colour) painted on it."""
    card = np.full((120, 160, 3), 255, dtype=np.uint8)
    for x, y, w, h, colour in blocks:
        card[y:y + h, x:x + w] = colour
    return card


def _key(x: int, y: int, colour) -> list:
    """A legend key: a 9 x 9 swatch with its series name (a grey text block) to the right."""
    return [(x, y, 9, 9, colour), (x + 12, y + 1, 4, 8, GREY)]


class LegendCheckTest(unittest.TestCase):
    """The legend rule of j06 on synthetic cards: a plot colour needs a legend swatch of the same colour."""

    def test_bars_with_a_legend_swatch_of_the_same_colour_pass(self) -> None:
        card = _card((20, 40, 120, 70, BLUE), *_key(100, 10, BLUE))
        plot = card[40:80, 6:154]
        self.assertEqual(pixels.legend_missing(card, plot), [])

    def test_a_legend_swatch_in_another_colour_fails(self) -> None:
        card = _card((20, 40, 120, 70, BLUE), *_key(100, 10, ORANGE))
        plot = card[40:80, 6:154]
        self.assertEqual(pixels.legend_missing(card, plot), [str(BLUE)])

    def test_a_card_without_a_legend_fails(self) -> None:
        card = _card((20, 40, 120, 70, BLUE))
        plot = card[40:80, 6:154]
        self.assertEqual(pixels.legend_missing(card, plot), [str(BLUE)])

    def test_a_thin_line_needs_some_legend_swatch_on_the_card(self) -> None:
        line = _card((20, 60, 120, 2, BLUE))
        self.assertEqual(pixels.legend_missing(line, line), ["no legend swatch on the card"])
        with_key = _card((20, 60, 120, 2, BLUE), *_key(100, 10, BLUE))
        self.assertEqual(pixels.legend_missing(with_key, with_key), [])

    def test_a_large_block_is_not_a_legend_swatch(self) -> None:
        card = _card((20, 40, 120, 70, BLUE))
        self.assertFalse(pixels.has_swatch(card, BLUE))

    def test_a_tiny_bar_segment_without_a_series_name_is_not_a_swatch(self) -> None:
        card = _card((20, 40, 120, 70, BLUE), (60, 20, 8, 8, BLUE))
        plot = card[40:80, 6:154]
        self.assertFalse(pixels.has_swatch(card, BLUE))
        self.assertEqual(pixels.legend_missing(card, plot), [str(BLUE)])

    def test_a_tinted_area_fill_with_a_legend_of_the_same_hue_passes(self) -> None:
        card = _card((20, 40, 120, 70, TINT_OF_BLUE), *_key(100, 10, BLUE))
        plot = card[40:80, 6:154]
        self.assertTrue(pixels.is_tint_of(TINT_OF_BLUE, BLUE))
        self.assertEqual(pixels.legend_missing(card, plot), [])

    def test_a_tinted_fill_whose_legend_key_is_another_hue_fails(self) -> None:
        card = _card((20, 40, 120, 70, TINT_OF_BLUE), *_key(100, 10, ORANGE))
        plot = card[40:80, 6:154]
        self.assertEqual(pixels.legend_missing(card, plot), [str(TINT_OF_BLUE)])

    def test_a_tint_of_another_hue_is_not_a_tint_of_blue(self) -> None:
        self.assertFalse(pixels.is_tint_of((184, 214, 163), BLUE))
        self.assertFalse(pixels.is_tint_of(TINT_OF_BLUE, GREEN))
        self.assertFalse(pixels.is_tint_of((0, 120, 212), BLUE))

    def test_a_24_percent_tint_of_the_key_colour_is_accepted(self) -> None:
        self.assertTrue(pixels.is_tint_of((194, 223, 245), BLUE))

    def test_a_10_percent_tint_of_the_key_colour_is_rejected(self) -> None:
        self.assertFalse(pixels.is_tint_of((229, 241, 251), BLUE))

    def test_a_50_percent_tint_of_a_different_hue_is_rejected(self) -> None:
        self.assertFalse(pixels.is_tint_of((246, 190, 152), BLUE))


class BaselineSizeTest(unittest.TestCase):
    def test_baselines_are_downscaled_and_under_the_cap(self) -> None:
        if not BASELINES.exists():
            self.skipTest("no baselines written yet (run --accept)")
        from PySide6.QtGui import QImage

        files = sorted(p for p in BASELINES.rglob("*.png") if not p.name.startswith("._"))  # macOS metadata (OI-801)
        self.assertTrue(files, "the baseline folder exists but holds no PNG")
        total = sum(path.stat().st_size for path in files)
        self.assertLess(total, BASELINE_TOTAL_CAP, f"baselines total {total} bytes")
        for path in files:
            self.assertLessEqual(QImage(str(path)).width(), BASELINE_WIDTH_CAP, path.name)


if __name__ == "__main__":
    unittest.main()
