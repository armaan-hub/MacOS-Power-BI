"""j05: Add Column > Conditional Column with two clauses and an else value, then OK.

Clause 1: If Region equals "Region A" Then "A"; clause 2: If Region equals "Region B" Then "B"; Else "other".
The new column is the last column, so its values are read from the Advanced Editor's M text (the driver exposes the
first column's cells only). Known defect (expected-fail on the dark palette, fixed by UX1.8): the If/Then clause labels
are drawn with almost no contrast against the dark dialog.
"""

from __future__ import annotations

from journeys import common
from journeys.synthetic import write_orders_csv

NAME = "j05"
DIALOG = "window=Add Conditional Column"
COLUMN = "Tier"


def pick_column(d, index: int, column: str) -> None:
    combo = f"name=conditionalClauseColumn index={index}"
    d.click(combo)
    d.type(combo, column)
    d.key("Return")
    d.wait("idle")


def run(d, ctx) -> None:
    source = ctx.data / "orders.csv"
    write_orders_csv(source)
    ctx.expect_fail("clause_labels_contrast", "the If/Then clause labels are under 4.5:1 on the dark dialog",
                    fixed_by="UX1.8", palettes=("dark",))
    common.transform_csv(d, source)

    with ctx.step("dialog_opens"):
        common.click_tab(d, "Add Column")
        d.click("name=powerQueryCommand_conditional_column")
        d.wait("visible", "name=conditionalColumnNameEdit", timeout=30)
        ctx.shot(DIALOG)

    with ctx.step("clauses_filled"):
        d.type("name=conditionalColumnNameEdit", COLUMN, clear=True)
        pick_column(d, 0, "Region")
        d.type("name=conditionalClauseTestValue index=0", "Region A", clear=True)
        d.type("name=conditionalClauseOutputValue index=0", "A", clear=True)
        d.click("name=addConditionalClauseButton")
        d.wait("idle")
        pick_column(d, 1, "Region")
        d.type("name=conditionalClauseTestValue index=1", "Region B", clear=True)
        d.type("name=conditionalClauseOutputValue index=1", "B", clear=True)
        d.type("name=conditionalElseValue", "other", clear=True)
        text = common.text_of(d, DIALOG)
        ctx.check('value="Region A"' in text and 'value="Region B"' in text, "a clause value did not take the typed text")
        ctx.check('value="other"' in text and f'value="{COLUMN}"' in text, "the else value or the name did not take")
        ctx.shot(DIALOG)

    with ctx.step("clause_labels_contrast"):
        text = common.text_of(d, DIALOG)
        ratio = common.contrast_of(text, '"Then"')
        ctx.check(ratio is not None and ratio >= 4.5, f"the Then label contrast is {ratio}:1 (need 4.5:1)")
        ctx.shot(DIALOG)

    with ctx.step("ok_adds_column"):
        d.click("name=conditionalColumnOkButton")
        d.wait("gone", DIALOG, timeout=30)
        d.wait("idle")
        ctx.check("6 columns" in common.text_of(d, "name=powerQueryCountLabel"), "the query does not have 6 columns")
        ctx.shot("window=orders - Power Query Editor")

    with ctx.step("column_values_in_m"):
        common.click_tab(d, "Home")
        d.click("name=openPowerQueryMEditorHomeButton")
        d.wait("visible", "window=Advanced Editor", timeout=30)
        m_text = common.text_of(d, "window=Advanced Editor")
        for fragment in ('"Region A"', '"Region B"', '"other"', f'"{COLUMN}"'):
            ctx.check(fragment in m_text, f"{fragment} is not in the M text: {m_text[:200]!r}")
        ctx.shot("window=Advanced Editor")
        d.key("escape")
        d.wait("gone", "window=Advanced Editor", timeout=10)
