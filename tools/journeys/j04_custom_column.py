"""j04: Add Column > Custom Column with a formula that has a missing closing quote, then the correct formula.

Known defects (expected-fail, fixed by UX1.10): the syntax error does not show a message with its line and column, its
colour is not the error colour, and the Add column button is disabled with no visible reason.

The new column's values are not exposed by the driver (table cells beyond the first column have no text), so the check
reads the column count of the query and the formula in the Advanced Editor.
"""

from __future__ import annotations

import re

from journeys import common
from journeys.synthetic import write_orders_csv

NAME = "j04"
BAD_FORMULA = '[Region] = "x'
GOOD_FORMULA = "[Amount] * 2"
# the driver drops "&" typed into the formula editor (a QTest key mapping gap), so the formulas avoid it
# the completion popup covers the Add button after typing: a click on the dialog title closes it first
COLUMN = "Label"
REASON = "the error message does not give the line and column, and Add column is disabled without a visible reason"
FIXED_BY = "UX1.10"
DIALOG = "name=customColumnNameEdit"


def is_red(colour: str | None) -> bool:
    match = re.fullmatch(r"#([0-9a-f]{2})([0-9a-f]{2})([0-9a-f]{2})", colour or "")
    if not match:
        return False
    red, green, blue = (int(part, 16) for part in match.groups())
    return red >= 150 and red > 2 * max(green, blue)


def findings_in_dialog(d) -> list[dict]:
    return d.snapshot(scope="window=Custom Column")["findings"]


def status_line(d) -> str:
    text = common.text_of(d, "name=customColumnSyntaxStatus")
    return text.replace("\n", " ")


def run(d, ctx) -> None:
    source = ctx.data / "orders.csv"
    write_orders_csv(source)
    ctx.expect_fail("bad_formula_message", REASON, fixed_by=FIXED_BY)
    ctx.expect_fail("bad_formula_colour", "the syntax error is not drawn in the error colour", fixed_by=FIXED_BY)
    ctx.expect_fail("add_disabled_with_reason", REASON, fixed_by=FIXED_BY)
    ctx.expect_fail("correct_formula_enables_add", "after a syntax error, a corrected formula does not re-enable Add "
                    "column until the name is edited (found by this journey)", fixed_by=FIXED_BY)
    common.transform_csv(d, source)

    with ctx.step("custom_dialog_opens"):
        d.click("window=orders - Power Query Editor text=Add Column index=0")
        d.wait("idle")
        d.click("name=powerQueryCommand_add_custom_column")
        d.wait("visible", DIALOG, timeout=30)
        d.wait("idle")
        ctx.shot("window=Custom Column")

    with ctx.step("name_typed"):
        d.type(DIALOG, COLUMN, clear=True)
        ctx.check(common.text_of(d, DIALOG).find(f'value="{COLUMN}"') >= 0, "the name did not take the typed text")
        ctx.shot("window=Custom Column")

    with ctx.step("bad_formula_typed"):
        d.type("name=customColumnFormulaEdit", BAD_FORMULA, clear=True)
        d.click("name=customColumnDialogTitle")
        d.wait("idle")
        line = status_line(d)
        ctx.check(line.strip() != "" and "No syntax errors" not in line,
                  f"no syntax error shown for {BAD_FORMULA!r}: {line[:160]!r}")
        ctx.shot("window=Custom Column")

    with ctx.step("bad_formula_message"):
        line = status_line(d)
        ctx.check(re.search(r"line\s*\d+", line, re.I) is not None and re.search(r"column\s*\d+", line, re.I) is not None,
                  f"the error does not give a line and a column: {line[:160]!r}")

    with ctx.step("bad_formula_colour"):
        colour = common.fg_of(common.text_of(d, "name=customColumnSyntaxStatus"))
        ctx.check(is_red(colour), f"the error text colour is {colour}, not an error colour")

    with ctx.step("add_disabled_with_reason"):
        save = common.text_of(d, "name=customColumnSaveButton")
        ctx.check("disabled" in save, "the Add column button is enabled for a broken formula")
        reasonless = [row for row in findings_in_dialog(d) if row["kind"] == "disabled_without_reason"]
        ctx.check(not reasonless, f"Add column is disabled with no visible reason: {len(reasonless)} control(s)")
        ctx.shot("window=Custom Column")

    with ctx.step("correct_formula_enables_add"):
        d.type("name=customColumnFormulaEdit", GOOD_FORMULA, clear=True)
        d.click("name=customColumnDialogTitle")
        d.wait("idle")
        ctx.check("disabled" not in common.text_of(d, "name=customColumnSaveButton"),
                  f"Add column stays disabled for {GOOD_FORMULA!r}: {status_line(d)[:120]!r}")
        ctx.shot("window=Custom Column")

    if "disabled" in common.text_of(d, "name=customColumnSaveButton"):
        d.type(DIALOG, COLUMN, clear=True)
        d.wait("idle")

    with ctx.step("column_added"):
        d.click("name=customColumnSaveButton")
        d.wait("gone", DIALOG, timeout=30)
        d.wait("idle")
        ctx.shot("window=orders - Power Query Editor")

    with ctx.step("column_count_and_formula"):
        count = common.text_of(d, "name=powerQueryCountLabel")
        ctx.check("6 columns" in count, f"the query says {count.strip()[:90]!r}, expected 6 columns")
        common.click_tab(d, "Home")
        d.click("name=openPowerQueryMEditorHomeButton")
        d.wait("visible", "window=Advanced Editor", timeout=30)
        text = common.text_of(d, "window=Advanced Editor")
        ctx.check(COLUMN in text and "Amount" in text, f"the M text lacks the new column: {text[:200]!r}")
        d.key("escape")
        d.wait("gone", "window=Advanced Editor", timeout=10)

