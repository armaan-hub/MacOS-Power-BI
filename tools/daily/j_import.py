"""D01-D09: import and refresh."""

from __future__ import annotations

from daily import data
from daily.core import journey
from daily.ui import add_visual, card_texts, data_view, goto, load_file, parse_number
from journeys import common


def _refresh(d) -> None:
    common.click_named(d, "ribbonTab_Home")
    d.click("name=ribbonCommand_data.refresh")
    d.wait("idle", timeout=common.wait_cap(60))


def _steps(d) -> list[str]:
    pane = common.text_of(d, "name=powerQueryAppliedStepsPane")
    return [] if "powerQueryStepsEmptyState" in pane else common.row_labels(pane)


def _close_apply(d) -> None:
    common.click_tab(d, "Home")
    d.click("name=powerQueryCloseApplyButton")
    d.wait("gone", "name=powerQueryCloseApplyButton", timeout=common.wait_cap(60))
    d.wait("idle")


@journey("D01", "CSV (comma, 200 rows): Load gives typed columns", "import")
def d01(d, ctx):
    path = ctx.data / "orders.csv"
    rows = data.write_orders_csv(path, 200)
    with ctx.step("load"):
        load_file(d, path)
        view = data_view(d)
        ctx.check(view.total_rows == 200, f"Data view says {view.page_range!r}/{view.info!r}, expected 200 rows")
        ctx.shot()
    with ctx.step("types"):
        view = data_view(d)
        types = view.types()
        ctx.check(types.get("Amount") in ("Whole number", "Decimal number", "Fixed decimal number"),
                  f"Amount is typed {types.get('Amount')!r}, expected a number type")
        ctx.check(types.get("OrderDate") == "Date", f"OrderDate is typed {types.get('OrderDate')!r}, expected Date")
        ctx.check(view.names == data.ORDER_HEADER, f"headers {view.names}")
        first = view.rows[0]
        ctx.check(first[:1] == [rows[0][0]] and first[-1] == rows[0][-1], f"first row {first} vs {rows[0]}")


@journey("D02", "CSV with semicolons and a BOM: clean steps and headers", "import")
def d02(d, ctx):
    path = ctx.data / "semi.csv"
    rows = data.write_semicolon_bom_csv(path)
    with ctx.step("transform_steps"):
        common.open_csv(d, path)
        d.click("name=navigatorTransformDataButton")
        d.wait("visible", "name=powerQueryCloseApplyButton", timeout=common.wait_cap(60))
        steps = _steps(d)
        for want in ("Source", "Promoted Headers", "Changed Type"):
            ctx.check(want in steps, f"applied steps {steps} lack {want!r}")
        ctx.shot()
    with ctx.step("clean_headers"):
        _close_apply(d)
        view = data_view(d)
        ctx.check(view.names == ["Item", "Amount", "Day"], f"headers {view.names!r} (BOM or delimiter not handled)")
        ctx.check(view.total_rows == len(rows), f"{view.page_range!r}, expected {len(rows)} rows")


@journey("D03", "Excel with two sheets ticked: two tables, right row counts", "import")
def d03(d, ctx):
    path = ctx.data / "book.xlsx"
    shape = data.write_xlsx_two_sheets_and_table(path)
    with ctx.step("navigator"):
        common.open_excel(d, path)
        d.click("name=navigatorSelectMultiple")
        text = common.text_of(d, "name=navigatorTree")
        ctx.check(common.row_present(text, "Alpha") and common.row_present(text, "Beta"), f"sheets not listed: {text[:300]}")
        label = next((r for r in common.row_labels(text) if r.startswith("book.xlsx")), None)
        ctx.check(label is not None, f"no book row in {common.row_labels(text)}")
        for sheet in ("Alpha", "Beta"):
            d.click(f"name=navigatorTree item={label}/{sheet} part=check")
            d.wait("idle")
        ctx.shot("name=navigatorTree")
    with ctx.step("load_two"):
        d.click("name=navigatorLoadButton")
        d.wait("idle", timeout=common.wait_cap(30))
        goto(d, "Report")
        text = common.text_of(d)
        ctx.check("fieldTable_Alpha" in text and "fieldTable_Beta" in text, "two tables missing in the field list")
    for sheet in ("Alpha", "Beta"):
        with ctx.step(f"rows_{sheet}"):
            view = data_view(d, sheet)
            ctx.check(view.total_rows == shape[sheet][1], f"{sheet}: {view.page_range!r}, expected {shape[sheet][1]} rows")


@journey("D04", "Excel Table object in the Navigator: header from the Table", "import")
def d04(d, ctx):
    path = ctx.data / "book.xlsx"
    shape = data.write_xlsx_two_sheets_and_table(path)
    with ctx.step("table_listed"):
        common.open_excel(d, path)
        text = common.text_of(d, "name=navigatorTree")
        ctx.check(common.row_present(text, "Facts"), f"the Excel Table 'Facts' is not in the Navigator: {common.row_labels(text)}")
    with ctx.step("load_table"):
        label = next(r for r in common.row_labels(common.text_of(d, "name=navigatorTree")) if r.startswith("book.xlsx"))
        d.click(f"name=navigatorTree item={label}/Facts")
        d.wait("idle")
        d.click("name=navigatorLoadButton")
        d.wait("idle", timeout=common.wait_cap(30))
        view = data_view(d, "Facts")
        ctx.check(view.names == shape["Facts"][0], f"headers {view.names}, expected {shape['Facts'][0]}")
        ctx.check(view.total_rows == shape["Facts"][1], f"{view.page_range!r}, expected {shape['Facts'][1]} rows")


@journey("D05", "Folder of 3 CSVs: Combine Files gives one table", "import")
def d05(d, ctx):
    folder = ctx.data / "parts"
    rows = data.write_folder_of_csvs(folder)
    with ctx.step("combine"):
        d.click("name=ribbonCommandPrimary_data.openPicker")
        d.files(folder)
        d.click("name=getDataSource_Folder")
        d.click("name=getDataConnectButton")
        d.wait("idle", timeout=common.wait_cap(30))
        d.click("text=Preview combined data")
        d.wait("idle", timeout=common.wait_cap(60))
        d.click("window=Combine files from folder text=Load")
        d.wait("idle", timeout=common.wait_cap(60))
        ctx.shot()
    with ctx.step("one_table_rows_and_source_name"):
        text = common.text_of(d)
        if "navigatorLoadButton" in text:
            d.click("name=navigatorLoadButton")
            d.wait("idle", timeout=common.wait_cap(30))
        view = data_view(d)
        ctx.check(view.total_rows == len(rows), f"{view.page_range!r}, expected {len(rows)} rows")
        ctx.check("Source.Name" in view.names, f"no Source.Name column in {view.names}")


@journey("D06", "Nested JSON: expand the Record column", "import")
def d06(d, ctx):
    from daily.j_clean import apply_close, steps
    from daily.ui import data_view
    path = ctx.data / "nested.json"
    records = data.write_nested_json(path)
    with ctx.step("open_json_in_the_editor"):
        d.click("name=ribbonCommandPrimary_data.openPicker")
        d.files(path)
        d.click("name=getDataSource_JSON")
        d.click("name=getDataConnectButton")
        d.wait("idle", timeout=common.wait_cap(30))
        if "navigatorTransformDataButton" in common.text_of(d):
            d.click("name=navigatorTransformDataButton")
            d.wait("visible", "name=powerQueryCloseApplyButton", timeout=common.wait_cap(60))
        ctx.shot()
    with ctx.step("expand_record"):
        # The expand icon of a Record column sits inside the column header, 23 px left of its filter button; the driver clicks the centre of a widget.
        # So the header is made one row high (Column Quality and Column Profile off) and the editor window 1522 px wide: then the centre of the header
        # strip (548 px from its left edge) is the centre of the third column's expand icon (537..559), and a real left click on the strip opens the dialog.
        d.resize(1522, 800, target="window=nested - Power Query Editor")
        d.wait("idle")
        common.click_tab(d, "View")
        for name in ("Column Quality", "Column Profile"):
            d.click(f"text={name} index=0")
            d.wait("idle")
        d.click("class=_PowerQueryProfileHeader")
        d.wait("visible", "name=expandNestedOkButton", timeout=30)
        fields = common.row_labels(common.text_of(d, "name=expandFieldList"))
        ctx.check({"city", "score"} <= set(fields), f"the Expand dialog lists {fields}, expected the fields city and score of the record")
        ctx.shot(target="window=Expand info")
        d.click("name=expandNestedOkButton")
        d.wait("gone", "name=expandNestedOkButton", timeout=common.wait_cap(30))
        d.wait("idle")
        got = steps(d)
        ctx.check(len(got) >= 3 and "Table.ExpandRecordColumn(" in common.text_of(d, "name=powerQueryFormulaBar"), f"steps {got}, expected an Table.ExpandRecordColumn step")
        common.click_tab(d, "Home")
        apply_close(d)
    with ctx.step("expanded_columns_and_values"):
        view = data_view(d)
        ctx.check(view.names == ["id", "name", "info.city", "info.score"], f"headers {view.names}, expected id, name, info.city, info.score")
        want = [[str(r["id"]), r["name"], r["info"]["city"], str(r["info"]["score"])] for r in records]
        ctx.check(view.total_rows == len(want), f"{view.page_range!r}, expected {len(want)} rows")
        ctx.check(view.rows == want[:len(view.rows)], f"rows {view.rows[:3]} vs {want[:3]}")
        ctx.shot()


@journey("D07", "SQLite, two tables ticked: both tables, right row counts", "import")
def d07(d, ctx):
    path = ctx.data / "app.sqlite"
    counts = data.write_sqlite(path)
    with ctx.step("navigator"):
        d.click("name=ribbonCommandPrimary_data.openPicker")
        d.files(path)
        d.click("name=getDataSource_SQLite database")
        d.click("name=getDataConnectButton")
        d.wait("visible", "name=navigatorTree", timeout=common.wait_cap(60))
        text = common.text_of(d, "name=navigatorTree")
        for name in counts:
            ctx.check(common.row_present(text, name), f"{name} not in {common.row_labels(text)}")
    with ctx.step("load_both"):
        d.click("name=navigatorSelectMultiple")
        label = next(r for r in common.row_labels(common.text_of(d, "name=navigatorTree")) if r.startswith("app.sqlite"))
        for name in counts:
            d.click(f"name=navigatorTree item={label}/{name} part=check")
            d.wait("idle")
        d.click("name=navigatorLoadButton")
        d.wait("idle", timeout=common.wait_cap(30))
        for name, n in counts.items():
            view = data_view(d, name)
            ctx.check(view.total_rows == n, f"{name}: {view.page_range!r}, expected {n}")


@journey("D08", "CSV gets 5 more rows: Refresh gives 205 rows and the new total", "import")
def d08(d, ctx):
    path = ctx.data / "orders.csv"
    rows = data.write_orders_csv(path, 200)
    with ctx.step("load_and_card"):
        load_file(d, path)
        add_visual(d, "card", {"Fields": "Amount"}, "orders")
        goto(d, "Report")
        want = sum(int(v) for v in data.col(rows, "Amount"))
        got = [parse_number(t) for t in card_texts(d)]
        ctx.check(got and abs(got[0] - want) < 1, f"card {card_texts(d)} vs plain sum {want}")
    more = rows + data.orders(5, seed=99, start_id=201)
    data.write_csv(path, data.ORDER_HEADER, more)
    with ctx.step("refresh_total"):
        _refresh(d)
        view = data_view(d)
        ctx.check(view.total_rows == 205, f"{view.page_range!r}, expected 205 rows")
        goto(d, "Report")
        want = sum(int(v) for v in data.col(more, "Amount"))
        got = [parse_number(t) for t in card_texts(d)]
        ctx.check(got and abs(got[0] - want) < 1, f"card {card_texts(d)} vs new plain sum {want}")
        ctx.shot()


@journey("D09", "Column renamed on disk: Refresh shows the error, last good data stays", "import")
def d09(d, ctx):
    path = ctx.data / "orders.csv"
    rows = data.write_orders_csv(path, 200)
    with ctx.step("load"):
        load_file(d, path)
    renamed = ["OrderId", "CustomerId", "Region", "Product", "Qty", "Price", "AmountRenamed", "OrderDate"]
    data.write_csv(path, renamed, rows)
    with ctx.step("refresh_error"):
        _refresh(d)
        text = common.text_of(d)
        ctx.shot()
        ctx.check("Could not refresh" in text and "Amount" in text, "no visible error text naming the missing column after Refresh")
        # Refresh opens a modal message box (OK button messageBoxButton_OK) next to the banner; a user clicks OK, so does the journey.
        # While it is open the workspace buttons cannot be clicked (that is what a modal box does, not an app defect).
        ctx.check("messageBoxButton_OK" in text, "the refresh error message box with its OK button is not on the screen")
        d.click("name=messageBoxButton_OK")
        d.wait("idle", timeout=10)
        ctx.check("messageBoxButton_OK" not in common.text_of(d), "the refresh error message box stays open after OK")
    with ctx.step("last_good_data_in_field_pane"):
        text = common.text_of(d)
        ctx.check("200 rows" in text and "reportFieldName_Amount " in text, "the field pane no longer shows the 200 rows and the Amount field after the failed refresh")
    with ctx.step("data_view_still_opens"):
        goto(d, "Data")
        d.wait("idle", timeout=10)
        ctx.check("dataViewWorkspace" in common.text_of(d), "after the refresh error was closed with OK, one click on Data view leaves the Report view open")
        view = data_view(d)
        ctx.check(view.total_rows == 200 and "Amount" in view.names, f"data changed: {view.page_range!r} {view.names}")
