"""UX8.5: report page tooltips. Pure functions, no Qt and no controller.

A report page may be a tooltip page. It is saved on the page (a page without the key is a normal page):
  tooltipPage: {"width": int, "height": int}      # our small canvas size; the Power BI default size is NEEDS-PBI-CHECK
A chart (column, bar, clustered or stacked types, line, area, pie, donut) chooses its tooltip in the Format pane. It is saved on the visual:
  tooltip_type: "Default" | "Report page"          # a visual without the key is "Default" (today's behaviour)
  tooltip_page: <page id>                          # the tooltip page shown on hover (only read with "Report page")
The filter of a hovered point is never saved: it is built while the popup is shown (same filter as UX7.7 drill through).
"""

from __future__ import annotations

from typing import Any

DEFAULT_WIDTH = 320  # our size (the Power BI default tooltip canvas size is NEEDS-PBI-CHECK)
DEFAULT_HEIGHT = 240
MIN_SIDE = 80
MAX_WIDTH = 1280
MAX_HEIGHT = 720

TOOLTIP_TYPE_DEFAULT = "Default"
TOOLTIP_TYPE_PAGE = "Report page"
TOOLTIP_TYPES = (TOOLTIP_TYPE_DEFAULT, TOOLTIP_TYPE_PAGE)
# column, bar, clustered and stacked types; UX9.4 B4 (OI-108): line and area points, pie and donut slices too
TOOLTIP_VISUAL_TYPES = frozenset({"column", "bar", "stackedColumn", "stackedBar", "column100", "bar100", "line", "area", "pie", "donut"})
# UX9.4 B1: the types whose data points show the Default hover popup (category and value fields of the hovered point)
DEFAULT_TOOLTIP_TYPES = frozenset({"column", "bar", "stackedColumn", "stackedBar", "column100", "bar100", "line", "area", "pie", "donut", "scatter"})


def validate_page(setup: Any) -> str:
    """The reason a saved page tooltipPage value is not usable, or the empty text."""
    if not isinstance(setup, dict):
        return "A report page tooltipPage must be an object."
    for key, low, high in (("width", MIN_SIDE, MAX_WIDTH), ("height", MIN_SIDE, MAX_HEIGHT)):
        value = setup.get(key, DEFAULT_WIDTH if key == "width" else DEFAULT_HEIGHT)
        if type(value) is not int or not (low <= value <= high):
            return f"A report page tooltipPage {key} must be a whole number from {low} to {high}."
    return ""


def validate_visual(visual: dict[str, Any]) -> str:
    """The reason the tooltip keys of a saved visual are not usable, or the empty text."""
    if "tooltip_type" in visual and visual["tooltip_type"] not in TOOLTIP_TYPES:
        return "Report visual tooltip_type must be Default or Report page."
    if "tooltip_page" in visual and (not isinstance(visual["tooltip_page"], str) or not visual["tooltip_page"]):
        return "Report visual tooltip_page must be a page id."
    return ""


def is_tooltip_page(page: dict[str, Any] | None) -> bool:
    return isinstance((page or {}).get("tooltipPage"), dict)


def size_of(page: dict[str, Any] | None) -> tuple[int, int]:
    setup = (page or {}).get("tooltipPage")
    if not isinstance(setup, dict):
        return DEFAULT_WIDTH, DEFAULT_HEIGHT
    return int(setup.get("width", DEFAULT_WIDTH)), int(setup.get("height", DEFAULT_HEIGHT))


def tooltip_pages(pages: list[dict[str, Any]]) -> list[dict[str, str]]:
    """The tooltip pages, in page order, as {"id", "name"}."""
    return [
        {"id": str(page.get("id", "")), "name": str(page.get("name", ""))}
        for page in pages if isinstance(page, dict) and is_tooltip_page(page)
    ]


def visual_page_id(visual: dict[str, Any] | None, pages: list[dict[str, Any]]) -> str:
    """The id of the tooltip page a visual shows on hover, or the empty text (Default, no page chosen, page gone or no longer a tooltip page)."""
    if not isinstance(visual, dict) or visual.get("tooltip_type", TOOLTIP_TYPE_DEFAULT) != TOOLTIP_TYPE_PAGE:
        return ""
    wanted = str(visual.get("tooltip_page", ""))
    return wanted if any(item["id"] == wanted for item in tooltip_pages(pages)) else ""
