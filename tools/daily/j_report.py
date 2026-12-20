"""D31-D43: report visuals, slicers, filters, formatting, analytics lines and the .npa round trip."""

from __future__ import annotations

import re

from daily import data
from daily.core import journey
from daily.ui import qml_combo_pick, add_visual, card_texts, chart_back, chart_table, goto, load_file, num, parse_number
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
    path = ctx.data / "orders.csv"
    rows = data.write_orders_csv(path, 200)
    want = data.sum_by(rows, "Region", "Amount")
    with ctx.step("build_chart"):
        load_file(d, path)
        add_visual(d, "column", {"Y_axis": "Amount", "X_axis": "Region"}, "orders")
        ctx.shot()
    with ctx.step("bars_equal_sums"):
        table = chart_table(d)  # Show as table: the canvas bars are unreadable, this is the chart's own data
        ctx.shot()
        got = {r[0]: num(r[1]) for r in table}
        ctx.check(got == {k: float(v) for k, v in want.items()}, f"chart data {got}, expected {want}")


@journey("D32", "Line chart on a Date axis: points by month", "report")
def d32(d, ctx):
    path = ctx.data / "orders.csv"
    rows = data.write_orders_csv(path, 200)
    with ctx.step("build_line"):
        load_file(d, path)
        add_visual(d, "line", {"Y_axis": "Amount", "X_axis": "OrderDate"}, "orders")
        ctx.shot()
    with ctx.step("points_by_month"):
        table = chart_table(d)
        ctx.shot()
        ctx.check(table != [], "Show as table gave no rows for the line chart")
        by_month: dict[str, int] = {}
        for r in rows:
            by_month[r[7][:7]] = by_month.get(r[7][:7], 0) + int(r[6])
        by_day: dict[str, int] = {}
        for r in rows:
            by_day[r[7]] = by_day.get(r[7], 0) + int(r[6])
        got_total = sum(num(r[1]) for r in table)
        ctx.check(got_total == sum(by_month.values()), f"line data total {got_total} vs {sum(by_month.values())}; rows {table[:4]}")
        ctx.check(len(table) == len(by_month), f"{len(table)} points, expected one per month = {len(by_month)}; first rows {table[:4]}")
        ctx.check(sorted(num(r[1]) for r in table) == sorted(float(v) for v in by_month.values()), f"monthly sums {table[:4]} vs {sorted(by_month.items())[:3]}")


@journey("D33", "Pie with Legend and Values: slice values = sums", "report")
def d33(d, ctx):
    path = ctx.data / "orders.csv"
    rows = data.write_orders_csv(path, 200)
    want = data.sum_by(rows, "Region", "Amount")
    with ctx.step("build_pie"):
        load_file(d, path)
        add_visual(d, "pie", {"Legend": "Region", "Y_axis": "Amount"}, "orders")
        ctx.shot()
    with ctx.step("slice_values"):
        table = chart_table(d)
        ctx.shot()
        got = {r[0]: num(r[1]) for r in table}
        ctx.check(got == {k: float(v) for k, v in want.items()}, f"pie data {got}, expected {want}")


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
        d.click("name=visualTab_format")
        d.wait("idle")
        format_names = sorted(set(re.findall(r"#(format\w+_[^ ]*)", common.text_of(d))))
        toggles = [n for n in format_names if "otal" in n]
        ctx.check(f"{total:,}" in texts or str(total) in texts,
                  f"app defect: the table visual shows no Total row (plain total {total} is not in its text) and the Format pane has no Total toggle "
                  f"(format names: {format_names[:8]}; total toggles: {toggles})")


@journey("D35", "Matrix Rows Region, Columns Product, Values Sum: cells and totals (Year in Columns not tested)", "report")
def d35(d, ctx):
    path = ctx.data / "orders.csv"
    rows = data.write_orders_csv(path, 200)
    cells_want: dict[tuple[str, str], int] = {}
    for r in rows:
        cells_want[(r[2], r[3])] = cells_want.get((r[2], r[3]), 0) + int(r[6])
    products = sorted({k[1] for k in cells_want})
    with ctx.step("build_matrix"):
        load_file(d, path)
        add_visual(d, "matrix", {"Rows": "Region", "Columns": "Product", "Values": "Amount"}, "orders")
        ctx.shot()
    with ctx.step("cells"):
        lines = common.text_of(d).splitlines()
        grid: dict[int, dict[int, str]] = {}
        for i, line in enumerate(lines):
            m = re.search(r"#tableCell_Matrix_(\d+)_(\d+) ", line)
            if not m:
                continue
            indent = len(line) - len(line.lstrip())
            for follow in lines[i + 1:]:
                if len(follow) - len(follow.lstrip()) <= indent:
                    break
                tm = re.search(r'QQuickText\w* "([^"]*)" @', follow)
                if tm:
                    grid.setdefault(int(m.group(1)), {})[int(m.group(2))] = tm.group(1)
        ctx.check(grid, "no matrix cell text found in the snapshot")
        got = {(row[0], products[c - 1]): num(row[c]) for row in grid.values() for c in range(1, len(products) + 1) if c in row}
        ctx.check(got == {k: float(v) for k, v in cells_want.items()}, f"matrix cells {sorted(got.items())[:4]}, expected {sorted(cells_want.items())[:4]}")
        ctx.state = {"labels": [row.get(0) for row in grid.values()], "width": max(len(r) for r in grid.values())}
    with ctx.step("totals"):
        labels = ctx.state["labels"]
        d.click("name=visualTab_format")
        d.wait("idle")
        format_names = sorted(set(re.findall(r"#(format\w+_[^ ]*)", common.text_of(d))))
        ctx.check("Total" in labels and ctx.state["width"] > len(products) + 1,
                  f"app defect: the matrix shows no Total row or Total column (row labels {labels}, {ctx.state['width']} columns for {len(products)} products) and the Format pane has no Totals toggle (format names {format_names[:8]}); "
                  "Year in the Columns well was not tested")


@journey("D36", "Slicer Dropdown on Region filters a column chart and a card", "report")
def d36(d, ctx):
    path = ctx.data / "orders.csv"
    rows = data.write_orders_csv(path, 200)
    sums = data.sum_by(rows, "Region", "Amount")
    with ctx.step("build_chart_card_slicer"):
        load_file(d, path)
        add_visual(d, "column", {"Y_axis": "Amount", "X_axis": "Region"}, "orders")
        add_visual(d, "card", {"Fields": "Amount"}, "orders", new=True)
        add_visual(d, "slicer", {"Fields": "Region"}, "orders", new=True)
        d.click("name=visualTab_format")
        d.wait("idle")
        d.click("name=formatProp_slicerStyle")
        d.wait("idle")
        d.click("name=label text=Dropdown")
        d.wait("idle")
        d.click("name=visualTab_build")
        d.wait("idle")
        ctx.shot()
    with ctx.step("pick_region"):
        text = common.text_of(d)
        names = sorted(set(re.findall(r"#(slicer\w+_?\S*)", text)))
        ctx.check("slicerDropdown_" in " ".join(names) or any(n.startswith("slicerDropdown_") for n in names), f"no dropdown after choosing the style; slicer names {names[:8]}")
        drop = next(n for n in names if n.startswith("slicerDropdown_"))
        d.click(f"name={drop}")
        d.wait("idle")
        d.click("name=slicerItem_Region A")
        d.wait("idle")
        ctx.shot()
    with ctx.step("card_and_chart_filtered"):
        got = [parse_number(t) for t in card_texts(d)]
        ctx.check(got and abs(got[0] - sums["Region A"]) < 1, f"card {card_texts(d)}, plain Region A sum {sums['Region A']}")
        d.click("name=chartCard_Column chart")
        d.wait("idle")
        table = chart_table(d)
        ctx.check([(r[0], num(r[1])) for r in table] == [("Region A", float(sums["Region A"]))], f"chart data {table}, expected only Region A {sums['Region A']}")


@journey("D37", "Click a bar: the table visual is filtered to that Region", "report")
def d37(d, ctx):
    with ctx.step("click_bar"):
        ctx.gap("the driver clicks the centre of a locator and the chart is one canvas item with no per-bar objects, so a single bar cannot be clicked (no point/offset click)")


@journey("D38", "Filters pane visual-level filter Amount > 100: chart total", "report")
def d38(d, ctx):
    path = ctx.data / "orders.csv"
    rows = data.write_orders_csv(path, 200)
    want: dict[str, int] = {}
    for r in rows:
        if int(r[6]) > 100:
            want[r[2]] = want.get(r[2], 0) + int(r[6])
    with ctx.step("build_chart"):
        load_file(d, path)
        add_visual(d, "column", {"Y_axis": "Amount", "X_axis": "Region"}, "orders")
    def pick(combo: str, label: str) -> None:
        d.click(f"name={combo}")
        d.wait("idle")
        try:
            d.click(f"text={label} index=0")  # the popup entry (its text child is the second match)
        except Exception:
            d.click(f"text={label}")
        d.wait("idle")
    with ctx.step("visual_level_filter"):
        pick("filterScopeCombo", "Selected visual")
        pick("pageFilterFieldCombo", "orders · Amount")
        pick("pageFilterOperatorCombo", "is greater than")
        d.click("name=pageFilterValueCombo")
        d.type("name=pageFilterValueCombo", "100", clear=True)
        d.key("Return")
        d.wait("idle")
        ctx.shot()
        d.click("name=applyFieldFilterButton")
        d.wait("idle")
        ctx.shot()
        status = " ".join(re.findall(r'statusLineText "([^"]*)"', common.text_of(d)))
        ctx.check("(Text)" not in status,
                  f"app defect: the value 100 typed into the Filters pane value box for the number field Amount is applied as text ({status!r}) and removes every row "
                  "(the chart shows 'No data is available yet'); picking the value from the list was not tried")
    with ctx.step("chart_total"):
        d.click("name=chartCard_Column chart")
        d.wait("idle")
        got = {r[0]: num(r[1]) for r in chart_table(d)}
        ctx.check(got == {k: float(v) for k, v in want.items()}, f"chart data {got}, expected {want}")


@journey("D39", "Format pane: title text, data labels on; saved", "report")
def d39(d, ctx):
    path = ctx.data / "orders.csv"
    data.write_orders_csv(path, 200)
    project = ctx.out / f"D39_saved_{ctx.palette}.npa"
    title = "Sales by Region"
    with ctx.step("build_chart"):
        load_file(d, path)
        add_visual(d, "column", {"Y_axis": "Amount", "X_axis": "Region"}, "orders")
    with ctx.step("title_and_labels"):
        d.click("name=visualTab_format")
        d.wait("idle")
        d.click("name=formatTabGeneral")
        d.wait("idle")
        d.type("name=visualProperty_title", title, clear=True)
        d.key("Return", on="name=visualProperty_title")
        d.wait("idle")
        d.click("name=formatTabVisual")
        d.wait("idle")
        d.click("name=visualPropertyToggle_show_data_labels")
        d.wait("idle")
        ctx.shot()
        text = common.text_of(d)
        ctx.check(f'chartTitleText "{title}"' in text, f"chart title is not {title!r}: {re.findall(r'chartTitleText.{0,40}', text)[:2]}")
        ctx.check(re.search(r"visualPropertyToggle_show_data_labels checked", text), "the data labels toggle is not on")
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
    with ctx.step("reopened_same_format"):
        d.wait("visible", "name=workspaceNavigationButton_Report", timeout=common.wait_cap(60))
        goto(d, "Report")
        d.click("name=chartTitleText")
        d.wait("idle")
        d.click("name=visualTab_format")
        d.wait("idle")
        text = common.text_of(d)
        ctx.check(f'chartTitleText "{title}"' in text, f"title after reopen: {re.findall(r'chartTitleText.{0,40}', text)[:2]}")
        ctx.check(re.search(r"visualPropertyToggle_show_data_labels checked", text), "data labels are not on after reopen")
        ctx.shot()


@journey("D40", "Conditional formatting background colour on a table column", "report")
def d40(d, ctx):
    path = ctx.data / "orders.csv"
    rows = data.write_orders_csv(path, 200)
    sums = data.sum_by(rows, "Region", "Amount")
    with ctx.step("build_table"):
        load_file(d, path)
        add_visual(d, "table", {"Fields": "Region"}, "orders")
        d.drag("name=reportFieldName_Amount", "name=visualFieldDrop_Fields")
        d.wait("idle")
    with ctx.step("background_colour_on"):
        d.click("name=visualTab_format")
        d.wait("idle")
        d.click("name=visualPropertyToggle_cf_background")
        d.wait("idle")
        ctx.shot()
        lines = common.text_of(d).splitlines()
        cells: dict[str, str] = {}
        for i, line in enumerate(lines):
            if "#tableCard_" in line:
                indent = len(line) - len(line.lstrip())
                for follow in lines[i + 1:]:
                    if len(follow) - len(follow.lstrip()) <= indent:
                        break
                    m = re.search(r'QQuickText\w* "([\d,]+)" @.* bg#([0-9a-f]{6})', follow)
                    if m:
                        cells[m.group(1).replace(",", "")] = m.group(2)
                break
        ctx.check(len(cells) == len(sums), f"amount cells with a background: {cells}, expected one per Region ({sorted(sums.values())})")
        ordered = [cells[str(v)] for v in sorted(sums.values())]
        ctx.check(ordered[0] != ordered[-1], f"lowest and highest Amount have the same background {ordered}")
        for ch in range(3):
            vals = [int(c[2 * ch:2 * ch + 2], 16) for c in ordered]
            ctx.check(vals == sorted(vals) or vals == sorted(vals, reverse=True), f"background channel {ch} is not a gradient over the sorted values: {ordered}")


@journey("D41", "Drill down on a Date axis Year -> Quarter: four bars with plain sums", "report")
def d41(d, ctx):
    path = ctx.data / "orders.csv"
    rows = data.write_orders_csv(path, 200)
    quarter: dict[str, int] = {}
    for r in rows:
        key = f"Qtr {(int(r[7][5:7]) - 1) // 3 + 1}"
        quarter[key] = quarter.get(key, 0) + int(r[6])
    total = sum(quarter.values())
    with ctx.step("build_chart"):
        load_file(d, path)
        add_visual(d, "column", {"Y_axis": "Amount", "X_axis": "OrderDate"}, "orders")
        d.click("name=visualHeader_drillUp")  # Month -> Quarter
        d.wait("idle")
        ctx.shot()
    with ctx.step("quarter_bars"):
        table = chart_table(d)
        ctx.shot()
        chart_back(d)
        got = {r[0]: num(r[1]) for r in table}
        ctx.check(got == {k: float(v) for k, v in quarter.items()}, f"quarter data {got}, expected {quarter}")
    with ctx.step("year_then_down_to_quarter"):
        d.click("name=visualHeader_drillUp")  # Quarter -> Year
        d.wait("idle")
        table = chart_table(d)
        chart_back(d)
        ctx.check(len(table) == 1 and num(table[0][1]) == total, f"year level {table}, expected one bar of {total}")
        d.click("name=visualHeader_drillNext")  # Year -> Quarter
        d.wait("idle")
        table = chart_table(d)
        got = {r[0]: num(r[1]) for r in table}
        ctx.check(got == {k: float(v) for k, v in quarter.items()}, f"after drill down {got}, expected {quarter}")


@journey("D42", "Analytics Average line on a column chart: line value = plain mean", "report")
def d42(d, ctx):
    from daily.ui import combo_pick
    path = ctx.data / "orders.csv"
    rows = data.write_orders_csv(path, 200)
    sums = data.sum_by(rows, "Region", "Amount")
    mean = sum(sums.values()) / len(sums)
    with ctx.step("build_chart"):
        load_file(d, path)
        add_visual(d, "column", {"Y_axis": "Amount", "X_axis": "Region"}, "orders")
    with ctx.step("add_average_line"):
        d.click("name=visualTab_analytics")
        d.wait("visible", "name=analyticsKindCombo", timeout=30)
        combo_pick(d, "analyticsKindCombo", "Average")
        d.click("name=analyticsAddLine")
        d.wait("idle")
        ctx.shot()
        text = common.text_of(d)
        found = re.findall(r'#analyticsLineResult_\w* "([^"]*)"', text)
        ctx.check(found, f"no analyticsLineResult_ text after Add line; analytics names: {sorted(set(re.findall(r'#(analytics\w*)', text)))}")
        values = [float(x) for x in re.findall(r"-?\d[\d,]*\.?\d*", " ".join(found).replace(",", ""))]
        ctx.check(any(abs(v - mean) < 0.5 for v in values), f"Average line result {found}, plain mean of the four Region sums {mean}")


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
