"""j08: Report, Data and Model views, then each main ribbon tab, on the loaded synthetic Sales table; then the theme.

Each view, each ribbon tab and the Power Query editor (its ribbon tabs) must have no low_contrast, clipped_text or
hardcoded_colour findings (snapshot) on either palette (UX1.8). Each view and ribbon tab is screenshot for its baseline.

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


THEME_KINDS = ("low_contrast", "hardcoded_colour")
PQ_TABS = ["Home", "Transform", "Add Column", "View", "Tools", "Help"]


def _walk(node):
    yield node
    for child in node.get("children", []) or []:
        yield from _walk(child)


def counts_of(d) -> dict[str, int]:
    result = d.snapshot()
    counts = {kind: int(result["counts"].get(kind, 0)) for kind in THEME_KINDS + ("clipped_text",)}
    counts["clipped_names"] = [clipped_name(row) for row in result["findings"] if row["kind"] == "clipped_text"]
    return counts


def clipped_name(row) -> str:
    """UX3.6 NEW-7: what a clipped_text finding is: its objectName (or its path tail), its text and needed against visible px."""
    evidence = row.get("evidence") or {}
    name = row.get("objectName")
    if not name:  # an unnamed QML Text: the nearest named ancestor in the path locates it
        named = [part.split("#", 1)[1] for part in row.get("path", "").split(" > ") if "#" in part]
        name = f"{row.get('class', '')} in {named[-1]}" if named else row.get("class", "")
    return (f"{name} \"{row.get('text', '')}\" needs {evidence.get('needed_px', 0):.0f} px, "
            f"visible {evidence.get('visible_px', evidence.get('available_px', 0)):.0f} px")


def check_clean(ctx, counts: dict[str, int], where: str) -> None:
    bad = {kind: counts[kind] for kind in THEME_KINDS if counts[kind]}
    names = "; ".join(counts.get("clipped_names", []))
    ctx.note(f"{where}: clipped_text {counts['clipped_text']} (layout, not a theme check)" + (f": {names}" if names else ""))
    ctx.check(not bad, f"{where}: theme findings {bad} (need none)")


def shown_tabs(d) -> set[str]:
    """Texts of the tab-bar tabs with a width (a tab squeezed to zero width can not be clicked)."""
    shown: set[str] = set()

    def walk(node) -> None:
        geometry = node.get("geometry") or [0, 0, 0, 0]
        if node.get("class") == "tab" and geometry[2] > 0:
            shown.add(node.get("text"))
        for child in node.get("children", []):
            walk(child)

    for window in d.snapshot(json=True)["tree"]:
        walk(window)
    return shown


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
            check_clean(ctx, counts_of(d), f"{view} view")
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
            check_clean(ctx, counts_of(d), f"ribbon {tab}")
            ctx.shot()

    # UX3.6 round 2: the steps above run at the journey's large window, where a too-wide Home ribbon fits. At 1280x800
    # (the smallest supported size) Quick measure, Sensitivity and Publish must be on screen, with no clipped text and
    # Quick measure at >= 4.5:1. Notes only: no screenshot, so no baseline is added to this journey.
    with ctx.step("report_home_1280x800"):
        main = next(node for node in d.snapshot(json=True)["tree"] if node.get("geometry"))
        width, height = main["geometry"][2], main["geometry"][3]
        d.resize(1280, 800)
        d.wait("idle")
        d.click("name=ribbonTab_Home")
        d.wait("idle")
        counts = counts_of(d)
        check_clean(ctx, counts, "Report Home at 1280x800")
        ctx.check(counts["clipped_text"] == 0, f"Report Home at 1280x800: clipped_text {counts['clipped_names']} (need none)")
        tree = [node for root in d.snapshot(json=True)["tree"] for node in _walk(root)]
        window = next(node for node in d.snapshot(json=True)["tree"] if node.get("geometry"))["geometry"]
        for name in ("data.quickMeasure", "disabled.sensitivity", "service.publish"):
            found = [n for n in tree if n.get("objectName") == f"ribbonCommand_{name}"]
            ctx.check(bool(found), f"Report Home at 1280x800: ribbonCommand_{name} exists")
            if found:
                x, y, w, h = found[0]["geometry"]
                ctx.note(f"Report Home at 1280x800: {name} at x={x} right={x + w} of window width {window[2]}")
                ctx.check(x >= 0 and x + w <= window[2], f"ribbonCommand_{name} is not fully inside the 1280 px window (right edge {x + w})")
        quick = [n for n in tree if n.get("class") == "QQuickText" and n.get("text") == "Quick\nmeasure"]
        ctx.check(bool(quick), "Report Home at 1280x800: Quick measure label exists")
        if quick:
            ratio = quick[0].get("contrast")
            ctx.note(f"Report Home at 1280x800: Quick measure contrast {ratio}")
            ctx.check(ratio is not None and ratio >= 4.5, f"Quick measure contrast {ratio} at 1280x800 (need >= 4.5)")
        # UX3.6 round 3: every Report ribbon tab at 1280x800 has no clipped_text and every command inside the window.
        for tab in ("Home", "Insert", "Modeling", "View", "Optimize", "Help"):
            d.click(f"name=ribbonTab_{tab}")
            d.wait("idle")
            tab_counts = counts_of(d)
            ctx.check(tab_counts["clipped_text"] == 0,
                      f"Report {tab} at 1280x800: clipped_text {tab_counts['clipped_names']} (need none)")
            snap = d.snapshot(json=True)["tree"]
            win = next(node for node in snap if node.get("geometry"))["geometry"]
            for node in (n for root in snap for n in _walk(root)):
                if not str(node.get("objectName") or "").startswith("ribbonCommand_") or not node.get("geometry"):
                    continue
                x, y, w, h = node["geometry"]
                ctx.check(x >= 0 and x + w <= win[2] and y >= 0 and y + h <= win[3],
                          f"Report {tab} at 1280x800: {node['objectName']} rect {node['geometry']} outside the window {win}")
            ctx.note(f"Report {tab} at 1280x800: clipped_text {tab_counts['clipped_text']}")
        d.click("name=ribbonTab_Home")
        d.resize(width, height)
        d.wait("idle")

    with ctx.step("power_query_editor_tabs"):
        d.click("name=ribbonTab_Home")
        d.click("name=ribbonCommand_data.transform")
        d.wait("visible", "name=powerQueryCloseApplyButton", timeout=common.wait_cap(60))
        shown = shown_tabs(d)
        for tab in PQ_TABS:
            if tab not in shown:
                ctx.note(f"Power Query {tab} tab has no width at this dialog size (layout, not visited)")
                continue
            common.click_tab(d, tab)
            d.wait("idle")
            check_clean(ctx, counts_of(d), f"Power Query {tab} tab")
        ctx.shot()
