"""UX5.6: chart looks (class L of docs/audits/ux5-chart-gaps.md): many categories, long labels, card resize.
Power BI rules are from docs, not measured. Expected values are plain Python on the synthetic rows written here."""

from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent))

import pytest

from ux56_harness import _list_property, long_labels_csv, many_categories_csv, open_studio


def _rects(card, name: str) -> list[dict]:
    return [dict(item) for item in _list_property(card, name)]


@pytest.mark.parametrize("csv_text", [many_categories_csv(600), long_labels_csv()], ids=["600 categories", "60 char labels"])
def test_bar_chart_bottom_value_ticks_stay_inside_the_card_and_never_overlap(csv_text) -> None:
    """A bar chart's value axis ticks (the last one sits on the plot's right end) are drawn fully inside the card and do not
    overlap each other, also after the card is made narrower. Power BI keeps axis labels inside the visual (from docs, not measured)."""
    first = csv_text.splitlines()[0].split(",")[0]
    with open_studio(csv_text) as studio:
        studio.add("bar", "UX56 bar", [("X-axis", first), ("Y-axis", "Sales")])
        card = studio.card("UX56 bar")
        for width in (420, 300, 240):
            studio.resize(card, width, 300)
            ticks = _rects(card, "lastDrawnTickRects")
            assert ticks, f"no tick at width {width}"
            assert all(t["left"] >= 0 and t["right"] <= t["canvas"] for t in ticks), (width, ticks)
            ordered = sorted(ticks, key=lambda t: t["left"])
            assert all(a["right"] <= b["left"] for a, b in zip(ordered, ordered[1:])), (width, ordered)


def test_line_chart_draws_a_marker_per_point_only_when_the_points_are_apart() -> None:
    """A line chart of 600 categories draws a plain line (no marker per point, they merged into a band); one of 4 keeps its 4 markers.
    Power BI draws a plain line for a crowded axis (from docs, not measured)."""
    with open_studio(many_categories_csv(600)) as studio:
        studio.add("line", "UX56 many", [("X-axis", "Product"), ("Y-axis", "Sales")])
        assert int(studio.card("UX56 many").property("lastLineMarkerCount")) == 0
    with open_studio(long_labels_csv()) as studio:
        studio.add("line", "UX56 few", [("X-axis", "Region"), ("Y-axis", "Sales")])
        assert int(studio.card("UX56 few").property("lastLineMarkerCount")) == 4  # plain Python: 4 rows in long_labels_csv


def test_pie_legend_names_are_cut_with_an_ellipsis_inside_the_card() -> None:
    """60+ character pie legend names end inside the card (the Qt build ignores fillText maxWidth, so they ran past the edge);
    the legend keeps one entry per slice. Power BI truncates long legend text with an ellipsis (from docs, not measured)."""
    with open_studio(long_labels_csv()) as studio:
        card = studio.add("pie", "UX56 pie", [("Legend", "Region"), ("Y-axis", "Sales")], size=(307, 231))
        rects = _rects(card, "lastPieLegendRects")
        assert len(rects) == 4  # plain Python: 4 rows in long_labels_csv
        assert all(r["right"] <= r["canvas"] for r in rects), rects
        assert all(r["text"].endswith("…") for r in rects), rects  # every name is longer than the room


def test_pie_of_600_slices_still_draws_its_colours() -> None:
    """With 600 slices the white slice edges covered the fills and the pie drew white; the pie now keeps colour in its disc."""
    from tools.ui_charts import _grab_item

    with open_studio(many_categories_csv(600)) as studio:
        card = studio.add("pie", "UX56 pie600", [("Legend", "Product"), ("Y-axis", "Sales")], size=(307, 231))
        studio.settle(0.4)
        image = _grab_item(card, studio.window.grabWindow(), studio.window.devicePixelRatio())
        width, height = image.width(), image.height()
        coloured = total = 0
        for y in range(int(height * 0.25), int(height * 0.9)):
            for x in range(int(width * 0.05), int(width * 0.5)):  # the left half holds the pie, the legend is on the right
                pixel = image.pixelColor(x, y)
                total += 1
                if max(pixel.red(), pixel.green(), pixel.blue()) - min(pixel.red(), pixel.green(), pixel.blue()) > 40:
                    coloured += 1
        assert coloured / total > 0.2, coloured / total  # a disc of colour fills about 40 % of this window; a white pie about 0 %
