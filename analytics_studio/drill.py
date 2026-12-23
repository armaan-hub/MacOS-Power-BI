"""UX6.6: drill down / up on a chart axis. Pure functions, no Qt and no controller.

A visual's axis is a hierarchy of levels:
  * the automatic date hierarchy of one date field: Year, Quarter ("Qtr 1"), Month (full name), Day;
  * several fields in the X-axis well: one level per field, in well order.
(Power BI: automatic date hierarchy and the drill buttons; from docs, not measured.)

Saved on the visual (a visual without them draws as before UX6.6):
  drillLevel    int, the level the axis shows (0 = first level)
  drillPath     list, one entry per level above drillLevel: the member (its label) the visual was filtered to, or None
  drillMode     bool, the "Drill down" toggle: a click on a data point drills into that member
  drillExpanded bool, labels join the levels not filtered by drillPath ("2024 Qtr 1")
"""

from __future__ import annotations

from datetime import date
from typing import Any, Callable

DATE_PARTS = ("year", "quarter", "month", "day")
DATE_PART_NAMES = {"year": "Year", "quarter": "Quarter", "month": "Month", "day": "Day"}
_MONTH_NAMES = (
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
)


def date_part_label(day: date, part: str) -> str:
    if part == "year":
        return str(day.year)
    if part == "quarter":
        return f"Qtr {(day.month - 1) // 3 + 1}"
    if part == "month":
        return _MONTH_NAMES[day.month - 1]
    return str(day.day)


def date_part_sort(day: date, part: str) -> str:
    if part == "year":
        return f"{day.year:04d}"
    if part == "quarter":
        return f"{(day.month - 1) // 3 + 1}"
    if part == "month":
        return f"{day.month:02d}"
    return f"{day.day:02d}"


def date_levels(column: str) -> list[dict[str, Any]]:
    return [{"column": column, "part": part, "name": DATE_PART_NAMES[part]} for part in DATE_PARTS]


def field_levels(columns: list[str]) -> list[dict[str, Any]]:
    return [{"column": column, "part": None, "name": column} for column in columns]


def default_level(levels: list[dict[str, Any]], day_years: set[int] | None) -> int:
    """The level a visual shows before any drill action, matching how it draws today.

    A date axis draws Year (several years) or Month (one year), so those are levels 0 and 2.
    """
    if levels and levels[0]["part"] == "year" and day_years is not None and len(day_years) <= 1:
        return 2
    return 0


def state_of(visual: dict[str, Any], levels: list[dict[str, Any]], day_years: set[int] | None = None) -> dict[str, Any]:
    """The drill state of a visual, clamped to the levels it has."""
    last = len(levels) - 1
    level = visual.get("drillLevel")
    if isinstance(level, bool) or not isinstance(level, int):
        level = default_level(levels, day_years)
    level = max(0, min(level, last)) if last >= 0 else 0
    raw_path = visual.get("drillPath")
    path = list(raw_path)[:level] if isinstance(raw_path, list) else []
    path = [None if item is None else str(item) for item in path]
    path += [None] * (level - len(path))
    return {
        "level": level,
        "path": path,
        "mode": bool(visual.get("drillMode")),
        "expanded": bool(visual.get("drillExpanded")) and level > 0,
        "last": last,
    }


def has_drill_state(visual: dict[str, Any]) -> bool:
    """True once a drill action moved the visual (level, path or expand); the mode toggle alone changes nothing drawn."""
    return any(key in visual for key in ("drillLevel", "drillPath", "drillExpanded"))


def _part(row, lv, days, to_day, to_text):
    """(label, sort text) of one row at one level; label None for a blank member. ValueError for a non-date."""
    raw = row.get(lv["column"])
    if lv["part"] is None:
        if raw is None or raw == "":
            return None, "~"
        text = to_text(raw)
        return text, text.casefold()
    if raw is None:
        return None, "~"
    if raw not in days:
        days[raw] = to_day(raw)
    day = days[raw]
    if day is None:
        raise ValueError("not a date")
    return date_part_label(day, lv["part"]), date_part_sort(day, lv["part"])


def _shown_levels(state):
    level, path = state["level"], state["path"]
    shown = [level] if not state["expanded"] else [i for i in range(level + 1) if i >= len(path) or path[i] is None]
    if level not in shown:
        shown.append(level)
    return shown


def group_rows(
    rows: list[dict[str, Any]],
    levels: list[dict[str, Any]],
    state: dict[str, Any],
    to_day: Callable[[Any], date | None],
    to_text: Callable[[Any], str],
    cell_key: Callable[[Any], Any],
) -> tuple[list[dict[str, Any]], dict[Any, dict[str, set[Any]]], dict[Any, tuple[str, tuple]]] | None:
    """The rows of the shown level, grouped.

    Returns (rows with the group label in the level's column, the raw values of each group per column (the measure
    filter), the sort order of the groups), or None when a date level meets a value that is not a date.
    Rows outside drillPath are dropped. Blank members get the label None.
    """
    level, path = state["level"], state["path"]
    column = levels[level]["column"]
    parts = _shown_levels(state)
    days: dict[Any, date | None] = {}

    def part_of(row: dict[str, Any], index: int) -> tuple[str | None, str]:
        return _part(row, levels[index], days, to_day, to_text)

    out: list[dict[str, Any]] = []
    members: dict[Any, dict[str, set[Any]]] = {}
    order: dict[Any, tuple[str, tuple]] = {}
    try:
        for row in rows:
            skip = False
            for i, member in enumerate(path):
                if member is not None and part_of(row, i)[0] != member:
                    skip = True
                    break
            if skip:
                continue
            labels, sorts = [], []
            for index in parts:
                label, sort = part_of(row, index)
                labels.append(label)
                sorts.append(sort)
            label = None if all(item is None for item in labels) else " ".join(item or "" for item in labels)
            key = cell_key(label)
            out.append({**row, column: label})
            columns_in_group = members.setdefault(key, {})
            # OI-219: the drilled members filter a measure too, not only the levels on show
            for index in [*parts, *(i for i, member in enumerate(path) if member is not None)]:
                columns_in_group.setdefault(levels[index]["column"], set()).add(row.get(levels[index]["column"]))
            order[key] = ("~" if label is None else "|".join(sorts), ())
    except ValueError:
        return None
    return out, members, order


def member_parts(label: str | None, rows: list[dict[str, Any]], levels: list[dict[str, Any]], state: dict[str, Any],
                 to_day: Callable[[Any], date | None], to_text: Callable[[Any], str], cell_key: Callable[[Any], Any]) -> list[str | None] | None:
    """The new drillPath behind a click on a label (a label of an expanded axis names several levels); None if no row has it."""
    level, path = state["level"], state["path"]
    shown = _shown_levels(state)
    days: dict[Any, date | None] = {}
    try:
        for row in rows:
            if any(member is not None and _part(row, levels[i], days, to_day, to_text)[0] != member for i, member in enumerate(path)):
                continue
            parts = [_part(row, levels[i], days, to_day, to_text)[0] for i in shown]
            joined = None if all(p is None for p in parts) else " ".join(p or "" for p in parts)
            if cell_key(joined) == cell_key(label):
                result = list(path)
                for i, part in zip(shown, parts):
                    if i < level:
                        result[i] = part
                return result + [parts[shown.index(level)]]
    except ValueError:
        return None
    return None
