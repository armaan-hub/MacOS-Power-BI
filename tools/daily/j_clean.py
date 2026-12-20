"""D10-D26: cleaning in the Power Query editor. Only the first column of the preview is readable, so each journey puts
its target column first in the synthetic file, applies the step, closes and applies, and reads the Data view."""

from __future__ import annotations

from daily import data
from daily.core import journey
from daily.ui import data_view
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


def not_probed(ctx, what: str) -> None:
    raise AssertionError(f"not driven in UX7.1: {what}")


@journey("D10", "Remove Top Rows 2 + Use First Row as Headers (title block CSV)", "clean")
def d10(d, ctx):
    header, rows = data.write_title_block_csv(ctx.data / "t.csv")
    with ctx.step("remove_top_rows_dialog"):
        not_probed(ctx, "the Remove Top Rows dialog (Home > Remove Rows submenu) was not probed for objectNames")


@journey("D11", "Remove Columns + Rename a column: step names, headers", "clean")
def d11(d, ctx):
    rows = data.write_orders_csv(ctx.data / "orders.csv", 30)
    with ctx.step("remove_columns"):
        to_editor(d, ctx.data / "orders.csv")
        common.click_tab(d, "Home")
        select_first(d)
        d.click("name=powerQueryRibbonCollapsedGroup index=0")
        d.wait("idle")
        d.click("name=menu_action:Remove Columns")
        d.wait("idle")
        ctx.check("Removed Columns" in steps(d), f"steps {steps(d)}")
    with ctx.step("rename_column"):
        not_probed(ctx, "the Rename dialog's objectNames were not probed")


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
    with ctx.step("replace_then_remove_blank"):
        not_probed(ctx, "Replace Values with null and Remove Blank Rows: the null entry and the Remove Rows submenu were not probed")


@journey("D15", "Split Column by Delimiter (comma): two columns", "clean")
def d15(d, ctx):
    with ctx.step("split"):
        ctx.gap("typing a delimiter into the Split Column dialog's editable combo does not reach the field (UX1.5 follow-up, see tools/journeys/j03)")


@journey("D16", "Merge Columns with '-'", "clean")
def d16(d, ctx):
    with ctx.step("merge"):
        not_probed(ctx, "the Merge Columns dialog and a two-column selection (the preview exposes only the first column) were not probed")


@journey("D17", "Text filter begins with + number filter greater than", "clean")
def d17(d, ctx):
    with ctx.step("filters"):
        not_probed(ctx, "the filter dialogs for 'begins with' and 'greater than' were not probed")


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
    with ctx.step("group_by_sum"):
        not_probed(ctx, "the Group By dialog's aggregation operation and column combos (Sum of Amount) were not probed")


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
        ctx.gap("the column chart is a canvas: its bar values and data labels are not exposed to the driver")


@journey("D21", "Conditional Column Amount > 100 -> High else Low", "clean")
def d21(d, ctx):
    with ctx.step("conditional_column"):
        not_probed(ctx, "the clause operator combo (greater than) was not probed")


@journey("D22", "Add Column > Date > Year and Name of Month", "clean")
def d22(d, ctx):
    with ctx.step("date_parts"):
        not_probed(ctx, "the Add Column > Date menu actions were not probed")


@journey("D23", "Unpivot Other Columns on a month-per-column table", "clean")
def d23(d, ctx):
    with ctx.step("unpivot"):
        ctx.gap("the preview exposes only its first column, so 'Item' cannot be kept while Jan/Feb/Mar are selected to unpivot (Unpivot Other Columns)")


@journey("D24", "Merge Queries (left outer) Orders + Customers, expand one column", "clean")
def d24(d, ctx):
    with ctx.step("merge_queries"):
        not_probed(ctx, "the Merge Queries dialog (second query, key columns, join kind) was not probed")


@journey("D25", "Append Queries of two tables with the same columns", "clean")
def d25(d, ctx):
    with ctx.step("append"):
        not_probed(ctx, "the Append Queries dialog was not probed")


@journey("D26", "Fill Down on a column with gaps", "clean")
def d26(d, ctx):
    path = ctx.data / "gaps.csv"
    vals = ["A", "", "", "B", "", "C", "", ""]
    data.write_csv(path, ["Grp", "N"], [[v, str(i)] for i, v in enumerate(vals)])
    with ctx.step("fill_down"):
        to_editor(d, path)
        command(d, "Transform", "powerQueryCommand_fill_down")
        apply_close(d)
        got = first_column(data_view(d))
        want, last = [], ""
        for v in vals:
            last = v or last
            want.append(last)
        ctx.check(got == want, f"Grp column {got}, expected {want}")
