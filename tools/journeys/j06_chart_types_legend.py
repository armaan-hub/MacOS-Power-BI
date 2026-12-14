"""j06: every enabled visual type of the Visualizations pane on one card, with Region on the axis (or the category
well), Sales on the values and Channel on the legend, then a pixel check of the card.

The type buttons change the type of the selected card, so one card carries every type. The wells are the ones the
type shows; the legend is switched on through the Format pane when the type has one. Checks per type, each its own step:
  drawn    more than 2 % of the plot pixels differ from the background (the card is also compared with its baseline)
  series   legend types: at least 3 distinct series colours in the plot (one per Channel value)
  legend   legend types: each series colour also appears in the legend strip
  clipped  no text is clipped at the card edge (the snapshot's clipped_text finding)
"""

from __future__ import annotations

import re

import numpy as np

from journeys import common
from journeys.synthetic import write_sales_csv

NAME = "j06"
CARD_PREFIXES = ("chartCard_", "tableCard_", "matrixCard_", "cardVisual_")
NO_LEGEND_TYPES = {"card", "table", "matrix", "gauge", "kpi", "scorecard", "funnel"}
PLOT_TYPES = {
    "column", "bar", "stackedColumn", "stackedBar", "column100", "bar100", "line", "area", "stackedArea", "area100",
    "ribbon", "lineClusteredColumn", "lineStackedColumn", "pie", "donut", "scatter", "funnel", "waterfall",
    "treemap",
}
TABLE_TYPES = {"table", "matrix", "card"}
CATEGORY_WELLS = ["visualFieldDrop_X_axis", "visualFieldDrop_Legend", "visualFieldDrop_Rows", "visualFieldDrop_Fields"]
VALUE_WELLS = ["visualFieldDrop_Y_axis", "visualFieldDrop_Values", "visualFieldDrop_Fields"]
SERIES_MIN = 3
TITLE_BAND = 40
LEGEND_BAND = 40
INK_MIN = 0.02
# step name -> (reason, fixed_by): the chart defects measured in the run (both palettes)
FAILING: dict[str, tuple[str, str]] = {
    'chart_area100_legend': ("measured on the synthetic Channel legend: area100: legend colours not in the legend (canvas strip): ['(184, 214, 163)', '(246, 190, 152)']", 'chart fixes (after UX1.12 replan)'),
    'chart_area_legend': ("measured on the synthetic Channel legend: area: legend colours not in the legend (node strip): ['(194, 223, 245)']", 'chart fixes (after UX1.12 replan)'),
    'chart_area_series': ('measured on the synthetic Channel legend: area: 1 series colours in the plot, need at least 3 (one per Channel value)', 'chart fixes (after UX1.12 replan)'),
    'chart_bar100_legend': ("measured on the synthetic Channel legend: bar100: legend colours not in the legend (canvas strip): ['(112, 173, 71)', '(237, 125, 49)', '(136, 187, 102)', '(244, 176, 130)']", 'chart fixes (after UX1.12 replan)'),
    'chart_bar_legend': ("measured on the synthetic Channel legend: bar: legend colours not in the legend (node strip): ['(164, 207, 239)', '(82, 163, 226)', '(111, 178, 231)']", 'chart fixes (after UX1.12 replan)'),
    'chart_column100_legend': ("measured on the synthetic Channel legend: column100: legend colours not in the legend (canvas strip): ['(112, 173, 71)', '(237, 125, 49)']", 'chart fixes (after UX1.12 replan)'),
    'chart_column_legend': ("measured on the synthetic Channel legend: column: legend colours not in the legend (node strip): ['(191, 221, 245)']", 'chart fixes (after UX1.12 replan)'),
    'chart_column_series': ('measured on the synthetic Channel legend: column: 2 series colours in the plot, need at least 3 (one per Channel value)', 'chart fixes (after UX1.12 replan)'),
    'chart_donut_legend': ("measured on the synthetic Channel legend: donut: legend colours not in the legend (canvas strip): ['(237, 125, 49)', '(128, 100, 162)']", 'chart fixes (after UX1.12 replan)'),
    'chart_line_series': ('measured on the synthetic Channel legend: line: 0 series colours in the plot, need at least 3 (one per Channel value)', 'chart fixes (after UX1.12 replan)'),
    'chart_pie_legend': ("measured on the synthetic Channel legend: pie: legend colours not in the legend (canvas strip): ['(237, 125, 49)', '(128, 100, 162)']", 'chart fixes (after UX1.12 replan)'),
    'chart_ribbon_legend': ("measured on the synthetic Channel legend: ribbon: legend colours not in the legend (canvas strip): ['(104, 169, 86)']", 'chart fixes (after UX1.12 replan)'),
    'chart_scatter_series': ('measured on the synthetic Channel legend: scatter: 0 series colours in the plot, need at least 3 (one per Channel value)', 'chart fixes (after UX1.12 replan)'),
    'chart_stackedArea_legend': ("measured on the synthetic Channel legend: stackedArea: legend colours not in the legend (canvas strip): ['(184, 214, 163)', '(246, 190, 152)']", 'chart fixes (after UX1.12 replan)'),
    'chart_stackedBar_legend': ("measured on the synthetic Channel legend: stackedBar: legend colours not in the legend (canvas strip): ['(112, 173, 71)', '(237, 125, 49)']", 'chart fixes (after UX1.12 replan)'),
    'chart_stackedColumn_legend': ("measured on the synthetic Channel legend: stackedColumn: legend colours not in the legend (canvas strip): ['(112, 173, 71)', '(237, 125, 49)']", 'chart fixes (after UX1.12 replan)'),
}
MEASURED: dict = {}


def enabled_types(text: str) -> list[str]:
    found: list[str] = []
    for line in text.splitlines():
        match = re.search(r"visualTypeButton_(\w+)", line)
        if match and " disabled" not in line and match.group(1) not in found:
            found.append(match.group(1))
    return found


def card_name(d) -> str | None:
    stack = list(d.snapshot(json=True)["tree"])
    while stack:
        node = stack.pop(0)
        name = node.get("objectName") or ""
        if name.startswith(CARD_PREFIXES) and node.get("visible", True):
            return name
        stack.extend(node.get("children", []) or [])
    return None


def rect_of(text: str, name: str) -> tuple[int, int, int, int] | None:
    line = common.line_with(text, f"#{name} ")
    match = re.search(r"@(-?\d+),(-?\d+) (\d+)x(\d+)", line or "")
    return tuple(int(v) for v in match.groups()) if match else None


def set_legend_on(d) -> None:
    common.click_named(d, "visualTab_format")
    if "visualPropertyToggle_show_legend" in common.text_of(d) and \
            "visualPropertyToggle_show_legend checked" not in common.text_of(d):
        d.key("space", on="name=visualPropertyToggle_show_legend")
        d.wait("idle")
    common.click_named(d, "visualTab_build")


def run(d, ctx) -> None:
    source = ctx.data / "sales.csv"
    write_sales_csv(source)
    common.open_csv(d, source)
    d.click("name=navigatorLoadButton")
    d.wait("idle", timeout=30)
    d.click("name=workspaceNavigationButton_Report")
    d.wait("idle")
    types = enabled_types(common.text_of(d))
    ctx.note(f"{len(types)} enabled visual types exercised; disabled buttons of the pane are not")
    ctx.note("the type buttons change the selected card, so one card carries every type")
    for visual in types:
        run_type(d, ctx, visual)


def run_type(d, ctx, visual: str) -> None:
    prefix = f"chart_{visual}"
    for check in ("drawn", "series", "legend", "clipped"):
        step = f"{prefix}_{check}"
        if step in FAILING:
            ctx.expect_fail(step, *FAILING[step])
    if visual not in PLOT_TYPES and visual not in TABLE_TYPES:
        with ctx.step(f"{prefix}_drawn"):
            d.click(f"name=visualTypeButton_{visual}")
            d.wait("idle")
            ctx.skip(f"{visual} is not a plot type with a Channel legend (map, gauge, KPI, slicer or text visual)")
        return

    with ctx.step(f"{prefix}_drawn"):
        d.click(f"name=visualTypeButton_{visual}")
        d.wait("idle")
        wells = set(re.findall(r"#(visualFieldDrop_\w+)", common.text_of(d)))
        category = next((w for w in CATEGORY_WELLS if w in wells), None)
        value = next((w for w in VALUE_WELLS if w in wells), None)
        if category:
            d.drag("name=reportFieldName_Region", f"name={category}")
        if value:
            d.drag("name=reportFieldName_Sales", f"name={value}")
        legend = "visualFieldDrop_Legend" in wells and visual not in NO_LEGEND_TYPES
        if legend:
            d.drag("name=reportFieldName_Channel", "name=visualFieldDrop_Legend")
            d.wait("idle")
            set_legend_on(d)
        card = card_name(d)
        ctx.check(card is not None, f"{visual}: no card on the page")
        path = ctx.capture(f"name={card}")
        MEASURED.clear()
        MEASURED.update(_measure(path, d.snapshot(scope=f"name={card}")["text"], legend))
        drawn = MEASURED["ink"]
        ctx.check(drawn > INK_MIN, f"{visual}: {drawn * 100:.2f} % of the plot has marks (need more than 2 %)")
        ctx.shot(f"name={card}")

    if visual in NO_LEGEND_TYPES or not legend:
        return

    with ctx.step(f"{prefix}_series"):
        colours = MEASURED["colours"]
        ctx.check(colours >= SERIES_MIN, f"{visual}: {colours} series colours in the plot, need at least "
                  f"{SERIES_MIN} (one per Channel value)")

    with ctx.step(f"{prefix}_legend"):
        missing = MEASURED["legend_missing"]
        ctx.check(not missing, f"{visual}: legend colours not in the legend ({MEASURED['legend_source']} strip): "
                  f"{missing}")

    with ctx.step(f"{prefix}_clipped"):
        clipped = common.findings(d, f"name={card}", "clipped_text")
        ctx.check(not clipped, f"{visual}: {len(clipped)} clipped text item(s) at the card edge")


def _measure(path, card_text: str, legend: bool) -> dict:
    from analytics_studio.drive import pixels
    from PySide6.QtGui import QImage

    from journeys.common import line_with

    rgb = pixels.to_rgb(QImage(str(path)))
    height, width = rgb.shape[:2]
    strip = None
    for name in ("chartLegendTop", "chartLegendBottom"):
        line = line_with(card_text, f"#{name} @")
        match = re.search(r"@(-?\d+),(-?\d+) (\d+)x(\d+)", line or "")
        if match:
            x, y, w, h = (int(v) for v in match.groups())
            origin_x, origin_y = rect_card(card_text)
            strip = (x - origin_x, y - origin_y, w, h)
    top_band = rgb[:TITLE_BAND]
    bottom_band = rgb[height - LEGEND_BAND:]
    plot = rgb[TITLE_BAND:height - LEGEND_BAND, 6:width - 6]
    colours = pixels.series_colours(plot)
    if strip is not None:
        sx, sy, sw, sh = strip
        legend_rgb = rgb[max(0, sy):sy + sh, max(0, sx):sx + sw]
        source = "node"
    else:
        legend_rgb = None
        source = "canvas"
    result = {"ink": pixels.ink_fraction(plot), "colours": len(colours), "legend_found": strip is not None,
              "legend_source": source, "legend_missing": []}
    if legend:
        if legend_rgb is None:
            legend_rgb = np.concatenate([top_band, bottom_band], axis=0)
        result["legend_missing"] = [str(c) for c in colours if not pixels.colour_present(legend_rgb, c)]
        result["legend_found"] = result["legend_found"] or bool(legend_rgb.size)
    return result


def rect_card(card_text: str) -> tuple[int, int]:
    line = common.line_with(card_text, "ChartCard_QMLTYPE") or common.line_with(card_text, "#chart")
    match = re.search(r"@(-?\d+),(-?\d+)", line or "")
    return (int(match.group(1)), int(match.group(2))) if match else (0, 0)
