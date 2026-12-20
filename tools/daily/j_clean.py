"""D10-D26: cleaning in the Power Query editor. Only the first column of the preview is readable, so each journey puts
its target column first in the synthetic file, applies the step, closes and applies, and reads the Data view."""

from __future__ import annotations

from daily import data
from daily.core import journey
from daily.ui import combo_pick, data_view
from journeys import common
from journeys.j05_conditional_column import pick_column


def to_editor(d, path) -> None:
    common.transform_csv(d, path)


def select_first(d) -> None:
    first = common.preview_first_column(d)
    d.click(f"name=powerQueryDataPreview item={first[0].strip()}")


def steps(d) -> list[str]:
    pane = common.text_of(d, "name=powerQueryAppliedStepsPane")
    return [] if "powerQueryStepsEmptyState" in pane else common.row_labels(pane)


def command(d, tab: str, name: str) -> None:
    common.click_tab(d, tab)
    select_first(d)
    d.click(f"name={name}")
    d.wait("idle")


def apply_close(d) -> None:
    common.click_tab(d, "Home")
    d.click("name=powerQueryCloseApplyButton")
    d.wait("gone", "name=powerQueryCloseApplyButton", timeout=common.wait_cap(60))
    d.wait("idle")


def first_column(view) -> list[str]:
    return [row[0] for row in view.rows]


def menu(d, group: int, *actions: str) -> None:
    """Open the collapsed ribbon group <group> of the open tab and click the nested menu actions in order."""
    d.click(f"name=powerQueryRibbonCollapsedGroup index={group}")
    d.wait("idle")
    for action in actions:
        d.click(f"name=menu_action:{action}")
        d.wait("idle")


def not_probed(ctx, what: str) -> None:  # temporary: removed when every journey is driven
    raise AssertionError(f"driver gap: {what}")


def operation_ok(d) -> None:
    d.click("name=powerQueryOperationOkButton")
    d.wait("gone", "name=powerQueryOperationOkButton", timeout=common.wait_cap(30))
    d.wait("idle")


def filter_rows(d, column: str, operator: str, value: str) -> None:
    common.click_tab(d, "Transform")
    select_first(d)
    menu(d, 0, "Filter Rows")
    d.wait("visible", "name=powerQueryStep_value_edit", timeout=30)
    combo_pick(d, "powerQueryStep_column_combo", column)
    combo_pick(d, "powerQueryStep_option_combo", operator)
    d.type("name=powerQueryStep_value_edit", value, clear=True)
    operation_ok(d)


@journey("D10", "Remove Top Rows 2 + Use First Row as Headers (title block CSV)", "clean")
def d10(d, ctx):
    header, rows = data.write_title_block_csv(ctx.data / "t.csv")
    with ctx.step("demote_remove_top_promote"):
        to_editor(d, ctx.data / "t.csv")
        command(d, "Transform", "powerQueryCommand_demote_headers")  # the app promotes line 1 on import: give the title line back
        common.click_tab(d, "Home")
        select_first(d)
        menu(d, 1, "Remove Rows", "Remove Top Rows")
        d.type("name=powerQueryStep_value_edit", "2", clear=True)
        operation_ok(d)
        menu(d, 2, "Use First Row as Headers")
        got = steps(d)
        ctx.check("Removed Top Rows" in got and got[-1].startswith("Promoted Headers"), f"steps {got}")
    with ctx.step("headers_and_rows"):
        apply_close(d)
        view = data_view(d)
        ctx.check(view.names == header, f"headers {view.names}, expected {header}")
        ctx.check(view.total_rows == len(rows), f"{view.page_range!r}, expected {len(rows)} rows")
        ctx.check(first_column(view) == [r[0] for r in rows][:len(view.rows)], f"values {first_column(view)}")


@journey("D11", "Remove Columns + Rename a column: step names, headers", "clean")
def d11(d, ctx):
    rows = data.write_orders_csv(ctx.data / "orders.csv", 30)
    want_names = [("Client" if n == "CustomerId" else n) for n in data.ORDER_HEADER[1:]]
    with ctx.step("remove_columns"):
        to_editor(d, ctx.data / "orders.csv")
        common.click_tab(d, "Home")
        select_first(d)
        menu(d, 0, "Remove Columns")
        ctx.check("Removed Columns" in steps(d), f"steps {steps(d)}")
    with ctx.step("rename_column"):
        common.click_tab(d, "Transform")
        select_first(d)  # the first column is now CustomerId
        d.click("name=powerQueryCommand_rename_column")
        d.wait("visible", "name=powerQueryStep_value_edit", timeout=30)
        d.type("name=powerQueryStep_value_edit", "Client", clear=True)
        operation_ok(d)
        ctx.check("Renamed Columns" in steps(d), f"steps {steps(d)}")
        apply_close(d)
        view = data_view(d)
        ctx.check(view.names == want_names, f"headers {view.names}, expected {want_names}")
        ctx.check(first_column(view) == [r[1] for r in rows][:len(view.rows)], f"Client values {first_column(view)[:5]}")


@journey("D12", "Change Type text -> Whole Number: 0 error cells", "clean")
def d12(d, ctx):
    path = ctx.data / "nums.csv"
    rows = [[str(i * 3), f"2024-01-{i:02d}"] for i in range(1, 21)]
    data.write_csv(path, ["Num", "When"], rows)
    with ctx.step("change_type"):
        to_editor(d, path)
        command(d, "Transform", "powerQueryCommand_convert_type")
        ctx.check(any("Type" in s for s in steps(d)), f"steps {steps(d)}")
    with ctx.step("no_error_cells"):
        apply_close(d)
        view = data_view(d)
        ctx.check(view.total_rows == 20, f"{view.page_range!r}")
        ctx.check(first_column(view) == [r[0] for r in rows][:len(view.rows)], f"values {first_column(view)[:5]}")


@journey("D13", "Trim + Capitalize Each Word", "clean")
def d13(d, ctx):
    path = ctx.data / "names.csv"
    raw = ["  alpha beta ", "gamma delta", " EPSILON zeta  ", "eta theta", "iota"]
    data.write_csv(path, ["Name", "Id"], [[v, str(i)] for i, v in enumerate(raw)])
    with ctx.step("trim_and_proper"):
        to_editor(d, path)
        command(d, "Transform", "powerQueryCommand_trim_text")
        command(d, "Transform", "powerQueryCommand_proper_case_text")
        apply_close(d)
        got = first_column(data_view(d))
        want = [v.strip().title() for v in raw]
        ctx.check(got == want, f"Name column {got}, expected {want}")


@journey("D14", "Replace Values N/A -> null, then Remove Blank Rows", "clean")
def d14(d, ctx):
    path = ctx.data / "na.csv"
    rows = [["N/A" if i % 4 == 0 else f"K{i}", "" if i % 4 == 0 else str(i)] for i in range(1, 21)]
    data.write_csv(path, ["Key", "N"], rows)
    kept = [r for r in rows if r[0] != "N/A"]
    with ctx.step("replace_na_with_empty"):
        to_editor(d, path)
        common.click_tab(d, "Home")
        select_first(d)
        menu(d, 2, "Replace Values", "Replace Values")
        d.type("name=replaceValuesFind", "N/A", clear=True)
        d.click("name=replaceValuesOkButton")
        d.wait("gone", "name=replaceValuesOkButton", timeout=common.wait_cap(30))
        d.wait("idle")
        ctx.check("Replaced Value" in steps(d), f"steps {steps(d)}")
    with ctx.step("remove_blank_rows"):
        common.click_tab(d, "Home")
        select_first(d)
        menu(d, 1, "Remove Rows", "Remove Blank Rows")
        apply_close(d)
        view = data_view(d)
        ctx.check(view.total_rows == len(kept), f"{view.page_range!r}, expected {len(kept)} rows")
        ctx.check(first_column(view) == [r[0] for r in kept][:len(view.rows)], f"Key {first_column(view)}")


@journey("D15", "Split Column by Delimiter (comma): two columns", "clean")
def d15(d, ctx):
    with ctx.step("split"):
        ctx.gap("typing a delimiter into the Split Column dialog's editable combo does not reach the field (UX1.5 follow-up, see tools/journeys/j03)")


@journey("D16", "Merge Columns with '-'", "clean")
def d16(d, ctx):
    rows = data.write_orders_csv(ctx.data / "orders.csv", 30)
    with ctx.step("merge_columns"):
        to_editor(d, ctx.data / "orders.csv")
        common.click_tab(d, "Add Column")
        select_first(d)
        d.click("name=powerQueryCommand_merge_columns")
        d.wait("visible", "name=keepTransformColumnsList", timeout=30)
        d.type("name=powerQueryStep_value_edit", "RegionProduct", clear=True)
        d.type("name=splitColumnDelimiterEdit", "-", clear=True)
        for column in ("Region", "Product"):
            d.click(f"name=keepTransformColumnsList item={column}")
            d.key("space", on="name=keepTransformColumnsList")  # the click selects the row, Space ticks it
            d.wait("idle")
        operation_ok(d)
        apply_close(d)
        view = data_view(d)
        ctx.check("RegionProduct" in view.names, f"columns {view.names}")
        i = view.names.index("RegionProduct")
        want = [f"{r[2]}-{r[3]}" for r in rows][:len(view.rows)]
        ctx.check([row[i] for row in view.rows] == want, f"merged {[row[i] for row in view.rows][:4]} vs {want[:4]}")


@journey("D17", "Text filter begins with + number filter greater than", "clean")
def d17(d, ctx):
    path = ctx.data / "people.csv"
    rows = [[f"{'Al' if i % 3 == 0 else 'Bo'}{i:02d}", str(i * 7 % 50)] for i in range(1, 31)]
    data.write_csv(path, ["Name", "Score"], rows)
    kept = [r for r in rows if r[0].startswith("Al") and int(r[1]) > 20]
    with ctx.step("begins_with"):
        to_editor(d, path)
        filter_rows(d, "Name", "Begins with", "Al")
    with ctx.step("greater_than"):
        filter_rows(d, "Score", "Greater than", "20")
        apply_close(d)
        view = data_view(d)
        ctx.check(view.total_rows == len(kept), f"{view.page_range!r}, expected {len(kept)} rows")
        ctx.check(first_column(view) == [r[0] for r in kept][:len(view.rows)], f"Name {first_column(view)}")


@journey("D18", "Remove Duplicates on a key: row count", "clean")
def d18(d, ctx):
    path = ctx.data / "dups.csv"
    keys = [f"K{i % 7}" for i in range(30)]
    data.write_csv(path, ["Key", "N"], [[k, "1"] for k in keys])
    with ctx.step("remove_duplicates"):
        to_editor(d, path)
        common.click_tab(d, "Home")
        select_first(d)
        d.click("name=powerQueryRibbonCollapsedGroup index=1")
        d.wait("idle")
        d.click("name=menu_action:Remove Rows")
        d.wait("idle")
        d.click("name=menu_action:Remove Duplicates")
        d.wait("idle")
        apply_close(d)
        view = data_view(d)
        ctx.check(view.total_rows == 1, f"{view.page_range!r}, expected 1 row (all rows equal after dedupe of Key+N... computed {len(set((k, '1') for k in keys))})") \
            if len(set((k, "1") for k in keys)) == 1 else ctx.check(view.total_rows == len(set((k, "1") for k in keys)),
                                                                 f"{view.page_range!r}, expected {len(set((k, '1') for k in keys))} rows")


@journey("D19", "Group By Region, Sum of Amount: sums and the M text in the formula bar", "clean")
def d19(d, ctx):
    rows = data.write_orders_csv(ctx.data / "orders.csv", 40)
    want = data.sum_by(rows, "Region", "Amount")
    with ctx.step("group_by_sum"):
        to_editor(d, ctx.data / "orders.csv")
        common.click_tab(d, "Home")
        select_first(d)
        menu(d, 2, "Group By")
        d.wait("visible", "name=groupByOkButton", timeout=30)
        combo_pick(d, "groupByColumnCombo_0", "Region")
        d.type("name=groupByNewName_0", "Total", clear=True)
        combo_pick(d, "groupByOperation_0", "Sum")
        combo_pick(d, "groupByAggColumn_0", "Amount")
        d.click("name=groupByOkButton")
        d.wait("gone", "name=groupByOkButton", timeout=common.wait_cap(30))
        d.wait("idle")
        ctx.check("Grouped Rows" in steps(d), f"steps {steps(d)}")
    with ctx.step("formula_bar_m_text"):
        bar = common.text_of(d, "name=powerQueryFormulaBar")
        ctx.check("Table.Group" in bar, f"formula bar {bar[:160]!r}")
        ctx.check("unavailable" not in bar, f"formula bar {bar[:160]!r}")
    with ctx.step("sums"):
        apply_close(d)
        view = data_view(d)
        got = {row[0]: int(row[1]) for row in view.rows}
        ctx.check(got == want, f"Region sums {got}, expected {want}")


@journey("D20", "Custom Column [Qty] * [Price], then a column chart sums it", "clean")
def d20(d, ctx):
    path = ctx.data / "orders.csv"
    rows = data.write_orders_csv(path, 30)
    with ctx.step("custom_column"):
        to_editor(d, path)
        common.click_tab(d, "Add Column")
        d.click("name=powerQueryCommand_add_custom_column")
        d.wait("visible", "name=customColumnNameEdit", timeout=30)
        d.type("name=customColumnNameEdit", "Line", clear=True)
        d.type("name=customColumnFormulaEdit", "[Qty] * [Price]", clear=True)
        d.click("name=customColumnDialogTitle")
        d.wait("idle")
        d.click("name=customColumnSaveButton")
        d.wait("gone", "name=customColumnNameEdit", timeout=30)
        d.wait("idle")
        apply_close(d)
        view = data_view(d)
        ctx.check("Line" in view.names, f"columns {view.names}")
        i = view.names.index("Line")
        want = [str(int(r[4]) * int(r[5])) for r in rows][:len(view.rows)]
        ctx.check([row[i] for row in view.rows] == want, f"Line {[row[i] for row in view.rows][:5]} vs {want[:5]}")
    with ctx.step("chart_sums_it"):
        from daily.ui import add_visual, chart_table, num
        add_visual(d, "column", {"Y_axis": "Line", "X_axis": "Region"}, "orders")
        got = {r[0]: num(r[1]) for r in chart_table(d)}
        want: dict[str, float] = {}
        for r in rows:
            want[r[2]] = want.get(r[2], 0) + int(r[4]) * int(r[5])
        ctx.check(got == want, f"chart data {got}, expected {want}")


@journey("D21", "Conditional Column Amount > 100 -> High else Low", "clean")
def d21(d, ctx):
    rows = data.write_orders_csv(ctx.data / "orders.csv", 40)
    with ctx.step("conditional_column"):
        to_editor(d, ctx.data / "orders.csv")
        common.click_tab(d, "Add Column")
        d.click("name=powerQueryCommand_conditional_column")
        d.wait("visible", "name=conditionalColumnNameEdit", timeout=30)
        d.type("name=conditionalColumnNameEdit", "Size", clear=True)
        combo_pick(d, "conditionalClauseColumn", "Amount")
        combo_pick(d, "conditionalClauseOperator", "is greater than")
        d.type("name=conditionalClauseTestValue index=0", "100", clear=True)
        d.type("name=conditionalClauseOutputValue index=0", "High", clear=True)
        d.type("name=conditionalElseValue", "Low", clear=True)
        d.click("name=conditionalColumnOkButton")
        d.wait("gone", "name=conditionalColumnOkButton", timeout=30)
        d.wait("idle")
        apply_close(d)
        view = data_view(d)
        i = view.names.index("Size")
        want = ["High" if int(r[6]) > 100 else "Low" for r in rows][:len(view.rows)]
        ctx.check([row[i] for row in view.rows] == want, f"Size {[row[i] for row in view.rows][:6]} vs {want[:6]}")
        ctx.check(want.count("High") > 0 and want.count("Low") > 0, "synthetic data has only one class")


@journey("D22", "Add Column > Date > Year and Name of Month", "clean")
def d22(d, ctx):
    path = ctx.data / "dates.csv"
    days = [f"2024-{m:02d}-{(m * 3) % 27 + 1:02d}" for m in range(1, 13)]
    data.write_csv(path, ["When", "N"], [[v, str(i)] for i, v in enumerate(days)])
    with ctx.step("add_year_and_month_name"):
        to_editor(d, path)
        for action in ("Year", "Name of Month"):
            common.click_tab(d, "Add Column")
            select_first(d)
            d.click("name=powerQueryAddDateButton")
            d.wait("idle")
            d.click(f"name=menu_action:{action}")
            d.wait("idle")
        apply_close(d)
        view = data_view(d)
        ctx.check(view.names[-2:] == ["Year", "Month Name"], f"columns {view.names}")
        import calendar
        yi, mi = view.names.index("Year"), view.names.index("Month Name")
        n = len(view.rows)
        ctx.check([r[yi] for r in view.rows] == ["2024"] * n, f"Year {[r[yi] for r in view.rows]}")
        want = [calendar.month_name[int(v[5:7])] for v in days][:n]
        ctx.check([r[mi] for r in view.rows] == want, f"Month Name {[r[mi] for r in view.rows]} vs {want}")


@journey("D23", "Unpivot Other Columns on a month-per-column table", "clean")
def d23(d, ctx):
    path = ctx.data / "months.csv"
    items = [f"Item {i}" for i in range(1, 6)]
    table = [[it, str(i * 10), str(i * 10 + 1), str(i * 10 + 2)] for i, it in enumerate(items, 1)]
    data.write_csv(path, ["Item", "Jan", "Feb", "Mar"], table)
    want = [[row[0], month, row[1 + k]] for row in table for k, month in enumerate(["Jan", "Feb", "Mar"])]
    with ctx.step("unpivot_other_columns"):
        to_editor(d, path)
        common.click_tab(d, "Transform")
        select_first(d)  # Item is selected: "other columns" are the three months
        d.key("down", on="name=powerQueryCommand_unpivot_columns")  # the arrow half of the split button
        d.wait("idle")
        if "menu_action:Unpivot Other Columns" not in common.text_of(d):
            ctx.gap("the Unpivot Columns split button's dropdown (Unpivot Other Columns) cannot be opened: the driver click has no offset to hit the arrow half "
                    "and the Down key opens no menu")
        d.click("name=menu_action:Unpivot Other Columns")
        d.wait("idle")
        ctx.check(any("Unpivot" in s for s in steps(d)), f"steps {steps(d)}")
        apply_close(d)
    with ctx.step("unpivoted_rows"):
        view = data_view(d)
        ctx.check(view.names == ["Item", "Attribute", "Value"], f"headers {view.names}")
        ctx.check(view.total_rows == len(want), f"{view.page_range!r}, expected {len(want)} rows")
        got = view.rows
        ctx.check(got == want[:len(got)], f"rows {got[:4]} vs {want[:4]}")


@journey("D24", "Merge Queries (left outer) Orders + Customers, expand one column", "clean")
def d24(d, ctx):
    from daily.ui import load_file
    orders = data.write_orders_csv(ctx.data / "orders.csv", 40)
    header, crows = data.customers()
    data.write_csv(ctx.data / "customers.csv", header, crows)
    segment = {r[0]: r[2] for r in crows}
    with ctx.step("load_both_and_open_editor"):
        load_file(d, ctx.data / "orders.csv")
        load_file(d, ctx.data / "customers.csv")
        common.click_named(d, "ribbonTab_Home")
        d.click("name=ribbonCommand_data.transform")
        d.wait("visible", "name=powerQueryCloseApplyButton", timeout=common.wait_cap(60))
    with ctx.step("merge_queries_left_outer"):
        common.click_tab(d, "Home")
        menu(d, 3, "Merge Queries")
        d.wait("visible", "text=Create query", timeout=30)
        text = common.text_of(d)
        ctx.check('value="orders"' in text and 'value="customers"' in text, "the merge dialog does not offer orders (left) and customers (right) by default")
        ctx.check("Left outer" in text, "the default join kind is not Left outer")
        ctx.shot()
        d.click("class=QPushButton text=Create query")
        d.wait("gone", "text=Create query", timeout=30)
        d.wait("idle")
        apply_close(d)
    with ctx.step("merged_values"):
        view = data_view(d, "Merge query")
        i = next((k for k, n in enumerate(view.names) if n.endswith("Segment")), None)
        ctx.check(i is not None, f"no Segment column in the merged table: {view.names}")
        ctx.check(view.total_rows == len(orders), f"{view.page_range!r}, a left outer merge keeps {len(orders)} rows")
        want = [segment[r[1]] for r in orders][:len(view.rows)]
        got = [row[i] for row in view.rows]
        ctx.check(got == want, f"Segment {got[:5]} vs {want[:5]}")


@journey("D25", "Append Queries of two tables with the same columns", "clean")
def d25(d, ctx):
    from daily.ui import load_file, select_table
    first = data.orders(20, seed=7)
    second = data.orders(15, seed=9, start_id=101)
    data.write_csv(ctx.data / "orders_a.csv", data.ORDER_HEADER, first)
    data.write_csv(ctx.data / "orders_b.csv", data.ORDER_HEADER, second)
    with ctx.step("load_both_and_open_editor"):
        load_file(d, ctx.data / "orders_a.csv")
        load_file(d, ctx.data / "orders_b.csv")
        common.click_named(d, "ribbonTab_Home")
        d.click("name=ribbonCommand_data.transform")
        d.wait("visible", "name=powerQueryCloseApplyButton", timeout=common.wait_cap(60))
    with ctx.step("append_queries"):
        common.click_tab(d, "Home")
        menu(d, 3, "Append Queries")
        d.wait("visible", "text=Create query", timeout=30)
        ctx.shot()
        d.click("class=QPushButton text=Create query")
        d.wait("gone", "text=Create query", timeout=30)
        d.wait("idle")
        apply_close(d)
    with ctx.step("appended_rows"):
        view = data_view(d, "Append query")
        ctx.check(view.total_rows == len(first) + len(second), f"{view.page_range!r}, expected {len(first) + len(second)} rows")
        ids = [r[0] for r in view.rows]
        ctx.check(ids == [r[0] for r in first][:len(ids)], f"OrderId {ids[:5]}")


@journey("D26", "Fill Down on a column with gaps", "clean")
def d26(d, ctx):
    import openpyxl
    path = ctx.data / "gaps.xlsx"
    vals = ["A", None, None, "B", None, "C", None, None]
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "Data"
    sheet.append(["Grp", "N"])
    for i, v in enumerate(vals):
        sheet.append([v, i])
    book.save(path)
    with ctx.step("open_in_editor"):
        common.open_excel(d, path)
        d.click(f"name=navigatorTree item={path.name} [1]/Data part=check")
        d.wait("idle")
        d.click("name=navigatorTransformDataButton")
        d.wait("visible", "name=powerQueryCloseApplyButton", timeout=common.wait_cap(60))
    with ctx.step("fill_down_fills_nulls"):
        command(d, "Transform", "powerQueryCommand_fill_down")
        apply_close(d)
        got = first_column(data_view(d))
        want, last = [], None
        for v in vals:
            last = v if v is not None else last
            want.append(last)
        ctx.check(got == want, f"Grp column {got}, expected {want} (Excel empty cells are nulls)")
