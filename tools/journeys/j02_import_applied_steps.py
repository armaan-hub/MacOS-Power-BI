"""j02: the sheet with a title row, opened with Transform Data: the Applied Steps and the Advanced Editor.

Power BI's Excel import gives Source, Navigation, Promoted Headers, Changed Type. Today the title row is not promoted,
so the Applied Steps differ (expected-fail, fixed by the import replan UX1.12).
"""

from __future__ import annotations

from journeys import common
from journeys.synthetic import write_multi_sheet_xlsx

NAME = "j02"
EXPECTED_STEPS = ["Source", "Navigation", "Promoted Headers", "Changed Type"]
FIXED_BY = "import applied steps (after UX1.12 replan)"


def run(d, ctx) -> None:
    book = ctx.data / "synthetic_multi.xlsx"
    write_multi_sheet_xlsx(book)
    ctx.expect_fail("applied_steps_import", "the Applied Steps of the title-row sheet are empty; Power BI gives "
                    "Source, Navigation, Promoted Headers, Changed Type", fixed_by=FIXED_BY)

    with ctx.step("transform_opens"):
        common.open_excel(d, book)
        d.click("name=navigatorTree item=synthetic_multi.xlsx [3]/Costs")
        d.click("name=navigatorTransformDataButton")
        d.wait("visible", "name=powerQueryCloseApplyButton", timeout=60)
        ctx.check(common.row_present(common.text_of(d, "name=powerQueryQueriesList"), "Costs"),
                  "the Costs query is not in the Queries list")
        ctx.shot("window=Costs - Power Query Editor")

    with ctx.step("applied_steps_import"):
        pane = common.text_of(d, "name=powerQueryAppliedStepsPane")
        steps = [] if "powerQueryStepsEmptyState" in pane else common.row_labels(pane)
        ctx.check(steps == EXPECTED_STEPS, f"applied steps are {steps}, expected {EXPECTED_STEPS}")
        ctx.shot("window=Costs - Power Query Editor")

    with ctx.step("advanced_editor_text"):
        d.click("name=openPowerQueryMEditorHomeButton")
        d.wait("visible", "window=Advanced Editor", timeout=30)
        text = common.text_of(d, "window=Advanced Editor")
        ctx.check("let" in text.lower() and "Source" in text, f"the Advanced Editor shows no M text: {text[:300]}")
        ctx.shot("window=Advanced Editor")
        d.key("escape")
        d.wait("gone", "window=Advanced Editor", timeout=10)
