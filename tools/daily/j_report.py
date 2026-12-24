"""D31-D43: report visuals, slicers, filters, formatting, analytics lines and the .npa round trip."""

from __future__ import annotations

import re

from daily import data
from daily.core import journey
from daily.ui import add_visual, card_texts, centre, chart_back, chart_geometry, chart_table, combo_pick, contains, goto, header_over, load_file, num, parse_number, qml_combo_pick, rect_in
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
        d.click("name=visualTab_format")
        d.wait("idle")
        format_names = sorted(set(re.findall(r"#(format\w+_[^ ]*)", common.text_of(d))))
        # UX8.2: Format > Totals is a switch, off until it is turned on (step added to this journey: "turn Totals on")
        d.click("name=visualPropertyToggle_table_totals")
        d.wait("idle")
        ctx.shot()
        texts = table_texts(d)
        ctx.check(f"{total:,}" in texts or str(total) in texts,
                  f"after turning Totals on the table shows no Total row (plain total {total} is not in its text {texts[-6:]}; format names: {format_names[:8]})")
        ctx.check("Total" in texts, f"the Total row has no 'Total' label: {texts[-6:]}")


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
    def read_grid() -> dict[int, dict[int, str]]:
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
        return grid

    with ctx.step("cells"):
        grid = read_grid()
        ctx.check(grid, "no matrix cell text found in the snapshot")
        got = {(row[0], products[c - 1]): num(row[c]) for row in grid.values() for c in range(1, len(products) + 1) if c in row}
        ctx.check(got == {k: float(v) for k, v in cells_want.items()}, f"matrix cells {sorted(got.items())[:4]}, expected {sorted(cells_want.items())[:4]}")
    with ctx.step("totals"):
        # UX8.2: Format > Subtotals has Row subtotals and Column subtotals switches, off until turned on (step added to this journey:
        # "turn Totals on"); the Total row and the Total column are then checked against plain sums
        d.click("name=visualTab_format")
        d.wait("idle")
        d.click("name=visualPropertyToggle_matrix_row_subtotals")
        d.wait("idle")
        d.click("name=visualPropertyToggle_matrix_column_subtotals")
        d.wait("idle")
        ctx.shot()
        grid = read_grid()
        labels = [row.get(0) for row in grid.values()]
        ctx.check("Total" in labels, f"after turning Row subtotals on the matrix shows no Total row (row labels {labels})")
        width = max(len(r) for r in grid.values())
        ctx.check(width == len(products) + 2, f"after turning Column subtotals on the matrix has {width} columns, expected {len(products) + 2} (a Total column)")
        by_label = {row[0]: row for row in grid.values()}
        for region in sorted({k[0] for k in cells_want}):
            want_total = sum(v for k, v in cells_want.items() if k[0] == region)
            ctx.check(num(by_label[region][len(products) + 1]) == want_total, f"Total column of {region}: {by_label[region].get(len(products) + 1)}, expected {want_total}")
        for c, product in enumerate(products, start=1):
            want_total = sum(v for k, v in cells_want.items() if k[1] == product)
            ctx.check(num(by_label["Total"][c]) == want_total, f"Total row of {product}: {by_label['Total'].get(c)}, expected {want_total}")
        grand = sum(cells_want.values())
        ctx.check(num(by_label["Total"][len(products) + 1]) == grand, f"grand total {by_label['Total'].get(len(products) + 1)}, expected {grand}")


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
    path = ctx.data / "orders.csv"
    rows = data.write_orders_csv(path, 200)
    sums = data.sum_by(rows, "Region", "Amount")
    regions = sorted(sums, key=lambda region: (-sums[region], region))  # a column chart's bars run largest first
    target = regions[1]  # the second bar from the left
    card_name, canvas_name = "chartCard_Column chart", "chartCanvas_Column chart"
    state: dict = {}
    with ctx.step("build_chart_and_table"):
        load_file(d, path)
        add_visual(d, "column", {"Y_axis": "Amount", "X_axis": "Region"}, "orders")
        add_visual(d, "table", {"Fields": "Region"}, "orders", new=True)
        d.drag("name=reportFieldName_Amount", "name=visualFieldDrop_Fields")
        d.wait("idle")
        ctx.shot()
        before = table_texts(d)
        ctx.check(all(region in before for region in regions), f"the table does not list every region before the click: {before[:12]}")
        # the bar rectangles come from the chart's own paint (the snapshot reports them), not from padding copied here
        text = common.text_of(d)
        plot, bars = chart_geometry(text, "Column chart")
        ctx.check(sorted(bars) == sorted(regions), f"the chart reports bars {sorted(bars)}, expected {sorted(regions)}")
        ctx.check(all(contains(plot, centre(rect)) for rect in bars.values()), f"a bar centre lies outside the reported plot {plot}: {bars}")
        state["card"], state["canvas"], state["bar"] = rect_in(text, card_name), rect_in(text, canvas_name), bars[target]
        state["point"] = centre(state["bar"])
        ctx.check(contains(state["bar"], state["point"]), f"the {target} bar rectangle {state['bar']} does not contain the point {state['point']} the journey uses")
        # a hover away from the chart: a spot of the report page under every visual
        body = rect_in(text, "reportPageBody")
        low = max(rect_in(text, name)[1] + rect_in(text, name)[3] for name in re.findall(r"#(reportVisual_\S+)", text))
        state["away"] = (state["point"][0], min(low + 12, body[1] + body[3] - 4))
        ctx.check(not contains(state["card"], state["away"]), f"the hover-away point {state['away']} is inside the chart card {state['card']}")
        ctx.check(not header_over(text, state["card"]), "the visual header is already over the chart before any hover (the table is the selected visual)")
    def hover_at(point: tuple[int, int]) -> str:
        d.hover(f"name={canvas_name}", offset=(point[0] - state["canvas"][0], point[1] - state["canvas"][1]))
        d.wait("idle")
        return common.text_of(d)
    with ctx.step("hover_reaches_the_chart"):
        # a hover over a bar must be seen by the chart: the visual header moves onto the hovered chart; this is before any click,
        # so a click clearing the selection cannot make a hover that did nothing pass
        text = hover_at(state["point"])
        ctx.shot()
        ctx.check(header_over(text, state["card"]), f"hovering the {target} bar at {state['point']} did not bring the visual header onto the chart (header {rect_in(text, 'visualHeader')}, chart {state['card']})")
        texts = table_texts(d)
        ctx.check(all(region in texts for region in regions), f"a hover over the {target} bar filtered the table: {texts[:12]}")
        text = hover_at(state["away"])
        ctx.check(not header_over(text, state["card"]), f"after the hover moved away at {state['away']} the visual header is still over the chart")
        texts = table_texts(d)
        ctx.check(all(region in texts for region in regions), f"a hover away from the chart filtered the table: {texts[:12]}")
    with ctx.step("click_bar"):
        d.click(f"name={card_name}", offset=(state["point"][0] - state["card"][0], state["point"][1] - state["card"][1]))
        d.wait("idle")
        ctx.shot()
    with ctx.step("table_filtered"):
        texts = table_texts(d)
        shown = [region for region in regions if region in texts]
        ctx.check(shown == [target], f"after clicking the {target} bar at {state['point']} the table lists {shown} (read {texts[:12]}), expected only {target}")
        total = sums[target]
        ctx.check(f"{total:,}" in texts or str(total) in texts, f"the {target} sum {total} is not in the table text {texts[:12]}")
    with ctx.step("second_click_clears"):
        d.click(f"name={card_name}", offset=(state["point"][0] - state["card"][0], state["point"][1] - state["card"][1]))  # the same bar again clears the selection
        d.wait("idle")
        texts = table_texts(d)
        ctx.check(all(region in texts for region in regions), f"a second click on the selected bar left the table filtered: {texts[:12]}")
        ctx.shot()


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
        lines = common.text_of(d, contrast=True).splitlines()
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


# ---- UX8.1: the UX7 chart and table features as daily journeys (D48-D54)
def region_amount_rows(path, n: int = 200):
    rows = data.write_orders_csv(path, n)
    return rows, data.sum_by(rows, "Region", "Amount")


def table_grid(d, name: str = "Table", colours: bool = True) -> list[list[dict]]:
    """The table visual's cells by row: [{"text", "bg", "icon"}]. bg is the colour behind the text (the Rules / gradient colour), icon is True when a cellIcon is drawn.
    colours=False is the fast readout (no window grab): the same texts, bg stays None."""
    lines = common.text_of(d, contrast=colours).splitlines()
    grid: dict[int, dict[int, dict]] = {}
    here = None
    base = 0
    for line in lines:
        m = re.search(rf"#tableCell_{re.escape(name)}_(\d+)_(\d+) ", line)
        if m:
            here, base = (int(m.group(1)), int(m.group(2))), len(line) - len(line.lstrip())
            grid.setdefault(here[0], {})[here[1]] = {"text": "", "bg": None, "icon": False}
            continue
        if here is None:
            continue
        if line.strip() and len(line) - len(line.lstrip()) <= base:
            here = None
            continue
        cell = grid[here[0]][here[1]]
        if "#cellIcon" in line:
            cell["icon"] = True
            continue
        t = re.search(r'QQuickText\w* "([^"]*)" @(?:.* bg#([0-9a-f]{6}))?', line)
        if t and colours and t.group(2) is None:
            continue  # as before: with colours, only a text whose colour could be measured counts
        if t:
            cell["text"], cell["bg"] = t.group(1), t.group(2)
    return [[grid[r][c] for c in sorted(grid[r])] for r in sorted(grid)]


def _chart_names(d) -> list[str]:
    return re.findall(r"#chartCard_([^\s\"]+(?: [^\s\"#]+)*) ", common.text_of(d))


def _select_chart(d, name: str) -> None:
    d.click(f"name=chartCard_{name}")
    d.wait("idle")


def _drawn(d, card: str) -> str:
    """The snapshot line of one chart canvas: the numbers its last paint recorded (trend=, rtick[..], point[..], bar[..])."""
    return next(line for line in common.text_of(d).splitlines() if f"#chartCanvas_{card} " in line)


# Literal colours, not read from the app's own recording: the default data colour, the combo's line, the trend line.
BAR_COLOUR, COMBO_LINE_COLOUR, TREND_COLOUR = "#0078D4", "#C65911", "#197278"


def _canvas_picture(d, ctx, name: str, card: str):
    """(has(x, y, colour), share(rect, colour), bars by label) of one chart canvas picture, in window coordinates."""
    from daily import pixels
    shot = ctx.out / f"{ctx.jid}_{name}.png"
    d.shot(shot, target=f"name=chartCanvas_{card}")
    ctx.pngs.append(str(shot))
    img = pixels.load(shot)
    text = common.text_of(d)
    left, top, width, _ = rect_in(text, f"chartCanvas_{card}")
    scale = img.width / width

    def at(x, y, colour, tolerance=60):
        px, py = int((x - left) * scale), int((y - top) * scale)
        return 0 <= px < img.width and 0 <= py < img.height and pixels.near(img.getpixel((px, py)), pixels.hex_rgb(colour), tolerance)

    def has(x, y, colour, reach=3):
        return any(at(x + dx, y + dy, colour) for dx in range(-reach, reach + 1) for dy in range(-reach, reach + 1))

    def share(rect, colour):
        bx, by, bw, bh = rect[0] + 3, rect[1] + 3, rect[2] - 6, rect[3] - 6  # inside a hovered bar's outline
        spots = [at(bx + bw * (i + 0.5) / 9, by + bh * (j + 0.5) / 9, colour, 40) for i in range(9) for j in range(9)]
        return sum(spots) / len(spots)

    return has, share, chart_geometry(text, card)[1]


def _check_bars_painted(ctx, share, bars) -> None:
    thin = {label: round(share(rect, BAR_COLOUR), 2) for label, rect in bars.items() if rect[3] >= 10 and share(rect, BAR_COLOUR) < 0.7}
    ctx.check(not thin, f"bar colour {BAR_COLOUR} fills too little of the recorded bar rectangles: {thin}")


@journey("D48", "Trend line on a column chart: least-squares slope and intercept", "report")
def d48(d, ctx):
    import statistics
    path = ctx.data / "orders.csv"
    rows, sums = region_amount_rows(path)
    with ctx.step("column_chart_with_trend_line"):
        load_file(d, path)
        add_visual(d, "column", {"Y_axis": "Amount", "X_axis": "Region"}, "orders")
        d.click("name=visualTab_analytics")
        d.wait("visible", "name=analyticsKindCombo", timeout=30)
        combo_pick(d, "analyticsKindCombo", "Trend")
        d.click("name=analyticsAddLine")
        d.wait("idle")
        text = common.text_of(d)
        ctx.check('analyticsLineName_0 "Trend line"' in text, f"no Trend line entry in the Analytics pane: {re.findall(r'analyticsLine\w+ .{0,40}', text)[:3]}")
        ctx.shot()
    with ctx.step("plotted_points_are_the_region_sums"):
        _select_chart(d, "Column chart")
        table = chart_table(d)
        ctx.shot()
        chart_back(d)
        labels = [r[0] for r in table]
        ctx.check(sorted(labels) == sorted(sums), f"categories {labels}, expected {sorted(sums)}")
        ctx.check([num(r[1]) for r in table] == [float(sums[k]) for k in labels], f"plotted values {table}, plain sums {sums}")
        ctx.state["ys"] = [float(sums[k]) for k in labels]
        ctx.state["labels"] = labels
    with ctx.step("slope_and_intercept"):
        # the numbers of the line as drawn: from x0, y0 to x1, y1 in category positions and values
        found = re.search(r" trend=([^,]+),([^,]+),([^,]+),(\S+)", _drawn(d, "Column chart"))
        ctx.check(found, "no drawn trend line in the chart's snapshot line")
        x0, y0, x1, y1 = (float(v) for v in found.groups())
        slope = (y1 - y0) / (x1 - x0)
        got = {"x0": x0, "x1": x1, "slope": slope, "intercept": y0 - slope * x0}
        ys = ctx.state["ys"]
        fit = statistics.linear_regression(list(range(len(ys))), ys)  # the standard library, not the code under test
        ctx.check((got["x0"], got["x1"]) == (0, len(ys) - 1), f"trend line {got}")
        ctx.check(abs(got["slope"] - fit.slope) < 1e-6 and abs(got["intercept"] - fit.intercept) < 1e-6,
                  f"trend slope {got['slope']}, intercept {got['intercept']}; least squares on {ys} gives {fit.slope}, {fit.intercept}")
    with ctx.step("trend_line_and_bars_in_the_picture"):
        has, share, bars = _canvas_picture(d, ctx, "trend_pixels", "Column chart")
        _check_bars_painted(ctx, share, bars)
        rects = [bars[label] for label in ctx.state["labels"]]
        tallest = max(range(len(ys)), key=lambda i: ys[i])
        base, per_unit = rects[tallest][1] + rects[tallest][3], rects[tallest][3] / ys[tallest]  # value -> pixel row
        xs = [x + w / 2 for x, _, w, _ in rects]
        missing = []
        for i in range(len(ys) - 1):
            for part in (0.0, 0.25, 0.5, 0.75, 1.0):
                t = i + part
                spot = (xs[i] + (xs[i + 1] - xs[i]) * part, base - (fit.intercept + fit.slope * t) * per_unit)
                if not has(*spot, TREND_COLOUR):
                    missing.append((t, round(spot[0]), round(spot[1])))
        ctx.check(not missing, f"no trend line colour {TREND_COLOUR} at (category position, x, y): {missing}")


COMBO_ROWS = [("North", 10, 100), ("South", 20, 250), ("East", 30, 400), ("West", 40, 200), ("North", 5, 50), ("East", 5, 0)]


@journey("D49", "Combo chart secondary axis on: the line's largest value sits on the right axis top tick", "report")
def d49(d, ctx):
    path = ctx.data / "combo.csv"
    data.write_csv(path, ["Region", "Sales", "Units"], [[a, str(b), str(c)] for a, b, c in COMBO_ROWS])
    sales: dict[str, int] = {}
    units: dict[str, int] = {}
    for region, s, u in COMBO_ROWS:
        sales[region] = sales.get(region, 0) + s
        units[region] = units.get(region, 0) + u
    card = "Line and clustered column chart"
    with ctx.step("build_combo"):
        load_file(d, path)
        add_visual(d, "lineClusteredColumn", {"X_axis": "Region", "Column_Y_axis": "Sales", "Line_Y_axis": "Units"}, "combo")
        _select_chart(d, card)
        table = {r[0]: [num(r[1])] for r in chart_table(d)}  # the column series (Sales); Show as table also lists the line's values (OI-152)
        chart_back(d)
        ctx.check(table == {k: [float(sales[k])] for k in sales}, f"plotted column values {table}, plain sums of Sales {sales}")
        d.click("name=visualTab_format")
        d.wait("idle")
        d.click("name=formatTabVisual")
        d.wait("idle")
        ctx.check("visualPropertyToggle_show_secondary_axis unchecked" in common.text_of(d), "the Show secondary toggle is not off by default")
        off = _drawn(d, card)
        off_picture = _canvas_picture(d, ctx, "single_axis_pixels", card)
        ctx.shot()
    with ctx.step("secondary_axis_on"):
        d.click("name=visualPropertyToggle_show_secondary_axis")
        d.wait("idle")
        ctx.check("visualPropertyToggle_show_secondary_axis checked" in common.text_of(d), "the Show secondary toggle did not switch on")
        on = _drawn(d, card)
        on_picture = _canvas_picture(d, ctx, "secondary_axis_pixels", card)
        ctx.shot()

    def marks(line):
        """(y of the line's largest point, top of the tallest column, the columns' base, y of the highest right-axis tick)."""
        points = [(float(v), int(y)) for v, y in re.findall(r" point\[[^\]]*\]=([^@ ]+)@(-?\d+)", line)]
        bars = [(int(y), int(h)) for y, h in re.findall(r" bar\[[^\]]*\]@-?\d+,(-?\d+) \d+x(\d+)", line)]
        ticks = [int(y) for y in re.findall(r" rtick\[[^\]]*\]@(-?\d+)", line)]
        ctx.check(points and bars, f"cannot read the drawn numbers: {line[-300:]}")
        return max(points)[1], min(y for y, _ in bars), max(y + h for y, h in bars), min(ticks, default=None)

    with ctx.step("line_and_bars_in_the_picture"):
        for state, line, (has, share, bars) in (("single axis", off, off_picture), ("secondary axis", on, on_picture)):
            _check_bars_painted(ctx, share, bars)
            points = [(bars[label][0] + bars[label][2] / 2, int(y))  # the line's x is its column's centre
                      for label, y in re.findall(r" point\[([^\]]*)\]=[^@ ]+@(-?\d+)", line)]
            ctx.check(len(points) == len(sales), f"{state}: {len(points)} line points, expected {len(sales)}")
            halves = [((a + c) / 2, (b + e) / 2) for (a, b), (c, e) in zip(points, points[1:])]  # a marker alone is no line
            missing = [(round(x), round(y)) for x, y in points + halves if not has(x, y, COMBO_LINE_COLOUR)]
            ctx.check(not missing, f"{state}: no line colour {COMBO_LINE_COLOUR} at {missing}")
    with ctx.step("line_max_on_the_right_top_tick"):
        l_top, b_top, base, top_tick = marks(on)
        ctx.check(top_tick is not None and abs(l_top - top_tick) <= 4,
                  f"with the secondary axis on, the line's largest point (Units {max(units.values())}) is at pixel row {l_top}, the top right tick at {top_tick}")
        # the columns have their own scale now: the tallest column (Sales) rises well above the 1/10 height it had on the shared scale
        o_line, o_bar_top, o_base, _ = marks(off)
        shared = (o_base - o_bar_top) / max(1, o_base - o_line)
        want_shared = max(sales.values()) / max(units.values())  # plain Python: both series on one scale
        ctx.check(abs(shared - want_shared) <= 0.04, f"single axis: tallest column / line maximum is {shared:.3f} in pixels, {want_shared:.3f} from the values")
        own = (base - b_top) / max(1, base - l_top)
        ctx.check(own >= 0.6, f"secondary axis on: tallest column / line maximum is {own:.3f}; the columns still look like they share the line's scale")


def _piece_sums(rows, products):
    """Plain Python: Amount per (Region, Product)."""
    sums: dict[str, dict[str, int]] = {}
    for r in rows:
        sums.setdefault(r[2], {p: 0 for p in products})[r[3]] += int(r[6])
    return sums


def _check_split(ctx, table, rows):
    products = sorted({r[3] for r in rows})
    want = _piece_sums(rows, products)
    got = {r[0]: [num(c) for c in r[1:]] for r in table}
    ctx.check(sorted(got) == sorted(want), f"categories {sorted(got)}, expected {sorted(want)}")
    for region, pieces in sorted(got.items()):
        ctx.check(pieces == [float(want[region][p]) for p in products],
                  f"{region}: pieces {pieces}, plain sums per {products} are {[want[region][p] for p in products]}")
    return want


@journey("D50", "Waterfall chart with a Breakdown field: each step is split into one piece per Product", "report")
def d50(d, ctx):
    path = ctx.data / "orders.csv"
    rows, sums = region_amount_rows(path)
    with ctx.step("build_waterfall_with_breakdown"):
        load_file(d, path)
        add_visual(d, "waterfall", {"X_axis": "Region", "Y_axis": "Amount", "Breakdown": "Product"}, "orders")
        ctx.shot()
    with ctx.step("pieces_equal_the_sums"):
        _select_chart(d, "Waterfall chart")
        table = chart_table(d)
        ctx.shot()
        want = _check_split(ctx, table, rows)
        for region, pieces in want.items():
            ctx.check(sum(pieces.values()) == sums[region], f"{region}: the pieces add to {sum(pieces.values())}, the Region sum is {sums[region]}")


@journey("D51", "Treemap with a Legend field: each group is split by Product", "report")
def d51(d, ctx):
    path = ctx.data / "orders.csv"
    rows, _ = region_amount_rows(path)
    with ctx.step("build_treemap_with_legend"):
        load_file(d, path)
        add_visual(d, "treemap", {"X_axis": "Region", "Y_axis": "Amount", "Legend": "Product"}, "orders")
        ctx.shot()
    with ctx.step("groups_equal_the_sums"):
        _select_chart(d, "Treemap")
        table = chart_table(d)
        ctx.shot()
        _check_split(ctx, table, rows)


@journey("D52", "Pie with a Date legend: drill Year -> Quarter, slice values = plain sums", "report")
def d52(d, ctx):
    path = ctx.data / "orders.csv"
    rows, _ = region_amount_rows(path)
    total = sum(int(r[6]) for r in rows)
    quarter: dict[str, int] = {}
    for r in rows:
        key = f"Qtr {(int(r[7][5:7]) - 1) // 3 + 1}"
        quarter[key] = quarter.get(key, 0) + int(r[6])
    with ctx.step("pie_by_date"):
        load_file(d, path)
        add_visual(d, "pie", {"Legend": "OrderDate", "Y_axis": "Amount"}, "orders")
        ctx.shot()
    with ctx.step("year_level_is_one_slice"):
        _select_chart(d, "Pie chart")
        for _ in range(2):  # the pie opens at Month (as the column chart of D41): Month -> Quarter -> Year
            d.click("name=visualHeader_drillUp")
            d.wait("idle")
        table = chart_table(d)
        ctx.shot()
        chart_back(d)
        ctx.check(len(table) == 1 and num(table[0][1]) == total, f"Year level {table}, expected one slice of {total}")
    with ctx.step("drill_to_quarter"):
        d.click("name=visualHeader_drillNext")
        d.wait("idle")
        ctx.shot()
        table = chart_table(d)
        ctx.shot()
        got = {r[0]: num(r[1]) for r in table}
        ctx.check(got == {k: float(v) for k, v in quarter.items()}, f"quarter slices {got}, expected {quarter}")


@journey("D53", "Table Rules and Icons: cells coloured and marked = the rows that meet the rule", "report")
def d53(d, ctx):
    path = ctx.data / "orders.csv"
    rows, sums = region_amount_rows(path)
    ordered = sorted(sums.values())
    threshold = (ordered[1] + ordered[2]) // 2  # two Region sums are above it, two below
    meet = {k for k, v in sums.items() if v >= threshold}
    with ctx.step("build_table"):
        load_file(d, path)
        add_visual(d, "table", {"Fields": "Region"}, "orders")
        d.drag("name=reportFieldName_Amount", "name=visualFieldDrop_Fields")
        d.wait("idle")
    with ctx.step("background_rule"):
        d.click("name=visualTab_format")
        d.wait("idle")
        d.click("name=visualPropertyToggle_cf_background")
        d.wait("idle")
        qml_combo_pick(d, "formatProp_cf_background_style", "Rules")
        d.key("down", on="name=formatProp_cf_background_rule_action")  # one press adds one rule
        d.wait("idle")
        d.type("name=visualProperty_cf_background_r0_value", str(threshold), clear=True)
        d.key("Return", on="name=visualProperty_cf_background_r0_value")
        d.wait("idle")
        ctx.shot()
        grid = table_grid(d)
        by_bg = {r[0]["text"]: r[1]["bg"] for r in grid}
        hit = {k for k, bg in by_bg.items() if bg == by_bg[max(sums, key=sums.get)]}  # the largest Region meets every sensible rule: its colour is the rule colour
        ctx.check(hit == meet, f"coloured rows {sorted(hit)} (backgrounds {by_bg}), rows with Amount >= {threshold}: {sorted(meet)} ({sums})")
    with ctx.step("icon_rule"):
        d.click("name=visualPropertyToggle_cf_icons")
        d.wait("idle")
        d.key("down", on="name=formatProp_cf_icons_rule_action")
        d.wait("idle")
        d.type("name=visualProperty_cf_icons_r0_value", str(threshold), clear=True)
        d.key("Return", on="name=visualProperty_cf_icons_r0_value")
        d.wait("idle")
        ctx.shot()
        grid = table_grid(d)
        marked = {r[0]["text"] for r in grid if r[1]["icon"]}
        ctx.check(marked == meet, f"rows with an icon {sorted(marked)}, rows with Amount >= {threshold}: {sorted(meet)}")


@journey("D54", "Table header click sorts by that column: ascending, then descending", "report")
def d54(d, ctx):
    path = ctx.data / "orders.csv"
    rows, sums = region_amount_rows(path)
    with ctx.step("build_table"):
        load_file(d, path)
        add_visual(d, "table", {"Fields": "Region"}, "orders")
        d.drag("name=reportFieldName_Amount", "name=visualFieldDrop_Fields")
        d.wait("idle")
    with ctx.step("click_amount_header_twice"):
        d.click("name=tableHeaderSort_Table_1")
        d.wait("idle")
        up = [r[0]["text"] for r in table_grid(d)]
        ctx.shot()
        ctx.check(up == sorted(sums, key=lambda k: sums[k]), f"after one click the rows are {up}, ascending by Amount is {sorted(sums, key=lambda k: sums[k])} ({sums})")
        d.click("name=tableHeaderSort_Table_1")
        d.wait("idle")
        down = [r[0]["text"] for r in table_grid(d)]
        ctx.shot()
        ctx.check(down == sorted(sums, key=lambda k: -sums[k]), f"after two clicks the rows are {down}, descending by Amount is {sorted(sums, key=lambda k: -sums[k])}")
