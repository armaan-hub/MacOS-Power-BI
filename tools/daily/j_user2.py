"""D71-D82 (UX10.1): twelve more whole jobs a person does. Expected values come from user_expect2.py (committed before the first run);
a failing step is an app defect, a missing feature or a driver gap, never a reason to change an expectation.
Every step is real input through the ribbon, menus and panes; the app's own Python is never called."""

from __future__ import annotations

import csv
import re
import time
from pathlib import Path

from daily import pixels
from daily import user_data as ud
from daily import user_data2 as u
from daily import user_expect2 as ue
from daily.core import journey
from daily.j_clean import apply_close, data_type, menu, operation_ok, steps
from daily.j_model import commit_measure, make_measure
from daily.j_report import table_grid, table_texts
from daily.j_user import (add_custom_column, card_value, chart_pairs, click_bar, click_slicer, editor_wide, file_save_as, matrix_grid,
                          matrix_headers, names, near, page_filter, pick_column, remove_rows_menu, status_line)
from daily.ui import (add_visual, card_texts, chart_table, combo_pick, data_view, ensure_field, goto, num, pane_table,
                      qml_combo_pick, select_table)
from journeys import common


# ------------------------------------------------------------------ helpers
def same(got: dict, want: dict) -> bool:
    return set(got) == set(want) and all(near(got[k], v) for k, v in want.items())


def split_button(d, name: str, action: str) -> None:
    """Open the arrow half (right 12 px) of a split ribbon button and click the menu action."""
    found = re.search(rf"#{name} .*?@-?\d+,-?\d+ (\d+)x(\d+)", common.text_of(d, f"name={name}"))
    width, height = (int(found.group(1)), int(found.group(2))) if found else (105, 23)
    d.click(f"name={name}", offset=(width - 6, height // 2))
    d.wait("idle")
    d.click(f"name=menu_action:{action}")
    d.wait("idle")


def open_editor(d, path: Path) -> None:
    common.transform_csv(d, path)


def load(d, path: Path) -> None:
    common.open_csv(d, path)
    d.click("name=navigatorLoadButton")
    d.wait("idle", timeout=common.wait_cap(60))


def drag_field(d, table: str, field: str, well: str) -> None:
    # with one table the selector is disabled and already shows it: nothing to pick
    if not re.search(rf'QQuickText "{re.escape(table)}"', common.text_of(d, "name=reportTableSelector")):
        pane_table(d, table)
    ensure_field(d, table, field)
    d.drag(f"name=reportFieldName_{field}", f"name=visualFieldDrop_{well}")
    d.wait("idle")


def new_visual(d, vtype: str) -> None:
    goto(d, "Report")
    common.click_named(d, "ribbonTab_Home")
    d.click("name=ribbonCommand_insert.newVisual")
    d.wait("idle")
    d.click(f"name=visualTypeButton_{vtype}")
    d.wait("idle")


def relate(d, many: tuple[str, str], one: tuple[str, str], cross: str | None = None, active: bool = True,
           shot: Path | None = None) -> None:
    """Model view > Manage relationships > New relationship: tables, columns, cross-filter direction, active box, Save."""
    goto(d, "Model")
    d.click("name=modelManageRelationshipsButton")
    d.wait("visible", "class=QPushButton window=Manage relationships text=New relationship", timeout=30)
    d.click("class=QPushButton window=Manage relationships text=New relationship")
    d.wait("idle")
    win = "class=QComboBox window=Manage relationships index="
    combo_pick(d, win + "0", many[0])
    combo_pick(d, win + "1", many[1])
    combo_pick(d, win + "2", one[0])
    combo_pick(d, win + "3", one[1])
    if cross:
        combo_pick(d, win + "5", cross)
    if not active:
        d.click("class=QCheckBox window=Manage relationships", offset=(8, 10))  # only the box and its text take the click
        d.wait("idle")
    d.click("class=QPushButton window=Manage relationships text=Add relationship")
    d.wait("idle")
    if shot is not None:
        d.shot(shot, target="window=Manage relationships")
    d.click("class=QPushButton window=Manage relationships text=Save")
    d.wait("gone", "text=Add relationship", timeout=30)
    d.wait("idle")


def measure(d, ctx, formula: str) -> None:
    goto(d, "Report")
    make_measure(d, ctx, formula)
    commit_measure(d)


def calendar_table(d, ctx, first: str, last: str, columns: list[str]) -> None:
    """Modeling > New table Calendar = CALENDAR(..), then one calculated column per entry."""
    goto(d, "Data")
    common.click_named(d, "ribbonTab_Modeling")
    d.click("name=ribbonCommand_model.newCalculatedTable")
    d.wait("visible", "name=formulaBarEditor", timeout=10)
    y1, m1, d1 = (int(x) for x in first.split("-"))
    y2, m2, d2 = (int(x) for x in last.split("-"))
    d.type("name=formulaBarEditor", f"Calendar = CALENDAR(DATE({y1},{m1},{d1}), DATE({y2},{m2},{d2}))", clear=True)
    d.wait("idle")
    commit_measure(d)
    for formula in columns:
        goto(d, "Data")
        select_table(d, "Calendar")
        common.click_named(d, "ribbonTab_Modeling")
        d.click("name=ribbonCommand_model.newCalculatedColumn")
        d.wait("visible", "name=formulaBarEditor", timeout=30)
        d.type("name=formulaBarEditor", formula, clear=True)
        d.wait("idle")
        commit_measure(d)


def drag_measure(d, name: str, well: str) -> None:
    """Drag a measure from the Data pane: it is listed under its home table, so open table nodes until it shows."""
    entry = f"reportFieldName___dax_measure__:{name}"
    for table in names(d, "fieldTable_"):
        if f"#{entry} " in common.text_of(d):
            break
        d.click(f"name={table}")
        d.wait("idle")
    d.drag(f"name={entry}", f"name=visualFieldDrop_{well}")
    d.wait("idle")


def focus_table(d) -> None:
    """Visual header > Focus mode: the table fills the canvas, so all 12 rows are drawn."""
    d.click("name=visualHeader_focus")
    d.wait("idle")


def rows_by_first(d, name: str = "Table") -> dict[str, list[str]]:
    return {r[0]["text"]: [c["text"] for c in r[1:]] for r in table_grid(d, name) if r}


def card_name(d) -> str:
    found = names(d, "chartCard_")
    if not found:
        raise AssertionError("no chart on the page")
    return found[0].removeprefix("chartCard_")


def select_chart(d) -> str:
    card = card_name(d)
    d.click(f"name=chartCard_{card}", offset=(4, 4))
    d.wait("idle")
    return card


def chart_rows(d) -> list[tuple[str, float]]:
    select_chart(d)
    rows = [(r[0], num(r[1])) for r in chart_table(d)]
    d.click("name=visualHeader_back")
    d.wait("idle")
    return rows


def set_title(d, title: str) -> None:
    select_chart(d)
    d.click("name=visualTab_format")
    d.wait("idle")
    d.click("name=formatTabGeneral")
    d.wait("idle")
    d.type("name=visualProperty_title", title, clear=True)
    d.key("Return", on="name=visualProperty_title")
    d.wait("idle")


def title_text(d) -> str:
    found = re.findall(r'chartTitleText "([^"]*)"', common.text_of(d))
    return found[0] if found else ""


# ------------------------------------------------------------------ D71
@journey("D71", "Export clean-up: split Place, conditional Size, Group By two aggregations", "clean")
def d71(d, ctx):
    want = ue.d71(u.write_places(ctx.data / "places.csv"))
    with ctx.step("split_place_by_hyphen"):
        open_editor(d, ctx.data / "places.csv")
        common.click_tab(d, "Home")
        pick_column(d, 1)
        menu(d, 2, "Split Column", "By Delimiter...")
        d.wait("visible", "name=splitDelimiterCombo", timeout=30)
        combo_pick(d, "splitDelimiterCombo", "--Custom--")
        d.type("name=splitCustomDelimiterEdit", "-", clear=True)
        d.click("name=splitOkButton")
        d.wait("gone", "name=splitOkButton", timeout=common.wait_cap(30))
        d.wait("idle")
        ctx.check(any("Split" in s for s in steps(d)), f"steps {steps(d)}")
    with ctx.step("rename_second_part_country"):
        common.click_tab(d, "Transform")
        pick_column(d, 2)
        d.click("name=powerQueryCommand_rename_column")
        d.wait("visible", "name=powerQueryStep_value_edit", timeout=30)
        d.type("name=powerQueryStep_value_edit", "Country", clear=True)
        operation_ok(d)
        ctx.check("Renamed Columns" in steps(d), f"steps {steps(d)}")
    with ctx.step("conditional_column_size"):
        common.click_tab(d, "Add Column")
        d.click("name=powerQueryCommand_conditional_column")
        d.wait("visible", "name=conditionalColumnNameEdit", timeout=30)
        d.type("name=conditionalColumnNameEdit", "Size", clear=True)
        combo_pick(d, "conditionalClauseColumn", "Amount")
        combo_pick(d, "conditionalClauseOperator", "is greater than or equal to")
        d.type("name=conditionalClauseTestValue index=0", "200", clear=True)
        d.type("name=conditionalClauseOutputValue index=0", "Big", clear=True)
        d.type("name=conditionalElseValue", "Small", clear=True)
        d.click("name=conditionalColumnOkButton")
        d.wait("gone", "name=conditionalColumnOkButton", timeout=30)
        d.wait("idle")
    with ctx.step("group_by_country_and_size"):
        common.click_tab(d, "Home")
        menu(d, 2, "Group By")
        d.wait("visible", "name=groupByOkButton", timeout=30)
        d.click("name=groupByAdvancedRadio")
        d.wait("idle")
        combo_pick(d, "groupByColumnCombo_0", "Country")
        d.click("name=groupByAddGrouping")
        d.wait("idle")
        combo_pick(d, "groupByColumnCombo_1", "Size")
        d.type("name=groupByNewName_0", "Total", clear=True)
        combo_pick(d, "groupByOperation_0", "Sum")
        combo_pick(d, "groupByAggColumn_0", "Amount")
        d.click("name=groupByAddAggregation")
        d.wait("idle")
        d.type("name=groupByNewName_1", "Orders", clear=True)
        combo_pick(d, "groupByOperation_1", "Count Rows")
        ctx.shot()
        d.click("name=groupByOkButton")
        d.wait("gone", "name=groupByOkButton", timeout=common.wait_cap(30))
        d.wait("idle")
        apply_close(d)
    with ctx.step("grouped_rows"):
        view = data_view(d)
        ctx.shot()
        ctx.check(view.names == ["Country", "Size", "Total", "Orders"], f"headers {view.names}")
        ctx.check(view.total_rows == want["rows"], f"Data view {view.page_range!r}, expected {want['rows']} rows")
        got = {(r[0], r[1]): (num(r[2]), num(r[3])) for r in view.rows}
        ctx.check(set(got) == set(want["groups"]) and all(near(got[k][0], v[0]) and got[k][1] == v[1] for k, v in want["groups"].items()),
                  f"app defect: group rows {got}, expected {want['groups']}")


# ------------------------------------------------------------------ D72
@journey("D72", "Budget sheet: Unpivot Other Columns, Remove Columns + Pivot Column Sum", "clean")
def d72(d, ctx):
    budget = u.write_budget(ctx.data / "budget_wide.csv")
    metrics = u.write_metrics(ctx.data / "metrics_long.csv")
    want = ue.d72(budget, metrics, u.MONTHS[:6])
    with ctx.step("unpivot_budget_and_rename_month"):
        open_editor(d, ctx.data / "budget_wide.csv")
        common.click_tab(d, "Transform")
        pick_column(d, 0)
        split_button(d, "powerQueryCommand_unpivot_columns", "Unpivot Other Columns")
        ctx.check(any("Unpivot" in s for s in steps(d)), f"steps {steps(d)}")
        pick_column(d, 1)
        d.click("name=powerQueryCommand_rename_column")
        d.wait("visible", "name=powerQueryStep_value_edit", timeout=30)
        d.type("name=powerQueryStep_value_edit", "Month", clear=True)
        operation_ok(d)
        apply_close(d)
    with ctx.step("metrics_remove_week"):
        open_editor(d, ctx.data / "metrics_long.csv")
        common.click_tab(d, "Home")
        pick_column(d, 1)
        menu(d, 0, "Remove Columns")
        ctx.check("Removed Columns" in steps(d), f"steps {steps(d)}")
    with ctx.step("pivot_metric_sum_value"):
        common.click_tab(d, "Transform")
        pick_column(d, 1)
        d.click("name=powerQueryCommand_pivot_column")
        d.wait("visible", "name=pivotOkButton", timeout=30)
        combo_pick(d, "pivotValuesColumnCombo", "Value")
        d.click("name=pivotAdvancedOptionsToggle")
        d.wait("idle")
        combo_pick(d, "pivotAggregationCombo", "Sum")
        ctx.shot()
        d.click("name=pivotOkButton")
        d.wait("gone", "name=pivotOkButton", timeout=common.wait_cap(30))
        d.wait("idle")
        apply_close(d)
    with ctx.step("metrics_rows"):
        view = data_view(d, "metrics_long")
        ctx.shot()
        ctx.check(set(view.names) == {"Store", "Units", "Revenue"}, f"headers {view.names}")
        ctx.check(view.total_rows == len(want["stores"]), f"Data view {view.page_range!r}, expected {len(want['stores'])} rows")
        i, j, k = (view.names.index(n) for n in ("Store", "Units", "Revenue"))
        got = {r[i]: (num(r[j]), num(r[k])) for r in view.rows}
        ctx.check(got == want["stores"], f"app defect: pivot rows {got}, expected {want['stores']}")
    with ctx.step("budget_rows_and_matrix"):
        view = data_view(d, "budget_wide")
        ctx.check(view.total_rows == want["budget_rows"], f"Data view {view.page_range!r}, expected {want['budget_rows']} rows")
        ctx.check(view.names == ["Account", "Month", "Value"], f"headers {view.names}")
        goto(d, "Report")
        pane_table(d, "budget_wide")
        add_visual(d, "matrix", {"Rows": "Account", "Columns": "Month", "Values": "Value"}, "budget_wide")
        ctx.shot()
        header = matrix_headers(d)
        rows = {r[0]: r for r in matrix_grid(d).values() if 0 in r}
        got = {(a, m): num(rows[a][c]) for a in rows for c, m in header.items() if m in u.MONTHS[:6] and c in rows[a]}
        ctx.check(same(got, want["cells"]), f"app defect: matrix has {len(got)} month cells (headers {header}); first wrong "
                  f"{[(k, got.get(k), v) for k, v in want['cells'].items() if got.get(k) != v][:3]}")


# ------------------------------------------------------------------ D73
@journey("D73", "Wrong types: Replace Errors with 0, Remove Errors, card sum", "clean")
def d73(d, ctx):
    want = ue.d73(u.write_invoices(ctx.data / "invoices.csv"))
    with ctx.step("amount_to_decimal"):
        open_editor(d, ctx.data / "invoices.csv")
        editor_wide(d)
        common.click_tab(d, "Home")
        pick_column(d, 1)
        data_type(d, "Decimal Number")
        ctx.check(any("Type" in s for s in steps(d)), f"steps {steps(d)}")
        ctx.shot()
    with ctx.step("replace_errors_with_0"):
        common.click_tab(d, "Home")  # Replace Values (with Replace Errors under its arrow) is on the Home tab
        pick_column(d, 1)
        split_button(d, "powerQueryCommand_replace_value", "Replace Errors")
        d.wait("visible", "name=replaceErrorsValueEdit", timeout=30)
        d.type("name=replaceErrorsValueEdit", "0", clear=True)
        d.click("name=replaceErrorsOkButton")
        d.wait("gone", "name=replaceErrorsOkButton", timeout=common.wait_cap(30))
        d.wait("idle")
        ctx.check(any("Replaced Errors" in s for s in steps(d)), f"steps {steps(d)}")
    with ctx.step("qty_whole_number_remove_errors"):
        common.click_tab(d, "Home")
        pick_column(d, 2)
        data_type(d, "Whole Number")
        pick_column(d, 2)
        remove_rows_menu(d, "Remove Errors")
        ctx.check(any("Removed Errors" in s for s in steps(d)), f"steps {steps(d)}")
        apply_close(d)
    with ctx.step("rows_and_no_error_cell"):
        view = data_view(d)
        ctx.shot()
        ctx.check(view.total_rows == want["rows"], f"app defect: Data view {view.page_range!r}, expected {want['rows']} rows")
        ctx.check(not any("Error" in c for r in view.rows for c in r), "app defect: an Error cell is still shown")
    with ctx.step("card_sum_amount"):
        add_visual(d, "card", {"Fields": "Amount"}, "invoices")
        ctx.shot()
        ctx.check(near(card_value(d), want["sum"]), f"app defect: card {card_texts(d)}, expected {want['sum']}")


# ------------------------------------------------------------------ D74
@journey("D74", "Star model: two relationships, two measures, chart, slicer, matrix with a measure", "model")
def d74(d, ctx):
    files = u.write_star(ctx.data)
    want = ue.d74(files["customers"], files["products"], files["orders2"])
    with ctx.step("load_three_tables"):
        for name in ("orders2", "customers", "products"):
            load(d, ctx.data / f"{name}.csv")
    with ctx.step("two_relationships"):
        relate(d, ("orders2", "CustomerID"), ("customers", "CustomerID"))
        relate(d, ("orders2", "ProductID"), ("products", "ProductID"))
        ctx.shot()
    with ctx.step("measures_and_cards"):
        goto(d, "Report")
        pane_table(d, "orders2")
        measure(d, ctx, "Total = SUM(orders2[Amount])")
        measure(d, ctx, 'Online Total = CALCULATE([Total], customers[Segment] = "Online")')
        goto(d, "Report")
        add_visual(d, "card", {"Fields": "__dax_measure__:Total"}, "orders2")
        add_visual(d, "card", {"Fields": "__dax_measure__:Online Total"}, "orders2", new=True)

    def check_view(view: dict, when: str) -> None:
        got = [card_value(d, 0), card_value(d, 1)]
        ctx.check(near(got[0], view["total"]) and near(got[1], view["online"]),
                  f"app defect: cards {card_texts(d)} {when}, expected {view['total']} and {view['online']}")
        chart = dict(chart_rows(d))
        ctx.check(same(chart, view["categories"]), f"app defect: column chart {chart} {when}, expected {view['categories']}")

    with ctx.step("column_chart_category_by_amount"):
        new_visual(d, "column")
        drag_field(d, "products", "Category", "X_axis")
        drag_field(d, "orders2", "Amount", "Y_axis")
        ctx.shot()
        check_view(want["all"], "with no slicer choice")
    with ctx.step("slicer_country"):
        new_visual(d, "slicer")
        drag_field(d, "customers", "Country", "Fields")
        click_slicer(d, want["country"])
        ctx.shot()
        check_view(want["picked"], f"with Country {want['country']}")
    with ctx.step("slicer_cleared"):
        click_slicer(d, want["country"])
        check_view(want["all"], "after clearing the slicer")
    with ctx.step("matrix_segment_by_category_with_measure"):
        new_visual(d, "matrix")
        drag_field(d, "customers", "Segment", "Rows")
        drag_field(d, "products", "Category", "Columns")
        after_columns = status_line(d)
        ctx.shot()
        drag_measure(d, "Total", "Values")
        ctx.shot()
        header = matrix_headers(d)
        rows = {r[0]: r for r in matrix_grid(d).values() if 0 in r}
        got = {(s, c_name): num(rows[s][c]) for s in rows for c, c_name in header.items()
               if c_name in ud.CATEGORIES and rows[s].get(c)}
        refused = "bound to another table" in after_columns
        kind = "missing feature: a Matrix cannot take Rows and Columns from two related tables;" if refused else "app defect:"
        ctx.check(same(got, want["cells"]), f"{kind} matrix cells {got} (headers {header}, status {status_line(d)!r}), expected {want['cells']}; after adding Category to Columns the status said {after_columns!r}")


# ------------------------------------------------------------------ D75
@journey("D75", "Bridge table with a Both-direction relationship: balance per person, total counts joint accounts once", "model")
def d75(d, ctx):
    files = u.write_bridge(ctx.data)
    want = ue.d75(files["accounts"], files["people"], files["bridge"])
    with ctx.step("load_three_tables"):
        for name in ("accounts", "people", "bridge"):
            load(d, ctx.data / f"{name}.csv")
    with ctx.step("relationships_one_both"):
        relate(d, ("bridge", "PersonID"), ("people", "PersonID"))
        relate(d, ("bridge", "AccountID"), ("accounts", "AccountID"), cross="Both")
        ctx.shot()
    with ctx.step("table_name_by_balance_with_totals"):
        new_visual(d, "table")
        drag_field(d, "people", "Name", "Fields")
        drag_field(d, "accounts", "Balance", "Fields")
        d.click("name=visualTab_format")
        d.wait("idle")
        d.click("name=visualPropertyToggle_table_totals")
        d.wait("idle")
        ctx.shot()
    with ctx.step("each_person_and_total"):
        focus_table(d)  # driver: eight people do not fit the default card, and only drawn rows can be read
        ctx.shot()
        rows = rows_by_first(d)
        got = {k: num(v[0]) for k, v in rows.items() if k in want["people"] and v and v[0]}
        refused = "related-table field needs" in status_line(d)
        kind = "missing feature: a Table cannot sum a related table's column without a measure;" if refused else "app defect:"
        ctx.check(same(got, want["people"]), f"{kind} per-person sums {got} (status {status_line(d)!r}), expected {want['people']}")
        texts = table_texts(d)
        at = texts.index("Total") if "Total" in texts else -1
        ctx.check(at >= 0 and near(num(texts[at + 1]), want["total"]),
                  f"app defect: Total row {texts[at:at + 2] if at >= 0 else 'missing'}, expected {want['total']} (sum of rows would be {want['sum_of_rows']})")


# ------------------------------------------------------------------ D76
@journey("D76", "Role-playing date: active OrderDate, inactive ShipDate with USERELATIONSHIP", "model")
def d76(d, ctx):
    want = ue.d76(u.write_shipments(ctx.data / "shipments.csv"))
    with ctx.step("load_shipments"):
        load(d, ctx.data / "shipments.csv")
    with ctx.step("calendar_and_month_column"):
        calendar_table(d, ctx, "2024-01-01", "2024-12-31", ["MonthNo = MONTH(Calendar[Date])"])
    with ctx.step("active_and_inactive_relationship"):
        relate(d, ("shipments", "OrderDate"), ("Calendar", "Date"))
        relate(d, ("shipments", "ShipDate"), ("Calendar", "Date"), active=False, shot=ctx.out / "D76_second_relationship.png")
        ctx.shot()
    with ctx.step("measures"):
        measure(d, ctx, "Ordered = SUM(shipments[Amount])")
        measure(d, ctx, "Shipped = CALCULATE([Ordered], USERELATIONSHIP(shipments[ShipDate], Calendar[Date]))")
    with ctx.step("table_monthno_ordered_shipped"):
        new_visual(d, "table")
        drag_field(d, "Calendar", "MonthNo", "Fields")
        for name in ("Ordered", "Shipped"):
            drag_measure(d, name, "Fields")
        focus_table(d)
        ctx.shot()
        rows = rows_by_first(d)
        got = {int(k): (num(v[0]), num(v[1])) for k, v in rows.items() if k.isdigit() and len(v) > 1 and v[0] and v[1]}
        ctx.check(set(got) == set(want["months"]) and all(near(got[m][0], o) and near(got[m][1], s) for m, (o, s) in want["months"].items()),
                  f"app defect: table rows {sorted(got.items())[:4]} ({len(got)} rows; status {status_line(d)!r}), "
                  f"expected {sorted(want['months'].items())[:4]}")


# ------------------------------------------------------------------ D77
@journey("D77", "Year to date: Calendar marked as date table, YTD and last year", "model")
def d77(d, ctx):
    want = ue.d77(u.write_two_years(ctx.data / "sales_two_years.csv"))
    with ctx.step("load_two_years"):
        load(d, ctx.data / "sales_two_years.csv")
    with ctx.step("calendar_year_and_month"):
        calendar_table(d, ctx, "2023-01-01", "2024-12-31", ["YearNo = YEAR(Calendar[Date])", "MonthNo = MONTH(Calendar[Date])"])
    with ctx.step("mark_as_date_table"):
        goto(d, "Data")
        select_table(d, "Calendar")
        common.click_named(d, "ribbonTab_Table tools")
        d.click("name=ribbonCommand_model.markDateTable")
        d.wait("visible", "class=QPushButton text=Mark as date table", timeout=20)
        combo_pick(d, "class=QComboBox window=Mark as date table index=0", "Calendar")
        combo_pick(d, "class=QComboBox window=Mark as date table index=1", "Date")
        ctx.shot()
        d.click("class=QPushButton text=Mark as date table")
        d.wait("gone", "class=QPushButton text=Mark as date table", timeout=20)
        d.wait("idle")
    with ctx.step("relationship_and_measures"):
        relate(d, ("sales_two_years", "Date"), ("Calendar", "Date"))
        measure(d, ctx, "Rev = SUM(sales_two_years[Revenue])")
        measure(d, ctx, "YTD = TOTALYTD([Rev], Calendar[Date])")
        measure(d, ctx, "LY = CALCULATE([Rev], SAMEPERIODLASTYEAR(Calendar[Date]))")
    with ctx.step("table_with_page_filter_2024"):
        new_visual(d, "table")
        drag_field(d, "Calendar", "MonthNo", "Fields")
        for name in ("Rev", "YTD", "LY"):
            drag_measure(d, name, "Fields")
        ensure_field(d, "Calendar", "YearNo")
        page_filter(d, "Calendar · YearNo", "is", "2024")
        focus_table(d)
        ctx.shot()
    with ctx.step("twelve_by_three_values"):
        rows = rows_by_first(d)
        got = {int(k): tuple(num(x) if x else None for x in v[:3]) for k, v in rows.items() if k.isdigit()}
        wrong = [(m, got.get(m), want["months"][m]) for m in want["months"]
                 if m not in got or len(got[m]) < 3 or any(g is None or not near(g, w) for g, w in zip(got[m], want["months"][m]))]
        ctx.check(not wrong and len(got) == 12, f"app defect: {len(got)} rows; wrong (month, got, expected) {wrong[:3]}; status {status_line(d)!r}")


# ------------------------------------------------------------------ D78
@journey("D78", "Report polish: Sort by column, sort ascending, title, colour rule, Executive theme, reopen", "report")
def d78(d, ctx):
    want = ue.d78(u.write_month_orders(ctx.data / "orders_months.csv"))
    project = ctx.data / "d78_saved.npa"
    title = "Amount by month"
    months = [m for m, _ in want["months"]]

    def check_order(when: str) -> None:
        got = chart_rows(d)
        ctx.check([g[0] for g in got] == months and all(near(g[1], w[1]) for g, w in zip(got, want["months"])),
                  f"app defect: {when} the chart rows are {got}, expected Jan..Dec {want['months'][:3]}")

    def coloured() -> list[str]:
        rows = {r[0]["text"]: r[1]["bg"] for r in table_grid(d) if len(r) > 1}
        top = max(want["regions"], key=want["regions"].get)
        return sorted(k for k, bg in rows.items() if k in want["regions"] and bg == rows.get(top))

    def bar_colour(tag: str) -> tuple:
        path = ctx.out / f"D78_bars_{tag}.png"
        d.shot(path, target=f"name=chartCard_{card_name(d)}")
        ctx.pngs.append(str(path))
        return pixels.dominant_colour(pixels.load(path))

    with ctx.step("load_and_sort_by_column"):
        load(d, ctx.data / "orders_months.csv")
        goto(d, "Data")
        d.click("name=dataColumnHeaderName_1")
        d.wait("idle")
        common.click_named(d, "ribbonTab_Column tools")
        d.click("name=columnToolsSortBy")
        d.wait("idle")
        d.click("text=MonthNo index=0")
        d.wait("idle")
        ctx.check('"MonthNo"' in common.text_of(d, "name=columnToolsSortBy"), f"Sort by column does not show MonthNo: {status_line(d)!r}")
        ctx.shot()
    with ctx.step("column_chart_sorted_by_category"):
        add_visual(d, "column", {"X_axis": "MonthName", "Y_axis": "Amount"}, "orders_months")
        for item in ("visualHeader_sortByCategory", "visualHeader_sortAsc"):
            select_chart(d)
            d.click("name=visualHeader_more")
            d.wait("idle")
            d.click(f"name={item}")
            d.wait("idle")
        ctx.shot()
        check_order("after Sort ascending")
    with ctx.step("title"):
        set_title(d, title)
        ctx.check(title_text(d) == title, f"chart title {title_text(d)!r}, expected {title!r}")
    with ctx.step("table_colour_rule"):
        new_visual(d, "table")
        drag_field(d, "orders_months", "Region", "Fields")
        drag_field(d, "orders_months", "Amount", "Fields")
        d.click("name=visualTab_format")
        d.wait("idle")
        d.click("name=formatTabVisual")  # the pane stays on General, where the title was typed
        d.wait("idle")
        d.click("name=visualPropertyToggle_cf_background")
        d.wait("idle")
        qml_combo_pick(d, "formatProp_cf_background_style", "Rules")
        d.key("down", on="name=formatProp_cf_background_rule_action")
        d.wait("idle")
        d.type("name=visualProperty_cf_background_r0_value", str(want["threshold"]), clear=True)
        d.key("Return", on="name=visualProperty_cf_background_r0_value")
        d.wait("idle")
        ctx.shot()
        ctx.check(coloured() == want["coloured"], f"app defect: coloured rows {coloured()}, expected {want['coloured']}")
    with ctx.step("executive_theme"):
        before = bar_colour("before_theme")
        common.click_named(d, "ribbonTab_View")
        d.click("name=ribbonCommand_theme.executive")
        d.wait("idle")
        themed = bar_colour("themed")
        ctx.check(themed != before, f"app defect: View > Executive theme left the bar colour at {before}")
        ctx.shot()
    with ctx.step("save_new_reopen"):
        file_save_as(d, project)
        ctx.check(project.exists(), "the project file was not written")
        d.click("name=ribbonTab_File")
        d.wait("idle")
        d.click("name=ribbonCommand_project.new")
        d.wait("idle", timeout=30)
        d.click("name=ribbonTab_File")
        d.wait("idle")
        d.files(project)
        d.click("name=ribbonCommand_project.open")
        d.wait("idle", timeout=60)
        d.wait("visible", "name=workspaceNavigationButton_Report", timeout=common.wait_cap(60))
        goto(d, "Report")
        ctx.shot()
    with ctx.step("same_after_reopen"):
        ctx.check(title_text(d) == title, f"app defect: title after reopen {title_text(d)!r}")
        ctx.check(coloured() == want["coloured"], f"app defect: coloured rows after reopen {coloured()}, expected {want['coloured']}")
        again = bar_colour("reopened")
        ctx.check(again == themed, f"app defect: bar colour after reopen {again}, themed {themed}")
        check_order("after reopen")


# ------------------------------------------------------------------ D79
@journey("D79", "Drill to Year, down into 2024 quarters, up, then export the chart's data", "report")
def d79(d, ctx):
    want = ue.d79(ud.write_orders_csv(ctx.data / "orders.csv"))
    target = ctx.data / "chart.csv"

    def level() -> dict:
        return dict(chart_rows(d))

    with ctx.step("build_chart_and_drill_to_year"):
        load(d, ctx.data / "orders.csv")
        add_visual(d, "column", {"X_axis": "OrderDate", "Y_axis": "Amount"}, "orders")
        for _ in range(4):
            if set(level()) == set(want["years"]):
                break
            select_chart(d)
            d.click("name=visualHeader_drillUp")
            d.wait("idle")
        got = level()
        ctx.check(same(got, want["years"]), f"app defect: year level {got}, expected {want['years']}")
    with ctx.step("drill_down_from_2024"):
        card = select_chart(d)
        d.click("name=visualHeader_drillMode")
        d.wait("idle")
        click_bar(d, ctx, card, "2024")
        ctx.shot()
        got = level()
        ctx.check(same(got, want["quarters_2024"]), f"app defect: after drilling from 2024 the chart holds {got}, expected {want['quarters_2024']}")
    with ctx.step("drill_up"):
        select_chart(d)
        d.click("name=visualHeader_drillUp")
        d.wait("idle")
        got = level()
        ctx.check(same(got, want["years"]), f"app defect: after drill up {got}, expected {want['years']}")
    with ctx.step("more_options_export_data"):
        select_chart(d)
        d.click("name=visualHeader_more")
        d.wait("idle")
        text = common.text_of(d)
        ctx.shot()
        ctx.check('"Show as table"' in text, "the More options menu did not open")
        ctx.check('"Export data"' in text, "missing feature: the chart's More options menu has no Export data")
        d.files(target)
        d.click("name=visualHeader_exportData")
        d.wait("idle", timeout=30)
        ctx.check(target.exists(), "app defect: no chart.csv was written")
        rows = list(csv.reader(target.read_text(encoding="utf-8-sig").splitlines()))[1:]
        got = {r[0]: float(r[-1].replace(",", "")) for r in rows if r}
        ctx.check(same(got, want["years"]), f"app defect: chart.csv holds {got}, expected {want['years']}")


# ------------------------------------------------------------------ D80
@journey("D80", "Change your mind: retitle, delete the chart, Ctrl+Z and Ctrl+Y", "report")
def d80(d, ctx):
    want = ue.d80(ud.write_orders_csv(ctx.data / "orders.csv"))
    title = "My regions"

    def has_chart() -> bool:
        return bool(names(d, "chartCard_"))

    def key(chord: str) -> None:
        d.key(chord)
        d.wait("idle")

    with ctx.step("card_and_chart"):
        load(d, ctx.data / "orders.csv")
        add_visual(d, "card", {"Fields": "Amount"}, "orders")
        add_visual(d, "column", {"X_axis": "Region", "Y_axis": "Amount"}, "orders", new=True)
        ctx.check(near(card_value(d), want["total"]), f"app defect: card {card_texts(d)}, expected {want['total']}")
        got = dict(chart_rows(d))
        ctx.check(same(got, want["regions"]), f"app defect: chart {got}, expected {want['regions']}")
    with ctx.step("new_title"):
        ctx.state["old"] = title_text(d)
        set_title(d, title)
        ctx.check(title_text(d) == title, f"chart title {title_text(d)!r}, expected {title!r}")
    with ctx.step("delete_chart"):
        select_chart(d)
        key("Delete")
        if has_chart():
            common.click_named(d, "ribbonTab_Home")
            d.click("name=ribbonCommand_format.cut")
            d.wait("idle")
            ctx.state["note"] = "OI-140: the Delete key did nothing, Cut used"
        ctx.shot()
        ctx.check(not has_chart(), "app defect: neither the Delete key nor Cut removes the chart")
    with ctx.step("undo_brings_chart_back"):
        key("Ctrl+Z")
        ctx.shot()
        ctx.check(has_chart(), "missing feature: Ctrl+Z does not bring the deleted chart back (no Undo)" + f" {ctx.state.get('note', '')}")
        ctx.check(title_text(d) == title, f"app defect: title after undo {title_text(d)!r}, expected {title!r}")
        got = dict(chart_rows(d))
        ctx.check(same(got, want["regions"]), f"app defect: chart after undo {got}, expected {want['regions']}")
    with ctx.step("undo_again_old_title"):
        key("Ctrl+Z")
        ctx.check(title_text(d) == ctx.state["old"], f"app defect: title {title_text(d)!r}, expected the old title {ctx.state['old']!r}")
    with ctx.step("redo_twice"):
        key("Ctrl+Y")
        ctx.check(title_text(d) == title, f"app defect: title after redo {title_text(d)!r}, expected {title!r}")
        key("Ctrl+Y")
        ctx.check(not has_chart(), "app defect: the second redo did not remove the chart again")
    with ctx.step("undo_chart_back"):
        key("Ctrl+Z")
        ctx.check(has_chart(), "app defect: Ctrl+Z did not bring the chart back")


# ------------------------------------------------------------------ D81
@journey("D81", "Rename a field in use: Region > Area, Amount > Sales; visuals keep their numbers", "model")
def d81(d, ctx):
    want = ue.d80(ud.write_orders_csv(ctx.data / "orders.csv"))

    def numbers(when: str) -> None:
        ctx.check(near(card_value(d), want["total"]), f"app defect: card {card_texts(d)} {when}, expected {want['total']}")
        got = dict(chart_rows(d))
        ctx.check(same(got, want["regions"]), f"app defect: chart {got} {when}, expected {want['regions']}")
        ctx.check(all(f"slicerItem_{r} " in common.text_of(d) for r in want["regions"]), f"app defect: the slicer lost its entries {when}")

    with ctx.step("build_page"):
        load(d, ctx.data / "orders.csv")
        add_visual(d, "column", {"X_axis": "Region", "Y_axis": "Amount"}, "orders")
        measure(d, ctx, "Total = SUM(orders[Amount])")
        goto(d, "Report")
        add_visual(d, "card", {"Fields": "__dax_measure__:Total"}, "orders", new=True)
        add_visual(d, "slicer", {"Fields": "Region"}, "orders", new=True)
        ctx.shot()
        numbers("before renaming")
    with ctx.step("rename_region_and_amount"):
        for old, new in (("Region", "Area"), ("Amount", "Sales")):
            ensure_field(d, "orders", old)
            d.click(f"name=reportFieldName_{old}", button="right")
            d.wait("idle")
            text = common.text_of(d)
            ctx.shot()
            ctx.check('"New measure"' in text, "the field's right-click menu did not open")
            ctx.check('"Rename"' in text, "missing feature: right-click on a field in the Data pane offers no Rename (only New measure, New column)")
            d.click("name=fieldMenuRename")  # driver: text=Rename also matches the labels inside the menu item
            d.wait("idle")
            d.type("name=fieldRenameInput", new, clear=True)  # driver: "focus=true" is not a locator key
            d.key("Return")
            d.wait("idle")
    with ctx.step("new_names_same_numbers"):
        text = common.text_of(d)
        ctx.check("reportFieldName_Area " in text and "reportFieldName_Sales " in text, "app defect: the field list does not show Area and Sales")
        numbers("after renaming")


# ------------------------------------------------------------------ D82
@journey("D82", "Large file: 100,000 rows, card, chart, slicer, page filter, each within the time limit", "report", timeout=360)
def d82(d, ctx):
    want = ue.d82(u.write_big(ctx.data / "big.csv"))
    seconds = ctx.state.setdefault("seconds", {})

    def timed(label: str, started: float, limit: float) -> None:
        seconds[label] = round(time.monotonic() - started, 1)
        print(f"D82 seconds {label} {seconds[label]}", flush=True)
        (ctx.out / "D82_seconds.txt").write_text("".join(f"{k} {v}\n" for k, v in seconds.items()), encoding="utf-8")
        ctx.check(seconds[label] <= limit, f"app defect: {label} took {seconds[label]} s, limit {limit:g} s")

    def numbers(view: dict, when: str) -> None:
        ctx.check(near(card_value(d), view["total"]), f"app defect: card {card_texts(d)} {when}, expected {view['total']}")
        got = dict(chart_rows(d))
        ctx.check(same(got, view["regions"]), f"app defect: chart {got} {when}, expected {view['regions']}")

    with ctx.step("load_to_data_view"):
        opened = time.monotonic()
        d.click("name=ribbonCommandPrimary_data.openPicker")
        d.files(ctx.data / "big.csv")
        d.click("name=getDataSource_Text/CSV")
        d.click("name=getDataConnectButton")
        # a large file offers only Load and Cancel (no Transform Data), so wait for Load to become usable
        d.wait("visible", "name=navigatorLoadButton", timeout=240)
        for _ in range(120):
            if "[disabled]" not in common.text_of(d, "name=navigatorLoadButton"):
                break
            time.sleep(1)
        print(f"D82 seconds navigator_preview {time.monotonic() - opened:.1f}", flush=True)
        seconds["navigator_preview"] = round(time.monotonic() - opened, 1)
        started = time.monotonic()
        d.click("name=navigatorLoadButton")
        d.wait("idle", timeout=120)
        # a large load ends with the modal "Large-data table summary"; the person closes it with OK
        d.click("class=QPushButton window=Large-data table summary text=OK")
        d.wait("idle")
        view = data_view(d)
        timed("load", started, 60)
        ctx.shot()
        ctx.check(view.total_rows == want["rows"], f"app defect: Data view {view.page_range!r}, expected {want['rows']} rows")
    with ctx.step("card_sum_amount"):
        goto(d, "Report")
        started = time.monotonic()
        add_visual(d, "card", {"Fields": "Amount"}, "big")
        timed("card", started, 10)
        ctx.check("cannot show a large table" not in status_line(d),
                  f"missing feature: {status_line(d)!r}")
        ctx.check(near(card_value(d), want["all"]["total"]), f"app defect: card {card_texts(d)}, expected {want['all']['total']}")
    with ctx.step("column_chart_region"):
        started = time.monotonic()
        add_visual(d, "column", {"X_axis": "Region", "Y_axis": "Amount"}, "big", new=True)
        timed("chart", started, 10)
        ctx.shot()
        numbers(want["all"], "with no choice")
    with ctx.step("slicer_product"):
        add_visual(d, "slicer", {"Fields": "Product"}, "big", new=True)
        started = time.monotonic()
        click_slicer(d, want["product"])
        timed("slicer_pick", started, 10)
        ctx.shot()
        numbers(want["picked"], f"with Product {want['product']}")
    with ctx.step("page_filter_qty_over_5"):
        ensure_field(d, "big", "Qty")
        started = time.monotonic()
        page_filter(d, "big · Qty", "is greater than", "5")
        timed("page_filter", started, 10)
        ctx.shot()
        numbers(want["filtered"], f"with Product {want['product']} and Qty > 5")
