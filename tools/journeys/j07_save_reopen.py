"""j07: a Transform step (Uppercase) on the Sales query, a column chart with Region, Sales and Channel, then save the
project, close the app, reopen the saved file and check the tables, the visual, its wells and the applied step again.
The report page must look the same before and after (at most 0.5 % of pixels differ).

The project is saved into the journey's temp folder (never the repository, never a real project file).
"""

from __future__ import annotations

import re

from journeys import common
from journeys.synthetic import write_sales_csv
from analytics_studio.drive import pixels

NAME = "j07"
MAX_SHARE = 0.005
WELLS = [("visualFieldDrop_X_axis", "Region"), ("visualFieldDrop_Y_axis", "Sales"),
         ("visualFieldDrop_Legend", "Channel")]


def run(d, ctx) -> None:
    source = ctx.data / "sales.csv"
    project = ctx.runner.out / NAME / f"saved_project_{ctx.palette}.npa"
    project.parent.mkdir(parents=True, exist_ok=True)
    write_sales_csv(source)

    with ctx.step("transform_step_on_sales"):
        common.transform_csv(d, source)
        common.click_tab(d, "Transform")
        first = common.preview_first_column(d)[0].strip()
        d.click(f"name=powerQueryDataPreview item={first}")
        d.click("name=powerQueryCommand_uppercase_text")
        d.wait("idle")
        steps = common.row_labels(common.text_of(d, "name=powerQueryAppliedStepsPane"))
        ctx.check("Uppercased Text" in steps, f"the applied steps are {steps}")
        common.click_tab(d, "Home")
        d.click("name=powerQueryCloseApplyButton")
        d.wait("gone", "name=powerQueryCloseApplyButton", timeout=common.wait_cap(60))
        d.wait("idle")

    with ctx.step("visual_built"):
        d.click("name=workspaceNavigationButton_Report")
        d.wait("idle")
        d.click("name=visualTypeButton_column")
        d.wait("idle")
        if "reportFieldName_Region" not in common.text_of(d):
            d.wait("visible", "name=fieldTable_sales", timeout=common.wait_cap(10))
            d.click("name=fieldTable_sales")
            d.wait("idle")
        for well, field in WELLS[:2]:
            d.drag(f"name=reportFieldName_{field}", f"name={well}")
            d.wait("idle")
        d.drag("name=reportFieldName_Channel", "name=visualFieldDrop_Legend")
        d.wait("idle")
        common.click_named(d, "visualTab_format")
        if "visualPropertyToggle_show_legend checked" not in common.text_of(d):
            d.key("space", on="name=visualPropertyToggle_show_legend")
            d.wait("idle")
        common.click_named(d, "visualTab_build")
        d.wait("visible", "name=fieldTable_sales", timeout=common.wait_cap(10))
        ctx.check("fieldTable_sales" in common.text_of(d), "the sales table is not in the field list")
        before = ctx.capture()
        ctx.shot()

    with ctx.step("project_saved"):
        d.click("name=ribbonTab_File")
        d.wait("idle")
        d.files(project)
        d.click("name=ribbonCommand_project.saveAs")
        d.wait("idle", timeout=30)
        ctx.check(project.exists(), "the project file was not written")

    d.stop()
    d.project = str(project)
    d.start()
    d.wait("visible", "name=workspaceNavigationButton_Report", timeout=common.wait_cap(60))

    with ctx.step("reopened_tables_visual_wells"):
        d.click("name=workspaceNavigationButton_Report")
        d.wait("idle")
        d.wait("visible", "name=fieldTable_sales", timeout=common.wait_cap(10))
        text = common.text_of(d)
        ctx.check("fieldTable_sales" in text, "the sales table is missing after reopen")
        ctx.check("chartCard_" in text, "the column chart is missing after reopen")
        common.click_named(d, "chartCard_Column chart")
        common.click_named(d, "visualTab_build")
        text = common.text_of(d)
        for well, field in WELLS:
            ctx.check(f'visualWellField "{field}"' in text, f"{field} is not on a well after reopen")

    with ctx.step("applied_step_after_reopen"):
        d.click("name=workspaceNavigationButton_Data")
        d.wait("idle")
        common.click_named(d, "ribbonTab_Home")
        d.click("name=ribbonCommand_data.transform")
        d.wait("visible", "name=powerQueryCloseApplyButton", timeout=common.wait_cap(60))
        d.click("name=powerQueryQueriesList item=sales")
        d.wait("idle")
        steps = common.row_labels(common.text_of(d, "name=powerQueryAppliedStepsPane"))
        ctx.check("Uppercased Text" in steps, f"the applied steps after reopen are {steps}")
        common.click_tab(d, "Home")
        d.click("name=powerQueryCloseApplyButton")
        d.wait("gone", "name=powerQueryCloseApplyButton", timeout=common.wait_cap(60))

    with ctx.step("report_page_unchanged"):
        d.click("name=workspaceNavigationButton_Report")
        d.wait("idle")
        card = re.search(r"#(chartCard_[^ ]+ ?[^\"@]*?)\"? @", d.snapshot()["text"])
        # OI-285: the card's title strip (top-left), never its centre: the centre lands on a column and picks it
        d.click(f"name={card.group(1).strip()}", offset=(12, 8)) if card else None
        d.wait("idle")
        after = ctx.capture()
        share = _diff(before, after)
        ctx.check(share <= MAX_SHARE, f"the report page differs by {share * 100:.2f} % after reopen (max 0.5 %)")
        ctx.shot()


def well_fields(text: str, well: str) -> set[str]:
    """Fields listed under one well's row of the snapshot (the lines that follow it, up to the next well)."""
    fields: set[str] = set()
    inside = False
    for line in text.splitlines():
        if f"#{well} " in line:
            inside = True
            continue
        if inside and "visualFieldDrop_" in line:
            break
        if inside:
            fields.update(re.findall(r'visualWellField "(.+?)"', line))
    return fields


def _diff(before, after) -> float:
    from PySide6.QtGui import QImage

    old = pixels.to_rgb(QImage(str(before)))
    new = pixels.to_rgb(QImage(str(after)))
    return pixels.diff_fraction(old, new)
