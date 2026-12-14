"""j08: Report, Data and Model views, then each main ribbon tab, on the loaded synthetic Sales table; then the theme.

No assert on the findings today: the counts of low_contrast and clipped_text findings (snapshot) are written into the
report as notes, and UX1.8 turns them into asserts. Each view and ribbon tab is screenshot for its baseline.

theme_follows_palette: the main window (its content control, pixels) must be mostly dark under the dark palette and
mostly light under the light one. The app has no dark QML theme: the palette only changes native Qt widgets, so under
dark the window stays light. That is the UX1.8 defect (one light theme everywhere, or a real dark one).
"""

from __future__ import annotations

from journeys import common
from journeys.synthetic import write_sales_csv

THEME_REASON = ("the main window does not follow the dark palette: the app has no dark QML theme, the palette only "
                "changes native widgets (measured: {share:.1f} % dark pixels in the window under dark, need more than 50 %)")

NAME = "j08"
VIEWS = ["Report", "Data", "Model"]
RIBBON_TABS = ["Home", "Insert", "Modeling", "View", "Optimize", "Help"]


def counts_of(d) -> dict[str, int]:
    result = d.snapshot()
    return {kind: int(result["counts"].get(kind, 0)) for kind in ("low_contrast", "clipped_text")}


def dark_share(path) -> float:
    """Percent of the window's pixels that are dark (luminance below half)."""
    from analytics_studio.drive import pixels
    from PySide6.QtGui import QImage

    rgb = pixels.to_rgb(QImage(str(path))).astype(float)
    lum = (0.2126 * rgb[..., 0] + 0.7152 * rgb[..., 1] + 0.0722 * rgb[..., 2]) / 255
    return float((lum < 0.5).mean() * 100)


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
    ctx.expect_fail("theme_follows_palette", THEME_REASON.format(share=0.7), "UX1.8", palettes=("dark",))
    with ctx.step("theme_follows_palette"):
        path = ctx.capture("name=ApplicationWindowContentControl")
        share = dark_share(path)
        if ctx.palette == "dark":
            ctx.check(share > 50, THEME_REASON.format(share=share))
        else:
            ctx.check(share < 50, f"light palette: {share:.1f} % dark pixels in the window, need less than 50 %")
    for tab in RIBBON_TABS:
        with ctx.step(f"ribbon_{tab.lower()}"):
            d.click(f"name=ribbonTab_{tab}")
            d.wait("idle")
            counts = counts_of(d)
            ctx.note(f"ribbon {tab} findings: low_contrast {counts['low_contrast']}, "
                     f"clipped_text {counts['clipped_text']}")
            ctx.shot()
