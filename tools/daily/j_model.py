"""D27-D30: relationships, measures and calculated columns."""

from __future__ import annotations

import re

from daily import data
from daily.core import journey
from daily.ui import add_visual, card_texts, goto, load_file, parse_number
from journeys import common


@journey("D27", "Relationship Orders -> Customers, column chart Segment x Sum Amount", "model")
def d27(d, ctx):
    from daily.ui import chart_table, ensure_field, num, pane_table
    orders = data.write_orders_csv(ctx.data / "orders.csv", 100)
    header, crows = data.customers()
    data.write_csv(ctx.data / "customers.csv", header, crows)
    segment = {r[0]: r[2] for r in crows}
    want: dict[str, int] = {}
    for r in orders:
        want[segment[r[1]]] = want.get(segment[r[1]], 0) + int(r[6])
    with ctx.step("load_two_tables"):
        load_file(d, ctx.data / "orders.csv")
        load_file(d, ctx.data / "customers.csv")
        goto(d, "Report")
        text = common.text_of(d)
        ctx.check("fieldTable_orders" in text and "fieldTable_customers" in text, f"tables in the field list: {re.findall(r'fieldTable_\\w+', text)}")
    with ctx.step("relationship"):
        from daily.ui import combo_pick
        goto(d, "Model")
        d.click("name=modelManageRelationshipsButton")
        d.wait("visible", "text=Add relationship", timeout=30)
        win = "class=QComboBox window=Manage relationships index="
        combo_pick(d, win + "1", "CustomerId")  # From: orders[CustomerId]
        combo_pick(d, win + "3", "CustomerId")  # To: customers[CustomerId]
        d.click("text=Add relationship")
        d.wait("idle")
        d.click("class=QPushButton window=Manage relationships text=Save")
        d.wait("gone", "text=Add relationship", timeout=30)
        d.wait("idle")
        ctx.check("orders[CustomerId]" in common.text_of(d), "the saved relationship orders[CustomerId] -> customers[CustomerId] is not listed in the Model view")
        ctx.shot()  # UX8.2 r2: after Add relationship and Save, so the picture shows the saved link (the dialog is a separate window)
    with ctx.step("chart_segment_by_amount"):
        goto(d, "Report")
        d.click("name=visualTypeButton_column")
        d.wait("idle")
        for well, table, field in (("X_axis", "customers", "Segment"), ("Y_axis", "orders", "Amount")):
            pane_table(d, table)  # only the active table's fields can be added
            ensure_field(d, table, field)
            d.drag(f"name=reportFieldName_{field}", f"name=visualFieldDrop_{well}")
            d.wait("idle")
        ctx.shot()
        status = " ".join(re.findall(r'statusLineText "([^"]*)"', common.text_of(d)))
        ctx.check("bound to another table" not in status,
                  f"app defect: a chart cannot combine a field of customers with a field of orders over the saved relationship; the status line says: {status!r}")
        got = {r[0]: num(r[1]) for r in chart_table(d)}
        ctx.shot()
        ctx.check(got == {k: float(v) for k, v in want.items()}, f"chart data {got}, expected {want}")
        # UX8.2 (step added to this journey): the Show as table header names the related field, not an object
        lines = common.text_of(d).splitlines()
        header: list[str] = []
        for i, line in enumerate(lines):
            if "#visualHeader_tableHeader" in line:
                base = len(line) - len(line.lstrip())
                for follow in lines[i + 1:]:
                    if len(follow) - len(follow.lstrip()) <= base:
                        break
                    match = re.search(r'QQuickText "([^"]*)" @', follow)
                    if match:
                        header.append(match.group(1))
                break
        ctx.check(header and header[0] == "customers · Segment", f"the Show as table header reads {header}, expected it to start with 'customers · Segment'")



def make_measure(d, ctx, formula: str, percent: bool = False) -> None:
    common.click_named(d, "ribbonTab_Home")
    d.click("name=ribbonCommand_data.newMeasure")
    d.wait("visible", "name=formulaBarEditor", timeout=30)
    if percent:
        d.click("name=measureFormatPercentButton")
        d.wait("idle")
    d.type("name=formulaBarEditor", formula, clear=True)
    d.wait("idle")
    ctx.shot()


def commit_measure(d) -> None:
    d.click("name=formulaBarCommit")
    d.wait("idle", timeout=30)


@journey("D28", "New measure Total = SUM(Orders[Amount]) in a card", "model")
def d28(d, ctx):
    path = ctx.data / "orders.csv"
    rows = data.write_orders_csv(path, 200)
    with ctx.step("measure_made"):
        load_file(d, path)
        make_measure(d, ctx, "Total = SUM(orders[Amount])")
        commit_measure(d)
        goto(d, "Report")
        text = common.text_of(d)
        named = [l.strip()[:80] for l in text.splitlines() if "Total" in l][:3]
        ctx.check("reportFieldName___dax_measure__:Total " in text, "the measure Total is not in the field list after the formula bar commit; "
                  f"lines with Total: {named}")
    with ctx.step("card_value"):
        add_visual(d, "card", {"Fields": "__dax_measure__:Total"}, "orders")
        want = sum(int(v) for v in data.col(rows, "Amount"))
        got = [parse_number(t) for t in card_texts(d)]
        ctx.check(got and abs(got[0] - want) < 1, f"card {card_texts(d)} vs plain sum {want}")
        ctx.shot()


@journey("D29", "Measure with DIVIDE formatted as a percentage: card text xx.x%", "model")
def d29(d, ctx):
    path = ctx.data / "orders.csv"
    rows = data.write_orders_csv(path, 200)
    a_total = sum(int(r[6]) for r in rows if r[2] == "Region A")
    total = sum(int(r[6]) for r in rows)
    with ctx.step("measure_made"):
        load_file(d, path)
        make_measure(d, ctx, 'Share = DIVIDE(SUM(orders[Amount]), SUM(orders[Amount]) * 4)')
    with ctx.step("commit_then_percentage_format"):
        # By design the number format belongs to a saved measure ("Save the measure first to set its number format."), and the "%" toggle
        # needs a chosen format ("Choose a number format first."): so commit, pick Percentage in the Format box, then add the card.
        commit_measure(d)
        goto(d, "Data")  # the Format box is in the Measure tools tab of the Data view and needs the saved measure selected in the Data fields list
        d.click("name=dataFieldSelect___dax_measure__:Share")
        d.wait("idle")
        d.click("name=dataNodeEditDax_Share")  # Edit DAX opens the saved measure in the formula bar, which enables the Format box
        d.wait("idle")
        common.click_named(d, "ribbonTab_Measure tools")
        ctx.check("measureFormatBox" in common.text_of(d), "no Format box on the Measure tools tab after the measure was saved")
        d.click("name=measureFormatBox")
        d.wait("idle")
        d.click("text=Percentage index=0")  # the popup entry of the Format box
        d.wait("idle")
        ctx.shot()
        goto(d, "Report")
    with ctx.step("card_text"):
        add_visual(d, "card", {"Fields": "__dax_measure__:Share"}, "orders")
        texts = card_texts(d)
        ctx.check(texts and re.fullmatch(r"\d+(\.\d+)?\s?%", texts[0].strip()),
                  f"the measure was saved and set to Percentage, yet the card text is {texts}, not xx.x% (plain Python: 25.0%)")
        ctx.check(abs(parse_number(texts[0]) - 25.0) < 0.05, f"card {texts[0]!r}, plain Python says 25.0%")


@journey("D30", "Calculated column [Amount] * 2 in the Data view", "model")
def d30(d, ctx):
    path = ctx.data / "orders.csv"
    rows = data.write_orders_csv(path, 30)
    with ctx.step("load"):
        load_file(d, path)
    with ctx.step("new_column"):
        goto(d, "Data")
        common.click_named(d, "ribbonTab_Modeling")
        d.click("name=ribbonCommand_model.newCalculatedColumn")
        d.wait("visible", "name=formulaBarEditor", timeout=30)
        d.type("name=formulaBarEditor", "Double = orders[Amount] * 2", clear=True)
        d.wait("idle")
        commit_measure(d)
        ctx.shot()
    with ctx.step("values_in_data_view"):
        from daily.ui import data_view
        view = data_view(d)
        ctx.check("Double" in view.names, f"columns {view.names}")
        i = view.names.index("Double")
        want = [str(int(r[6]) * 2) for r in rows][:len(view.rows)]
        got = [row[i] for row in view.rows]
        ctx.check(got == want, f"Double {got[:6]} vs {want[:6]}")
        ctx.shot()
