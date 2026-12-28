"""Small, bounded query operations over loaded project tables."""

from __future__ import annotations

from collections import defaultdict
from typing import Any, Sequence

from analytics_studio.file_import import (
    MAX_COLUMNS, MAX_DATA_ROWS, MAX_QUERY_ROWS, MAX_STEP_CELLS, ImportCandidate, lineaged_row,
)
from analytics_studio.power_query_values import cell_key, is_cell_error
from analytics_studio.transformations import copy_rows


# OI-477: an appended or merged table is a step result, so it may hold what a step may hold.
MAX_CELLS = MAX_STEP_CELLS


class QueryError(ValueError):
    """A saved local query cannot be evaluated against its source tables."""


JOIN_KINDS = {
    "inner",
    "left_outer",
    "right_outer",
    "full_outer",
    "left_anti",
    "right_anti",
}


def append_output_type(first_types: dict[str, str], second_types: dict[str, str], header: str) -> str:
    """Type of an appended column: the shared type, the type of the one table that has the column (UX4.2 DT-014), else text."""
    if header in first_types and header not in second_types:
        return first_types[header]
    if header in second_types and header not in first_types:
        return second_types[header]
    return first_types.get(header, "text") if first_types.get(header, "text") == second_types.get(header, "text") else "text"


def query_row_limit() -> int:
    """OI-488: never under the import limit, which the store diff tool raises for its own runs."""
    return max(MAX_QUERY_ROWS, MAX_DATA_ROWS)


def append_candidates(candidates: Sequence[ImportCandidate]) -> ImportCandidate:
    """Append two or more tables: the columns of all of them in first-seen order, null where a table has no such column.

    UX4.2 DT-014: Power Query's Table.Combine keeps every column of every table and fills the missing ones with null (from docs,
    not measured). Tables with identical ordered columns append exactly as before."""
    if len(candidates) < 2:
        raise QueryError("Append queries needs at least two source tables.")
    first = candidates[0]
    if not isinstance(first, ImportCandidate) or not first.headers:
        raise QueryError("The first append source is not a loaded table.")
    headers = list(first.headers)
    for index, candidate in enumerate(candidates, 1):
        if not isinstance(candidate, ImportCandidate):
            raise QueryError(f"Append source {index} is not a loaded table.")
        known = set(headers)
        headers.extend(header for header in candidate.headers if header not in known and not known.add(header))
    if len(headers) > MAX_COLUMNS:
        raise QueryError(f"The appended table exceeds the {MAX_COLUMNS:,}-column limit.")
    total = sum(len(candidate.rows) for candidate in candidates)  # both limits are checked before any row is copied
    if total > query_row_limit():
        raise QueryError(f"The appended table exceeds the {query_row_limit():,}-row limit.")
    if total * len(headers) > MAX_CELLS:
        raise QueryError(f"The appended table exceeds the {MAX_CELLS:,}-cell limit.")
    rows = []
    for candidate in candidates:
        missing = [header for header in headers if header not in candidate.headers]
        for row in copy_rows(candidate.rows):
            for header in missing:
                row[header] = None
            rows.append(row)
    return ImportCandidate(
        kind="query",
        headers=headers,
        rows=rows,
        options={"operation": "append"},
        notices=[],
    )


def merge_candidates(
    left: ImportCandidate,
    right: ImportCandidate,
    *,
    left_keys: Sequence[str],
    right_keys: Sequence[str],
    join_kind: str,
    right_name: str = "Right",
) -> ImportCandidate:
    """Join two tables by exact key values and flatten both sides into columns."""
    if not isinstance(left, ImportCandidate) or not left.headers:
        raise QueryError("The left merge source is not a loaded table.")
    if not isinstance(right, ImportCandidate) or not right.headers:
        raise QueryError("The right merge source is not a loaded table.")
    left_keys = list(left_keys)
    right_keys = list(right_keys)
    if not left_keys or len(left_keys) != len(right_keys):
        raise QueryError("Choose the same number of key columns from both tables.")
    if len(set(left_keys)) != len(left_keys) or len(set(right_keys)) != len(right_keys):
        raise QueryError("A key column can only be selected once per table.")
    if join_kind not in JOIN_KINDS:
        raise QueryError(f"Unsupported merge join kind: {join_kind!r}.")
    for side, keys, headers in (
        ("left", left_keys, left.headers),
        ("right", right_keys, right.headers),
    ):
        missing = next((key for key in keys if key not in headers), None)
        if missing is not None:
            raise QueryError(f"The {side} merge table has no key column {missing!r}.")

    output_headers = list(left.headers)
    column_sources: dict[str, dict[str, str]] = {
        header: {"side": "left", "column": header} for header in left.headers
    }
    used_headers = set(output_headers)
    right_name = right_name.strip() or "Right"
    for header in right.headers:
        output_header = header
        if output_header in used_headers:
            output_header = f"{right_name}.{header}"
        base_name = output_header
        suffix = 2
        while output_header in used_headers:
            output_header = f"{base_name}.{suffix}"
            suffix += 1
        used_headers.add(output_header)
        output_headers.append(output_header)
        column_sources[output_header] = {"side": "right", "column": header}

    if len(output_headers) > MAX_COLUMNS:
        raise QueryError(f"The merged table exceeds the {MAX_COLUMNS:,}-column limit.")

    right_index: dict[tuple[tuple[Any, ...], ...], list[int]] = defaultdict(list)
    right_keys_by_row: list[tuple[tuple[Any, ...], ...]] = []
    for row_index, row in enumerate(right.rows):
        key = _merge_key(row, right_keys)
        right_keys_by_row.append(key)
        right_index[key].append(row_index)
    left_keys_present = {
        _merge_key(row, left_keys)
        for row in left.rows
    }

    output_rows: list[dict[str, Any]] = []
    matched_right: set[int] = set()

    def add_row(left_index: int | None, right_index_value: int | None) -> None:
        if len(output_rows) >= query_row_limit():
            raise QueryError(f"The merged table exceeds the {query_row_limit():,}-row limit.")
        if (len(output_rows) + 1) * len(output_headers) > MAX_CELLS:
            raise QueryError(f"The merged table exceeds the {MAX_CELLS:,}-cell limit.")
        left_row = left.rows[left_index] if left_index is not None else None
        right_row = right.rows[right_index_value] if right_index_value is not None else None
        output: dict[str, Any] = {}
        for header in left.headers:
            output[header] = left_row.get(header) if left_row is not None else None
        for output_header in output_headers[len(left.headers):]:
            source_column = column_sources[output_header]["column"]
            output[output_header] = right_row.get(source_column) if right_row is not None else None
        parents = tuple(
            row for row in (left_row, right_row) if row is not None
        )
        output_rows.append(lineaged_row(output, *parents))

    for left_index, row in enumerate(left.rows):
        key = _merge_key(row, left_keys)
        matches = right_index.get(key, [])
        if join_kind == "left_anti":
            if not matches:
                add_row(left_index, None)
            continue
        if join_kind == "right_anti":
            continue
        if matches:
            for right_index_value in matches:
                matched_right.add(right_index_value)
                add_row(left_index, right_index_value)
        elif join_kind in {"left_outer", "full_outer"}:
            add_row(left_index, None)

    if join_kind == "right_anti":
        for right_index_value, key in enumerate(right_keys_by_row):
            if key not in left_keys_present:
                add_row(None, right_index_value)
    elif join_kind in {"right_outer", "full_outer"}:
        for right_index_value in range(len(right.rows)):
            if right_index_value not in matched_right:
                add_row(None, right_index_value)

    return ImportCandidate(
        kind="query",
        headers=output_headers,
        rows=output_rows,
        options={"operation": "merge", "column_sources": column_sources},
        notices=[],
    )


def calculated_column_names(candidates: Sequence[ImportCandidate]) -> list[str]:
    """Calculated column names on the candidates, in order, without repeats (CALC1)."""
    names: list[str] = []
    for candidate in candidates:
        for name in candidate.calculated_headers:
            if name not in names:
                names.append(name)
    return names


def calculated_columns_note(names: Sequence[str]) -> str:
    """Status sentence for calculated columns that an append or merge leaves out (CALC1)."""
    if not names:
        return ""
    return f"Calculated columns are not included: {', '.join(names)}."


def _merge_key(
    row: dict[str, Any], columns: Sequence[str]
) -> tuple[tuple[Any, ...], ...]:
    values = tuple(row.get(column) for column in columns)
    if any(is_cell_error(value) for value in values):
        raise QueryError("A merge key contains a cell error and cannot be compared.")
    return tuple(cell_key(value) for value in values)
