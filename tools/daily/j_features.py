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
