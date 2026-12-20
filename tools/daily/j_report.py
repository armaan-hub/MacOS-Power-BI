"""D31-D43: report visuals, slicers, filters, formatting, analytics lines and the .npa round trip."""

from __future__ import annotations

import re

from daily import data
from daily.core import journey
from daily.j_clean import not_probed
from daily.ui import add_visual, card_texts, goto, load_file, parse_number
from journeys import common

CHART_GAP = "the chart is a canvas (QQuickCanvasItem): its bar values, slice sizes and data labels are not exposed to the driver"


def table_texts(d) -> list[str]:
    """Every QQuickText inside the table visual card, in snapshot order."""
    lines = common.text_of(d).splitlines()
    out: list[str] = []
    for i, line in enumerate(lines):
        if "#tableCard_" in line:
            indent = len(line) - len(line.lstrip())
            for follow in lines[i + 1:]:
                if len(follow) - len(follow.lstrip()) <= indent:
                    break
                m = re.search(r'QQuickText[^"]*"([^"]*)" @', follow)
                if m:
                    out.append(m.group(1))
            break
    return out


def _chart(ctx, label: str):
    with ctx.step(label):
        ctx.gap(CHART_GAP)


@journey("D31", "Column chart Region x Sum Amount: values = sums", "report")
def d31(d, ctx):
    _chart(ctx, "bars_equal_sums")


@journey("D32", "Line chart on a Date axis: points by month", "report")
def d32(d, ctx):
    _chart(ctx, "points_by_month")


@journey("D33", "Pie with Legend and Values: slice values = sums", "report")
def d33(d, ctx):
    _chart(ctx, "slice_values")


@journey("D34", "Table visual Region, Product, Sum Amount: grouped rows and total", "report")
def d34(d, ctx):
    path = ctx.data / "orders.csv"
    rows = data.write_orders_csv(path, 200)
    with ctx.step("build_table"):
        load_file(d, path)
        add_visual(d, "table", {"Fields": "Region"}, "orders")
        for field in ("Product", "Amount"):
            d.drag(f"name=reportFieldName_{field}", "name=visualFieldDrop_Fields")
            d.wait("idle")
        ctx.shot()
    with ctx.step("grouped_rows"):
        texts = table_texts(d)
        sums: dict[tuple[str, str], int] = {}
        for r in rows:
            key = (r[2], r[3])
            sums[key] = sums.get(key, 0) + int(r[6])
        ctx.check(texts != [], "the table visual exposes no text to the driver (cells are not readable)")
        missing = [(k, v) for k, v in sorted(sums.items())
                   if not (k[0] in texts and k[1] in texts and (f"{v:,}" in texts or str(v) in texts))]
        ctx.check(not missing, f"{len(missing)} of {len(sums)} (Region, Product) sums not in the table text, e.g. {missing[:2]}; read {texts[:10]}")
    with ctx.step("total_row"):
        total = sum(int(r[6]) for r in rows)
        texts = table_texts(d)
        ctx.check(f"{total:,}" in texts or str(total) in texts, f"total {total} not shown in the table text {texts[-6:]}")


@journey("D35", "Matrix Rows Region, Columns Year, Values Sum: cells and totals", "report")
def d35(d, ctx):
    with ctx.step("matrix"):
        not_probed(ctx, "the matrix visual's cell text and the Year column well (date hierarchy) were not probed")


@journey("D36", "Slicer Dropdown on Region filters a column chart and a card", "report")
def d36(d, ctx):
    with ctx.step("slicer_filters_card"):
        not_probed(ctx, "the slicer Dropdown style and the choice of a Region item (slicerDropdown_/slicerItem_) were not probed")


@journey("D37", "Click a bar: the table visual is filtered to that Region", "report")
def d37(d, ctx):
    with ctx.step("click_bar"):
        ctx.gap("a bar inside the chart canvas has no item to click: the canvas exposes no per-bar objects")


@journey("D38", "Filters pane visual-level filter Amount > 100: chart total", "report")
def d38(d, ctx):
    with ctx.step("visual_filter"):
        ctx.gap("the chart total is drawn on a canvas and not readable; the visual-level filter flow was not probed either")


@journey("D39", "Format pane: title text, data labels on; saved", "report")
def d39(d, ctx):
    with ctx.step("format_title"):
        not_probed(ctx, "the Format pane's title text box and data-labels toggle objectNames for a chart were not probed")


@journey("D40", "Conditional formatting background colour on a table column", "report")
def d40(d, ctx):
    with ctx.step("conditional_format"):
        not_probed(ctx, "the conditional formatting dialog (UX4.7) was not probed")


@journey("D41", "Drill down on a Date axis Year -> Quarter: four bars with plain sums", "report")
def d41(d, ctx):
    _chart(ctx, "quarter_bars")


@journey("D42", "Analytics Average line on a column chart: line value = plain mean", "report")
def d42(d, ctx):
    with ctx.step("average_line"):
        not_probed(ctx, "the Analytics pane's Average line value text (analyticsLineResult_) for a column chart was not probed")


@journey("D43", "Save as .npa, close, reopen: visuals, tables and card value the same", "files")
def d43(d, ctx):
    path = ctx.data / "orders.csv"
    rows = data.write_orders_csv(path, 200)
    project = ctx.out / f"D43_saved_{ctx.palette}.npa"
    want = sum(int(v) for v in data.col(rows, "Amount"))
    with ctx.step("card_built"):
        load_file(d, path)
        add_visual(d, "card", {"Fields": "Amount"}, "orders")
        got = [parse_number(t) for t in card_texts(d)]
        ctx.check(got and abs(got[0] - want) < 1, f"card {card_texts(d)} vs plain sum {want}")
    with ctx.step("saved"):
        d.click("name=ribbonTab_File")
        d.wait("idle")
        d.files(project)
        d.click("name=ribbonCommand_project.saveAs")
        d.wait("idle", timeout=30)
        ctx.check(project.exists(), "the project file was not written")
    d.stop()
    d.project = str(project)
    d.start()
    with ctx.step("reopened_same_values"):
        d.wait("visible", "name=workspaceNavigationButton_Report", timeout=common.wait_cap(60))
        goto(d, "Report")
        text = common.text_of(d)
        ctx.check("fieldTable_orders" in text, "the orders table is missing after reopen")
        got = [parse_number(t) for t in card_texts(d)]
        ctx.check(got and abs(got[0] - want) < 1, f"card after reopen {card_texts(d)} vs plain sum {want}")
        ctx.shot()
