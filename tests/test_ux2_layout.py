"""UX2.7: layout leftovers from the UX1 audit. One test per item; synthetic data only; runs offscreen."""

from __future__ import annotations

import os
import re
import sys
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
for extra in (ROOT, ROOT / "tools"):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

from studio_drive import DriveError, StudioDriver  # noqa: E402

from journeys import common  # noqa: E402
from journeys.synthetic import write_sales_csv  # noqa: E402


class LoadedAppTest(unittest.TestCase):
    """One real app window at 1280x800 with a synthetic sales table loaded (the driver `resize` command sets the size)."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory(prefix="ux2_layout_")
        out = Path(cls.tmp.name)
        cls.csv = out / "sales.csv"
        write_sales_csv(cls.csv)
        cls.driver = StudioDriver(palette="light", out=out)
        cls.driver.start()
        cls.driver.resize(1280, 800)
        common.open_csv(cls.driver, cls.csv)
        cls.driver.click("name=navigatorLoadButton")
        cls.driver.wait("idle")

    @classmethod
    def tearDownClass(cls) -> None:
        try:
            cls.driver.stop()
        except DriveError:
            pass
        cls.tmp.cleanup()

    def test_resize_changes_the_window_size(self) -> None:
        window = self.driver.snapshot(json=True)["tree"][0]
        self.assertEqual(window["geometry"][2:], [1280, 800])
        self.driver.resize(1300, 820)
        self.driver.wait("idle")
        self.assertEqual(self.driver.snapshot(json=True)["tree"][0]["geometry"][2:], [1300, 820])
        self.driver.resize(1280, 800)
        self.driver.wait("idle")

    def test_filters_pane_has_no_clipped_text_no_duplicate_combo_and_readable_contrast(self) -> None:
        text = self.driver.snapshot(scope="name=reportFiltersPane")["text"]
        self.assertNotIn("CLIPPED", text, text)
        combos = re.findall(r"ComboBox\w*#(\w+)", text)
        self.assertEqual(len(combos), len(set(combos)), f"a combo is listed twice: {combos}")
        self.assertIn("pageFilterFieldCombo", combos)
        self.assertIn("pageFilterOperatorCombo", combos)
        self.assertIn("pageFilterValueCombo", combos)
        self.assertEqual(text.count("FilterChevron"), len(combos), "every combo has one chevron, no platform up/down pair")
        for fragment in ('"Page filters"', "#pageFilterSecondConditionCheck", '"Add page filter"'):
            ratio = common.contrast_of(text, fragment)
            self.assertIsNotNone(ratio, fragment)
            self.assertGreaterEqual(ratio, 4.5, fragment)
        field = common.line_with(text, "#pageFilterFieldCombo")
        apply = common.line_with(text, "#applyFieldFilterButton")
        top = lambda line: int(re.search(r"@-?\d+,(-?\d+)", line).group(1))  # noqa: E731
        pane = common.line_with(self.driver.snapshot()["text"], "#reportFiltersPane")
        self.assertLess(top(apply) - top(field), 160, "the page-filter card is compact")
        self.assertIsNotNone(pane)


if __name__ == "__main__":
    unittest.main()
