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
        for width in (420, 300, 240):
            card = studio.resize("UX56 bar", width, 300)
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


def _labels_overlap_or_leave(card) -> list[str]:
    """Problems of the category labels a card reports (lastCategoryLabels: text, centre x, width): a label outside the canvas, or two
    labels closer than 4 px."""
    labels = sorted((dict(item) for item in _list_property(card, "lastCategoryLabels")), key=lambda item: item["x"])
    canvas = float(card.property("width"))
    problems = [f"{l['text']} outside" for l in labels if l["x"] - l["w"] / 2 < -0.5 or l["x"] + l["w"] / 2 > canvas + 0.5]
    problems += [f"{a['text']} / {b['text']} overlap" for a, b in zip(labels, labels[1:]) if a["x"] + a["w"] / 2 + 4 > b["x"] - b["w"] / 2]
    return problems


@pytest.mark.parametrize("v_type", ["column", "line", "area", "stackedColumn"])
@pytest.mark.parametrize("csv_text,cat", [(many_categories_csv(600), "Product"), (long_labels_csv(), "Region")], ids=["600 categories", "60 char labels"])
def test_category_axis_labels_do_not_overlap_and_stay_in_the_card_after_a_resize(v_type, csv_text, cat) -> None:
    """The bottom category labels of column, line, area and stacked column charts: none overlaps another and none leaves the card, at
    three card widths, for 600 categories and 60+ character names. Power BI thins or truncates crowded labels (from docs, not measured)."""
    with open_studio(csv_text) as studio:
        studio.add(v_type, "UX56 labels", [("X-axis", cat), ("Y-axis", "Sales")], size=(420, 300))
        for width in (420, 260, 180):
            card = studio.resize("UX56 labels", width, 300)
            shown = list(_list_property(card, "lastDrawnAxisLabels"))
            assert shown, (v_type, width)
            assert not _labels_overlap_or_leave(card), (v_type, width, _labels_overlap_or_leave(card))


def test_line_chart_with_four_long_names_shows_all_four_cut_names() -> None:
    """A line chart of four 60+ character names labels every point with a cut name, like the column chart (it showed 2 of 4)."""
    with open_studio(long_labels_csv()) as studio:
        studio.add("line", "UX56 line", [("X-axis", "Region"), ("Y-axis", "Sales")], size=(420, 300))
        assert len(list(_list_property(studio.card("UX56 line"), "lastDrawnAxisLabels"))) == 4  # plain Python: 4 rows in long_labels_csv


GEO_CSV = "City,Lat,Lon,Sales\nBerlin,52.5,13.4,10\nParis,48.9,2.35,20\n"


def test_map_with_a_location_only_says_it_could_not_place_the_locations(tmp_path) -> None:
    """CG-011: a map with a Location and no Latitude / Longitude says why it is empty (Power BI looks the names up over the network
    and says when it cannot; from docs, not measured). It drew nothing and no message."""
    from test_ux2_chart_axis_wells import _controller

    controller = _controller(tmp_path, GEO_CSV)
    controller.add_visual("map", "CG011", 40, 40, 360, 240)
    controller.add_field_to_well("Location", "City")
    assert "Could not place the locations" in controller.visualErrorMessage("CG011")
    controller.add_field_to_well("Latitude", "Lat")
    controller.add_field_to_well("Longitude", "Lon")
    assert controller.visualErrorMessage("CG011") == ""
    assert len(controller.visualMapData("CG011")) == 2  # plain Python: 2 rows with coordinates in GEO_CSV


@pytest.mark.parametrize("well", ["Legend", "Column legend"])
def test_a_legend_field_turns_the_legend_on_and_removing_it_turns_it_off(tmp_path, well) -> None:
    """CG-014: a Legend field (and a combo chart's Column legend field) shows the legend by default, like Power BI (from docs, not
    measured); the Column legend field of lineClusteredColumn / lineStackedColumn left it off. The user's own toggle still wins."""
    from test_ux2_chart_axis_wells import _controller

    v_type = "column" if well == "Legend" else "lineClusteredColumn"
    controller = _controller(tmp_path, "Region,Channel,Sales,Cost\nEast,Online,1,1\nEast,Store,2,1\nWest,Online,3,1\n")
    controller.add_visual(v_type, "CG014", 40, 40, 360, 240)
    controller.add_field_to_well("X-axis", "Region")
    controller.add_field_to_well("Column Y-axis" if well == "Column legend" else "Y-axis", "Sales")
    visual = next(v for v in controller.activeVisualObjects if v["title"] == "CG014")
    assert not visual["show_legend"]
    controller.add_field_to_well(well, "Channel")
    visual = next(v for v in controller.activeVisualObjects if v["title"] == "CG014")
    assert visual["show_legend"]
    controller.remove_field_from_well(well, controller._active_page()["visuals"][0]["fields"][well][0])
    visual = next(v for v in controller.activeVisualObjects if v["title"] == "CG014")
    assert not visual["show_legend"]


@pytest.mark.parametrize("v_type,binds", [("table", [("Fields", "Region"), ("Fields", "Sales")]), ("matrix", [("Rows", "Region"), ("Values", "Sales")])])
def test_table_and_matrix_cut_text_carries_its_full_text_for_the_hover_tooltip(v_type, binds) -> None:
    """A 60+ character value cut with an ellipsis in a table or matrix cell shows its full text in a tooltip on hover (the cells had none:
    the full name could not be read). Power BI shows the full text of a truncated cell (from docs, not measured)."""
    from ux56_harness import _items

    with open_studio(long_labels_csv()) as studio:
        card = studio.add(v_type, "UX56 cells", binds, size=(307, 231))
        cut = [item for item in _items(card) if item.property("truncated") is True]
        assert cut, "no cell text is cut at this card width"
        assert all(item.property("tooltipText") == item.property("text") and item.property("text") for item in cut)
        assert any("region of the synthetic territory" in str(item.property("tooltipText")) for item in cut)  # the long names, not only headers


def test_shape_map_without_a_boundary_file_paints_its_message_inside_the_card() -> None:
    """CG-017: the card was blank: the report's drawn-shape item matched every type starting with "shape" (so "shapeMap" too) and covered the chart
    with an empty glyph. A drawn shape is only "shape" or "shape:<name>". Expected: the shape item is hidden for a shape map, the card carries
    the controller's own sentence, and the card shows ink (the message text) in its middle (from docs, not measured: Power BI asks for a map)."""
    from tools.ui_charts import _grab_item

    with open_studio("Region,Sales\nNorth,10\nSouth,20\n") as studio:
        card = studio.add("shapeMap", "UX56 shapemap", [("Location", "Region"), ("Values", "Sales")], size=(420, 300))
        studio.settle(0.6)
        assert card.property("emptyMessage") == "Choose a local GeoJSON or TopoJSON boundary file."
        shape_item = next(c for c in card.parentItem().childItems() if str(c.objectName()).startswith("reportShape_"))
        assert shape_item.property("visible") is False
        image = _grab_item(card, studio.window.grabWindow(), studio.window.devicePixelRatio())
        width, height = image.width(), image.height()
        dark = 0
        for y in range(int(height * 0.35), int(height * 0.65)):  # the centred message sits in the middle band
            for x in range(int(width * 0.1), int(width * 0.9)):
                if image.pixelColor(x, y).red() < 200:
                    dark += 1
        assert dark > 100, dark  # the message text (an empty card has 0 dark pixels there)


def _coloured_pixels(image) -> int:
    count = 0
    for y in range(image.height()):
        for x in range(image.width()):
            pixel = image.pixelColor(x, y)
            if max(pixel.red(), pixel.green(), pixel.blue()) - min(pixel.red(), pixel.green(), pixel.blue()) > 40:
                count += 1
    return count


def test_funnel_of_600_categories_draws_its_tiers_and_a_short_funnel_keeps_its_labels() -> None:
    """funnel_S07: 600 tiers drew a white card (each 5 px tier was hidden by the white edge of the next, 0.4 px below it). Dense tiers now touch
    and carry no white edge, and only every k-th tier is labelled; a funnel with room (30 tiers in 300 px) still draws one label per tier. Counts are plain Python."""
    from tools.ui_charts import _grab_item

    with open_studio(many_categories_csv(600)) as studio:
        card = studio.add("funnel", "UX56 funnel600", [("X-axis", "Product"), ("Y-axis", "Sales")], size=(420, 300))
        studio.settle(0.4)
        image = _grab_item(card, studio.window.grabWindow(), studio.window.devicePixelRatio())
        area = image.width() * image.height()
        coloured = _coloured_pixels(image)
        assert coloured > area * 0.05, (coloured, area)  # before the fix: 0 coloured pixels
        labels = _list_property(card, "lastDrawnFunnelLabels")
        assert 1 <= len(labels) <= 25, len(labels)  # one label per 12 px at most: the card is under 300 px, so under 25 labels
    with open_studio(many_categories_csv(30)) as studio:
        card = studio.add("funnel", "UX56 funnel30", [("X-axis", "Product"), ("Y-axis", "Sales")], size=(420, 500))
        assert len(_list_property(card, "lastDrawnFunnelLabels")) == 30  # 30 rows in many_categories_csv(30)
