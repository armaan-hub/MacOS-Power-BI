"""D27-D30: relationships, measures and calculated columns."""

from __future__ import annotations

import re

from daily import data
from daily.core import journey
from daily.j_clean import not_probed
from daily.ui import add_visual, card_texts, goto, load_file, parse_number
from journeys import common


@journey("D27", "Relationship Orders -> Customers, column chart Segment x Sum Amount", "model")
def d27(d, ctx):
    with ctx.step("relationship_and_chart"):
        ctx.gap("the column chart is a canvas: bar values and data labels are not exposed, so the Segment totals cannot be read "
                "(the relationship itself was not probed either: Manage relationships dialog objectNames)")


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
        make_measure(d, ctx, 'Share = DIVIDE(SUM(orders[Amount]), SUM(orders[Amount]) * 4)', percent=True)
    with ctx.step("commit"):
        commit_measure(d)
    with ctx.step("card_text"):
        add_visual(d, "card", {"Fields": "__dax_measure__:Share"}, "orders")
        texts = card_texts(d)
        ctx.check(texts and re.fullmatch(r"\d+(\.\d)?\s?%", texts[0].strip()), f"card text {texts} is not xx.x%")
        ctx.check(abs(parse_number(texts[0]) - 25.0) < 0.05, f"card {texts[0]!r}, plain Python says 25.0%")


@journey("D30", "Calculated column [Amount] * 2 in the Data view", "model")
def d30(d, ctx):
    path = ctx.data / "orders.csv"
    rows = data.write_orders_csv(path, 30)
    with ctx.step("load"):
        load_file(d, path)
    with ctx.step("new_column"):
        not_probed(ctx, "the New column entry (Table tools > New column dialog and its formula box) was not probed")
