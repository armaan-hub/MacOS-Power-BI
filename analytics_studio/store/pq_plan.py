from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Sequence

MAX_COLUMNS = 512
MAX_DATA_ROWS = 100_000  # the in-memory engine's own count limit (E0 default; the store path may raise it, see max_count)


def _store_row_limit() -> int:
    """The most rows a large-data table can hold: the ``max_rows`` default of ``run_large_import``.

    ``run_large_import`` is what the app's import and reload paths call, so its default is the effective limit.
    Read through ``inspect.signature`` (works for keyword-only and positional defaults); never a copied number.
    """
    import inspect

    from analytics_studio.store.large_import import run_large_import

    parameter = inspect.signature(run_large_import).parameters.get("max_rows")
    default = None if parameter is None else parameter.default
    if parameter is None or isinstance(default, bool) or not isinstance(default, int) or default < 1:
        raise RuntimeError(
            "pq_plan cannot find the large-data row limit: run_large_import must have a 'max_rows' parameter "
            f"with a whole-number default of at least 1 (found {parameter!r}). Update _store_row_limit in "
            "analytics_studio/store/pq_plan.py."
        )
    return default


STORE_MAX_ROWS = _store_row_limit()

_SUPPORTED_OPS = {
    "rename_column",
    "remove_column",
    "keep_columns",
    "reorder_columns",
    "duplicate_column",
    "keep_top_rows",
    "remove_top_rows",
}

_STEP_FIELDS: dict[str, set[str]] = {
    "rename_column": {"op", "column", "new_name"},
    "remove_column": {"op", "column"},
    "keep_columns": {"op", "columns"},
    "reorder_columns": {"op", "columns"},
    "duplicate_column": {"op", "column", "new_name"},
    "keep_top_rows": {"op", "count"},
    "remove_top_rows": {"op", "count"},
}


@dataclass(frozen=True)
class PlanSql:
    select_sql: str
    out_headers: list[str]


@dataclass(frozen=True)
class PlanRefusal:
    reason: str
    expected_error: str | None = None


def quote_identifier(name: str) -> str:
    """Quote an identifier using doubled quotes."""
    return '"' + name.replace('"', '""') + '"'


def _ascii_lower(s: str) -> str:
    return "".join(chr(ord(c) + 32) if "A" <= c <= "Z" else c for c in s)


def _check_store_header_refusal(h: str) -> str | None:
    """Store-only header checks (no expected_error)."""
    if not h or not h.strip():
        return "empty or space-only column name"
    if h.startswith("__"):
        return f"column name '{h}' starts with '__'"
    for ch in h:
        code = ord(ch)
        if code < 32 or code == 127:
            return f"column name '{h}' contains control character (ord {code})"
    return None


def plan_step(
    table_name: str,
    headers: Sequence[str],
    step: dict[str, Any],
    *,
    max_count: int | None = None,
    row_count: int | None = None,
) -> PlanSql | PlanRefusal:
    """Plan a single Power Query transformation step against a store table.

    Returns PlanSql on success or PlanRefusal on engine error / store refusal.

    ``max_count`` raises the largest count that Keep top rows and Remove top rows accept (default: the engine's
    100,000). A count above it is refused by name, with the limit and ``row_count`` (the table's rows, when known)
    in the text; a negative or non-integer count keeps the engine's text, which names the limit in force.
    """
    if not isinstance(step, dict) or any(not isinstance(k, str) for k in step):
        return PlanRefusal("Transformation step 1 must be an object with string keys.",
                           expected_error="Transformation step 1 must be an object with string keys.")

    op = step.get("op")
    if not isinstance(op, str) or op not in _SUPPORTED_OPS:
        return PlanRefusal("Transformation step 1 has an unsupported operation.",
                           expected_error="Transformation step 1 has an unsupported operation.")

    expected_fields = _STEP_FIELDS[op]
    if set(step.keys()) != expected_fields:
        return PlanRefusal("Transformation step 1 has missing or unsupported fields.",
                           expected_error="Transformation step 1 has missing or unsupported fields.")

    hdrs = list(headers)

    # Pre-check input table header limit
    if len(hdrs) > MAX_COLUMNS:
        return PlanRefusal(
            f"The table exceeds the {MAX_COLUMNS}-column import limit.",
            expected_error=f"The table exceeds the {MAX_COLUMNS}-column import limit.",
        )

    # 1. Op-specific validation and engine-matched errors
    if op == "rename_column":
        column = step.get("column")
        new_name_raw = step.get("new_name")
        if not isinstance(column, str) or not isinstance(new_name_raw, str):
            return PlanRefusal("Transformation step 1 values must be strings.",
                               expected_error="Transformation step 1 values must be strings.")
        if not column.strip():
            return PlanRefusal("Transformation step 1 needs a column name.",
                               expected_error="Transformation step 1 needs a column name.")
        new_name = new_name_raw.strip()
        if not new_name:
            return PlanRefusal("Transformation step 1 needs a new column name.",
                               expected_error="Transformation step 1 needs a new column name.")
        if column not in hdrs:
            return PlanRefusal(f"Column {column!r} does not exist.",
                               expected_error=f"Column {column!r} does not exist.")
        if new_name in hdrs and new_name != column:
            return PlanRefusal(f"Column {new_name!r} already exists.",
                               expected_error=f"Column {new_name!r} already exists.")

        out_headers = [new_name if h == column else h for h in hdrs]

    elif op == "remove_column":
        column = step.get("column")
        if not isinstance(column, str):
            return PlanRefusal("Transformation step 1 values must be strings.",
                               expected_error="Transformation step 1 values must be strings.")
        if not column.strip():
            return PlanRefusal("Transformation step 1 needs a column name.",
                               expected_error="Transformation step 1 needs a column name.")
        if column not in hdrs:
            return PlanRefusal(f"Column {column!r} does not exist.",
                               expected_error=f"Column {column!r} does not exist.")
        if len(hdrs) == 1:
            return PlanRefusal("Cannot remove the last column from a table.",
                               expected_error="Cannot remove the last column from a table.")

        out_headers = [h for h in hdrs if h != column]

    elif op == "duplicate_column":
        column = step.get("column")
        new_name_raw = step.get("new_name")
        if not isinstance(column, str) or not column.strip():
            return PlanRefusal("Transformation step 1 needs a column name.",
                               expected_error="Transformation step 1 needs a column name.")
        if not isinstance(new_name_raw, str) or not new_name_raw.strip():
            return PlanRefusal("Transformation step 1 needs a new column name.",
                               expected_error="Transformation step 1 needs a new column name.")
        column = column.strip()
        new_name = new_name_raw.strip()
        if column not in hdrs:
            return PlanRefusal(f"Column {column!r} does not exist.",
                               expected_error=f"Column {column!r} does not exist.")
        if new_name in hdrs:
            return PlanRefusal(
                f"Cannot duplicate {column!r}: output column {new_name!r} already exists.",
                expected_error=f"Cannot duplicate {column!r}: output column {new_name!r} already exists.",
            )
        if len(hdrs) >= MAX_COLUMNS:
            return PlanRefusal(
                f"The table exceeds the {MAX_COLUMNS}-column import limit.",
                expected_error=f"The table exceeds the {MAX_COLUMNS}-column import limit.",
            )

        out_headers = [*hdrs, new_name]

    elif op == "keep_columns":
        cols = step.get("columns")
        if not isinstance(cols, list) or not cols or any(
            not isinstance(c, str) or not c.strip() for c in cols
        ):
            return PlanRefusal("Transformation step 1 needs one or more column names.",
                               expected_error="Transformation step 1 needs one or more column names.")
        if len(set(cols)) != len(cols):
            return PlanRefusal("Transformation step 1 contains a duplicate column name.",
                               expected_error="Transformation step 1 contains a duplicate column name.")
        for c in cols:
            if c not in hdrs:
                return PlanRefusal(f"Column {c!r} does not exist.",
                                   expected_error=f"Column {c!r} does not exist.")

        selected = set(cols)
        out_headers = [h for h in hdrs if h in selected]

    elif op == "reorder_columns":
        cols = step.get("columns")
        if not isinstance(cols, list) or not cols or any(
            not isinstance(c, str) or not c.strip() for c in cols
        ):
            return PlanRefusal("Transformation step 1 needs one or more column names.",
                               expected_error="Transformation step 1 needs one or more column names.")
        cols = [c.strip() for c in cols]
        if len(set(cols)) != len(cols):
            return PlanRefusal("Transformation step 1 contains a duplicate column name.",
                               expected_error="Transformation step 1 contains a duplicate column name.")
        for c in cols:
            if c not in hdrs:
                return PlanRefusal(f"Column {c!r} does not exist.",
                                   expected_error=f"Column {c!r} does not exist.")

        selected = set(cols)
        slots = [idx for idx, h in enumerate(hdrs) if h in selected]
        out_headers = list(hdrs)
        for idx, c in zip(slots, cols):
            out_headers[idx] = c

    elif op in {"keep_top_rows", "remove_top_rows"}:
        count = step.get("count")
        limit = MAX_DATA_ROWS if max_count is None else max_count
        if not isinstance(count, int) or isinstance(count, bool) or count < 0:
            return PlanRefusal(
                f"Transformation step 1 needs a whole number from 0 to {limit:,}.",
                expected_error=f"Transformation step 1 needs a whole number from 0 to {limit:,}.",
            )
        if count > limit:
            if max_count is None:
                return PlanRefusal(
                    f"Transformation step 1 needs a whole number from 0 to {limit:,}.",
                    expected_error=f"Transformation step 1 needs a whole number from 0 to {limit:,}.",
                )
            table_rows = (
                f" This table has {row_count:,} row{'' if row_count == 1 else 's'}." if row_count is not None else ""
            )
            return PlanRefusal(
                f"The number of rows must be a whole number from 0 to {limit:,}, "
                f"the most a large-data table can hold.{table_rows}"
            )
        out_headers = list(hdrs)

    else:
        return PlanRefusal("Transformation step 1 has an unsupported operation.",
                           expected_error="Transformation step 1 has an unsupported operation.")

    # 2. Store-only named refusals (no expected_error):
    # - More than 512 headers after step
    if len(out_headers) > MAX_COLUMNS:
        return PlanRefusal(f"The table exceeds the {MAX_COLUMNS}-column import limit.")

    # - Header name checks on all output headers:
    #   control characters, empty or space-only, starts with '__'
    for h in out_headers:
        store_err = _check_store_header_refusal(h)
        if store_err is not None:
            return PlanRefusal(store_err)

    # - Headers equal under ASCII case folding after the step
    seen_ci: set[str] = set()
    for h in out_headers:
        folded = _ascii_lower(h)
        if folded in seen_ci:
            return PlanRefusal(f"duplicate column names under ASCII case folding: '{h}'")
        seen_ci.add(folded)

    # 3. SQL generation
    q_table = quote_identifier(table_name)

    if op == "rename_column":
        column = step["column"]
        new_name = step["new_name"].strip()
        select_items = [
            f"{quote_identifier(h)} AS {quote_identifier(new_name if h == column else h)}"
            for h in hdrs
        ]
        select_sql = f'SELECT {", ".join(select_items)}, "__rn" FROM {q_table} ORDER BY "__rn"'

    elif op == "remove_column":
        column = step["column"]
        select_items = [quote_identifier(h) for h in hdrs if h != column]
        select_sql = f'SELECT {", ".join(select_items)}, "__rn" FROM {q_table} ORDER BY "__rn"'

    elif op == "duplicate_column":
        column = step["column"].strip()
        new_name = step["new_name"].strip()
        select_items = [quote_identifier(h) for h in hdrs]
        select_items.append(f"{quote_identifier(column)} AS {quote_identifier(new_name)}")
        select_sql = f'SELECT {", ".join(select_items)}, "__rn" FROM {q_table} ORDER BY "__rn"'

    elif op == "keep_columns":
        select_items = [quote_identifier(h) for h in out_headers]
        select_sql = f'SELECT {", ".join(select_items)}, "__rn" FROM {q_table} ORDER BY "__rn"'

    elif op == "reorder_columns":
        select_items = [quote_identifier(h) for h in out_headers]
        select_sql = f'SELECT {", ".join(select_items)}, "__rn" FROM {q_table} ORDER BY "__rn"'

    elif op == "keep_top_rows":
        k = step["count"]
        select_items = [quote_identifier(h) for h in hdrs]
        select_sql = (
            f'SELECT {", ".join(select_items)}, "__rn" FROM {q_table} '
            f'WHERE "__rn" < {k} ORDER BY "__rn"'
        )

    elif op == "remove_top_rows":
        k = step["count"]
        select_items = [quote_identifier(h) for h in hdrs]
        select_sql = (
            f'SELECT {", ".join(select_items)}, "__rn" - {k} AS "__rn" FROM {q_table} '
            f'WHERE "__rn" >= {k} ORDER BY "__rn"'
        )

    # Lint: ensure ORDER BY carries __rn
    if "ORDER BY" in select_sql and '"__rn"' not in select_sql.split("ORDER BY", 1)[1]:
        raise ValueError("Generated SQL contains ORDER BY without __rn tie-break.")

    return PlanSql(select_sql=select_sql, out_headers=out_headers)
