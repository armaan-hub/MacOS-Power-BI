"""D10-D26: cleaning in the Power Query editor. Only the first column of the preview is readable, so each journey puts
its target column first in the synthetic file, applies the step, closes and applies, and reads the Data view."""

from __future__ import annotations

import re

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
    path = ctx.data / "split.csv"
    pairs = [(f"a{i}", f"b{i}") for i in range(1, 9)]
    data.write_csv(path, ["Code", "N"], [[f"{a},{b}", str(i)] for i, (a, b) in enumerate(pairs, 1)])
    dialog = "window=Split Column by Delimiter"
    with ctx.step("split_dialog_comma"):
        to_editor(d, path)
        common.click_tab(d, "Home")
        select_first(d)
        menu(d, 2, "Split Column", "By Delimiter...")
        d.wait("visible", "name=splitDelimiterCombo", timeout=30)
        def delimiter() -> str | None:
            found = re.search(r'splitDelimiterCombo value="([^"]*)"', common.text_of(d, dialog))
            return found.group(1) if found else None

        combo_pick(d, "splitDelimiterCombo", "Semicolon")  # a plain (not editable) combo: the type-ahead picks the entry; away from the default first
        ctx.check(delimiter() == "Semicolon", f"the delimiter combo shows {delimiter()!r} after choosing Semicolon (input did not reach it)")
        combo_pick(d, "splitDelimiterCombo", "Comma")
        ctx.check(delimiter() == "Comma", f"the delimiter combo shows {delimiter()!r}, expected 'Comma'")
        ctx.shot(target=dialog)
        d.click("name=splitOkButton")
        d.wait("gone", "name=splitOkButton", timeout=common.wait_cap(30))
        d.wait("idle")
        got = steps(d)
        ctx.check(any("Split" in s for s in got), f"steps {got}")
    with ctx.step("two_columns"):
        apply_close(d)
        view = data_view(d)
        ctx.check(len(view.names) == 3 and view.names[2] == "N" and view.names[0].startswith("Code") and view.names[1].startswith("Code"), f"headers {view.names}, expected Code.1, Code.2, N")
        n = len(view.rows)
        ctx.check([r[0] for r in view.rows] == [a for a, _ in pairs][:n], f"first part {[r[0] for r in view.rows]}")
        ctx.check([r[1] for r in view.rows] == [b for _, b in pairs][:n], f"second part {[r[1] for r in view.rows]}")
        ctx.check(view.total_rows == len(pairs), f"{view.page_range!r}, expected {len(pairs)} rows")
        ctx.shot()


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


@journey("D23", "Unpivot Other Columns on a month-per-column table (the Item column selected, the arrow half of the Unpivot Columns button)", "clean")
def d23(d, ctx):
    path = ctx.data / "months.csv"
    items = [f"Item {i}" for i in range(1, 6)]
    months = ["Jan", "Feb", "Mar"]
    table = [[str(i * 10), str(i * 10 + 1), str(i * 10 + 2), it] for i, it in enumerate(items, 1)]
    data.write_csv(path, months + ["Item"], table)
    want = [[row[3], month, row[k]] for row in table for k, month in enumerate(months)]
    with ctx.step("unpivot_other_columns_with_item_selected"):
        to_editor(d, path)
        common.click_tab(d, "Transform")
        select_first(d)
        for _ in range(len(months)):
            d.key("Right", on="name=powerQueryDataPreview")  # Jan -> Feb -> Mar -> Item (the Right key works before the first step)
        d.wait("idle")
        # UX9.3 B2: the arrow half of the split button opens its menu with the offset click (UX8.2), (its width is read from the snapshot)
        import re as _re
        found = _re.search(r"QToolButton#powerQueryCommand_unpivot_columns .*? @\d+,\d+ (\d+)x(\d+)", common.text_of(d, "name=powerQueryCommand_unpivot_columns"))
        width, height = (int(found.group(1)), int(found.group(2))) if found else (105, 23)
        d.click("name=powerQueryCommand_unpivot_columns", offset=(width - 6, height // 2))  # the arrow is the right 12 px of the button
        d.wait("idle")
        d.click("name=menu_action:Unpivot Other Columns")
        d.wait("idle")
        got = steps(d)
        bar = common.text_of(d, "name=powerQueryFormulaBar")
        ctx.check("Table.UnpivotOtherColumns(" in bar and '{"Item"}' in bar, f"formula bar {bar[:200]!r}, expected Table.UnpivotOtherColumns on the Item column")
        ctx.shot(target="window=months - Power Query Editor")
        apply_close(d)
    with ctx.step("unpivoted_rows"):
        view = data_view(d)
        ctx.check(view.names == ["Item", "Attribute", "Value"], f"headers {view.names}")
        ctx.check(view.total_rows == len(want), f"{view.page_range!r}, expected {len(want)} rows")
        got = view.rows
        ctx.check(got == want[:len(got)], f"rows {got[:4]} vs {want[:4]}")
        ctx.shot()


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


# ---- UX8.1: the UX7 cleaning features as daily journeys (D44-D47). Each file puts its target column first (only that column is readable in the editor).
def _wide(d, name: str) -> None:
    """Make the Power Query editor window wide so every preview column exists (the ribbon groups then stay open)."""
    d.resize(1500, 800, target=f"window={name} - Power Query Editor")
    d.wait("idle")


def data_type(d, label: str) -> None:
    """Home > Data Type > <label> on the selected column (the narrow layout keeps the Transform group collapsed)."""
    common.click_tab(d, "Home")
    if "powerQueryDataTypeButton" in common.text_of(d):  # wide window: the button is open
        d.click("name=powerQueryDataTypeButton")
        d.wait("idle")
        d.click(f"name=menu_action:{label}")
        d.wait("idle")
    else:
        menu(d, 2, "Data Type: Any", label)


@journey("D44", "Transform > Statistics > Average: the query becomes one value = the mean", "clean")
def d44(d, ctx):
    path = ctx.data / "amounts.csv"
    rows = data.orders(40)
    amounts = [int(r[6]) for r in rows]
    data.write_csv(path, ["Amount", "Region"], [[r[6], r[2]] for r in rows])
    mean = sum(amounts) / len(amounts)
    with ctx.step("whole_number_then_average"):
        to_editor(d, path)
        select_first(d)
        data_type(d, "Whole Number")
        common.click_tab(d, "Transform")
        select_first(d)
        menu(d, 0, "Number Column", "Statistics", "Average")
        got = steps(d)
        bar = common.text_of(d, "name=powerQueryFormulaBar")
        ctx.check("List.Average(" in bar, f"steps {got}, formula bar {bar[:160]!r}, expected a List.Average step")  # the M function is measured; step and column names are not coded
        ctx.shot(target="window=amounts - Power Query Editor")
    with ctx.step("one_value_equals_the_mean"):
        apply_close(d)
        view = data_view(d)
        ctx.check(len(view.names) == 1 and view.total_rows == 1, f"columns {view.names}, {view.page_range!r}; expected one column and 1 row")
        shown = float(view.rows[0][0])
        ctx.check(abs(shown - mean) < 1e-9 * max(1.0, abs(mean)) or round(mean, 4) == shown,
                  f"Average shows {view.rows[0][0]}, plain mean of the Amount column is {mean}")
        ctx.shot()


@journey("D45", "Transform > Reverse Rows: the first row is the last input row", "clean")
def d45(d, ctx):
    path = ctx.data / "orders.csv"
    rows = data.write_orders_csv(path, 30)
    ids = [r[0] for r in rows]
    with ctx.step("reverse_rows"):
        to_editor(d, path)
        common.click_tab(d, "Transform")
        select_first(d)
        menu(d, 0, "Reverse Rows")
        got = steps(d)
        bar = common.text_of(d, "name=powerQueryFormulaBar")
        ctx.check("Table.ReverseRows(" in bar, f"steps {got}, formula bar {bar[:160]!r}, expected a Table.ReverseRows step")
        ctx.shot(target="window=orders - Power Query Editor")
    with ctx.step("first_row_is_the_last_input_row"):
        apply_close(d)
        view = data_view(d)
        ctx.check(view.total_rows == len(rows), f"{view.page_range!r}, expected {len(rows)} rows")
        col = first_column(view)
        ctx.check(col == ids[::-1][:len(col)], f"OrderId column {col[:5]}, expected the input reversed {ids[::-1][:5]}")
        ctx.check(col[0] == ids[-1] and ids[0] not in col[:1], f"first row {col[0]!r}, the last input row is {ids[-1]!r}")
        ctx.shot()


@journey("D46", "Date Filters > Year > This Year: row count of the current year", "clean")
def d46(d, ctx):
    from datetime import date
    year = date.today().year
    path = ctx.data / "dates.csv"
    rows = []
    for yy, months in ((year - 1, 8), (year, 12), (year + 1, 5)):  # dates chosen from today's year, so the expectation never ages
        rows += [[date(yy, m, 10).isoformat(), "Region A", str(m)] for m in range(1, months + 1)]
    data.write_csv(path, ["OrderDate", "Region", "Amount"], rows)
    kept = [r for r in rows if r[0].startswith(f"{year}-")]
    with ctx.step("type_date_then_this_year"):
        to_editor(d, path)
        select_first(d)
        data_type(d, "Date")
        select_first(d)
        d.click("name=powerQueryHeaderFilterButton0")
        d.wait("idle")
        for action in ("Date Filters", "Year", "This Year"):
            d.click(f"name=menu_action:{action}")
            d.wait("idle")
        got = steps(d)
        bar = common.text_of(d, "name=powerQueryFormulaBar")
        ctx.check("Date.IsInCurrentYear([OrderDate])" in bar, f"formula bar {bar[:160]!r}")
        ctx.shot(target="window=dates - Power Query Editor")
    with ctx.step("rows_of_this_year"):
        apply_close(d)
        view = data_view(d)
        ctx.check(view.total_rows == len(kept), f"{view.page_range!r}, expected the {len(kept)} rows of {year}")
        col = first_column(view)
        ctx.check(col == [r[0] for r in kept][:len(col)], f"OrderDate {col[:4]}, expected {[r[0] for r in kept][:4]}")
        ctx.shot()


@journey("D47", "Change Type Fixed decimal number (4 places) and Percentage (value unchanged)", "clean")
def d47(d, ctx):
    from decimal import ROUND_HALF_EVEN, Decimal
    path = ctx.data / "fx.csv"
    # none of these is an exact tie at the fifth place (the measured tie rule is in tests/test_ux7_clean.py: Currency.From(1.00005) = 1.0000)
    price = ["5.123456", "2.100049", "7.9", "3.14158", "10.200051", "0.333349"]
    rate = ["0.25", "0.5", "0.125", "0.75", "0.2", "0.05"]
    data.write_csv(path, ["Price", "Rate", "Key"], [[p, r, f"K{i}"] for i, (p, r) in enumerate(zip(price, rate))])
    want_price = [str(Decimal(p).quantize(Decimal("0.0001"), rounding=ROUND_HALF_EVEN).normalize()) for p in price]
    with ctx.step("fixed_decimal_on_price"):
        to_editor(d, path)
        _wide(d, "fx")
        select_first(d)
        data_type(d, "Fixed decimal number")
        bar = _last_step_bar(d)
        ctx.check("Currency.Type" in bar and '"Price"' in bar, f"formula bar {bar[:200]!r}")
    with ctx.step("percentage_on_rate_after_a_step"):
        # UX9.3 B3: the second column after the first applied step. The Home > Data Type menu closes with the editor not the active window, so
        # the driver's key went to the main window (focusWidget() was None); the driver now sends the key to the widget it names (drive/actions.py cmd_key)
        select_first(d)
        d.key("Right", on="name=powerQueryDataPreview")
        d.wait("idle")
        data_type(d, "Percentage")
        bar = _last_step_bar(d)
        ctx.check("Percentage.Type" in bar and '"Rate"' in bar, f"formula bar {bar[:200]!r}")
        ctx.shot(target="window=fx - Power Query Editor")
    with ctx.step("values_in_the_data_view"):
        apply_close(d)
        view = data_view(d)
        ctx.check(view.names == ["Price", "Rate", "Key"], f"headers {view.names}")
        got_price = [row[0] for row in view.rows]
        ctx.check([Decimal(g) for g in got_price] == [Decimal(w) for w in want_price[:len(got_price)]],
                  f"Price {got_price}, plain Decimal quantize to 4 places gives {want_price}")
        got_rate = [row[1] for row in view.rows]
        ctx.check([Decimal(g) for g in got_rate] == [Decimal(r) for r in rate[:len(got_rate)]], f"Rate {got_rate}, expected unchanged {rate}")
        # the Data view's type labels of these two types are not measured (OI-090): the types are checked through the M text of the steps above
        ctx.shot()


def _last_step_bar(d) -> str:
    """The formula bar of the last applied step (the new step is selected after it is added)."""
    return common.text_of(d, "name=powerQueryFormulaBar")
