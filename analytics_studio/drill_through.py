"""UX7.7: drill through to a detail page. Pure functions, no Qt and no controller.

A report page may be a drill-through target. It is saved on the page (a page without the key is a normal page):
  drillThrough: {"fields": [{"table_id": str, "column": str}, ...], "keepAllFilters": bool}
The drill-through FILTER ("<field> is <value>") is never saved: it lives in the running app only, so a project saved and
reopened on a target page shows that page unfiltered. (Power BI keeps the page filter too: from docs, not measured.)
"""

from __future__ import annotations

from typing import Any

DEFAULT_KEEP_ALL_FILTERS = True  # NEEDS-PBI-CHECK (OI-081): the Power BI default of this switch is not measured; ours is on, reversible by the switch


def validate(setup: Any) -> str:
    """The reason a saved drillThrough value is not usable, or the empty text."""
    if not isinstance(setup, dict):
        return "A report page drillThrough must be an object."
    fields = setup.get("fields")
    if not isinstance(fields, list):
        return "A report page drillThrough needs a fields list."
    seen: set[tuple[str, str]] = set()
    for field in fields:
        if not isinstance(field, dict):
            return "Each drill-through field must be an object."
        table_id, column = field.get("table_id"), field.get("column")
        if not isinstance(table_id, str) or not table_id or not isinstance(column, str) or not column:
            return "Each drill-through field needs a table_id and a column."
        key = (table_id, column)
        if key in seen:
            return "A drill-through field can be added only once."
        seen.add(key)
    if type(setup.get("keepAllFilters", DEFAULT_KEEP_ALL_FILTERS)) is not bool:
        return "A report page drillThrough keepAllFilters must be true or false."
    return ""


def fields_of(page: dict[str, Any] | None) -> list[tuple[str, str]]:
    """The (table_id, column) pairs a page takes as drill-through fields (empty for a normal page)."""
    setup = (page or {}).get("drillThrough")
    if not isinstance(setup, dict):
        return []
    return [
        (str(field.get("table_id", "")), str(field.get("column", "")))
        for field in setup.get("fields", []) if isinstance(field, dict)
    ]


def keep_all_filters(page: dict[str, Any] | None) -> bool:
    setup = (page or {}).get("drillThrough")
    if not isinstance(setup, dict):
        return DEFAULT_KEEP_ALL_FILTERS
    return bool(setup.get("keepAllFilters", DEFAULT_KEEP_ALL_FILTERS))


def target_pages(pages: list[dict[str, Any]], active_page_id: str, table_id: str, column: str) -> list[dict[str, str]]:
    """The pages (other than the active one) whose drill-through fields contain (table_id, column), in page order."""
    return [
        {"id": str(page.get("id", "")), "name": str(page.get("name", ""))}
        for page in pages
        if isinstance(page, dict) and page.get("id") != active_page_id and (table_id, column) in fields_of(page)
    ]


def value_filter(table_id: str, column: str, values: list[str]) -> dict[str, Any]:
    """The filter dict of "<column> is <value>" in the saved-filter shape the filter context reads (same as a clicked bar)."""
    return {
        "table_id": table_id,
        "column": column,
        "logic": "and",
        "clauses": [{"operator": "is_any_of", "values": [str(value) for value in values]}],
    }
