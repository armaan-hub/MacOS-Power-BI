"""j08: Report, Data and Model views, then each main ribbon tab, on the loaded synthetic Sales table.

No assert on the findings today: the counts of low_contrast and clipped_text findings (snapshot) are written into the
report as notes, and UX1.8 turns them into asserts. Each view and ribbon tab is screenshot for its baseline.
"""

from __future__ import annotations

from journeys import common
from journeys.synthetic import write_sales_csv

NAME = "j08"
VIEWS = ["Report", "Data", "Model"]
RIBBON_TABS = ["Home", "Insert", "Modeling", "View", "Optimize", "Help"]


def counts_of(d) -> dict[str, int]:
    result = d.snapshot()
    return {kind: int(result["counts"].get(kind, 0)) for kind in ("low_contrast", "clipped_text")}


def run(d, ctx) -> None:
    source = ctx.data / "sales.csv"
    write_sales_csv(source)
    common.open_csv(d, source)
    d.click("name=navigatorLoadButton")
    d.wait("idle", timeout=30)

    for view in VIEWS:
        with ctx.step(f"view_{view.lower()}"):
            d.click(f"name=workspaceNavigationButton_{view}")
            d.wait("idle")
            counts = counts_of(d)
            ctx.note(f"{view} view findings: low_contrast {counts['low_contrast']}, "
                     f"clipped_text {counts['clipped_text']}")
            ctx.shot()

    d.click("name=workspaceNavigationButton_Report")
    d.wait("idle")
    for tab in RIBBON_TABS:
        with ctx.step(f"ribbon_{tab.lower()}"):
            d.click(f"name=ribbonTab_{tab}")
            d.wait("idle")
            counts = counts_of(d)
            ctx.note(f"ribbon {tab} findings: low_contrast {counts['low_contrast']}, "
                     f"clipped_text {counts['clipped_text']}")
            ctx.shot()
