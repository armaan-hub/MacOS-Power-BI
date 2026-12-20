"""UX7.3 D: Date Filters that read the clock (In the Next / In the Previous N units, This / Next / Previous Year, Quarter, Month,
Week, Day, Year to Date). Each one is a step ``Table.SelectRows(prev, each Date.IsInNextNDays([When], 5))``.

The M functions are the engine's own ``Date.IsIn*`` functions, each with a measured Power BI answer in ``tests/pq_clock_answers.json``
(the engine reads the clock once per evaluation; tests freeze it with ``analytics_studio.m_engine.clock.freeze``). The menu names, their
grouping and the step name are from docs, not measured (NEEDS-PBI-CHECK); the values come from the engine.
"""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class DateFilter:
    key: str
    label: str
    function: str          # the M function (Date.IsIn...)
    counted: bool          # takes N: Date.IsInNextNDays([c], 5)


_UNITS = (("days", "Days"), ("weeks", "Weeks"), ("months", "Months"), ("quarters", "Quarters"), ("years", "Years"))

_FILTERS: list[DateFilter] = [
    DateFilter("current_year", "This Year", "Date.IsInCurrentYear", False),
    DateFilter("next_year", "Next Year", "Date.IsInNextYear", False),
    DateFilter("previous_year", "Previous Year", "Date.IsInPreviousYear", False),
    DateFilter("year_to_date", "Year to Date", "Date.IsInYearToDate", False),
    DateFilter("current_quarter", "This Quarter", "Date.IsInCurrentQuarter", False),
    DateFilter("next_quarter", "Next Quarter", "Date.IsInNextQuarter", False),
    DateFilter("previous_quarter", "Previous Quarter", "Date.IsInPreviousQuarter", False),
    DateFilter("current_month", "This Month", "Date.IsInCurrentMonth", False),
    DateFilter("next_month", "Next Month", "Date.IsInNextMonth", False),
    DateFilter("previous_month", "Previous Month", "Date.IsInPreviousMonth", False),
    DateFilter("current_week", "This Week", "Date.IsInCurrentWeek", False),
    DateFilter("next_week", "Next Week", "Date.IsInNextWeek", False),
    DateFilter("previous_week", "Previous Week", "Date.IsInPreviousWeek", False),
    DateFilter("current_day", "Today", "Date.IsInCurrentDay", False),
    DateFilter("next_day", "Tomorrow", "Date.IsInNextDay", False),
    DateFilter("previous_day", "Yesterday", "Date.IsInPreviousDay", False),
]
for _direction, _word in (("next", "Next"), ("previous", "Previous")):
    for _unit, _unit_label in _UNITS:
        _FILTERS.append(DateFilter(
            f"{_direction}_n_{_unit}", f"In the {_word} {_unit_label}", f"Date.IsIn{_word}N{_unit.title()}", True,
        ))
FILTERS: dict[str, DateFilter] = {item.key: item for item in _FILTERS}
UNITS = tuple(unit for unit, _ in _UNITS)
SUBMENUS: dict[str, tuple[str, ...]] = {
    "Year": ("current_year", "next_year", "previous_year", "year_to_date"),
    "Quarter": ("current_quarter", "next_quarter", "previous_quarter"),
    "Month": ("current_month", "next_month", "previous_month"),
    "Week": ("current_week", "next_week", "previous_week"),
    "Day": ("current_day", "next_day", "previous_day"),
}
MAX_COUNT = 100_000


def check(key: object, count: object) -> int | None:
    """The validated count (None for a filter without one). Raises ValueError with a sentence for the user."""
    if not isinstance(key, str) or key not in FILTERS:
        raise ValueError("Unsupported date filter.")
    if FILTERS[key].counted:
        if isinstance(count, bool) or not isinstance(count, int) or not 1 <= count <= MAX_COUNT:
            raise ValueError(f"Enter a whole number from 1 to {MAX_COUNT:,}.")
        return count
    if count is not None:
        raise ValueError(f"{FILTERS[key].label} has no number.")
    return None


def _field(column: str) -> str:
    if re.fullmatch(r"[A-Za-z0-9_ ]+", column) and column == column.strip() and column:
        return f"[{column}]"
    return '[#"' + column.replace('"', '""') + '"]'


def predicate(key: str, column: str, count: int | None) -> str:
    """The text after ``each``: ``Date.IsInNextNDays([When], 5)``."""
    item = FILTERS[key]
    return f"{item.function}({_field(column)}, {count})" if item.counted else f"{item.function}({_field(column)})"


_CALL = re.compile(
    r'(?P<fn>Date\.IsIn[A-Za-z]+)\(\s*(?P<col>\[#"(?:[^"]|"")*"\]|\[[A-Za-z0-9_ ]+\])\s*(?:,\s*(?P<n>[0-9]+)\s*)?\)'
)
_BY_FUNCTION = {item.function: item for item in _FILTERS}


def parse(text: str) -> tuple[str, str, int | None] | None:
    """The reverse of ``predicate`` (None when the text is not one of these filters)."""
    match = _CALL.fullmatch(text.strip())
    if match is None:
        return None
    item = _BY_FUNCTION.get(match.group("fn"))
    if item is None or item.counted != (match.group("n") is not None):
        return None
    field = match.group("col")
    column = field[3:-2].replace('""', '"') if field.startswith("[#") else field[1:-1]
    return item.key, column, int(match.group("n")) if item.counted else None
