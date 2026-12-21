"""D59-D70 (UX9.1): twelve whole jobs a person does, written from the user's side. Expected values come from user_expect.py
(committed before the first run); a failing step is an app defect or a driver gap, never a reason to change an expectation.
Every step is real input through the ribbon, menus and panes; the app's own Python is never called."""

from __future__ import annotations

import re
from pathlib import Path

from daily import user_data as ud
from daily import user_expect as ue
from daily.core import journey
from daily.j_clean import apply_close, menu, select_first, steps
from daily.j_features import card_text_lines
from daily.j_model import commit_measure, make_measure
from daily.j_report import table_texts
from daily.ui import (add_visual, card_texts, centre, chart_geometry, chart_table, combo_pick, data_view, ensure_field, goto, load_file,
                      num, parse_number, pane_table, rect_in, select_table)
from journeys import common

TOL = 0.005  # a displayed money value is a 2-decimal number


def near(got: float, want: float | None) -> bool:
    return want is not None and abs(got - want) <= TOL + 1e-9


# ------------------------------------------------------------------ Power Query helpers
def editor_wide(d) -> None:
    """Make the Power Query Editor window wider (what a user does by maximising it) so every column header is on screen."""
    d.resize(1500, 900, target="window=powerQueryEditorDialog")
    d.wait("idle")


def pick_column(d, index: int) -> None:
    """Select a column of the preview: click a cell of the first column, then the Right arrow key to the wanted column.
    (A click on a column header opens its sort / filter popup and the next click is taken by that popup.)"""
    select_first(d)
    for _ in range(index):
        d.key("Right", on="name=powerQueryDataPreview")
        d.wait("idle")


def select_all_columns(d, count: int) -> None:
    """Select every column: the corner button of the preview (what a user clicks to select the whole table)."""
    d.click("class=QTableCornerButton")
    d.wait("idle")


def remove_rows_menu(d, action: str) -> None:
    common.click_tab(d, "Home")
    d.click("name=powerQueryCommand_remove_top_rows", offset=(25, 64))  # the arrow under the button opens the menu
    d.wait("idle")
    d.click(f"name=menu_action:{action}")
    d.wait("idle")


def formula_bar(d) -> str:
    return common.text_of(d, "name=powerQueryFormulaBar")


def shown_numbers(texts: list[str]) -> list[float]:
    return [parse_number(t) for t in texts if re.fullmatch(r"-?[\d,]*\.?\d+", t.strip())]


# ------------------------------------------------------------------ report helpers
def names(d, prefix: str) -> list[str]:
    text = common.text_of(d)
    return sorted(set(m.rstrip() for m in re.findall(rf"#({prefix}[^\"@]*?) (?:\"|@)", text)))


def card_value(d, index: int = 0) -> float:
    texts = card_texts(d)
    if len(texts) <= index:
        raise AssertionError(f"no card value on the page (card texts {texts})")
    return parse_number(texts[index])


def table_products(d) -> dict[str, tuple[float, float]]:
    """Rows Product, Sum of Qty, Sum of Amount of the table visual: {product: (qty, amount)} read from its text, row by row."""
    texts = table_texts(d)
    out: dict[str, tuple[float, float]] = {}
    for i, t in enumerate(texts):
        if t in ud.PRODUCTS and i + 2 < len(texts):
            out[t] = (num(texts[i + 1]), num(texts[i + 2]))
    return out


def chart_pairs(d, card: str) -> dict[str, float]:
    d.click(f"name=chartCard_{card}", offset=(4, 4))  # the middle of a chart can be a bar: a click there cross-filters the page
    d.wait("idle")
    got = {r[0]: num(r[1]) for r in chart_table(d)}
    d.click("name=visualHeader_back")  # back from Show as table to the chart
    d.wait("idle")
    return got


def matrix_grid(d, name: str = "Matrix") -> dict[int, dict[int, str]]:
    lines = common.text_of(d).splitlines()
    grid: dict[int, dict[int, str]] = {}
    for i, line in enumerate(lines):
        m = re.search(rf"#tableCell_{name}_(\d+)_(\d+) ", line)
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


def matrix_headers(d, name: str = "Matrix") -> dict[int, str]:
    """The header texts of the matrix by column (driver gap: matrix_grid reads the body cells only, so row 0 there is the first data row)."""
    lines = common.text_of(d).splitlines()
    headers: dict[int, str] = {}
    for i, line in enumerate(lines):
        m = re.search(rf"#tableHeaderCell_{name}_(\d+) ", line)
        if not m:
            continue
        indent = len(line) - len(line.lstrip())
        for follow in lines[i + 1:]:
            if len(follow) - len(follow.lstrip()) <= indent:
                break
            tm = re.search(r'QQuickText\w* "([^"]*)" @', follow)
            if tm:
                headers.setdefault(int(m.group(1)), tm.group(1))
    return headers


def file_save_as(d, project: Path) -> None:
    d.click("name=ribbonTab_File")
    d.wait("idle")
    d.files(project)
    d.click("name=ribbonCommand_project.saveAs")
    d.wait("idle", timeout=30)


def page_filter(d, field: str, operator: str, value: str) -> None:
    """Filters pane (Page scope is the default): field, condition, value, Add."""
    def pick(combo: str, label: str) -> None:
        d.click(f"name={combo}")
        d.wait("idle")
        try:
            d.click(f"text={label} index=0")
        except Exception:
            d.click(f"text={label}")
        d.wait("idle")
    pick("pageFilterFieldCombo", field)
    pick("pageFilterOperatorCombo", operator)
    d.click("name=pageFilterValueCombo")
    d.type("name=pageFilterValueCombo", value, clear=True)
    d.key("Return")
    d.wait("idle")
    d.click("name=applyFieldFilterButton")
    d.wait("idle")


def status_line(d) -> str:
    return " ".join(re.findall(r'statusLineText "([^"]*)"', common.text_of(d)))


# ------------------------------------------------------------------ D59
@journey("D59", "Messy CSV clean-up: Trim, Capitalize Each Word, Remove Duplicates, Remove Empty, Close & Apply", "clean")
def d59(d, ctx):
    rows = ud.write_sales_messy_csv(ctx.data / "sales_messy.csv")
    want = ue.d59(rows)
    with ctx.step("transform_data"):
        common.transform_csv(d, ctx.data / "sales_messy.csv")
        editor_wide(d)
    with ctx.step("trim_then_capitalize_region"):
        common.click_tab(d, "Transform")
        pick_column(d, 1)
        d.click("name=powerQueryCommand_trim_text")
        d.wait("idle")
        pick_column(d, 1)
        d.click("name=powerQueryCommand_proper_case_text")
        d.wait("idle")
        ctx.check("Trimmed Text" in steps(d) and "Capitalized Each Word" in steps(d), f"applied steps {steps(d)}")
    with ctx.step("remove_duplicates_all_columns"):
        select_all_columns(d, 4)
        remove_rows_menu(d, "Remove Duplicates")
        ctx.check("Removed Duplicates" in steps(d), f"applied steps {steps(d)}")
        bar = formula_bar(d)
        ctx.check(all(f'"{c}"' in bar for c in ud.MESSY_HEADER), f"Remove Duplicates did not use every column: {bar[:200]}")
        ctx.shot()
    with ctx.step("remove_empty_amount"):
        pick_column(d, 3)
        d.click("name=powerQueryHeaderFilterButton3")
        d.wait("idle")
        d.click("name=menu_action:Remove Empty")
        d.wait("idle")
        ctx.check("Filtered Rows" in steps(d), f"applied steps {steps(d)}")
        ctx.shot()
    with ctx.step("close_and_apply"):
        apply_close(d)
        view = data_view(d)
        ctx.shot()
        ctx.check(view.total_rows == want["rows"], f"Data view {view.page_range!r}, expected {want['rows']} rows")
    with ctx.step("card_and_region_table"):
        add_visual(d, "card", {"Fields": "Amount"}, "sales_messy")
        ctx.check(near(card_value(d), want["sum"]), f"card {card_texts(d)}, expected Sum of Amount {want['sum']}")
        add_visual(d, "table", {"Fields": "Region"}, "sales_messy", new=True)
        texts = table_texts(d)
        regions = [t for t in texts if t in want["regions"] or t.strip().lower() in {r.lower() for r in want["regions"]}]
        ctx.check(sorted(set(regions)) == want["regions"] and len(regions) == len(want["regions"]),
                  f"Region table lists {texts[:12]}, expected exactly {want['regions']}")
        ctx.shot()


# ------------------------------------------------------------------ D60
def _model_relationship(d, ctx, many_combo: str, one_combo: str) -> None:
    goto(d, "Model")
    d.click("name=modelManageRelationshipsButton")
    d.wait("visible", "text=Add relationship", timeout=30)
    win = "class=QComboBox window=Manage relationships index="
    combo_pick(d, win + "1", many_combo)
    combo_pick(d, win + "3", one_combo)
    d.click("text=Add relationship")
    d.wait("idle")
    d.click("class=QPushButton window=Manage relationships text=Save")
    d.wait("gone", "text=Add relationship", timeout=30)
    d.wait("idle")


@journey("D60", "Two tables, a relationship on CustomerID, a Segment x Year matrix with subtotals", "model")
def d60(d, ctx):
    customers = ud.write_customers_csv(ctx.data / "customers.csv")
    orders = ud.write_orders_csv(ctx.data / "orders.csv")
    want = ue.d60(customers, orders)
    with ctx.step("load_orders_and_customers"):
        load_file(d, ctx.data / "orders.csv")
        load_file(d, ctx.data / "customers.csv")
        goto(d, "Report")
        text = common.text_of(d)
        ctx.check("fieldTable_orders" in text and "fieldTable_customers" in text, "the two tables are not both in the field list")
    with ctx.step("relate_customerid"):
        _model_relationship(d, ctx, "CustomerID", "CustomerID")
        ctx.check("orders[CustomerID]" in common.text_of(d), "the saved relationship orders[CustomerID] -> customers[CustomerID] is not listed in the Model view")
        ctx.shot()
    with ctx.step("matrix_segment_by_year"):
        goto(d, "Report")
        d.click("name=visualTypeButton_matrix")
        d.wait("idle")
        pane_table(d, "customers")
        ensure_field(d, "customers", "Segment")
        d.drag("name=reportFieldName_Segment", "name=visualFieldDrop_Rows")
        d.wait("idle")
        pane_table(d, "orders")
        ensure_field(d, "orders", "OrderDate")
        d.drag("name=reportFieldName_OrderDate", "name=visualFieldDrop_Columns")
        d.wait("idle")
        ensure_field(d, "orders", "Amount")
        d.drag("name=reportFieldName_Amount", "name=visualFieldDrop_Values")
        d.wait("idle")
        ctx.shot()
        status = status_line(d)
        ctx.check("bound to another table" not in status,
                  f"app defect: a matrix cannot combine Segment (customers) with fields of orders over the saved relationship; the status line says: {status!r}")
        grid = matrix_grid(d)
        ctx.check(grid, "the matrix shows no cells: " + status)
        header = matrix_headers(d)
        ctx.check([header.get(c) for c in range(1, len(want["years"]) + 1)] == [str(y) for y in want["years"]],
                  f"the matrix column headers are {header}, expected the years {want['years']} (Year of OrderDate)")
    with ctx.step("cells"):
        grid = matrix_grid(d)
        by_label = {row[0]: row for row in grid.values() if 0 in row}
        for seg in want["segments"]:
            for c, year in enumerate(want["years"], start=1):
                got = num(by_label[seg][c])
                ctx.check(near(got, want["cells"][(seg, year)]), f"cell {seg} x {year}: {by_label[seg].get(c)}, expected {want['cells'][(seg, year)]}")
    with ctx.step("subtotals"):
        d.click("name=visualTab_format")
        d.wait("idle")
        d.click("name=visualPropertyToggle_matrix_row_subtotals")
        d.wait("idle")
        d.click("name=visualPropertyToggle_matrix_column_subtotals")
        d.wait("idle")
        ctx.shot()
        grid = matrix_grid(d)
        by_label = {row[0]: row for row in grid.values() if 0 in row}
        ctx.check("Total" in by_label, f"no Total row: row labels {sorted(by_label)}")
        width = len(want["years"]) + 1
        for seg in want["segments"]:
            ctx.check(near(num(by_label[seg][width]), want["row_totals"][seg]), f"Total column of {seg}: {by_label[seg].get(width)}, expected {want['row_totals'][seg]}")
        for c, year in enumerate(want["years"], start=1):
            ctx.check(near(num(by_label["Total"][c]), want["col_totals"][year]), f"Total row of {year}: {by_label['Total'].get(c)}, expected {want['col_totals'][year]}")
        ctx.check(near(num(by_label["Total"][width]), want["grand"]), f"grand total {by_label['Total'].get(width)}, expected {want['grand']}")


# ------------------------------------------------------------------ D61-D64, D67, D68, D70 share the orders page
def build_page(d, ctx) -> None:
    """The 4-visual report page of D61."""
    load_file(d, ctx.data / "orders.csv")
    add_visual(d, "card", {"Fields": "Amount"}, "orders")
    add_visual(d, "column", {"X_axis": "Region", "Y_axis": "Amount"}, "orders", new=True)
    add_visual(d, "line", {"X_axis": "Month", "Y_axis": "Amount"}, "orders", new=True)
    add_visual(d, "table", {"Fields": "Product"}, "orders", new=True)
    for field in ("Qty", "Amount"):
        ensure_field(d, "orders", field)
        d.drag(f"name=reportFieldName_{field}", "name=visualFieldDrop_Fields")
        d.wait("idle")


@journey("D61", "A 4-visual report page: card, column by Region, line by Month, table by Product", "report")
def d61(d, ctx):
    rows = ud.write_orders_csv(ctx.data / "orders.csv")
    want = ue.d61(rows)
    with ctx.step("build_four_visuals"):
        build_page(d, ctx)
        ctx.shot()
        text = common.text_of(d)
        ctx.check(len(set(re.findall(r"#(reportVisual_\S+)", text))) == 4, f"visuals on the page: {sorted(set(re.findall(r'#(reportVisual_\S+)', text)))}")
    with ctx.step("card"):
        ctx.check(near(card_value(d), want["card"]), f"card {card_texts(d)}, expected {want['card']}")
    with ctx.step("column_chart_by_region"):
        got = chart_pairs(d, "Column chart")
        ctx.shot()
        ctx.check(set(got) == set(want["regions"]) and all(near(got[k], v) for k, v in want["regions"].items()), f"column data {got}, expected {want['regions']}")
    with ctx.step("line_chart_by_month"):
        got = chart_pairs(d, "Line chart")
        ctx.shot()
        ctx.check(set(got) == set(want["months"]) and all(near(got[k], v) for k, v in want["months"].items()), f"line data {sorted(got.items())[:4]}, expected {sorted(want['months'].items())[:4]}")
    with ctx.step("table_by_product"):
        got = table_products(d)
        ctx.shot()
        ctx.check(set(got) == set(want["products"]), f"table products {sorted(got)}, expected {sorted(want['products'])}")
        for p, (q, a) in want["products"].items():
            ctx.check(got[p][0] == q and near(got[p][1], a), f"table row {p}: {got[p]}, expected ({q}, {a})")


def click_bar(d, ctx, card: str, region: str) -> None:
    text = common.text_of(d)
    plot, bars = chart_geometry(text, card)
    ctx.check(region in bars, f"the chart reports bars {sorted(bars)}, none for {region}")
    box = rect_in(text, f"chartCard_{card}")
    point = centre(bars[region])
    d.click(f"name=chartCard_{card}", offset=(point[0] - box[0], point[1] - box[1]))
    d.wait("idle")


@journey("D62", "Cross-filter: click a Region bar, card and table follow; click again, totals are back", "report")
def d62(d, ctx):
    rows = ud.write_orders_csv(ctx.data / "orders.csv")
    want = ue.d62(rows)
    with ctx.step("build_page"):
        build_page(d, ctx)
        ctx.shot()
    with ctx.step("click_east_bar"):
        click_bar(d, ctx, "Column chart", want["region"])
        ctx.shot()
        ctx.check(near(card_value(d), want["card"]), f"card after clicking {want['region']}: {card_texts(d)}, expected {want['card']}")
        got = table_products(d)
        ctx.check(set(got) == set(want["products"]), f"table after the click lists {sorted(got)}, expected {sorted(want['products'])}")
        for p, (q, a) in want["products"].items():
            ctx.check(got[p][0] == q and near(got[p][1], a), f"table row {p}: {got[p]}, expected ({q}, {a})")
    with ctx.step("click_again_clears"):
        click_bar(d, ctx, "Column chart", want["region"])
        ctx.shot()
        t = want["totals"]
        ctx.check(near(card_value(d), t["card"]), f"card after the second click: {card_texts(d)}, expected {t['card']}")
        got = table_products(d)
        ctx.check(set(got) == set(t["products"]), f"table after the second click lists {sorted(got)}, expected {sorted(t['products'])}")
        for p, (q, a) in t["products"].items():
            ctx.check(got[p][0] == q and near(got[p][1], a), f"table row {p}: {got[p]}, expected ({q}, {a})")


def slicer_and_filter(d, ctx) -> dict:
    """D63's page: D61 + a Product slicer, pick Gadget, page filter Amount > 100."""
    want = ue.d63(ud.orders())
    build_page(d, ctx)
    add_visual(d, "slicer", {"Fields": "Product"}, "orders", new=True)
    d.click(f"name=slicerItem_{want['product']}")
    d.wait("idle")
    page_filter(d, "orders · Amount", "is greater than", "100")
    return want


@journey("D63", "Slicer on Product plus a page filter Amount > 100: card and column bars follow", "report")
def d63(d, ctx):
    ud.write_orders_csv(ctx.data / "orders.csv")
    with ctx.step("build_page_slicer_and_filter"):
        want = slicer_and_filter(d, ctx)
        ctx.shot()
        ctx.check("(Text)" not in status_line(d), f"app defect: the page filter value 100 for the number field Amount is applied as text ({status_line(d)!r})")
    with ctx.step("card_and_bars"):
        ctx.check(near(card_value(d), want["card"]), f"card {card_texts(d)}, expected Sum of Amount {want['card']} (Product {want['product']}, Amount > 100)")
        got = chart_pairs(d, "Column chart")
        ctx.shot()
        ctx.check(set(got) == set(want["regions"]) and all(near(got[k], v) for k, v in want["regions"].items()), f"column data {got}, expected {want['regions']}")


@journey("D64", "Save as, File > New, File > Open: page, 5 visuals, slicer choice, page filter and card are back", "files")
def d64(d, ctx):
    ud.write_orders_csv(ctx.data / "orders.csv")
    project = ctx.data / "d64_saved.npa"
    with ctx.step("build_and_save"):
        want = slicer_and_filter(d, ctx)
        ctx.check(near(card_value(d), want["card"]), f"card before saving {card_texts(d)}, expected {want['card']}")
        file_save_as(d, project)
        ctx.check(project.exists(), "the project file was not written")
        ctx.shot()
    with ctx.step("file_new"):
        d.click("name=ribbonTab_File")
        d.wait("idle")
        d.click("name=ribbonCommand_project.new")
        d.wait("idle", timeout=30)
        goto(d, "Report")
        ctx.check("fieldTable_orders" not in common.text_of(d), "File > New still shows the orders table")
        ctx.shot()
    with ctx.step("file_open"):
        d.click("name=ribbonTab_File")
        d.wait("idle")
        d.files(project)
        d.click("name=ribbonCommand_project.open")
        d.wait("idle", timeout=60)
        d.wait("visible", "name=workspaceNavigationButton_Report", timeout=common.wait_cap(60))
        goto(d, "Report")
        text = common.text_of(d)
        ctx.shot()
        ctx.check("fieldTable_orders" in text, "the orders table is missing after File > Open")
        visuals = set(re.findall(r"#(reportVisual_\S+)", text))
        ctx.check(len(visuals) == 5, f"after File > Open the page has {len(visuals)} visuals {sorted(visuals)}, expected 5")
    with ctx.step("same_values"):
        text = common.text_of(d)
        ctx.check("Amount > 100" in text, "the page filter pill 'Amount > 100' is not shown after File > Open")
        ctx.check(near(card_value(d), want["card"]),
                  f"app defect: after File > Open the card shows {card_texts(d)}, expected {want['card']}: the Product slicer choice {want['product']} is not restored "
                  "(the page filter is)")
        got = chart_pairs(d, "Column chart")
        ctx.check(set(got) == set(want["regions"]) and all(near(got[k], v) for k, v in want["regions"].items()), f"column data after reopening {got}, expected {want['regions']}")


# ------------------------------------------------------------------ D65
def add_custom_column(d, name: str, formula: str) -> None:
    common.click_tab(d, "Add Column")
    d.click("name=powerQueryCommand_add_custom_column")
    d.wait("visible", "name=customColumnNameEdit", timeout=30)
    d.type("name=customColumnNameEdit", name, clear=True)
    d.type("name=customColumnFormulaEdit", formula, clear=True)
    d.click("name=customColumnDialogTitle")
    d.wait("idle")
    d.click("name=customColumnSaveButton")
    d.wait("gone", "name=customColumnNameEdit", timeout=30)
    d.wait("idle")


@journey("D65", "Month-end ledger: Net column, Date between, Close & Apply, matrix, measure card, Group By", "clean")
def d65(d, ctx):
    rows = ud.write_ledger_csv(ctx.data / "ledger.csv")
    want = ue.d65(rows)
    with ctx.step("net_column"):
        common.transform_csv(d, ctx.data / "ledger.csv")
        add_custom_column(d, "Net", "[Debit] - [Credit]")
        ctx.check("Added Custom" in " ".join(steps(d)), f"applied steps {steps(d)}")
    with ctx.step("date_between_second_month"):
        d.click("name=powerQueryHeaderFilterButton0")
        d.wait("idle")
        d.click("name=menu_action:Date Filters")
        d.wait("idle")
        d.click("name=menu_action:Between…")
        d.wait("visible", "name=applyPowerQueryConditionButton", timeout=30)
        win = "class=QLineEdit window=powerQueryConditionDialog index="
        d.type(win + "0", "2024-02-01", clear=True)
        d.type(win + "1", "2024-02-29", clear=True)
        d.wait("idle")
        ctx.shot()
        d.click("name=applyPowerQueryConditionButton")
        d.wait("gone", "name=applyPowerQueryConditionButton", timeout=30)
        d.wait("idle")
        ctx.check("Filtered Rows" in steps(d), f"applied steps {steps(d)}")
        ctx.shot()
    with ctx.step("close_and_apply_rows"):
        apply_close(d)
        view = data_view(d)
        ctx.shot()
        ctx.check("Net" in view.names, f"columns {view.names}")
        ctx.check(view.total_rows == want["rows"], f"Data view {view.page_range!r}, expected {want['rows']} rows (the second month, both end days included)")
    with ctx.step("matrix_account_by_net"):
        add_visual(d, "matrix", {"Rows": "Account", "Values": "Net"}, "ledger")
        d.click("name=visualTab_format")
        d.wait("idle")
        d.click("name=visualPropertyToggle_matrix_row_subtotals")
        d.wait("idle")
        ctx.shot()
        grid = matrix_grid(d)
        by_label = {row[0]: row for row in grid.values() if 0 in row}
        ctx.check(set(by_label) - {"Total"} >= set(want["accounts"]), f"matrix rows {sorted(by_label)}, expected {sorted(want['accounts'])} and Total")
        for account, net in want["accounts"].items():
            ctx.check(near(num(by_label[account][1]), net), f"{account}: {by_label[account].get(1)}, expected {net}")
        ctx.check("Total" in by_label and near(num(by_label["Total"][1]), want["total"]), f"Total row {by_label.get('Total')}, expected {want['total']}")
    with ctx.step("measure_net_total_on_a_card"):
        make_measure(d, ctx, "Net Total = SUM(ledger[Debit]) - SUM(ledger[Credit])")
        commit_measure(d)
        goto(d, "Report")
        add_visual(d, "card", {"Fields": "__dax_measure__:Net Total"}, "ledger", new=True)
        ctx.shot()
        ctx.check(near(card_value(d), want["card"]), f"card {card_texts(d)}, expected {want['card']}")
    with ctx.step("group_by_account_as_second_query"):
        common.click_named(d, "ribbonTab_Home")
        d.click("name=ribbonCommand_data.transform")
        d.wait("visible", "name=powerQueryCloseApplyButton", timeout=common.wait_cap(60))
        d.click("name=powerQueryManageQueriesButton")
        d.wait("idle")
        d.click("name=menu_action:Reference Query")
        d.wait("idle")
        common.click_tab(d, "Home")
        pick_column(d, 1)
        menu(d, 2, "Group By")
        d.wait("visible", "name=groupByOkButton", timeout=30)
        combo_pick(d, "groupByColumnCombo_0", "Account")
        d.type("name=groupByNewName_0", "Net", clear=True)
        combo_pick(d, "groupByOperation_0", "Sum")
        combo_pick(d, "groupByAggColumn_0", "Net")
        d.click("name=groupByOkButton")
        d.wait("gone", "name=groupByOkButton", timeout=common.wait_cap(30))
        d.wait("idle")
        ctx.shot()
        ctx.check("Grouped Rows" in steps(d), f"applied steps {steps(d)}")
        apply_close(d)
    with ctx.step("group_by_rows"):
        view = data_view(d, "ledger (Reference)")
        ctx.shot()
        ctx.check(view.names == ["Account", "Net"], f"columns {view.names}")
        ctx.check(view.total_rows == len(want["group_by"]), f"Data view {view.page_range!r}, expected {len(want['group_by'])} rows")
        got = {r[0]: num(r[1]) for r in view.rows}
        ctx.check(set(got) == set(want["group_by"]) and all(near(got[k], v) for k, v in want["group_by"].items()), f"Group By rows {got}, expected {want['group_by']}")


# ------------------------------------------------------------------ D66
@journey("D66", "Month over month: Calendar table, MonthNo, relationship, Rev and Prev measures", "model")
def d66(d, ctx):
    rows = ud.write_sales_daily_csv(ctx.data / "sales_daily.csv")
    want = ue.d66(rows)
    with ctx.step("load_daily_sales"):
        load_file(d, ctx.data / "sales_daily.csv")
    with ctx.step("new_calendar_table"):
        goto(d, "Data")
        common.click_named(d, "ribbonTab_Modeling")
        d.click("name=ribbonCommand_model.newCalculatedTable")
        try:
            d.wait("visible", "name=formulaBarEditor", timeout=6)
        except Exception:
            ctx.check(False, "app defect: Modeling > New table opens no formula bar (no place to type Calendar = CALENDAR(...)) and creates no table; "
                             f"the status line says: {status_line(d)!r}")
        d.type("name=formulaBarEditor", "Calendar = CALENDAR(DATE(2024,1,1), DATE(2024,3,31))", clear=True)
        d.wait("idle")
        commit_measure(d)
        ctx.shot()
        goto(d, "Report")
        ctx.check("fieldTable_Calendar" in common.text_of(d), "the Calendar table is not in the field list after New table")
    with ctx.step("month_column_and_relationship"):
        goto(d, "Data")
        select_table(d, "Calendar")
        common.click_named(d, "ribbonTab_Modeling")
        d.click("name=ribbonCommand_model.newCalculatedColumn")
        d.wait("visible", "name=formulaBarEditor", timeout=30)
        d.type("name=formulaBarEditor", "MonthNo = MONTH(Calendar[Date])", clear=True)
        d.wait("idle")
        commit_measure(d)
        _model_relationship(d, ctx, "Date", "Date")
        ctx.shot()
    with ctx.step("measures_rev_and_prev"):
        goto(d, "Report")
        make_measure(d, ctx, "Rev = SUM(sales_daily[Revenue])")
        commit_measure(d)
        make_measure(d, ctx, "Prev = CALCULATE([Rev], DATEADD(Calendar[Date], -1, MONTH))")
        commit_measure(d)
        ctx.shot()
    with ctx.step("table_monthno_rev_prev"):
        pane_table(d, "Calendar")
        add_visual(d, "table", {"Fields": "MonthNo"}, "Calendar")
        for measure in ("Rev", "Prev"):
            d.drag(f"name=reportFieldName___dax_measure__:{measure}", "name=visualFieldDrop_Fields")
            d.wait("idle")
        ctx.shot()
        from daily.j_report import table_grid
        texts = table_texts(d)
        got: dict[int, tuple[str, str]] = {}
        for grid_row in table_grid(d):  # row by row, so a blank Prev cell keeps its place (driver gap: the text list drops blank cells)
            if len(grid_row) >= 3 and grid_row[0]["text"].strip().isdigit():
                got[int(grid_row[0]["text"])] = (grid_row[1]["text"], grid_row[2]["text"])
        ctx.check(sorted(got) == want["months"], f"the table lists months {sorted(got)} (texts {texts[:12]}), expected {want['months']}")
        for m in want["months"]:
            ctx.check(near(num(got[m][0]), want["rev"][m]), f"Rev of month {m}: {got[m][0]}, expected {want['rev'][m]}")
            if want["prev"][m] is None:
                ctx.check(got[m][1].strip() in ("", "(Blank)", "Blank"), f"Prev of month {m}: {got[m][1]!r}, expected blank")
            else:
                ctx.check(near(num(got[m][1]), want["prev"][m]), f"Prev of month {m}: {got[m][1]}, expected {want['prev'][m]}")


# ------------------------------------------------------------------ D67
def click_slicer(d, value: str) -> None:
    """Click one entry of a slicer (a list entry, a tile or a dropdown entry): the item whose objectName ends in the value."""
    found = re.findall(rf"#(slicer\w*_{re.escape(value)}) ", common.text_of(d))
    if not found:
        raise AssertionError(f"no slicer entry for {value!r}; slicer entries on the page: {sorted(set(re.findall(r'#(slicer\w*_[^ ]+) ', common.text_of(d))))[:12]}")
    d.click(f"name={found[0]}")
    d.wait("idle")


def add_year_column(d) -> None:
    """Home > Transform data > Add Column > Date > Year on OrderDate, Close & Apply."""
    common.click_named(d, "ribbonTab_Home")
    d.click("name=ribbonCommand_data.transform")
    d.wait("visible", "name=powerQueryCloseApplyButton", timeout=common.wait_cap(60))
    common.click_tab(d, "Add Column")
    pick_column(d, ud.ORDER_HEADER.index("OrderDate"))
    d.click("name=powerQueryAddDateButton")
    d.wait("idle")
    d.click("name=menu_action:Year")
    d.wait("idle")
    apply_close(d)


@journey("D67", "Sales dashboard with a bookmark: pick East 2024, bookmark, change, click the bookmark", "report")
def d67(d, ctx):
    rows = ud.write_orders_csv(ctx.data / "orders.csv")
    want = ue.d67(rows)
    with ctx.step("build_dashboard"):
        load_file(d, ctx.data / "orders.csv")
        add_year_column(d)  # the field list has no Year of a date and YEAR() is not allowed in a calculated column: Power Query adds it
        goto(d, "Report")
        add_visual(d, "slicer", {"Fields": "Region"}, "orders")
        d.click("name=visualTab_format")
        d.wait("idle")
        d.click("name=formatProp_slicerStyle")
        d.wait("idle")
        d.click("name=label text=Tile")
        d.wait("idle")
        d.click("name=visualTab_build")
        d.wait("idle")
        add_visual(d, "slicer", {"Fields": "Year"}, "orders", new=True)
        add_visual(d, "column", {"X_axis": "Product", "Y_axis": "Amount"}, "orders", new=True)
        add_visual(d, "card", {"Fields": "Amount"}, "orders", new=True)
        ctx.shot()
    with ctx.step("pick_east_2024"):
        click_slicer(d, want["first"][0])
        click_slicer(d, str(want["first"][1]))
        ctx.shot()
        ctx.check(near(card_value(d), want["card_first"]), f"card after {want['first']}: {card_texts(d)}, expected {want['card_first']}")
        got = chart_pairs(d, "Column chart")
        ctx.check(set(got) == set(want["products_first"]) and all(near(got[k], v) for k, v in want["products_first"].items()),
                  f"column data {got}, expected {want['products_first']}")
    with ctx.step("add_bookmark"):
        common.click_named(d, "ribbonTab_View")
        d.click("name=ribbonCommand_view.bookmarks")
        d.wait("idle")
        d.click("name=bookmarkAddButton")
        d.wait("idle")
        rows_now = names(d, "bookmarkRow_")
        ctx.check(len(rows_now) == 1, f"after Add the pane lists {rows_now}")
        first = rows_now[0].removeprefix("bookmarkRow_")
        ctx.state["bookmark"] = first
        d.click(f"name=bookmarkRename_{first}")
        d.wait("visible", f"name=bookmarkRenameField_{first}", timeout=10)
        d.type(f"name=bookmarkRenameField_{first}", "East 2024", clear=True)
        d.key("Return")
        d.wait("idle")
        ctx.check("East 2024" in common.text_of(d), "the bookmark is not named East 2024 after Rename")
        ctx.shot()
    with ctx.step("change_to_west_2023"):
        click_slicer(d, want["first"][0])  # East off
        click_slicer(d, want["second"][0])
        click_slicer(d, str(want["first"][1]))  # 2024 off
        click_slicer(d, str(want["second"][1]))
        ctx.shot()
        ctx.check(near(card_value(d), want["card_second"]), f"card after {want['second']}: {card_texts(d)}, expected {want['card_second']}")
        ctx.check(not near(card_value(d), want["card_first"]), "the card did not change after the slicers changed")
    with ctx.step("click_bookmark_restores"):
        d.click(f"name=bookmarkRow_{ctx.state['bookmark']}", offset=(170, 6))
        d.wait("idle")
        ctx.shot()
        ctx.check(near(card_value(d), want["card_first"]), f"card after the bookmark: {card_texts(d)}, expected {want['card_first']} (East 2024)")
        got = chart_pairs(d, "Column chart")
        ctx.check(set(got) == set(want["products_first"]) and all(near(got[k], v) for k, v in want["products_first"].items()),
                  f"column data after the bookmark {got}, expected {want['products_first']} (both slicers back to East / 2024)")


# ------------------------------------------------------------------ D68
@journey("D68", "Drill through from the West bar to a Details page and Back", "report")
def d68(d, ctx):
    rows = ud.write_orders_csv(ctx.data / "orders.csv")
    want = ue.d68(rows)
    with ctx.step("build_overview_and_details"):
        load_file(d, ctx.data / "orders.csv")
        add_visual(d, "column", {"X_axis": "Region", "Y_axis": "Amount"}, "orders")
        ctx.state["chart"] = "Column chart"
        d.click("name=addReportPageButton")
        d.wait("idle")
        add_visual(d, "table", {"Fields": "OrderID"}, "orders", new=True)
        for field in ("CustomerID", "Amount", "Region"):
            ensure_field(d, "orders", field)
            d.drag(f"name=reportFieldName_{field}", "name=visualFieldDrop_Fields")
            d.wait("idle")
        add_visual(d, "card", {"Fields": "Amount"}, "orders", new=True)
        d.click("name=reportPageTab_Overview")
        d.wait("idle")
        d.click("name=reportPageTab_Page 2")  # the page tab leaves no visual selected: the Drill through well shows
        d.wait("idle")
        ensure_field(d, "orders", "Region")
        d.drag("name=reportFieldName_Region", "name=drillThroughWell")
        d.wait("idle")
        ctx.check("drillThroughField" in common.text_of(d), "the Region field did not land in the Drill through well")
        ctx.shot()
        d.click("name=reportPageTab_Overview")
        d.wait("idle")
    with ctx.step("right_click_west_bar_and_drill_through"):
        text = common.text_of(d)
        plot, bars = chart_geometry(text, "Column chart")
        box = rect_in(text, "chartCard_Column chart")
        point = centre(bars[want["region"]])
        d.click("name=chartCard_Column chart", button="right", offset=(point[0] - box[0], point[1] - box[1]))
        d.wait("idle")
        d.click("text=Drill through index=0")
        d.wait("idle")
        ctx.shot()
        d.click("name=drillThroughTarget_Page 2")
        d.wait("idle")
        ctx.shot()
    with ctx.step("details_rows_and_sum"):
        text = common.text_of(d)
        ctx.check("drillThroughBackButton" in text, "no Back button on the detail page")
        texts = table_texts(d)
        counter = re.search(r"Showing (\d+) of (\d+) rows", " ".join(re.findall(r'QQuickText[^"]*"([^"]*)" @', text)))
        ids = [t for t in texts if t in set(want["order_ids"])]
        ctx.check(counter is not None and int(counter.group(2)) == want["rows"],
                  f"the Details table counts {counter.group(0) if counter else 'no rows line'}, expected {want['rows']} {want['region']} orders")
        ctx.check(ids and set(ids) <= set(want["order_ids"]), f"the Details table shows orders outside {want['region']}: {ids[:6]}")
        lines = card_text_lines(d, "cardVisual_Card")
        ctx.check(any(near(parse_number(line), want["sum"]) for line in lines if re.search(r"\d", line)),
                  f"the Details card shows {lines[:4]}, expected Sum of Amount {want['sum']} of {want['region']}")
    with ctx.step("back_returns_to_overview"):
        d.click("name=drillThroughBackButton")
        d.wait("idle")
        text = common.text_of(d)
        ctx.check("drillThroughBackButton" not in text and "chartCard_Column chart" in text, "Back did not return to the overview page")
        ctx.shot()


# ------------------------------------------------------------------ D69
@journey("D69", "Append two quarters, merge products, column chart Category x Sum of Amount", "clean")
def d69(d, ctx):
    parts = ud.write_append_merge_files(ctx.data)
    want = ue.d69(parts["q1"], parts["q2"], parts["products"])
    with ctx.step("load_three_files_and_open_editor"):
        for name in ("sales_q1", "sales_q2", "products"):
            load_file(d, ctx.data / f"{name}.csv")
        common.click_named(d, "ribbonTab_Home")
        d.click("name=ribbonCommand_data.transform")
        d.wait("visible", "name=powerQueryCloseApplyButton", timeout=common.wait_cap(60))
    with ctx.step("append_queries_as_new"):
        common.click_tab(d, "Home")
        menu(d, 3, "Append Queries")
        d.wait("visible", "text=Create query", timeout=30)
        ctx.shot()
        d.click("class=QPushButton text=Create query")
        d.wait("gone", "text=Create query", timeout=30)
        d.wait("idle")
    with ctx.step("merge_queries_left_outer_with_products"):
        common.click_tab(d, "Home")
        menu(d, 3, "Merge Queries")
        d.wait("visible", "text=Create query", timeout=30)
        combo_pick(d, "class=QComboBox index=0", "Append query")  # Left table: the appended query
        combo_pick(d, "class=QComboBox index=1", "products")  # Right table
        text = common.text_of(d)
        ctx.check("Left outer" in text, "the default join kind is not Left outer")
        ctx.check(text.count('value="ProductID"') >= 2, "the key pair ProductID = ProductID is not set in the Merge dialog")
        ctx.shot()
        d.click("class=QPushButton text=Create query")
        d.wait("gone", "text=Create query", timeout=30)
        d.wait("idle")
        apply_close(d)
    with ctx.step("merged_rows_and_category"):
        view = data_view(d, "Merge query")
        ctx.shot()
        category = next((n for n in view.names if n.endswith("Category")), None)
        ctx.check(category is not None, f"no Category column in the merged table: {view.names}")
        ctx.check(view.total_rows == want["rows"], f"Data view {view.page_range!r}, expected {want['rows']} rows (Q1 40 + Q2 50, a left outer merge keeps them)")
        ctx.state["category"] = category
    with ctx.step("column_chart_category_by_amount"):
        goto(d, "Report")
        pane_table(d, "Merge query")
        add_visual(d, "column", {"X_axis": ctx.state["category"], "Y_axis": "Amount"}, "Merge query")
        ctx.shot()
        got = chart_pairs(d, "Column chart")
        ctx.check(set(got) == set(want["categories"]) and all(near(got[k], v) for k, v in want["categories"].items()),
                  f"column chart data {got}, expected {want['categories']}")


# ------------------------------------------------------------------ D70
@journey("D70", "Top N: table CustomerID x Sum of Amount, Top 5 by Sum of Amount, sorted descending", "report")
def d70(d, ctx):
    from daily.j_report import table_grid
    rows = ud.write_orders_csv(ctx.data / "orders.csv")
    want = ue.d70(rows)
    with ctx.step("build_table"):
        load_file(d, ctx.data / "orders.csv")
        add_visual(d, "table", {"Fields": "CustomerID"}, "orders")
        ensure_field(d, "orders", "Amount")
        d.drag("name=reportFieldName_Amount", "name=visualFieldDrop_Fields")
        d.wait("idle")
        ctx.shot()
    def pick(combo: str, label: str) -> None:
        d.click(f"name={combo}")
        d.wait("idle")
        try:
            d.click(f"text={label} index=0")
        except Exception:
            d.click(f"text={label}")
        d.wait("idle")
    with ctx.step("top_5_filter_on_this_visual"):
        pick("filterScopeCombo", "Selected visual")
        pick("pageFilterFieldCombo", "orders · CustomerID")
        d.click("name=pageFilterOperatorCombo")
        d.wait("idle")
        entries = re.findall(r'ItemDelegate\w* "([^"]+)"', common.text_of(d))
        ctx.check("Top N" in entries, f"app defect: the Filters pane offers no Top N condition for the field CustomerID of a table visual; conditions offered: {entries}")
        d.key("Escape")
        d.wait("idle")
        pick("pageFilterOperatorCombo", "Top N")
        pick("topNOrderByCombo", "Sum of Amount")
        d.type("name=topNCountSpin", str(want["rows"]), clear=True)
        d.key("Return")
        d.wait("idle")
        d.click("name=applyFieldFilterButton")
        d.wait("idle")
        ctx.shot()
    with ctx.step("sort_descending"):
        for _ in range(2):
            d.click("name=tableHeaderSort_Table_1")
            d.wait("idle")
            got = [(r[0]["text"], num(r[1]["text"])) for r in table_grid(d) if len(r) > 1]
            if [a for _, a in got] == sorted((a for _, a in got), reverse=True) and len(got) > 1:
                break
        ctx.shot()
        ctx.check(len(got) == want["rows"], f"the table has {len(got)} rows {got}, expected {want['rows']}")
        ctx.check([c for c, _ in got] == [c for c, _ in want["top"]] and all(near(a, w) for (_, a), (_, w) in zip(got, want["top"])),
                  f"table rows {got}, expected the 5 largest customers {want['top']}")
