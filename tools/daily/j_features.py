"""F01...: feature journeys (new features of the UX7 tasks). They are counted apart from the 43 core journeys D01..D43."""

from __future__ import annotations

import re

from daily import data
from daily.core import journey
from daily.ui import add_visual, ensure_field, load_file, parse_number
from journeys import common


def card_text_lines(d, card: str) -> list[str]:
    """Every QQuickText line inside one card visual, in snapshot order."""
    lines = common.text_of(d).splitlines()
    out: list[str] = []
    for i, line in enumerate(lines):
        if f"#{card} " in line:
            indent = len(line) - len(line.lstrip())
            for follow in lines[i + 1:]:
                if len(follow) - len(follow.lstrip()) <= indent:
                    break
                match = re.search(r'QQuickText[^"]*"([^"]*)" @', follow)
                if match:
                    out.append(match.group(1))
            break
    return out


@journey("F01", "Multi-row card by Region: one row per Region with the Amount sum", "feature")
def f01(d, ctx):
    path = ctx.data / "orders.csv"
    rows = data.write_orders_csv(path, 200)
    sums = data.sum_by(rows, "Region", "Amount")
    with ctx.step("build_multi_row_card"):
        load_file(d, path)
        add_visual(d, "multiRowCard", {"Fields": "Region"}, "orders", new=True)
        ensure_field(d, "orders", "Amount")
        d.drag("name=reportFieldName_Amount", "name=visualFieldDrop_Fields")
        d.wait("idle")
        ctx.shot()
    with ctx.step("rows_are_the_region_sums"):
        texts = card_text_lines(d, "cardVisual_Multi-row card")
        for region, total in sorted(sums.items()):
            ctx.check(region in texts, f"no row titled {region!r}; the card shows {texts[:12]}")
            at = texts.index(region)
            ctx.check(at + 1 < len(texts) and abs(parse_number(texts[at + 1]) - total) < 0.5,
                      f"{region}: the card shows {texts[at + 1:at + 3]}, plain-Python sum of Amount {total}")
            ctx.check(at + 2 < len(texts) and texts[at + 2] == "Amount", f"{region}: label under the value is {texts[at + 2:at + 3]}, expected 'Amount'")
        titles = [t for t in texts if t in sums]
        ctx.check(titles == sorted(sums), f"rows in the order {titles}, expected A to Z {sorted(sums)}")


def _after(texts: list[str], marker: str) -> list[str]:
    return texts[texts.index(marker) + 1:] if marker in texts else []


@journey("F02", "Drill through from a Region bar to a detail page", "feature")
def f02(d, ctx):
    path = ctx.data / "orders.csv"
    rows = data.write_orders_csv(path, 200)
    sums = data.sum_by(rows, "Region", "Amount")
    with ctx.step("build_region_bars"):
        load_file(d, path)
        add_visual(d, "column", {"X_axis": "Region", "Y_axis": "Amount"}, "orders", new=True)
        found = re.findall(r"#chartCard_([^\s\"]+(?: [^\s\"#]+)*) ", common.text_of(d))
        ctx.check(bool(found), "no chart card on the page after adding the column chart")
        ctx.state["chart"] = found[0]
        ctx.shot()
    with ctx.step("detail_page_takes_region"):
        d.click("name=addReportPageButton")
        d.wait("idle")
        add_visual(d, "card", {"Fields": "Amount"}, "orders", new=True)
        d.click("name=reportPageTab_Overview")  # a page tab leaves no visual selected: the page's Drill through well shows
        d.wait("idle")
        d.click("name=reportPageTab_Page 2")
        d.wait("idle")
        ensure_field(d, "orders", "Region")
        d.drag("name=reportFieldName_Region", "name=drillThroughWell")
        d.wait("idle")
        ctx.check("drillThroughField" in common.text_of(d), "the Region field did not land in the Drill through well")
        ctx.shot()
        d.click("name=reportPageTab_Overview")
        d.wait("idle")
    with ctx.step("right_click_a_bar_and_drill_through"):
        d.click(f"name=chartCard_{ctx.state['chart']}", button="right")
        d.wait("idle")
        d.click("text=Drill through index=0")  # the menu item (its label and mnemonic text match too)
        d.wait("idle")
        ctx.shot()
        d.click("name=drillThroughTarget_Page 2")
        d.wait("idle")
        ctx.shot()
    with ctx.step("detail_shows_the_clicked_region"):
        text = common.text_of(d)
        match = re.search(r'drillThroughFilterText[^"]*"([^"]*) is ([^"]*)"', text)
        ctx.check(match is not None, "the Filters pane shows no drill-through filter on the detail page")
        region = match.group(2)
        ctx.check(match.group(1) == "Region" and region in sums, f"the drill-through filter is {match.group(0)[:80]!r}; Regions are {sorted(sums)}")
        lines = card_text_lines(d, "cardVisual_Card")
        ctx.check(any(abs(parse_number(line) - sums[region]) < 0.5 for line in lines if re.search(r"\d", line)),
                  f"the detail card shows {lines[:4]}, plain-Python Amount sum of {region} is {sums[region]}")
        ctx.check("drillThroughBackButton" in text, "no Back button on the detail page")
    with ctx.step("back_returns_to_the_source_page"):
        d.click("name=drillThroughBackButton")
        d.wait("idle")
        text = common.text_of(d)
        ctx.check("drillThroughBackButton" not in text, "the Back button is still shown on the source page")
        ctx.check(f"chartCard_{ctx.state['chart']}" in text, "the source chart is not shown after Back")
        ctx.shot()
