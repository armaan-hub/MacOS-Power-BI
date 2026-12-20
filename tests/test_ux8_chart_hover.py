"""UX8.2 round 2 (S1, S2): the real Analytics Studio, offscreen: a hover over a bar of a real column chart and the bar rectangles.

What the app does on a hover over a chart (ChartCard.qml has no tooltip or bar highlight; Main.qml `updateHoveredVisual`): the
visual under the mouse shows the visual header (one header bar: the hovered visual wins, else the selected one). So the visible
response read here is where the header bar is drawn: over the table (the selected visual) before the hover, over the chart while
the mouse is on one of its bars, and back over the table when the mouse moves off the chart. A hover that does nothing fails.
Bar rectangles come from the chart's own paint (the snapshot reports ChartCard.qml plotRect / barRects), data is synthetic.
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
for extra in (ROOT, ROOT / "tools"):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

CARD, CANVAS = "chartCard_Column chart", "chartCanvas_Column chart"


class RealAppChartHoverTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from daily import data
        from daily.ui import add_visual, load_file
        from journeys import common
        from studio_drive import StudioDriver

        cls.common = common
        cls.tmp = tempfile.TemporaryDirectory(prefix="ux82_hover_")
        out = Path(cls.tmp.name)
        path = out / "orders.csv"
        rows = data.write_orders_csv(path, 200)
        cls.sums = data.sum_by(rows, "Region", "Amount")
        cls.regions = sorted(cls.sums, key=lambda region: (-cls.sums[region], region))  # bars run largest first
        cls.driver = StudioDriver(palette="light", out=out)
        cls.driver.start()
        cls.driver.resize(1280, 800)
        load_file(cls.driver, path)
        add_visual(cls.driver, "column", {"Y_axis": "Amount", "X_axis": "Region"}, "orders")
        add_visual(cls.driver, "table", {"Fields": "Region"}, "orders", new=True)  # the table is now the selected visual
        cls.driver.drag("name=reportFieldName_Amount", "name=visualFieldDrop_Fields")
        cls.driver.wait("idle")

    @classmethod
    def tearDownClass(cls) -> None:
        from studio_drive import DriveError

        try:
            cls.driver.stop()
        except DriveError:
            pass
        cls.tmp.cleanup()

    # ----------------------------------------------------------------------------------------------- helpers
    def text(self) -> str:
        return self.common.text_of(self.driver)

    def geometry(self):
        from daily.ui import chart_geometry, rect_in

        text = self.text()
        plot, bars = chart_geometry(text, "Column chart")
        return text, plot, bars, rect_in(text, CARD), rect_in(text, CANVAS)

    def away_point(self, text: str, card) -> tuple[int, int]:
        """A spot of the report page under every visual (not on the chart)."""
        import re

        from daily.ui import rect_in

        body = rect_in(text, "reportPageBody")
        low = max(rect_in(text, name)[1] + rect_in(text, name)[3] for name in re.findall(r"#(reportVisual_\S+)", text))
        point = (card[0] + card[2] // 2, min(low + 12, body[1] + body[3] - 4))
        self.assertLess(point[1], body[1] + body[3], "no free spot under the visuals on the report page")
        return point

    def hover(self, point, canvas, move=None) -> str:
        (move or self.driver.hover)(f"name={CANVAS}", offset=(point[0] - canvas[0], point[1] - canvas[1]))
        self.driver.wait("idle")
        return self.text()

    def header_follows_the_hover(self, bar_rect, hover=None) -> tuple[bool, bool, bool]:
        """(header over the table before, over the chart while on the bar, over the chart after moving away)."""
        from daily.ui import centre, header_over

        text, _plot, _bars, card, canvas = self.geometry()
        away = self.away_point(text, card)
        before = header_over(self.hover(away, canvas, hover), card)  # mouse off the chart: the selected table's header
        on_bar = header_over(self.hover(centre(bar_rect), canvas, hover), card)
        after = header_over(self.hover(away, canvas, hover), card)
        return before, on_bar, after

    # ----------------------------------------------------------------------------------------------- tests
    def test_hover_on_a_bar_brings_the_header_onto_the_chart_and_away_takes_it_off(self) -> None:
        _text, _plot, bars, _card, _canvas = self.geometry()
        for region in self.regions:
            before, on_bar, after = self.header_follows_the_hover(bars[region])
            self.assertFalse(before, "the visual header is over the chart while the mouse is off it")
            self.assertTrue(on_bar, f"hovering the {region} bar did not bring the visual header onto the chart")
            self.assertFalse(after, "the visual header stayed over the chart after the mouse moved away")

    def test_a_hover_that_does_nothing_fails_the_check(self) -> None:
        text, _plot, bars, card, canvas = self.geometry()
        self.hover(self.away_point(text, card), canvas)  # a real move off the chart first: the mouse is where an earlier test left it
        before, on_bar, after = self.header_follows_the_hover(bars[self.regions[0]], hover=lambda locator, offset: None)
        self.assertFalse(on_bar, "a hover that moved no mouse still brought the header onto the chart")
        self.assertEqual((before, on_bar, after), (False, False, False))

    def test_a_hover_never_filters_the_table_and_never_selects_a_bar(self) -> None:
        from journeys import common  # noqa: F401
        from daily.j_report import table_texts

        _text, _plot, bars, _card, canvas = self.geometry()
        from daily.ui import centre

        for region in self.regions:
            self.hover(centre(bars[region]), canvas)
            texts = table_texts(self.driver)
            self.assertTrue(all(name in texts for name in self.regions), f"a hover over the {region} bar filtered the table: {texts[:12]}")

    def test_the_reported_bar_rectangle_contains_the_point_that_is_clicked_and_the_click_selects_that_bar(self) -> None:
        from daily.j_report import table_texts
        from daily.ui import centre, contains

        text, plot, bars, card, _canvas = self.geometry()
        self.assertEqual(sorted(bars), sorted(self.regions))
        self.assertEqual(list(bars), self.regions, "the bars are not reported in the order they are drawn (largest first)")
        for region in self.regions:
            rect = bars[region]
            point = centre(rect)
            self.assertTrue(contains(rect, point), f"{region}: bar rectangle {rect} does not contain {point}")
            self.assertTrue(contains(plot, point), f"{region}: bar centre {point} is outside the plot {plot}")
            self.driver.click(f"name={CARD}", offset=(point[0] - card[0], point[1] - card[1]))
            self.driver.wait("idle")
            texts = table_texts(self.driver)
            self.assertEqual([name for name in self.regions if name in texts], [region], f"clicking the {region} bar at {point}: table shows {texts[:12]}")
            self.assertTrue(str(self.sums[region]) in texts or f"{self.sums[region]:,}" in texts, texts[:12])
            self.driver.click(f"name={CARD}", offset=(point[0] - card[0], point[1] - card[1]))  # the same bar again clears it
            self.driver.wait("idle")
        # the paint drew the rectangles: the bar heights follow the sums (the largest sum is the tallest bar)
        heights = [bars[region][3] for region in self.regions]
        self.assertEqual(heights, sorted(heights, reverse=True), f"bar heights {heights} do not follow the sums {[self.sums[r] for r in self.regions]}")


if __name__ == "__main__":
    unittest.main()
