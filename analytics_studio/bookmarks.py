"""UX8.6: report bookmarks. Pure functions, no Qt and no controller.

A bookmark is a saved view of one report page. It is saved in the project at report["bookmarks"] (a project without the key has
no bookmarks), one object per bookmark, in the order they were added:
  id:             unique text
  name:           text ("Bookmark 1", "Bookmark 2", ... ours; the user may rename it)
  page_id:        the report page it was captured on (applying it switches to that page)
  visuals:        ids of the page's visuals at capture (a visual added later is left as it is on apply)
  hidden:         ids of the visuals hidden at capture (a subset of `visuals`)
  cross_filters:  {visual id: [picked labels]}   slicer selections and chart clicks (the click filter state)
  slicer_ranges:  {visual id: {"min": text, "max": text}}   Between slicer ranges
  page_filters:   the page's filters; report_filters: the report's filters
  visual_filters: [{"visual_id": id, "filter": <visual filter>}]  the page's visual filters (the filter keeps its visual_name)
Not captured (NEEDS-PBI-CHECK, not built): Data / Display / Current page options, drill state, sort, bookmark groups.
"""

from __future__ import annotations

import re
from typing import Any

MAX_BOOKMARKS = 200
MAX_NAME = 120
_NAME = re.compile(r"^Bookmark (\d+)$")


def next_name(existing: list[dict[str, Any]]) -> str:
    """"Bookmark 1", "Bookmark 2", ...: one more than the highest number in use (a deleted number is not reused)."""
    highest = 0
    for item in existing:
        match = _NAME.match(str(item.get("name", "")))
        if match:
            highest = max(highest, int(match.group(1)))
    return f"Bookmark {highest + 1}"


def clean_name(name: object) -> str:
    """The name to keep (trimmed), or the empty text when it is not usable."""
    text = str(name or "").strip()
    return text if 0 < len(text) <= MAX_NAME else ""


def _text_list(value: Any) -> bool:
    return isinstance(value, list) and all(isinstance(item, str) and item for item in value)


def validate_list(items: Any) -> str:
    """The reason a saved report["bookmarks"] value is not usable, or the empty text."""
    if not isinstance(items, list) or len(items) > MAX_BOOKMARKS:
        return f"The report bookmarks must be a list of at most {MAX_BOOKMARKS} bookmarks."
    seen: set[str] = set()
    keys = {"id", "name", "page_id", "visuals", "hidden", "cross_filters", "slicer_ranges",
            "page_filters", "report_filters", "visual_filters"}
    for item in items:
        if not isinstance(item, dict) or set(item) != keys:
            return "Each report bookmark must define exactly " + ", ".join(sorted(keys)) + "."
        if not isinstance(item["id"], str) or not item["id"] or item["id"] in seen:
            return "Report bookmark ids must be non-empty and unique."
        seen.add(item["id"])
        if not isinstance(item["name"], str) or not clean_name(item["name"]):
            return "A report bookmark needs a name."
        if not isinstance(item["page_id"], str) or not item["page_id"]:
            return "A report bookmark needs a page_id."
        if not _text_list(item["visuals"]) or not _text_list(item["hidden"]) or not set(item["hidden"]) <= set(item["visuals"]):
            return "A report bookmark's visuals and hidden must be lists of visual ids (hidden inside visuals)."
        picked = item["cross_filters"]
        if not isinstance(picked, dict) or any(
            not isinstance(key, str) or not isinstance(labels, list) or any(not isinstance(label, str) for label in labels)
            for key, labels in picked.items()
        ):
            return "A report bookmark's cross_filters must map visual ids to lists of picked values."
        ranges = item["slicer_ranges"]
        if not isinstance(ranges, dict) or any(
            not isinstance(key, str) or not isinstance(value, dict) or set(value) != {"min", "max"}
            or not isinstance(value["min"], str) or not isinstance(value["max"], str)
            for key, value in ranges.items()
        ):
            return "A report bookmark's slicer_ranges must map visual ids to a min and max text."
        for key in ("page_filters", "report_filters"):
            if not isinstance(item[key], list):
                return f"A report bookmark's {key} must be a list."
        if not isinstance(item["visual_filters"], list) or any(
            not isinstance(entry, dict) or set(entry) != {"visual_id", "filter"}
            or not isinstance(entry["visual_id"], str) or not isinstance(entry["filter"], dict)
            for entry in item["visual_filters"]
        ):
            return "A report bookmark's visual_filters must be a list of visual_id and filter objects."
    return ""
