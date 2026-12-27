"""OI-009: a Custom Column with mixed answers keeps its real values in the query; the model holds them as text.

No Qt. ``uses_mixed_column`` says whether a query can carry such values, ``load_mixed`` is the one conversion that runs
where a query is loaded into the model."""

from __future__ import annotations

from copy import copy
from datetime import date, time, timedelta
from decimal import Decimal
from typing import Any

from analytics_studio.file_import import ImportCandidate, lineaged_row
from analytics_studio.power_query_expression import expression_value_to_text

_SCALARS = (bool, int, float, Decimal, date, time, timedelta)  # datetime is a date


class MixedNumber(Decimal):
    """A number made by a Custom Column of type any. The mark stays with the value through reference, append, merge
    and unpivot, so a step can tell it from the numbers of every other column; ``load_mixed`` takes it off."""


def uses_mixed_column(project: dict[str, Any], source_id: str) -> bool:
    """True when the query, or a query it reads through its query_definition, has a Custom Column of type any."""
    sources = {str(item.get("id", "")): item for item in project.get("data_sources", [])}
    pending, seen = [str(source_id)], set()
    while pending:
        current = pending.pop()
        if current in seen:
            continue
        seen.add(current)
        source = sources.get(current, {})
        if any(
            step.get("op") == "add_custom_column" and step.get("output_type") == "any"
            for step in source.get("transform_steps", [])
        ):
            return True
        pending.extend(str(item) for item in source.get("query_definition", {}).get("source_ids", []))
    return False


def load_mixed(candidate: ImportCandidate, types: dict[str, str]) -> tuple[ImportCandidate, dict[str, str]]:
    """Every number, true/false, date, time or duration in a column of type any or text becomes its text; an empty,
    error or nested cell stays; type any becomes text. Columns of another type keep their values, without the mark."""
    headers = [header for header in candidate.headers if types.get(header, "text") in ("any", "text")]
    rows = []
    for row in candidate.rows:
        values = dict(row)
        for header in headers:
            value = values.get(header)
            if isinstance(value, _SCALARS):
                values[header] = expression_value_to_text(value)
        for header, value in values.items():
            if type(value) is MixedNumber:
                values[header] = Decimal(value)
        rows.append(lineaged_row(values, row))
    loaded = copy(candidate)
    loaded.rows = rows
    return loaded, {name: "text" if kind == "any" else kind for name, kind in types.items()}
