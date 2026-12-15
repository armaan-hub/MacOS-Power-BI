"""j08: Report, Data and Model views, then each main ribbon tab, on the loaded synthetic Sales table; then the theme.

No assert on the findings today: the counts of low_contrast and clipped_text findings (snapshot) are written into the
report as notes, and UX1.8 turns them into asserts. Each view and ribbon tab is screenshot for its baseline.

theme_dark_matches_light: the main window (its content control, pixels) must have the same share of dark pixels under the
dark palette as under the light one (within 2 points). UX1.8 forces one light theme everywhere, so the two renders are
equal and this step passes; a dark QML theme added later would fail it on purpose.
"""

from __future__ import annotations

from journeys import common
from journeys.synthetic import write_sales_csv

# Measured with dark_share() on the Report view of the synthetic Sales table (UX1.5 r3): 0.732 % dark pixels under the
# light palette and 0.732 % under the dark palette (the window is light in both, the renders are byte-identical).
LIGHT_WINDOW_DARK_SHARE = 0.732
THEME_TOLERANCE = 2.0
THEME_REASON = ("the main window looks different under the dark palette: {share:.3f} % dark pixels, the light palette "
                "gives {light:.3f} % (need the same within {tolerance} points)")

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
    with ctx.step("theme_dark_matches_light"):
        path = ctx.capture("name=ApplicationWindowContentControl")
        share = dark_share(path)
        ctx.check(abs(share - LIGHT_WINDOW_DARK_SHARE) < THEME_TOLERANCE,
                  THEME_REASON.format(share=share, light=LIGHT_WINDOW_DARK_SHARE, tolerance=THEME_TOLERANCE))
    for tab in RIBBON_TABS:
        with ctx.step(f"ribbon_{tab.lower()}"):
            d.click(f"name=ribbonTab_{tab}")
            d.wait("idle")
            counts = counts_of(d)
            ctx.note(f"ribbon {tab} findings: low_contrast {counts['low_contrast']}, "
                     f"clipped_text {counts['clipped_text']}")
            ctx.shot()
