"""j01: a multi-sheet Excel workbook through Get Data, the three sheets ticked in the Navigator, then Load.

Known defects (expected-fail, not fixed here): the Navigator's count text is under 4.5:1 on the dark palette (UX1.8);
the Costs sheet has a title row above its header, so the title row becomes the column header and the sheet keeps 6 rows
(import applied steps, after UX1.12).
"""

from __future__ import annotations

import re

from journeys import common
from journeys.synthetic import write_multi_sheet_xlsx

NAME = "j01"
SHEET_COLUMNS = {"Sales": ["Region", "Product", "Units", "Sales"], "Costs": ["Region", "Cost"],
                 "Targets": ["Region", "Target"]}
SHEET_ROWS = {"Sales": 20, "Costs": 4, "Targets": 4}
COSTS_FIXED_BY = "import applied steps (after UX1.12 replan)"
COSTS_REASON = "Costs has a title row above its header: the title row becomes the header and the rows are wrong"
BOOK_ITEM = "name=navigatorTree item=synthetic_multi.xlsx [3]"


def run(d, ctx) -> None:
    book = ctx.data / "synthetic_multi.xlsx"
    write_multi_sheet_xlsx(book)
    ctx.expect_fail("navigator_preview_costs", COSTS_REASON, fixed_by=COSTS_FIXED_BY)
    ctx.expect_fail("columns_costs", COSTS_REASON, fixed_by=COSTS_FIXED_BY)

    with ctx.step("navigator_lists_sheets"):
        common.open_excel(d, book)
        text = common.text_of(d, "name=navigatorTree")
        for sheet in SHEET_COLUMNS:
            ctx.check(common.row_present(text, sheet), f"sheet {sheet} is not listed: {text}")
        ctx.check(common.row_present(text, "synthetic_multi.xlsx [3]"), "book row with 3 sheets missing")
        ctx.shot("window=Navigator")

    d.click("name=navigatorSelectMultiple")
    for sheet in SHEET_COLUMNS:
        with ctx.step(f"navigator_preview_{sheet.lower()}"):
            d.click(f"{BOOK_ITEM}/{sheet}")
            label = common.line_with(common.text_of(d, "window=Navigator"), "rows total") or ""
            want = f"{len(SHEET_COLUMNS[sheet])} columns"
            match = re.search(r"(\d+) rows total", label)
            rows = int(match.group(1)) if match else -1
            ctx.check(want in label and rows == SHEET_ROWS[sheet],
                      f"preview of {sheet} says {label.strip()!r}, expected {want}, {SHEET_ROWS[sheet]} rows total")

    with ctx.step("navigator_text_contrast"):
        d.click(f"{BOOK_ITEM}/Sales")
        ratio = common.contrast_of(common.text_of(d, "window=Navigator"), "rows total")
        ctx.check(ratio is not None and ratio >= 4.5, f"navigator count text contrast {ratio}:1 (need 4.5:1)")

    with ctx.step("navigator_three_ticked"):
        for sheet in SHEET_COLUMNS:
            d.click(f"name=navigatorTree item=synthetic_multi.xlsx [3]/{sheet} part=check")
            d.wait("idle")
        states = _states(d)
        ctx.shot("name=navigatorTree")
        ctx.check(all(state == "checked" for state in states.values()), f"tick states after three clicks: {states}")

    states = _states(d)
    for sheet, state in states.items():
        if state != "checked":
            d.click(f"name=navigatorTree item=synthetic_multi.xlsx [3]/{sheet} part=check")
            d.wait("idle")

    with ctx.step("three_tables_loaded"):
        d.click("name=navigatorLoadButton")
        d.wait("idle", timeout=30)
        tree = common.text_of(d)
        for sheet in SHEET_COLUMNS:
            ctx.check(f"fieldTable_{sheet}" in tree, f"table {sheet} is not in the field list")
        ctx.shot()

    for sheet, columns in SHEET_COLUMNS.items():
        with ctx.step(f"columns_{sheet.lower()}"):
            names = common.fields_under(common.text_of(d), sheet)
            if not set(columns) <= names:
                d.click(f"name=fieldTable_{sheet}")
                names = common.fields_under(common.text_of(d), sheet)
            for column in columns:
                ctx.check(column in names, f"column {column} of {sheet} is not in the field list: {sorted(names)}")

    with ctx.step("transform_two_ticked"):
        common.open_excel(d, book)
        d.click("name=navigatorSelectMultiple")
        d.click("name=navigatorTree item=synthetic_multi.xlsx [3]/Sales part=check")
        d.click("name=navigatorTree item=synthetic_multi.xlsx [3]/Targets part=check")
        d.wait("idle")
        d.click("name=navigatorTransformDataButton")
        d.wait("visible", "name=powerQueryCloseApplyButton", timeout=60)
        queries = common.text_of(d, "name=powerQueryQueriesList")
        ctx.check(common.row_present(queries, "Sales (2)") and common.row_present(queries, "Targets (2)"),
                  f"the Queries list does not hold both ticked sheets as new queries: {queries}")
        ctx.shot("name=powerQueryQueriesList")
        d.click("name=powerQueryCloseApplyButton")
        d.wait("idle", timeout=30)


def _states(d) -> dict[str, str | None]:
    text = common.text_of(d, "name=navigatorTree")
    return {sheet: common.row_state(text, sheet) for sheet in SHEET_COLUMNS}
