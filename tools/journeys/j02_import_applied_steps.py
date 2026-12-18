"""j02: the sheet with a title row, opened with Transform Data: the Applied Steps and the Advanced Editor.

Power BI's Excel import gives Source, Navigation, Promoted Headers, Changed Type; since UX2.3 Transform Data does too
(the title row is promoted, as in Power BI).
"""

from __future__ import annotations

from journeys import common
from journeys.synthetic import write_multi_sheet_xlsx

NAME = "j02"
EXPECTED_STEPS = ["Source", "Navigation", "Promoted Headers", "Changed Type"]


def run(d, ctx) -> None:
    book = ctx.data / "synthetic_multi.xlsx"
    write_multi_sheet_xlsx(book)

    with ctx.step("transform_opens"):
        common.open_excel(d, book)
        d.click("name=navigatorTree item=synthetic_multi.xlsx [3]/Costs")
        d.click("name=navigatorTransformDataButton")
        d.wait("visible", "name=powerQueryCloseApplyButton", timeout=common.wait_cap(60))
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
        for fragment in ("Excel.Workbook(File.Contents(", '[Item="Costs",Kind="Sheet"]', "Table.PromoteHeaders("):
            ctx.check(fragment in text, f"the Advanced Editor M text has no {fragment}: {text[:300]}")
        ctx.check(text.count("Table.TransformColumnTypes(") == 1,
                  f"the Advanced Editor M text has {text.count('Table.TransformColumnTypes(')} Changed Type steps, expected 1")
        ctx.check("/tmp/studio_journey_data/" in text, f"the Source line does not show the fixed journey folder: {text[:300]}")
        ctx.shot("window=Advanced Editor")
        d.key("escape")
        d.wait("gone", "window=Advanced Editor", timeout=10)
