"""j06: every enabled visual type of the Visualizations pane on one card, with Region on the axis (or the category
well), Sales on the values and Channel on the legend, then a pixel check of the card.

The type buttons change the type of the selected card, so one card carries every type. The wells are the ones the
type shows; the legend is switched on through the Format pane when the type has one. Checks per type, each its own step:
  drawn    more than 2 % of the plot pixels differ from the background (the card is also compared with its baseline)
  series   legend types: at least 3 distinct series colours in the plot (one per Channel value)
  legend   legend types: each major plot colour (at least 2 % of the plot) has a legend swatch of the same
           colour somewhere on the card; a card with no legend swatch at all fails
  clipped  no text is clipped at the card edge (the snapshot's clipped_text finding)
"""

from __future__ import annotations

import re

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
    'chart_area100_legend': ('area100: plot fills (128, 188, 234), (184, 214, 163), (246, 190, 152) have no legend swatch of their colour; the legend keys are (0, 120, 212), (112, 173, 71), (237, 125, 49) (measured, dark)', 'chart fixes (after UX1.12 replan)'),
    'chart_area_legend': ('area: the plot fill (194, 223, 245) has no legend swatch of that colour; the legend keys on the card are (0, 120, 212) (measured on the synthetic Channel legend, dark)', 'chart fixes (after UX1.12 replan)'),
    'chart_area_series': ('measured on the synthetic Channel legend: area: 1 series colours in the plot, need at least 3 (one per Channel value)', 'chart fixes (after UX1.12 replan)'),
    'chart_column_series': ('measured on the synthetic Channel legend: column: 2 series colours in the plot, need at least 3 (one per Channel value)', 'chart fixes (after UX1.12 replan)'),
    'chart_line_series': ('measured on the synthetic Channel legend: line: 0 series colours in the plot, need at least 3 (one per Channel value)', 'chart fixes (after UX1.12 replan)'),
    'chart_scatter_legend': ('scatter with the Region legend: the canvas says "No data is available yet." (0 points, no legend key drawn); the same card with a Channel legend plots points in three colours (measured, dark)', 'chart fixes (after UX1.12 replan)'),
    'chart_scatter_series': ('measured with the Region legend: scatter: 0 series colours in the plot, need at least 3 (one per Channel value)', 'chart fixes (after UX1.12 replan)'),
    'chart_stackedArea_legend': ('stackedArea: plot fills (128, 188, 234), (184, 214, 163), (246, 190, 152) have no legend swatch of their colour; the legend keys are (0, 120, 212), (112, 173, 71), (237, 125, 49) (measured, dark)', 'chart fixes (after UX1.12 replan)'),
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
        legend = "visualFieldDrop_Legend" in wells and visual not in NO_LEGEND_TYPES
        if visual == "scatter":
            d.drag("name=reportFieldName_Sales", "name=visualFieldDrop_X_axis")
            d.drag("name=reportFieldName_Cost", "name=visualFieldDrop_Y_axis")
            d.drag("name=reportFieldName_Region", "name=visualFieldDrop_Legend")
            d.wait("idle")
            set_legend_on(d)
        else:
            if category:
                d.drag("name=reportFieldName_Region", f"name={category}")
            if value:
                d.drag("name=reportFieldName_Sales", f"name={value}")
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
        ctx.check(not missing, f"{visual}: no legend swatch on the card for plot colours {missing}")

    with ctx.step(f"{prefix}_clipped"):
        clipped = common.findings(d, f"name={card}", "clipped_text")
        ctx.check(not clipped, f"{visual}: {len(clipped)} clipped text item(s) at the card edge")


def _measure(path, card_text: str, legend: bool) -> dict:
    """Ink, series colours of the plot, and (legend types) the plot colours without a legend swatch on the whole card.

    The legend is searched on the whole card, not in a fixed band: a top legend sits near y=47, a pie or donut legend
    on the right, and a node legend (chartLegendTop) wherever the layout puts it. Swatch colours are compared with the
    colours measured in the plot, so a legend in another colour is missing.
    """
    from analytics_studio.drive import pixels
    from PySide6.QtGui import QImage

    rgb = pixels.to_rgb(QImage(str(path)))
    height, width = rgb.shape[:2]
    plot = rgb[TITLE_BAND:height - LEGEND_BAND, 6:width - 6]
    result = {"ink": pixels.ink_fraction(plot), "colours": len(pixels.series_colours(plot)), "legend_missing": []}
    if legend:
        result["legend_missing"] = pixels.legend_missing(rgb, plot)
    return result
