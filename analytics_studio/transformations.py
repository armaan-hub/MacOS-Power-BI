"""Replayable, local transformations for bounded imported tables.

Each step is a JSON-safe object with an ``op`` discriminator. Steps are applied
in list order to a copy of an :class:`ImportCandidate`; source files and the
supplied candidate are never changed.

Supported shapes::

    {"op": "rename_column", "column": "Old", "new_name": "New"}
    {"op": "remove_column", "column": "Old"}
    {"op": "filter_rows", "column": "Amount", "operator": "greater_than", "value": "10"}
    {"op": "filter_rows_advanced", "clauses": [
        {"column": "Region", "operator": "equals", "value": "West", "join": "and"},
        {"column": "Year", "operator": "greater_than_or_equal", "value": "2024", "join": "or"}
    ]}
    {"op": "sort_rows", "column": "Amount", "direction": "asc"}
    {"op": "sort_rows_by_columns", "sorts": [
        {"column": "Region", "direction": "asc"},
        {"column": "Revenue", "direction": "desc"}
    ]}
    {"op": "convert_type", "column": "Amount", "type": "number"}
    {"op": "transform_column_types", "columns": [["Region", "text"], ["Amount", "decimal_number"]]}
    {"op": "convert_type_using_locale", "column": "Amount",
        "type": "decimal_number", "culture": "de-DE"}
    {"op": "replace_value", "column": "Status", "value": "Open", "replacement": "Closed"}
    {"op": "extract_text_by_delimiter", "column": "Email", "side": "before",
        "delimiter": "@", "occurrence": 0}
    {"op": "extract_text_between_delimiters", "column": "Code",
        "start_delimiter": "[", "end_delimiter": "]",
        "start_occurrence": 0, "end_occurrence": 0}
    {"op": "split_column", "column": "Account", "delimiter": " "}
    {"op": "split_column_by_each_delimiter", "column": "Tags", "delimiter": ","}
    {"op": "split_column_to_rows", "column": "Accounts", "delimiter": ";"}
    {"op": "split_column_by_positions", "column": "Code", "positions": [0, 4, 9]}
    {"op": "merge_columns", "columns": ["First", "Last"],
        "separator": " ", "new_name": "Full name"}
    {"op": "fill_down", "columns": ["Region", "Category"]}
    {"op": "fill_up", "columns": ["Region", "Category"]}
    {"op": "duplicate_column", "column": "Revenue", "new_name": "Revenue copy"}
    {"op": "group_by", "columns": ["Region"], "aggregations": [
        {"operation": "sum", "column": "Revenue", "new_name": "Total revenue"}
    ]}
    {"op": "unpivot_columns", "columns": ["2024", "2025"],
        "attribute_name": "Attribute", "value_name": "Value"}
    {"op": "unpivot_other_columns", "columns": ["Region"],
        "attribute_name": "Attribute", "value_name": "Value"}
    {"op": "pivot_column", "attribute_column": "Attribute",
        "value_column": "Value", "aggregation": "none"}
    {"op": "add_custom_column", "name": "Net sales",
        "expression": "[Units] * [#\"Unit Price\"]"}
    {"op": "conditional_column", "name": "Price tier",
        "clauses": [{"column": "Tier", "operator": "equals",
            "test_value": "1", "test_value_kind": "value",
            "output": "Tier 1 Price", "output_kind": "column"}],
        "else_value": "Tier 3 Price", "else_kind": "column"}
    {"op": "trim_text", "column": "Name"}
    {"op": "clean_text", "column": "Name"}
    {"op": "lowercase_text", "column": "Name"}
    {"op": "uppercase_text", "column": "Name"}
    {"op": "proper_case_text", "column": "Name"}
    {"op": "reverse_text", "column": "Name"}
    {"op": "remove_duplicates"}
    {"op": "remove_duplicates", "columns": ["Customer ID"]}
    {"op": "keep_duplicates", "columns": ["Customer ID"]}
    {"op": "remove_blank_rows"}
    {"op": "remove_top_rows", "count": 4}
    {"op": "remove_bottom_rows", "count": 4}
    {"op": "remove_sparse_top_rows"}
    {"op": "remove_sparse_bottom_rows"}
    {"op": "m_sparse_boundary_helper", "name": "FilterNullAndWhitespace"}
    {"op": "keep_top_rows", "count": 4}
    {"op": "keep_bottom_rows", "count": 4}
    {"op": "keep_range_rows", "first_row": 6, "count": 8}
    {"op": "remove_alternate_rows", "first_row_to_remove": 2,
        "remove_count": 1, "keep_count": 1}
    {"op": "add_index_column", "new_name": "Index", "start": 0,
        "increment": 1}
    {"op": "keep_columns", "columns": ["Name", "Amount"]}
    {"op": "promote_headers"}
    {"op": "demote_headers"}
    {"op": "transpose_table"}
    {"op": "reverse_rows"}
    {"op": "column_statistic", "column": "Amount", "function": "sum"}

Filter operators include exact, text, numeric, and blank-state comparisons.
Numeric comparisons parse values as finite decimals. Null and empty text do not
match numeric comparisons. Blank-state operators match null or empty text and
do not take a comparison value. Advanced filters support up to 64 clauses
across columns; AND binds tighter than OR. Sorts are stable,
case-insensitive for text, numeric when every non-empty value is numeric, and
keep null and empty text at the end in either direction. Grouping uses typed
cell values and preserves the first-seen group order. Numeric aggregates ignore
null and empty values; cell errors propagate to aggregate cells. Min/max compare numeric
values when possible and otherwise compare case-insensitive text. Replace
values matches whole cell text. Merge columns combines at least two selected
fields in saved order, inserts the configured separator between every value,
replaces the selected fields at their first table position, and emits text.
Its combined output is capped at 80 MiB UTF-8. Remove duplicates keeps the first
row for each exact value tuple in its selected key columns; legacy steps without
keys compare the complete row. Keep duplicates retains every row whose exact
selected key tuple occurs more than once, preserving the current row order. Keep
columns retains the selected columns in their current source order. Unpivot retains other columns and emits one row
per selected non-null cell; unpivot-other keeps the selected columns fixed and
un-pivots the rest. Attribute values are the original column names. Both
generated columns have text type; null cells are omitted and empty-text cells
are retained.
Pivot turns distinct values from one attribute column into new columns, using
all remaining columns as row keys. It can keep a single value per key/category
or aggregate duplicates. Generated pivot columns default to text in the model.
Custom columns use a bounded, safe M-style expression subset over native scalar,
null, empty-text, and error values; they do not run arbitrary Python or implement
the full Power Query M language.
Conditional columns test ordered clauses against one row and return the first
matching literal or source-column value, followed by a literal or column value
for the final else branch. Equality and text operators compare exact strings;
ordered comparisons use finite decimal values when both sides parse as numbers
and otherwise use ordinal string ordering. Empty cells are normalized to blank
strings before a conditional step runs. Fill Down copies the preceding
non-null value into null cells; Fill Up copies the following non-null value
into null cells. Empty text is not filled. Leading or trailing nulls remain
null when no source value exists in that direction.
Sparse-boundary steps trim only consecutive rows from the selected edge while
at most one cell is non-null and non-whitespace. They keep internal sparse
rows; a cell error makes the row predicate false and stops trimming.
Duplicate Column appends an exact copy of the selected field's values, and the
model metadata keeps the source column's type for the copy.
Remove blank rows drops only rows where every cell is null or empty text;
whitespace-only text is retained.
Remove top rows removes the requested number of rows from the start of the
current row order and leaves the remaining order unchanged.
Remove bottom rows removes the requested number from the end of the current
row order and leaves the preceding rows unchanged.
Keep top rows retains the requested number of rows from the start of the
current row order; counts larger than the row count retain all rows.
Keep bottom rows retains the requested number of rows from the end of the
current row order while preserving their original order; a zero count keeps
no rows and counts larger than the row count keep all rows.
Keep range rows uses a one-based first-row position and a row count, then
retains that contiguous slice in its original order. A range beyond the end
returns only the rows still available, or no rows when it starts past the end.
Remove alternate rows keeps all rows before a one-based first-row position,
then repeatedly removes ``remove_count`` rows and keeps ``keep_count`` rows.
At least one of those counts must be positive so the pattern advances. A zero
remove count keeps all rows after the starting position; a zero keep count
removes all rows from that position onward.
Add Index Column appends signed 64-bit whole-number values, beginning at the
configured start and increasing by the configured increment for each row.
Lowercase Text applies Python's locale-neutral Unicode lowercase mapping to
each value in a text-typed column; no culture selector is available.
Uppercase Text applies Python's locale-neutral Unicode uppercase mapping to
each value in a text-typed column; no culture selector is available.
Transpose Table rotates the current data cells, drops the source column
names, and assigns sequential ``Column1``-style output names. Generated
columns default to text. A table with no data rows cannot be transposed because
the result would contain zero columns.
Split Column by Positions requires two or more strictly increasing
zero-based Unicode-code-point positions starting at 0. Each position starts
one output segment; the final segment includes the remaining suffix. It
replaces the source field with numbered text columns and checks output column
and cell limits before allocating the result.
Change Type Using Locale parses whole/decimal numbers and date/time values
with an explicit Babel/CLDR culture saved in the step. Numbers are normalized
to invariant decimal strings, and dates and times to ISO strings. Date parsing
uses the Gregorian calendar and Babel's locale-aware numeric date patterns;
localized date-times accept a date followed by a clock time, while ISO
timestamps keep their timezone offsets. This bounded local parser does not
implement every Power Query calendar or format rule.
"""

from __future__ import annotations

import contextlib
import dataclasses
import gc
import json
import math
import re
import unicodedata
from collections import Counter
from collections.abc import Callable, Hashable, Iterable, Iterator, Mapping, Sequence
from contextvars import ContextVar
from copy import copy, deepcopy
from datetime import date, datetime, time, timedelta
from difflib import SequenceMatcher
from decimal import (
    MAX_EMAX, MIN_EMIN, Decimal, DecimalException, ROUND_HALF_EVEN, localcontext,
)
from typing import Any

from babel import Locale
from babel.core import UnknownLocaleError
from babel.dates import parse_date, parse_time
from babel.numbers import parse_decimal

from analytics_studio import m_custom_column
from analytics_studio.file_import import (
    MAX_STEP_CELLS,
    MAX_COLUMNS,
    MAX_DATA_ROWS,
    MAX_QUERY_ROWS,
    _IMPORT_RULES,
    ImportCandidate,
    LineagedRow,
    lineaged_row,
    normalize_promoted_headers,
)
from analytics_studio.mixed_columns import MixedNumber
from analytics_studio.power_query_expression import (
    ExpressionError as PowerQueryExpressionError,
    MAX_EXPRESSION_OUTPUT_BYTES,
    compile_expression,
    evaluate_expression,
    expression_value_to_text,
    referenced_columns,
)
from analytics_studio.m_engine import budget as B
from analytics_studio.m_engine.live_source_names import is_gap_message
from analytics_studio.m_engine import clock as C  # CLK1: one clock sample per evaluation
from analytics_studio.m_custom_column import (
    MFormulaRefused,
    MStorageRefused,
    UnconvertedCell,
    evaluate_m_formula,
    usable_m_formula,
)
from analytics_studio.power_query_values import (
    NAN_CELL,
    is_nonfinite_cell,
    PowerQueryCellError,
    cell_key,
    cell_to_text,
    is_cell_error,
    NestedList,
    NestedRecord,
    NestedTable,
    is_nested_cell,
    is_supported_cell_value,
    value_in_words,
)


MAX_TRANSFORMATION_STEPS = 256
MAX_M_SCRIPT_STEP_CHARS = 32_000  # the same bound as a saved M script (project.MAX_M_SCRIPT_LENGTH)
MIN_INDEX_VALUE = -(2**63)
MAX_INDEX_VALUE = 2**63 - 1
MAX_GROUP_DECIMAL_PRECISION = 4096
MAX_SPLIT_POSITION = MAX_EXPRESSION_OUTPUT_BYTES
MAX_DELIMITER_OCCURRENCE = MAX_DATA_ROWS
MAX_CONVERSION_DIAGNOSTICS = 20
MAX_CONVERSION_DIAGNOSTIC_VALUE_CHARS = 120


class TransformationError(ValueError):
    """A malformed transformation or a step that cannot be replayed."""

    def __init__(
        self,
        message: str,
        *,
        row_diagnostics: list[dict[str, Any]] | None = None,
        error_count: int = 0,
    ) -> None:
        super().__init__(message)
        self.row_diagnostics = deepcopy(row_diagnostics or [])
        self.error_count = error_count


_FILTER_OPERATORS = {
    "equals",
    "not_equals",
    "is_null",
    "is_not_null",
    "is_blank",
    "is_not_blank",
    "contains",
    "does_not_contain",
    "begins_with",
    "does_not_begin_with",
    "ends_with",
    "does_not_end_with",
    "greater_than",
    "greater_than_or_equal",
    "less_than",
    "less_than_or_equal",
    "date_before",
    "date_after",
    "date_on_or_after",
    "date_on_or_before",
    "is_earliest",
    "is_latest",
}
FILTER_OPERATORS_WITHOUT_VALUE = frozenset({
    "is_null", "is_not_null", "is_blank", "is_not_blank",
    "is_earliest", "is_latest",
})
_DATE_FILTER_OPERATORS = {
    "date_before",
    "date_after",
    "date_on_or_after",
    "date_on_or_before",
}
_DATE_VALUE_REQUIRED_MESSAGE = "needs a valid date (yyyy-mm-dd) or datetime value."
_NUMERIC_FILTER_OPERATORS = {
    "greater_than",
    "greater_than_or_equal",
    "less_than",
    "less_than_or_equal",
}
_GROUP_ROW_OPERATIONS = {"count_rows", "count_distinct_rows"}
_GROUP_COLUMN_OPERATIONS = {
    "sum",
    "average",
    "median",
    "min",
    "max",
    "count_distinct_values",
}
# Optional third element of a Table.Group aggregation (Task 216). Stored exactly as
# Power BI's Group By dialog writes it; matched case-insensitively.
GROUP_AGGREGATION_M_TYPES = (
    "Int64.Type",
    "type number",
    "type nullable number",
    "type text",
    "type nullable text",
    "Number.Type",
    "Text.Type",
    "Currency.Type",
    "type any",
)
GROUP_AGGREGATION_M_TYPES_FOLDED = {item.casefold(): item for item in GROUP_AGGREGATION_M_TYPES}
_PIVOT_AGGREGATIONS = {
    "none",
    "count_all",
    "count_non_blank",
    "min",
    "max",
    "median",
    "sum",
    "average",
}
_CONDITIONAL_OPERATORS = {
    "equals",
    "not_equals",
    "greater_than",
    "greater_than_or_equal",
    "less_than",
    "less_than_or_equal",
    "begins_with",
    "does_not_begin_with",
    "ends_with",
    "does_not_end_with",
    "contains",
    "does_not_contain",
}
_CONDITIONAL_VALUE_KINDS = {"value", "column", "null"}
MAX_CONDITIONAL_CLAUSES = 64
MAX_FILTER_CLAUSES = 64
MAX_MERGE_SEPARATOR_CHARS = 32_767
SUPPORTED_COLUMN_TYPES = {
    "text",
    "whole_number",
    "decimal_number",
    "fixed_decimal",  # UX7.3 C: Currency.Type (the engine's measured conversion)
    "percentage",  # UX7.3 C: Percentage.Type
    "duration",  # UX8.3 B: Duration.Type (the engine's measured conversion); a cell is a datetime.timedelta
    "boolean",
    "date",
    "datetime",
    "time",
}
SUPPORTED_MODEL_COLUMN_TYPES = SUPPORTED_COLUMN_TYPES | {"any"}
_CONVERT_TYPES = SUPPORTED_COLUMN_TYPES | {"number", "any"}  # Keep M type-any steps and v4/v5 steps readable.
_LOCALE_CONVERT_TYPES = {"whole_number", "decimal_number", "date", "datetime", "time"}
_LOCALE_CLOCK_PATTERN = r"(?<!\S)\d{1,2}:\d{2}(?::\d{2}(?:[.,]\d{1,6})?)?"
_STEP_FIELDS: dict[str, set[str]] = {
    "count_rows": {"op"},
    "rename_column": {"op", "column", "new_name"},
    "remove_column": {"op", "column"},
    "filter_rows": {"op", "column", "operator", "value"},
    "filter_rows_advanced": {"op", "clauses"},
    "sort_rows": {"op", "column", "direction"},
    "sort_rows_by_columns": {"op", "sorts"},
    "convert_type": {"op", "column", "type"},
    "convert_type_using_locale": {"op", "column", "type", "culture"},
    "transform_column_types": {"op", "columns"},
    "replace_value": {"op", "column", "value", "replacement"},
    "extract_text_by_delimiter": {"op", "column", "side", "delimiter", "occurrence"},
    "extract_text_between_delimiters": {
        "op", "column", "start_delimiter", "end_delimiter",
        "start_occurrence", "end_occurrence",
    },
    "split_column": {"op", "column", "delimiter"},
    "split_column_by_each_delimiter": {"op", "column", "delimiter"},
    "split_column_to_rows": {"op", "column", "delimiter"},
    "split_column_by_positions": {"op", "column", "positions"},
    "split_column_by_characters": {"op", "column", "mode", "count"},
    "merge_columns": {"op", "columns", "separator", "new_name"},
    "fill_down": {"op", "columns"},
    "fill_up": {"op", "columns"},
    "duplicate_column": {"op", "column", "new_name"},
    # UX6.3: nested cells (Record / List / Table) of a JSON or XML source.
    "expand_record_column": {"op", "column", "fields", "new_names"},
    "expand_table_column": {"op", "column", "fields", "new_names"},
    "expand_list_to_rows": {"op", "column"},
    "extract_list_values": {"op", "column", "delimiter"},
    "group_by": {"op", "columns", "aggregations"},
    "unpivot_columns": {"op", "columns", "attribute_name", "value_name"},
    "unpivot_other_columns": {"op", "columns", "attribute_name", "value_name"},
    "pivot_column": {"op", "attribute_column", "value_column", "aggregation"},
    "add_custom_column": {"op", "name", "expression"},
    "conditional_column": {"op", "name", "clauses", "else_value", "else_kind"},
    "trim_text": {"op", "column"},
    "clean_text": {"op", "column"},
    "lowercase_text": {"op", "column"},
    "uppercase_text": {"op", "column"},
    "proper_case_text": {"op", "column"},
    "reverse_text": {"op", "column"},
    "transform_column_function": {"op", "column", "function", "args"},
    "remove_duplicates": {"op"},
    "keep_duplicates": {"op", "columns"},
    "remove_blank_rows": {"op"},
    "remove_rows_with_errors": {"op"},
    "keep_rows_with_errors": {"op"},
    "replace_error_values": {"op", "replacements"},
    "remove_top_rows": {"op", "count"},
    "remove_bottom_rows": {"op", "count"},
    "remove_sparse_top_rows": {"op"},
    "remove_sparse_bottom_rows": {"op"},
    "m_sparse_boundary_helper": {"op", "name"},
    "m_script": {"op", "script", "source_binding"},
    "keep_top_rows": {"op", "count"},
    "keep_bottom_rows": {"op", "count"},
    "keep_range_rows": {"op", "first_row", "count"},
    "remove_alternate_rows": {
        "op", "first_row_to_remove", "remove_count", "keep_count"
    },
    "add_index_column": {"op", "new_name", "start", "increment"},
    "keep_columns": {"op", "columns"},
    "reorder_columns": {"op", "columns"},
    "promote_headers": {"op"},
    "demote_headers": {"op"},
    "transpose_table": {"op"},
    "reverse_rows": {"op"},
    "column_statistic": {"op", "column", "function"},
    "date_clock_filter": {"op", "column", "filter", "count"},
    "table_pass_through": {"op"},
}


# UX24.B4: an imported typed column keeps the text of the file. A step the editor adds to such a table carries
# ``cells: typed`` and reads that text first; a step saved without the mark replays as before.
TYPED_CELL_OPS = frozenset({"convert_type", "unpivot_columns", "unpivot_other_columns"})

# a text filter works on the cell's text, so like the text commands it keeps the text cells
_TEXT_FILTER_OPERATORS = frozenset({
    "contains", "does_not_contain", "begins_with", "does_not_begin_with", "ends_with", "does_not_end_with"})


def _filtered_columns(step: dict[str, Any], headers: list[str]) -> list[str]:
    clauses = step["clauses"] if step["op"] == "filter_rows_advanced" else [step]
    text_filtered = {clause["column"] for clause in clauses if clause["operator"] in _TEXT_FILTER_OPERATORS}
    return [clause["column"] for clause in clauses if clause["column"] not in text_filtered]


# UX25.B1: a new csv / Excel import (option ``power_bi_typed``), or a step marked ``cells: power_bi``, reads the cells
# of a typed column as values before the step runs. These are the steps that read values, each with the columns it
# reads; a step that only moves columns or rows, or one that works on text (split, merge, extract, the text commands,
# custom columns, scripts, joins), is not listed and keeps the text cells.
_VALUE_STEP_COLUMNS: dict[str, Any] = {
    "convert_type": lambda step, headers: [step["column"]],
    "convert_type_using_locale": lambda step, headers: [step["column"]],
    "transform_column_types": lambda step, headers: (
        [] if step.get("retag") else [name for name, _ in step["columns"]]),
    "replace_value": lambda step, headers: [step["column"]],
    "replace_error_values": lambda step, headers: [column for column, _ in step["replacements"]],
    "unpivot_columns": lambda step, headers: step["columns"],
    "unpivot_other_columns": lambda step, headers: [name for name in headers if name not in step["columns"]],
    "fill_down": lambda step, headers: step["columns"],
    "fill_up": lambda step, headers: step["columns"],
    "remove_duplicates": lambda step, headers: step.get("columns") or headers,
    "keep_duplicates": lambda step, headers: step["columns"],
    "remove_blank_rows": lambda step, headers: headers,
    "filter_rows": _filtered_columns,
    "filter_rows_advanced": _filtered_columns,
    "sort_rows": lambda step, headers: [step["column"]],
    "sort_rows_by_columns": lambda step, headers: [sort["column"] for sort in step["sorts"]],
    "group_by": lambda step, headers: [
        *step["columns"], *(item["column"] for item in step["aggregations"] if item.get("column"))],
}


# The steps of that table which only compare, fill or replace: they read copies of the rows and output the loaded
# cells, so a later Merge / Append against a table that still holds text matches.
_COMPARE_STEPS = frozenset({
    "sort_rows", "sort_rows_by_columns", "filter_rows", "filter_rows_advanced", "remove_duplicates",
    "keep_duplicates", "remove_blank_rows", "fill_down", "fill_up", "replace_value", "replace_error_values"})


def _read_cell(text: str, column_type: str, row_index: int, column: str) -> Any:
    """The value of one imported text cell of a typed column; text that is no value of the type stays."""
    if _convert_null_cell(text, column_type) or (column_type == "time" and not text.strip(" ")):
        return None
    try:
        return _convert_value(text, column_type, row_index, column)
    except TransformationError:
        return text  # text that is not a value of the type stays; the step reports it as before


def _read_imported_cells(
    headers: list[str], rows: list[dict[str, Any]], step: dict[str, Any], mode: str,
    types_before: Callable[[], dict[str, str]],
) -> None:
    """The one reader of imported text cells, run before a step.

    ``typed`` (UX24.B4): a blank of a typed column is null, and Change Type takes a true/false or date/time cell as that
    value. ``power_bi`` (UX25.B1): every text cell of a typed column the step reads becomes its value (a blank is null).
    """
    op = step["op"]
    columns_of = _VALUE_STEP_COLUMNS.get(op)
    if columns_of is None or (mode == "typed" and op not in TYPED_CELL_OPS):
        return
    present = set(headers)
    columns = [name for name in columns_of(step, headers) if name in present
               and any(isinstance(row.get(name), str) for row in rows)]
    if not columns:
        return  # no cell can need reading, so the types are not asked
    types = types_before()
    target = canonical_column_type(step["type"]) if op == "convert_type" else None
    for column in columns:
        source = types.get(column, "text")
        if source in {"text", "any"}:
            continue
        read_value = mode == "power_bi" or (
            source == "boolean" and target in {"whole_number", "decimal_number"}) or (
            source == "datetime" and target == "date")
        seen: dict[str, Any] = {}  # one conversion for each distinct text (the values are immutable)
        for row_index, row in enumerate(rows, 1):
            value = row.get(column)
            if not isinstance(value, str):
                continue
            if read_value:
                if type(value) is not str:  # a marked text (str subclass) is not shared
                    row[column] = _read_cell(value, source, row_index, column)
                    continue
                if value not in seen:
                    seen[value] = _read_cell(value, source, row_index, column)
                row[column] = seen[value]
            elif _convert_null_cell(value, source):
                row[column] = None


def shown_cells(
    options: Mapping[str, Any], headers: list[str], rows: list[dict[str, Any]], steps: list[dict[str, Any]],
    types: dict[str, str],
) -> list[dict[str, Any]]:
    """UX27.B1 OI-681: the rows as the editor preview shows them, read by the one reader. For the screen only: the
    table the steps give keeps its loaded text, which Append, Merge and Close & Apply read as before.

    A typed column is read when a compare step ran on read cells, or when it already holds values beside text
    (a Change Type on one side of an Append). ``types`` are the column types after ``steps``."""
    if options.get("power_bi_ux28"):  # OI-729: also with no step
        rows = _spelled_logical(rows, [name for name in headers if types.get(name) == "boolean"])
    compared = any(step["op"] in _COMPARE_STEPS and (options.get("power_bi_typed") or step.get("cells") == "power_bi")
                   for step in steps)
    columns = [
        name for name in headers if types.get(name, "text") not in {"text", "any"}
        and (compared or len({isinstance(row.get(name), str) for row in rows if row.get(name) is not None}) == 2)]
    if not columns:
        return rows
    shown = [lineaged_row(row, row) for row in rows]
    with date_rules(options):
        _read_imported_cells(columns, shown, {"op": "remove_blank_rows"}, "power_bi", lambda: types)
    return shown


def read_combine_inputs(
    inputs: list[ImportCandidate], types: list[dict[str, str]], operation: str, definition: dict[str, Any],
    queries: Mapping[str, tuple[Any, ...]] | None = None,
) -> list[ImportCandidate]:
    """UX25.B3 OI-640: the inputs of a merge or append with their typed cells read as values by the one reader, when
    one of them is a new import (``power_bi_typed``): a key a step turned into values then matches the other side.
    Without a new import, only a merge key that is still text is read, and only when a Change Type step made the other
    key values (UX25.B7 OI-650). ``queries`` (``lineage_queries``) is where that step is looked for.

    A merge key pair with a text side, and an appended column whose types differ with a text one among them, stay as
    they are. A column without a type counts as text; the reader itself skips ``any`` columns.
    """
    if not any(item.options.get("power_bi_typed") for item in inputs):
        return _read_old_merge_keys(inputs, types, definition, queries or {}) if operation == "merge" else inputs
    kept: list[set[str]] = [set() for _ in inputs]
    if operation == "merge":
        for left, right in zip(definition.get("left_keys", []), definition.get("right_keys", [])):
            if "text" in (types[0].get(left, "text"), types[1].get(right, "text")):
                kept[0].add(left)
                kept[1].add(right)
    else:
        for name in {header for item in inputs for header in item.headers}:
            found = {own.get(name, "text") for item, own in zip(inputs, types) if name in item.headers}
            if len(found) > 1 and "text" in found:
                for names in kept:
                    names.add(name)
    result = []
    for item, own, names in zip(inputs, types, kept):
        read = copy(item)
        read.rows = [lineaged_row(row, row) for row in item.rows]
        _read_imported_cells(
            [header for header in item.headers if header not in names], read.rows,
            {"op": "remove_blank_rows"}, "power_bi", lambda own=own: own)
        result.append(read)
    return result


def lineage_queries(
    records: Iterable[Mapping[str, Any]], candidates: Mapping[str, ImportCandidate],
    project: Mapping[str, Any] | None = None,
    pre_rows: Callable[[Mapping[str, Any]], list[dict[str, Any]] | None] | None = None,
) -> dict[str, tuple[Any, ...]]:
    """(steps, query definition, output headers, column types, output rows, pre-step rows) by query id, from saved sources
    or Transform data query states. A saved source's column types are those of its model table in ``project``.
    Output rows are None for a query without a candidate. ``pre_rows`` gives an import's cells before its steps (None
    when they are not known); it is called only when a merge needs them."""
    types = {
        str(table.get("source_id") or table.get("id")): table.get("column_types", {})
        for table in (project or {}).get("model", {}).get("tables", [])
    }
    return {
        str(record.get("id", "")): (
            record.get("steps", record.get("transform_steps")) or [], record.get("query_definition") or {},
            getattr(candidates.get(str(record.get("id", ""))), "headers", ()),
            record.get("column_types") or types.get(str(record.get("id", "")), {}),
            getattr(candidates.get(str(record.get("id", ""))), "rows", None),
            (lambda record=record: pre_rows(record)) if pre_rows else lambda: None)
        for record in records
    }


def _key_origin(
    queries: Mapping[str, tuple[Any, ...]], definition: dict[str, Any], column: str,
) -> tuple[list[str], str]:
    """The queries an output column of a query comes from, and its name there."""
    parents = [str(item) for item in definition.get("source_ids", [])]
    if definition.get("operation") == "merge" and len(parents) == 2:
        prefix = f"{str(definition.get('right_name', '')).strip() or 'Right'}."
        if column.startswith(prefix):
            return parents[1:], column[len(prefix):]
        left = queries[parents[0]][2] if parents[0] in queries else ()
        return (parents[:1] if column in left else parents[1:]), column
    return parents, column


def _automatic_steps(queries: Mapping[str, tuple[Any, ...]], source_id: str) -> set[int]:
    """UX25.B8: the Change Type steps an Append or Merge writes by itself (no mark on them): the leading
    ``convert_type`` steps of the combined query, one per column, that give the type its parents already have."""
    steps, definition = queries[source_id][:2]
    found: set[int] = set()
    seen: set[str] = set()
    if definition.get("operation") not in {"append", "merge"}:
        return found
    for index, step in enumerate(steps):
        if step.get("op") != "convert_type":
            break
        column = str(step.get("column"))
        parents, name = _key_origin(queries, definition, column)
        inherited = {queries[item][3].get(name) for item in parents if item in queries} - {None}
        if column not in seen and inherited == {step.get("type")}:
            found.add(index)
        seen.add(column)
    return found


def _made_from_import(
    steps: list[dict[str, Any]], rows: list[dict[str, Any]] | None, column: str,
    result: Iterable[Mapping[str, Any]], result_column: str,
) -> bool:
    """True when the import's cells before its steps (``rows``) are known, hold no values in ``column``, and the values
    of the result's ``result_column`` are all numbers read from one column's text, or are not all values the file
    already held in some column: a step that only renames or duplicates a number column did not make them. A header-less import (its first step promotes the headers)
    is read under the name its first row gives the column."""
    if rows is None:
        return False
    result = list(result)
    carried_from, read_by = _named_source(steps, result_column)
    if rows and steps and steps[0].get("op") == "promote_headers":
        headers = {cell_to_text(value): key for key, value in rows[0].items()}
        if column not in rows[0]:
            rows, column = rows[1:], headers.get(column, column)
            carried_from = headers.get(carried_from, carried_from)
            read_by = [headers.get(name, name) for name in read_by]
    # UX27.B1 OI-691: the step names the columns it read, so equal cells in another column do not decide
    if read_by and rows and all(name in rows[0] for name in read_by):
        held = [_holds_values(rows, name) for name in read_by]
        if not any(held):
            return _holds_values(result, result_column)
        if all(held):
            return False
    if _holds_values(rows, column):
        return False
    if _carried_row_by_row(rows, result, result_column, carried_from):
        return False
    values = [value for value in (row.get(result_column) for row in result)
              if value is not None and not isinstance(value, (str, PowerQueryCellError))]
    if values and all(isinstance(value, (int, float, Decimal)) and not isinstance(value, bool)
                      and _is_finite_number(value) for value in values):
        numbers = {_parse_number(value) for value in values}
        # all of them read from one column's text: a step typed that text, whatever other columns hold
        if any(numbers <= {_read_cell(text, "decimal_number", 1, name)
                           for row in rows if isinstance(text := row.get(name), str)}
               for name in (rows[0] if rows else ())):
            return True
    own = {value for row in rows for value in row.values()
           if isinstance(value, (int, float, Decimal, date, time, timedelta)) and not _is_signalling_nan(value)}
    return any(not isinstance(value, Hashable) or _is_signalling_nan(value) or value not in own for value in values)


def _is_finite_number(value: int | float | Decimal) -> bool:
    """UX27.B1 OI-669: ``math.isfinite`` raises on a whole number past float range and on a signalling NaN."""
    if isinstance(value, Decimal):
        return value.is_finite()
    return isinstance(value, int) or math.isfinite(value)


def _is_signalling_nan(value: Any) -> bool:
    return isinstance(value, Decimal) and value.is_snan()  # it cannot be hashed or compared


def _script_carries(script: str) -> list[tuple[str, str]]:
    """UX26.B4 OI-685: (function, arguments after the table) of each rename or duplicate call in a script, the call
    that runs last first (it closes last), so a call nested in another one is read too."""
    found: list[tuple[int, str, str]] = []
    # comments are read past (a quote or bracket in one is no mark); text in quotes stays
    script = re.sub(r'("(?:[^"]|"")*")|//[^\n]*|/\*[\s\S]*?\*/', lambda match: match.group(1) or " ", script)
    for call in re.finditer(r"Table\.(RenameColumns|DuplicateColumn|AddColumn|TransformColumnTypes)\s*\(", script):
        depth, comma = 1, None
        for token in re.compile(r'"(?:[^"]|"")*"|[(){}\[\],]').finditer(script, call.end()):
            mark = token.group()
            if mark in ("(", "{", "["):
                depth += 1
            elif mark in (")", "}", "]"):
                depth -= 1
                if not depth:
                    if comma is not None:
                        found.append((token.start(), call.group(1), script[comma:token.start()]))
                    break
            elif mark == "," and depth == 1 and comma is None:
                comma = token.end()
    return [(name, arguments) for _, name, arguments in sorted(found, reverse=True)]


def _carried_source(steps: list[dict[str, Any]], column: str) -> str:
    """The name ``column`` had before the steps that renamed or copied it (``_named_source``)."""
    return _named_source(steps, column)[0]


def _named_source(steps: list[dict[str, Any]], column: str) -> tuple[str, list[str]]:
    """UX26.B2 OI-668: the name ``column`` had before the steps that renamed or copied it, in a script too.

    UX27.B1 OI-691: also the columns a formula or a script type change read to make it (none when no step says so).
    A formula that is one column only, ``[name]``, copies it."""
    read: list[str] = []

    def earlier(names: Mapping[str, str]) -> None:
        nonlocal column, read
        if read:
            read = [names.get(name, name) for name in read]
        else:
            column = names.get(column, column)

    for step in reversed(steps):
        op = step.get("op")
        calls: list[tuple[str, str]] = []
        if op in ("rename_column", "duplicate_column"):
            earlier({str(step.get("new_name", "")).strip(): step.get("column")})
        elif op == "add_custom_column":
            calls = [("AddColumn", f'"{str(step.get("name", "")).strip()}", each {step.get("expression", "")}')]
        elif op == "m_script":
            calls = _script_carries(str(step.get("script", "")))
        for name, arguments in calls:
            pattern = r'"([^"]*)"\s*,\s*"([^"]*)"'
            if name == "TransformColumnTypes":
                if not read and re.search(r'\{\s*"' + re.escape(column) + r'"\s*,', arguments):
                    read = [column]
            elif name == "AddColumn":
                added = re.match(r'\s*"([^"]*)"\s*,\s*(?:each\s+)?([\s\S]*?)\s*(?:,\s*[\w.]+\.Type\s*)?$', arguments)
                if added:
                    refs = re.findall(r"\[([^\[\]=\"]+)\]", added.group(2))
                    if re.fullmatch(r"\[[^\[\]=\"]+\]", added.group(2)):
                        earlier({added.group(1): refs[0]})
                    elif refs and not read and added.group(1) == column:
                        read = refs
            else:
                if name == "RenameColumns":
                    pattern = r"\{\s*" + pattern + r"\s*\}"
                earlier({new: old for old, new in re.findall(pattern, arguments)})
    return column, read


def _carried_row_by_row(
    rows: list[dict[str, Any]], result: list[Mapping[str, Any]], result_column: str, source: str,
) -> bool:
    """UX26.B2 OI-668: every number of ``result_column`` is the number cell ``source`` holds in the row it comes from
    (a step renamed or copied that column). Another column that equals it row by row does not count."""
    before = {origin: row for row in rows for origin in getattr(row, "source_rows", ())}
    found = False
    for row in result:
        value = row.get(result_column)
        if value is None or isinstance(value, (str, PowerQueryCellError)):
            continue
        origins = getattr(row, "source_rows", ())
        if len(origins) != 1 or origins[0] not in before:
            return False
        cell = before[origins[0]].get(source)
        if not isinstance(cell, (int, float, Decimal)) or isinstance(cell, bool) or cell != value:
            return False
        found = True
    return found


def _holds_values(rows: Iterable[Mapping[str, Any]], column: str) -> bool:
    return any(
        row.get(column) is not None and not isinstance(row.get(column), (str, PowerQueryCellError)) for row in rows)


def _key_type_changed(queries: Mapping[str, tuple[Any, ...]], source_id: str, column: str) -> bool:
    """True when the user made ``column`` values, here or in the queries it is built from (under the name it had there):
    by a Change Type step (not a ``retag``, not one of ``_automatic_steps``), or, UX25.B9 OI-665 and UX25.B10 OI-667, by
    any step, read from the result: it holds values and the cells before the steps (an import's own, a query's parents')
    do not. Cells that are not known count as made by no step."""
    if source_id not in queries:
        return False
    steps, definition = queries[source_id][:2]
    automatic = _automatic_steps(queries, source_id)
    rows, pre_step_rows = queries[source_id][4:]
    made = _holds_values(rows or (), column)
    result_column = column
    for index, step in reversed(list(enumerate(steps))):
        op = step.get("op")
        if index in automatic:
            made = made and step.get("column") != column
            continue
        if op in ("rename_column", "duplicate_column") and str(step.get("new_name", "")).strip() == column:
            column = step.get("column")
        elif op in ("convert_type", "convert_type_using_locale") and step.get("column") == column:
            return True
        elif op == "transform_column_types" and not step.get("retag") and column in [n for n, _ in step["columns"]]:
            return True
    parents, column = _key_origin(queries, definition, column)
    if made and (all(queries[item][4] is not None and not _holds_values(queries[item][4], column)
                     for item in parents if item in queries)
                 if definition else _made_from_import(steps, pre_step_rows(), column, rows or (), result_column)):
        return True
    return any(_key_type_changed(queries, parent, column) for parent in parents)


def _read_old_merge_keys(
    inputs: list[ImportCandidate], types: list[dict[str, str]], definition: dict[str, Any],
    queries: Mapping[str, tuple[Any, ...]],
) -> list[ImportCandidate]:
    """UX25.B7 OI-650: tables imported before ``power_bi_typed``. A Change Type on one input turns its key into values
    (or a script, UX25.B9) while the other key stays text, so nothing matches: that text key is read by the one reader,
    for the merge only. Without that every key is read as it was saved."""
    result = list(inputs)
    for keys in zip(definition.get("left_keys", []), definition.get("right_keys", [])):
        if "text" in (types[0].get(keys[0], "text"), types[1].get(keys[1], "text")):
            continue
        holds_values = [_holds_values(item.rows, key) for item, key in zip(result, keys)]
        if holds_values[0] == holds_values[1]:
            continue
        side = holds_values.index(False)
        sources = definition.get("source_ids", [])
        if len(sources) != 2 or not _key_type_changed(queries, str(sources[1 - side]), keys[1 - side]):
            continue
        read = copy(result[side])
        read.rows = [lineaged_row(row, row) for row in read.rows]
        _read_imported_cells(
            [keys[side]], read.rows, {"op": "remove_blank_rows"}, "power_bi", lambda side=side: types[side])
        result[side] = read
    return result


def _date_filter_value(clause: dict[str, Any], types: dict[str, str]) -> dict[str, Any]:
    """An equals filter on a date, date/time or time column holds the file's text ("2026-01-05 08:30:00"): write it as
    the read cell compares."""
    column_type = types.get(clause["column"], "text")
    if clause["operator"] not in {"equals", "not_equals"} or column_type not in {"date", "datetime", "time"} or (
        not isinstance(clause["value"], str)
    ):
        return clause
    value = _read_cell(clause["value"], column_type, 1, clause["column"])
    return clause if value is None or isinstance(value, str) else {**clause, "value": cell_to_text(value)}


def power_bi_text(value: Any) -> str:
    """Power BI's en-US text of a value (saved answers tests/pq_change_type_answers.json c0501 to c0573). A form no
    answer covers keeps the text ``cell_to_text`` writes."""
    if isinstance(value, bool):
        return "true" if value else "false"  # c0561
    if isinstance(value, datetime):
        if value.tzinfo is None and not value.microsecond:  # c0543, c0549
            return (f"{value.month}/{value.day}/{value.year} {value.hour % 12 or 12}:{value.minute:02}:"
                    f"{value.second:02} {'AM' if value.hour < 12 else 'PM'}")
    elif isinstance(value, date):
        return f"{value.month}/{value.day}/{value.year}"  # c0537
    elif isinstance(value, time):
        if value.tzinfo is None and not value.second and not value.microsecond:  # c0555
            return f"{value.hour % 12 or 12}:{value.minute:02} {'AM' if value.hour < 12 else 'PM'}"
    elif isinstance(value, (float, Decimal)):
        number = float(value)
        if math.isfinite(number) and abs(number) < 1e15:
            text = format(number, ".15g")
            if float(text) != number:
                text = format(number, ".17g")  # c0531
            if "e" not in text:
                return text
    return cell_to_text(value)


# OI-767: the steps that only drop or move rows and columns, or add a column: every other cell keeps the file's text
_FILE_TEXT_KEPT_OPS = frozenset((
    "filter_rows", "filter_rows_advanced", "sort_rows", "sort_rows_by_columns", "remove_duplicates",
    "keep_duplicates", "remove_blank_rows", "remove_rows_with_errors", "keep_rows_with_errors", "remove_top_rows",
    "remove_bottom_rows", "keep_top_rows", "keep_bottom_rows", "keep_range_rows", "remove_alternate_rows",
    "reverse_rows", "reorder_columns", "remove_sparse_top_rows", "remove_sparse_bottom_rows",
    "m_sparse_boundary_helper", "table_pass_through", "add_index_column", "add_custom_column", "conditional_column",
    "duplicate_column", "merge_columns", "remove_column", "keep_columns", "rename_column",
))
_FILE_TEXT_CHANGES_ITS_COLUMNS = frozenset((  # they change the named columns in place
    "replace_value", "trim_text", "clean_text", "lowercase_text", "uppercase_text", "proper_case_text",
    "reverse_text", "transform_column_function", "fill_down", "fill_up", "convert_type_using_locale",
))


def keeps_file_text(kind: str, loaded_headers: Iterable[str], steps: Iterable[dict[str, Any]], column: str) -> bool:
    """OI-767, both sizes: True when ``column``, after ``steps``, is a column of a CSV file as loaded (renamed or not),
    so a number in it was read from the file's text and not computed. A query (append, merge) is not a CSV. A step
    this does not know gives False: the cell then keeps today's text."""
    if kind != "csv":
        return False
    kept = set(loaded_headers)
    for step in steps:
        op = step.get("op")
        if op in ("convert_type", "transform_column_types"):
            if step.get("retag") is not True:  # only a change to Decimal number keeps the digits
                pairs = [(step.get("column"), step.get("type"))] if op == "convert_type" else step["columns"]
                kept -= {name for name, type_name in pairs if canonical_column_type(type_name) != "decimal_number"}
        elif op in _FILE_TEXT_CHANGES_ITS_COLUMNS:
            kept -= set(step.get("columns") or [step.get("column")])
        elif op == "rename_column":
            new_name = str(step.get("new_name", "")).strip()
            was_kept = step.get("column") in kept
            kept -= {step.get("column"), new_name}
            if was_kept:
                kept.add(new_name)
        elif op in _FILE_TEXT_KEPT_OPS:
            if op == "remove_column":
                kept.discard(step.get("column"))
            elif op == "keep_columns":
                kept &= {str(name).strip() for name in step.get("columns", [])}
            kept -= {str(step.get(key, "")).strip() for key in ("new_name", "name")}  # a new column of that name
        else:
            return False
    return column in kept


def _new_step_text(value: Any, new_mark: bool = False, file_text: bool = False) -> str:
    """The text of ``_marked_step_text``; with ``new_mark`` (a to-text step marked ``cells: pbi_decimal`` with no
    Decimal number column) a year below 1000 has four digits (OI-789; briefs/UX32_pbi_answers.md, #date(9,6,1) is
    "6/1/0009"). Off by default: number_rule.py and saved ``pbi_text`` steps keep their text."""
    if file_text and isinstance(value, Decimal) and value.is_finite() and value and abs(value) < Decimal("1E+16"):
        # OI-767: more than 15 significant digits are the source's, written plain (saved answers UX30_A1_1 items 0 to
        # 3, 17, 18). Never for a calculated or Excel number (tests/pq_audit1_answers.json key 210).
        if len("".join(map(str, value.as_tuple().digits)).rstrip("0")) > 15:
            return format(value, "f")
    text = _marked_step_text(value)
    if new_mark and isinstance(value, date) and value.year < 1000:
        day, space, clock = text.partition(" ")
        if day.endswith(f"/{value.year}"):  # a form that is not en-US (cell_to_text) has four digits already
            return f"{day[:-len(str(value.year))]}{value.year:04}{space}{clock}"
    return text


def _marked_step_text(value: Any) -> str:
    """OI-626: the text of a Change Type step marked ``cells: pbi_text`` (added from UX28 on); older steps keep
    ``power_bi_text``. Forms of briefs/ux27_pbi/m_pbi.json 'OI-626 numbers to text' / 'OI-626 datetime to text'.
    A date/time drops its fraction of a second (saved answers UX30_A1_1 items 25 to 30); below year 1000 only .25
    does, as before (no answer covers those years)."""
    if isinstance(value, datetime) and value.tzinfo is None and value.microsecond and (
            value.year >= 1000 or value.microsecond == 250_000):
        return power_bi_text(value.replace(microsecond=0))
    if isinstance(value, (float, Decimal)) and math.isfinite(float(value)):
        size = abs(float(value))
        if not size:
            return "0"  # OI-790: -0.0 too (saved answers UX30_A1_1 items 22 to 24)
        if 1e15 <= size < 1e16 and value == int(value):
            return str(int(value))
        if size and size < 0.0001:
            text = format(float(value), ".15g")
            if float(text) == float(value):
                return text.replace("e", "E")
        if isinstance(value, Decimal) and 0.0001 <= size < 1 and len(value.normalize().as_tuple().digits) == 17:
            return format(value.normalize(), "f")  # the source's 17 digits, not the double's; padded zeros do not count
    return power_bi_text(value)


def _is_to_text_step(step: dict[str, Any]) -> bool:
    if step["op"] == "convert_type":
        return canonical_column_type(step.get("type")) == "text"
    return step["op"] == "transform_column_types" and not step.get("retag") and any(
        canonical_column_type(kind) == "text" for _, kind in step["columns"])


def _is_to_decimal_step(step: dict[str, Any]) -> bool:
    if step["op"] == "convert_type":
        return canonical_column_type(step.get("type")) == "decimal_number"
    return step["op"] == "transform_column_types" and not step.get("retag") and any(
        canonical_column_type(kind) == "decimal_number" for _, kind in step["columns"])


def _new_text_mark(step: dict[str, Any]) -> bool:
    """A to-text step added or edited from UX32 on. A mixed Change Type (Text and Decimal number) carries the same
    mark since UX31 and keeps its text."""
    return step.get("cells") == "pbi_decimal" and _is_to_text_step(step) and not _is_to_decimal_step(step)


def _plain_decimal(value: Any) -> Any:
    """OI-785: the same number, spelled as Power BI shows it: a whole number below 1e15 without the exponent
    ("1e3" is 1000, tests/pq_convert_answers.json). Only for a step marked ``cells: pbi_decimal``."""
    if not isinstance(value, Decimal) or not value.is_finite():
        return value
    if value.as_tuple().exponent > 0 and abs(value) < Decimal("1E+15"):
        value = value.quantize(Decimal(1))
    return value


def _column_text(value: Any, power_bi: bool) -> str:
    """The text a text filter or Merge Columns sees: a true/false of a ``power_bi`` table is true / false (c0561)."""
    return power_bi_text(value) if power_bi and isinstance(value, bool) else cell_to_text(value)


def _values_before_change_type(
    rows: list[dict[str, Any]], column: str, type_name: str, new_text: bool = False, new_mark: bool = False,
    file_text: bool = False,
) -> None:
    """``power_bi`` cells only: Change Type takes a true/false as 1 / 0 (c0603) and writes the en-US text of a value."""
    target = canonical_column_type(type_name)
    for row in rows:
        value = row[column]
        if value is None or isinstance(value, str) or is_cell_error(value) or is_nonfinite_cell(value):
            continue
        if target == "text" and isinstance(value, (bool, date, time, timedelta, int, float, Decimal)):
            row[column] = _new_step_text(value, new_mark, file_text) if new_text else power_bi_text(value)
        elif isinstance(value, bool) and target in {"whole_number", "decimal_number"}:
            row[column] = int(value) if target == "whole_number" else Decimal(int(value))


_ERROR_KEY_REFUSALS = {
    "sort_rows": "Sorting", "sort_rows_by_columns": "Sorting",
    "remove_duplicates": "Removing duplicates", "keep_duplicates": "Removing duplicates",
}


def mark_new_steps(
    old_steps: list[dict[str, Any]], new_steps: list[dict[str, Any]], options: dict[str, Any],
    types_before: Callable[[int, list[dict[str, Any]]], dict[str, str]],
    spellings: Callable[[dict[str, Any]], list[dict[str, Any]]] = lambda step: [step],
    inserted: Iterable[int] = (),
) -> tuple[list[dict[str, Any]], list[int]]:
    """UX25.B2: the one place that marks the steps a writer adds or edits; returns (steps, indexes added or edited).

    A step equal to an old one (the key ``cells`` apart, in order) keeps that step's own mark or none. ``spellings``
    gives the units a step is compared as (a step read back from M is spelled another way). On a table without the
    import option ``power_bi_typed``, a new or edited step that reads a typed column is marked ``cells: power_bi``;
    an edited ``cells: typed`` step (UX24.B4) otherwise keeps that mark. ``inserted`` names the indexes of ``new_steps``
    the writer put in: they are new even when equal to a saved step, and take no part in the matching.
    """
    def bare(step: dict[str, Any]) -> dict[str, Any]:
        return {key: value for key, value in step.items() if key != "cells"}

    def units(steps: list[dict[str, Any]], skip: set[int]) -> tuple[list[str], list[int]]:
        keys, owners = [], []
        for index, step in enumerate(steps):
            if index in skip:
                continue
            for unit in spellings(bare(step)):
                keys.append(json.dumps(unit, sort_keys=True, default=repr))
                owners.append(index)
        return keys, owners

    put_in = set(inserted)
    old_keys, old_owners = units(old_steps, set())
    new_keys, new_owners = units(new_steps, put_in)
    # new index -> the old step it was edited from
    changed: dict[int, dict[str, Any] | None] = dict.fromkeys(put_in)
    same: dict[int, dict[str, Any]] = {}
    for tag, old_start, old_end, new_start, new_end in SequenceMatcher(
            None, old_keys, new_keys, autojunk=False).get_opcodes():
        if tag == "equal":
            for old_unit, new_unit in zip(range(old_start, old_end), range(new_start, new_end)):
                same.setdefault(new_owners[new_unit], old_steps[old_owners[old_unit]])
            continue
        olds = [old_steps[index] for index in dict.fromkeys(old_owners[old_start:old_end])]
        news = list(dict.fromkeys(new_owners[new_start:new_end]))
        for position, index in enumerate(news):  # one edited step may come back from M as several
            changed[index] = olds[max(0, position - max(0, len(news) - len(olds)))] if olds else None
    marked: list[dict[str, Any]] = []
    added: list[int] = []
    for index, new_step in enumerate(new_steps):
        step = bare(new_step)
        if index not in changed:
            mark = same.get(index, new_step).get("cells")
            marked.append({**step, "cells": mark} if mark else step)
            continue
        added.append(index)
        columns_of = _VALUE_STEP_COLUMNS.get(step["op"])
        if columns_of is not None and not options.get("power_bi_typed"):
            types = types_before(index, [*marked, step])
            if any(types.get(name, "text") not in {"text", "any"} for name in columns_of(step, list(types))):
                step["cells"] = (  # UX32: a to-text step added now writes the new text
                    "pbi_decimal" if _is_to_text_step(step) and not _is_to_decimal_step(step) else "power_bi")
        old = changed[index]
        if step["op"] == "uppercase_text" and "power_bi" in (new_step.get("cells"), (old or {}).get("cells")):
            step["cells"] = "power_bi"  # OI-519: the writer saw numbers in a mixed column
        if "cells" not in step and old and old.get("cells") == "typed" and step["op"] in TYPED_CELL_OPS:
            step["cells"] = "typed"
        if _is_to_text_step(step) and options.get("power_bi_typed"):
            step["cells"] = "pbi_decimal"  # OI-626, OI-789: only a step added or edited now
        if _is_to_decimal_step(step) and options.get("power_bi_typed"):
            step["cells"] = "pbi_decimal"  # OI-785: pbi_text plus plain decimals; fix37 wrote no such mark
        marked.append(step)
    return marked, added


def refuse_new_steps(
    steps: list[dict[str, Any]], added: list[int], table_before: Callable[[int], ImportCandidate],
) -> None:
    """OI-616: a sort or duplicate step added or edited now, whose key holds failed cells, is refused in words
    (Power BI gives errors: tests/pq_error_cells_answers.json ep1_8, ep1_55). A saved step is not checked: it replays
    as before."""
    for index in added:
        step = steps[index]
        action = _ERROR_KEY_REFUSALS.get(step["op"])
        if action is None:
            continue
        table = table_before(index)
        for column in _VALUE_STEP_COLUMNS[step["op"]](step, table.headers):
            if any(is_cell_error(row.get(column)) for row in table.rows):
                raise TransformationError(
                    f"{action} is not available for {column!r}: it holds cells that could not be converted. "
                    "Replace or remove the errors first.")


def validate_steps(
    steps: Any,
    *,
    allow_unused_sparse_boundary_helper: bool = False,
) -> list[dict[str, Any]]:
    """Validate and copy an ordered JSON-serializable step list."""
    if not isinstance(steps, list):
        raise TransformationError("Transformation steps must be a list.")
    if len(steps) > MAX_TRANSFORMATION_STEPS:
        raise TransformationError(
            f"A transformation sequence may contain at most {MAX_TRANSFORMATION_STEPS} steps."
        )

    validated: list[dict[str, Any]] = []
    for index, step in enumerate(steps, 1):
        if not isinstance(step, dict) or any(not isinstance(key, str) for key in step):
            raise TransformationError(f"Transformation step {index} must be an object with string keys.")
        op = step.get("op")
        if not isinstance(op, str) or op not in _STEP_FIELDS:
            raise TransformationError(f"Transformation step {index} has an unsupported operation.")
        if op == "table_pass_through":
            validated.append(dict(step))
            continue
        mark = step.get("cells")
        marked = (mark == "typed" and op in TYPED_CELL_OPS) or (
            mark in ("pbi_text", "pbi_decimal") and op in {"convert_type", "transform_column_types"}) or (
            mark == "power_bi" and (op in _VALUE_STEP_COLUMNS or op == "uppercase_text"))
        if marked:
            step = {key: value for key, value in step.items() if key != "cells"}
        if op == "remove_duplicates":
            allowed_shapes = (_STEP_FIELDS[op], _STEP_FIELDS[op] | {"columns"})
            if set(step) not in allowed_shapes:
                raise TransformationError(
                    f"Transformation step {index} has missing or unsupported fields."
                )
        elif op in {"remove_rows_with_errors", "keep_rows_with_errors"}:
            allowed_shapes = (_STEP_FIELDS[op], _STEP_FIELDS[op] | {"columns"})
            if set(step) not in allowed_shapes:
                raise TransformationError(
                    f"Transformation step {index} has missing or unsupported fields."
                )
        elif op == "replace_error_values":
            if set(step) != _STEP_FIELDS[op]:
                raise TransformationError(
                    f"Transformation step {index} has missing or unsupported fields."
                )
        elif op == "filter_rows":
            allowed_shapes = (
                _STEP_FIELDS[op],
                (_STEP_FIELDS[op] - {"value"}) | {"parameter"},
            )
            if set(step) not in allowed_shapes:
                raise TransformationError(
                    f"Transformation step {index} has missing or unsupported fields."
                )
        elif op == "add_custom_column":
            if set(step) - {"command"} not in (
                _STEP_FIELDS[op], _STEP_FIELDS[op] | {"output_type"}
            ) or step.get("command", "number_sin") not in set(_RIBBON_TRIG) | _NONFINITE_COMMANDS:
                raise TransformationError(f"Transformation step {index} has missing or unsupported fields.")
        elif op == "promote_headers":
            if not (_STEP_FIELDS[op] <= set(step) <= _STEP_FIELDS[op] | {"promote_all_scalars", "keep_spaces"}) or (
                step.get("keep_spaces", True) is not True
            ):
                raise TransformationError(f"Transformation step {index} has missing or unsupported fields.")
        elif op == "replace_value":
            allowed_shapes = (_STEP_FIELDS[op], _STEP_FIELDS[op] | {"replacer"})
            if set(step) not in allowed_shapes:
                raise TransformationError(f"Transformation step {index} has missing or unsupported fields.")
        elif op == "transform_column_types":
            # retag: UX2.4, a Changed Type Load generated that labels the types and leaves the cells as parsed.
            if set(step) not in (_STEP_FIELDS[op], _STEP_FIELDS[op] | {"retag"}) or step.get("retag", True) is not True:
                raise TransformationError(f"Transformation step {index} has missing or unsupported fields.")
        elif op in {"split_column", "split_column_by_each_delimiter"}:
            # missing_part is present only on scripts that kept the old explicit "" default (Task 209).
            if not (_STEP_FIELDS[op] <= set(step) <= _STEP_FIELDS[op] | {"from_end", "missing_part"}):
                raise TransformationError(f"Transformation step {index} has missing or unsupported fields.")
        elif set(step) != _STEP_FIELDS[op]:
            raise TransformationError(f"Transformation step {index} has missing or unsupported fields.")
        if op == "split_column_by_characters":
            mode, count = step["mode"], step["count"]
            if not isinstance(step["column"], str) or not step["column"].strip():
                raise TransformationError(f"Transformation step {index} needs a column name.")
            if mode not in SPLIT_CHARACTER_MODES:
                raise TransformationError(f"Transformation step {index} has an unsupported split mode.")
            if isinstance(count, bool) or not isinstance(count, int):
                raise TransformationError(f"Transformation step {index} needs a whole-number length.")
            if mode in {"right", "repeat"} and not 1 <= count <= MAX_SPLIT_POSITION:
                raise TransformationError(f"Transformation step {index} needs a length from 1 to {MAX_SPLIT_POSITION}.")
            if mode not in {"right", "repeat"} and count != 0:
                raise TransformationError(f"Transformation step {index}: a character-transition split has no length.")
        if op == "transform_column_function":
            from analytics_studio import pq_column_commands as _pcc

            if not isinstance(step["column"], str) or not step["column"]:
                raise TransformationError(f"Transformation step {index} needs a column.")
            if step["function"] not in _pcc.COMMANDS or not isinstance(step["args"], list):
                raise TransformationError(f"Transformation step {index} has an unsupported column function.")
            try:
                step = {**step, "args": _pcc.check_arguments(step["function"], list(step["args"]))}
            except ValueError as exc:
                raise TransformationError(f"Transformation step {index}: {exc}") from exc
        if op == "date_clock_filter":
            from analytics_studio import pq_date_filters as _pdf

            if not isinstance(step["column"], str) or not step["column"]:
                raise TransformationError(f"Transformation step {index} needs a column.")
            try:
                _pdf.check(step["filter"], step["count"])
            except ValueError as exc:
                raise TransformationError(f"Transformation step {index}: {exc}") from exc
        if op == "column_statistic":
            from analytics_studio import pq_column_commands as _pcc

            if not isinstance(step["column"], str) or not step["column"]:
                raise TransformationError(f"Transformation step {index} needs a column.")
            if step["function"] not in _pcc.STATISTICS:
                raise TransformationError(f"Transformation step {index} has an unsupported statistic.")
        if op == "add_custom_column" and "output_type" in step:
            if not isinstance(step["output_type"], str) or step["output_type"] not in {
                "text", "whole_number", "decimal_number", "boolean", "date", "datetime", "duration", "any"
            }:
                raise TransformationError(
                    f"Transformation step {index} has an unsupported custom-column output type."
                )
            if step["output_type"] == "text":
                step = dict(step)
                step.pop("output_type")
        if op == "promote_headers" and "promote_all_scalars" in step:
            if not isinstance(step["promote_all_scalars"], bool):
                raise TransformationError(
                    f"Transformation step {index} PromoteAllScalars setting must be Boolean."
                )
        if op == "split_column" and "from_end" in step:
            if not isinstance(step["from_end"], bool):
                raise TransformationError(
                    f"Transformation step {index} from_end setting must be Boolean."
                )
            if not step["from_end"]:
                step = dict(step)
                step.pop("from_end")
        if op == "m_sparse_boundary_helper":
            name = step["name"]
            if not isinstance(name, str) or not re.fullmatch(
                r"[A-Za-z_][A-Za-z0-9_]*", name
            ):
                raise TransformationError(
                    f"Transformation step {index} needs a simple M helper name."
                )
            step = {**step, "name": name}
        if op == "table_pass_through":
            continue
        if op == "m_script":
            script = step["script"]
            binding = step["source_binding"]
            if not isinstance(script, str) or not script.strip() or len(script) > MAX_M_SCRIPT_STEP_CHARS or (
                "\x00" in script
            ):
                raise TransformationError(
                    f"Transformation step {index} needs an M script of at most {MAX_M_SCRIPT_STEP_CHARS:,} characters."
                )
            if not isinstance(binding, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", binding):
                raise TransformationError(f"Transformation step {index} needs a simple source binding name.")
        if op in {"remove_duplicates", "keep_duplicates"} and "columns" in step:
            columns = step["columns"]
            if not isinstance(columns, list) or not columns or any(
                not isinstance(column, str) or not column.strip() for column in columns
            ):
                raise TransformationError(
                    f"Transformation step {index} needs one or more duplicate-key columns."
                )
            columns = [column.strip() for column in columns]
            if len(set(columns)) != len(columns):
                raise TransformationError(
                    f"Transformation step {index} selects a duplicate key column more than once."
                )
            step = {**step, "columns": columns}
        elif op in {"remove_rows_with_errors", "keep_rows_with_errors"} and "columns" in step:
            columns = step["columns"]
            # An empty list means no columns (Power BI); an omitted "columns" means all columns.
            if not isinstance(columns, list) or any(
                not isinstance(column, str) or not column.strip() for column in columns
            ):
                raise TransformationError(
                    f"Transformation step {index} needs a list of error-check column names."
                )
            columns = [column.strip() for column in columns]
            if len(set(columns)) != len(columns):
                raise TransformationError(
                    f"Transformation step {index} selects an error-check column more than once."
                )
            step = {**step, "columns": columns}
        elif op == "replace_error_values":
            replacements = step["replacements"]
            if not isinstance(replacements, list) or not replacements:
                raise TransformationError(
                    f"Transformation step {index} needs one or more replacement pairs."
                )
            validated_replacements: list[list[Any]] = []
            seen_columns: set[str] = set()
            for pair_idx, pair in enumerate(replacements, 1):
                if (
                    not isinstance(pair, (list, tuple))
                    or len(pair) != 2
                    or not isinstance(pair[0], str)
                    or not pair[0].strip()
                ):
                    raise TransformationError(
                        f"Replacement pair {pair_idx} in step {index} needs a column and value."
                    )
                col_name = pair[0].strip()
                if col_name in seen_columns:
                    raise TransformationError(
                        f"Transformation step {index} selects a duplicate column {col_name!r} more than once."
                    )
                seen_columns.add(col_name)
                rep_val = pair[1]
                if rep_val is not None and not isinstance(rep_val, (str, bool, int, float, Decimal)):
                    raise TransformationError(
                        f"Replacement pair {pair_idx} in step {index} value must be text, a number, true/false or null."
                    )
                if isinstance(rep_val, (float, Decimal)) and not Decimal(rep_val).is_finite():
                    raise TransformationError(
                        f"Replacement pair {pair_idx} in step {index} value must be a finite number."
                    )
                validated_replacements.append([col_name, rep_val])
            step = {**step, "replacements": validated_replacements}
        elif op in {
            "remove_top_rows", "remove_bottom_rows", "keep_top_rows",
            "keep_bottom_rows", "keep_range_rows",
        }:
            count = step["count"]
            if (
                not isinstance(count, int)
                or isinstance(count, bool)
                or count < 0
                or count > max_row_count()
            ):
                raise TransformationError(
                    f"Transformation step {index} needs a whole number from 0 to {max_row_count():,}."
                )
            if op == "keep_range_rows":
                first_row = step["first_row"]
                if (
                    not isinstance(first_row, int)
                    or isinstance(first_row, bool)
                    or first_row < 1
                    or first_row > max_row_count()
                ):
                    raise TransformationError(
                        f"Transformation step {index} needs a first row from 1 to {max_row_count():,}."
                    )
        elif op == "remove_alternate_rows":
            first_row = step["first_row_to_remove"]
            remove_count = step["remove_count"]
            keep_count = step["keep_count"]
            if (
                not isinstance(first_row, int)
                or isinstance(first_row, bool)
                or first_row < 1
                or first_row > max_row_count()
            ):
                raise TransformationError(
                    f"Transformation step {index} needs a first row to remove from 1 to {max_row_count():,}."
                )
            for field_name, field_value in (
                ("remove count", remove_count), ("keep count", keep_count)
            ):
                if (
                    not isinstance(field_value, int)
                    or isinstance(field_value, bool)
                    or field_value < 0
                    or field_value > max_row_count()
                ):
                    raise TransformationError(
                        f"Transformation step {index} needs a {field_name} from 0 to {max_row_count():,}."
                    )
            if remove_count == 0 and keep_count == 0:
                raise TransformationError(
                    f"Transformation step {index} must remove or keep at least one row per cycle."
                )
        elif op == "keep_columns":
            columns = step["columns"]
            if not isinstance(columns, list) or not columns or any(
                not isinstance(column, str) or not column.strip() for column in columns
            ):
                raise TransformationError(f"Transformation step {index} needs one or more column names.")
            if len(set(columns)) != len(columns):
                raise TransformationError(f"Transformation step {index} contains a duplicate column name.")
        elif op == "reorder_columns":
            columns = step["columns"]
            if not isinstance(columns, list) or not columns or any(
                not isinstance(column, str) or not column.strip() for column in columns
            ):
                raise TransformationError(f"Transformation step {index} needs one or more column names.")
            columns = [column.strip() for column in columns]
            if len(set(columns)) != len(columns):
                raise TransformationError(f"Transformation step {index} contains a duplicate column name.")
            step = {**step, "columns": columns}
        elif op in {"fill_down", "fill_up"}:
            columns = step["columns"]
            if not isinstance(columns, list) or not columns or any(
                not isinstance(column, str) or not column.strip() for column in columns
            ):
                raise TransformationError(f"Transformation step {index} needs one or more column names.")
            columns = [column.strip() for column in columns]
            if len(set(columns)) != len(columns):
                raise TransformationError(f"Transformation step {index} contains a duplicate column name.")
            step = {**step, "columns": columns}
        elif op == "transform_column_types":
            pairs = step["columns"]
            if not isinstance(pairs, list) or not pairs or len(pairs) > MAX_COLUMNS:
                raise TransformationError(
                    f"Transformation step {index} needs 1 to {MAX_COLUMNS} column and type pairs."
                )
            checked_pairs: list[list[str]] = []
            seen_type_columns: set[str] = set()
            for pair_index, pair in enumerate(pairs, 1):
                if (
                    not isinstance(pair, (list, tuple))
                    or len(pair) != 2
                    or not isinstance(pair[0], str)
                    or not pair[0].strip()
                    or not isinstance(pair[1], str)
                ):
                    raise TransformationError(
                        f"Column type pair {pair_index} in step {index} needs a column name and a type."
                    )
                if pair[1] not in _CONVERT_TYPES:
                    raise TransformationError(f"Transformation step {index} has an unsupported column type.")
                if pair[0] in seen_type_columns:
                    raise TransformationError(
                        f"Transformation step {index} sets the type of column {pair[0]!r} more than once."
                    )
                seen_type_columns.add(pair[0])
                checked_pairs.append([pair[0], pair[1]])
            step = {**step, "columns": checked_pairs}
        elif op in {"expand_record_column", "expand_table_column"}:
            if set(step) != _STEP_FIELDS[op]:
                raise TransformationError(f"Transformation step {index} has missing or unsupported fields.")
            fields, new_names = step["fields"], step["new_names"]
            if (
                not isinstance(step["column"], str) or not step["column"].strip()
                or not isinstance(fields, list) or not fields
                or not isinstance(new_names, list) or len(new_names) != len(fields)
                or any(not isinstance(item, str) or not item for item in [*fields, *new_names])
                or len(set(fields)) != len(fields) or len(set(new_names)) != len(new_names)
            ):
                raise TransformationError(
                    f"Transformation step {index} needs a column, its field names and one new name per field."
                )
        elif op == "expand_list_to_rows":
            if set(step) != _STEP_FIELDS[op] or not isinstance(step["column"], str) or not step["column"].strip():
                raise TransformationError(f"Transformation step {index} needs a column name.")
        elif op == "extract_list_values":
            if (
                set(step) != _STEP_FIELDS[op] or not isinstance(step["column"], str) or not step["column"].strip()
                or not isinstance(step["delimiter"], str)
            ):
                raise TransformationError(f"Transformation step {index} needs a column name and a delimiter.")
        elif op == "duplicate_column":
            column = step["column"]
            new_name = step["new_name"]
            if not isinstance(column, str) or not column.strip():
                raise TransformationError(f"Transformation step {index} needs a column name.")
            if not isinstance(new_name, str) or not new_name.strip():
                raise TransformationError(f"Transformation step {index} needs a new column name.")
            step = {**step, "column": column.strip(), "new_name": new_name.strip()}
        elif op == "split_column_by_positions":
            column = step["column"]
            positions = step["positions"]
            if not isinstance(column, str) or not column.strip():
                raise TransformationError(f"Transformation step {index} needs a column name.")
            if not isinstance(positions, list) or not 2 <= len(positions) <= MAX_COLUMNS:
                raise TransformationError(
                    f"Transformation step {index} needs 2 to {MAX_COLUMNS} split positions."
                )
            if any(
                not isinstance(position, int)
                or isinstance(position, bool)
                or position < 0
                or position > MAX_SPLIT_POSITION
                for position in positions
            ):
                raise TransformationError(
                    f"Transformation step {index} positions must be whole numbers from 0 to {MAX_SPLIT_POSITION:,}."
                )
            if positions[0] != 0:
                raise TransformationError(
                    f"Transformation step {index} positions must start at 0."
                )
            if any(left >= right for left, right in zip(positions, positions[1:])):
                raise TransformationError(
                    f"Transformation step {index} positions must be in strictly increasing order."
                )
            step = {
                **step,
                "column": column.strip(),
                "positions": list(positions),
            }
        elif op == "extract_text_by_delimiter":
            column = step["column"]
            side = step["side"]
            occurrence = step["occurrence"]
            if not isinstance(column, str) or not column.strip():
                raise TransformationError(f"Transformation step {index} needs a column name.")
            if not isinstance(side, str) or side not in {"before", "after"}:
                raise TransformationError(
                    f"Transformation step {index} must extract text before or after the delimiter."
                )
            if not isinstance(step["delimiter"], str) or not step["delimiter"]:
                raise TransformationError(f"Transformation step {index} needs a non-empty delimiter.")
            if (
                not isinstance(occurrence, int)
                or isinstance(occurrence, bool)
                or occurrence < 0
                or occurrence > MAX_DELIMITER_OCCURRENCE
            ):
                raise TransformationError(
                    f"Transformation step {index} needs a zero-based delimiter occurrence "
                    f"from 0 to {MAX_DELIMITER_OCCURRENCE:,}."
                )
            step = {**step, "column": column.strip()}
        elif op == "extract_text_between_delimiters":
            column = step["column"]
            if not isinstance(column, str) or not column.strip():
                raise TransformationError(f"Transformation step {index} needs a column name.")
            for field_name in ("start_delimiter", "end_delimiter"):
                delimiter = step[field_name]
                if not isinstance(delimiter, str) or not delimiter:
                    raise TransformationError(
                        f"Transformation step {index} needs a non-empty {field_name.replace('_', ' ')}."
                    )
            for field_name in ("start_occurrence", "end_occurrence"):
                occurrence = step[field_name]
                if (
                    not isinstance(occurrence, int)
                    or isinstance(occurrence, bool)
                    or occurrence < 0
                    or occurrence > MAX_DELIMITER_OCCURRENCE
                ):
                    raise TransformationError(
                        f"Transformation step {index} needs {field_name.replace('_', ' ')} "
                        f"from 0 to {MAX_DELIMITER_OCCURRENCE:,}."
                    )
            step = {**step, "column": column.strip()}
        elif op == "add_index_column":
            new_name = step["new_name"]
            if not isinstance(new_name, str) or not new_name.strip():
                raise TransformationError(f"Transformation step {index} needs a new column name.")
            for field_name in ("start", "increment"):
                field_value = step[field_name]
                if (
                    not isinstance(field_value, int)
                    or isinstance(field_value, bool)
                    or field_value < MIN_INDEX_VALUE
                    or field_value > MAX_INDEX_VALUE
                ):
                    raise TransformationError(
                        f"Transformation step {index} needs {field_name} to be a signed 64-bit whole number."
                    )
            step = {**step, "new_name": new_name.strip()}
        elif op == "merge_columns":
            columns = step["columns"]
            separator = step["separator"]
            new_name = step["new_name"]
            if not isinstance(columns, list) or len(columns) < 2 or any(
                not isinstance(column, str) or not column.strip() for column in columns
            ):
                raise TransformationError(
                    f"Transformation step {index} needs at least two columns to merge."
                )
            columns = [column.strip() for column in columns]
            if len(set(columns)) != len(columns):
                raise TransformationError(
                    f"Transformation step {index} contains a duplicate merge column."
                )
            if not isinstance(separator, str):
                raise TransformationError(
                    f"Transformation step {index} needs a text separator."
                )
            if len(separator) > MAX_MERGE_SEPARATOR_CHARS:
                raise TransformationError(
                    f"The merge separator may contain at most {MAX_MERGE_SEPARATOR_CHARS:,} characters."
                )
            if not isinstance(new_name, str) or not new_name.strip():
                raise TransformationError(
                    f"Transformation step {index} needs a new column name."
                )
            step = {
                **step,
                "columns": columns,
                "separator": separator,
                "new_name": new_name.strip(),
            }
        elif op == "group_by":
            columns = step["columns"]
            aggregations = step["aggregations"]
            if not isinstance(columns, list) or not columns or any(
                not isinstance(column, str) or not column.strip() for column in columns
            ):
                raise TransformationError(f"Transformation step {index} needs one or more group columns.")
            if len(set(columns)) != len(columns):
                raise TransformationError(f"Transformation step {index} contains a duplicate group column.")
            if not isinstance(aggregations, list) or not aggregations:
                raise TransformationError(f"Transformation step {index} needs one or more aggregations.")
            if len(columns) + len(aggregations) > MAX_COLUMNS:
                raise TransformationError(
                    f"A grouped result cannot exceed the {MAX_COLUMNS}-column import limit."
                )
            validated_aggregations: list[dict[str, str]] = []
            output_names: set[str] = set(columns)
            for aggregate_index, aggregate in enumerate(aggregations, 1):
                if not isinstance(aggregate, dict) or any(
                    not isinstance(key, str) for key in aggregate
                ):
                    raise TransformationError(
                        f"Aggregation {aggregate_index} in step {index} must be an object."
                    )
                operation = aggregate.get("operation")
                if not isinstance(operation, str) or operation not in (
                    _GROUP_ROW_OPERATIONS | _GROUP_COLUMN_OPERATIONS
                ):
                    raise TransformationError(
                        f"Aggregation {aggregate_index} in step {index} has an unsupported operation."
                    )
                if operation in _GROUP_ROW_OPERATIONS:
                    expected_fields = {"operation", "new_name"}
                elif operation in _GROUP_COLUMN_OPERATIONS:
                    expected_fields = {"operation", "column", "new_name"}
                else:
                    raise TransformationError(
                        f"Aggregation {aggregate_index} in step {index} has an unsupported operation."
                    )
                # "m_type" is optional (Task 216): the M type Power BI writes as the third element.
                optional_fields = set(aggregate) - expected_fields
                if not optional_fields <= {"m_type"} or not expected_fields <= set(aggregate) or any(
                    not isinstance(value, str) for value in aggregate.values()
                ):
                    raise TransformationError(
                        f"Aggregation {aggregate_index} in step {index} has missing or invalid fields."
                    )
                if "m_type" in aggregate and (
                    aggregate["m_type"].strip().casefold() not in GROUP_AGGREGATION_M_TYPES_FOLDED
                ):
                    raise TransformationError(
                        f"Aggregation {aggregate_index} in step {index} has an unsupported M type."
                    )
                new_name = aggregate["new_name"].strip()
                if not new_name:
                    raise TransformationError(
                        f"Aggregation {aggregate_index} in step {index} needs an output column name."
                    )
                if new_name in output_names:
                    raise TransformationError(
                        f"Group output column {new_name!r} conflicts with another output column."
                    )
                if "column" in expected_fields and not aggregate["column"].strip():
                    raise TransformationError(
                        f"Aggregation {aggregate_index} in step {index} needs a source column."
                    )
                output_names.add(new_name)
                validated_aggregations.append({
                    key: (new_name if key == "new_name" else value)
                    for key, value in aggregate.items()
                })
            step = {
                **step,
                "columns": list(columns),
                "aggregations": validated_aggregations,
            }
        elif op in {"unpivot_columns", "unpivot_other_columns"}:
            columns = step["columns"]
            if not isinstance(columns, list) or not columns or any(
                not isinstance(column, str) or not column.strip() for column in columns
            ):
                raise TransformationError(
                    f"Transformation step {index} needs one or more columns."
                )
            if len(set(columns)) != len(columns):
                raise TransformationError(
                    f"Transformation step {index} contains a duplicate column name."
                )
            if any(
                not isinstance(step[name], str) or not step[name].strip()
                for name in ("attribute_name", "value_name")
            ):
                raise TransformationError(
                    f"Transformation step {index} needs both output column names."
                )
            attribute_name = step["attribute_name"].strip()
            value_name = step["value_name"].strip()
            if attribute_name == value_name:
                raise TransformationError(
                    f"Transformation step {index} output column names must be different."
                )
            step = {
                **step,
                "columns": list(columns),
                "attribute_name": attribute_name,
                "value_name": value_name,
            }
        elif op == "pivot_column":
            if any(
                not isinstance(step[name], str) or not step[name].strip()
                for name in ("attribute_column", "value_column", "aggregation")
            ):
                raise TransformationError(
                    f"Transformation step {index} needs an attribute, value, and aggregation choice."
                )
            if step["attribute_column"].strip() == step["value_column"].strip():
                raise TransformationError(
                    f"Transformation step {index} must use different attribute and value columns."
                )
            aggregation = step["aggregation"].strip()
            if aggregation not in _PIVOT_AGGREGATIONS:
                raise TransformationError(
                    f"Transformation step {index} has an unsupported pivot aggregation."
                )
            step = {
                **step,
                "attribute_column": step["attribute_column"].strip(),
                "value_column": step["value_column"].strip(),
                "aggregation": aggregation,
            }
        elif op == "add_custom_column":
            name = step["name"]
            expression = step["expression"]
            if not isinstance(name, str) or not name.strip():
                raise TransformationError(
                    f"Transformation step {index} needs a new column name."
                )
            if not isinstance(expression, str) or not expression.strip():
                raise TransformationError(
                    f"Transformation step {index} needs a formula."
                )
            try:
                compile_expression(
                    expression,
                    allow_unknown_symbols=True,
                    allow_unknown_functions=True,
                )
            except PowerQueryExpressionError as exc:
                if usable_m_formula(expression) is None:
                    raise TransformationError(
                        f"Custom column formula in step {index}: {exc}"
                    ) from exc
            step = {**step, "name": name.strip(), "expression": expression.strip()}
        elif op == "conditional_column":
            name = step["name"]
            clauses = step["clauses"]
            else_value = step["else_value"]
            else_kind = step["else_kind"]
            if not isinstance(name, str) or not name.strip():
                raise TransformationError(
                    f"Transformation step {index} needs a new column name."
                )
            if not isinstance(clauses, list) or not clauses:
                raise TransformationError(
                    f"Transformation step {index} needs one or more conditional clauses."
                )
            if len(clauses) > MAX_CONDITIONAL_CLAUSES:
                raise TransformationError(
                    f"A conditional column may contain at most {MAX_CONDITIONAL_CLAUSES} clauses."
                )
            validated_clauses: list[dict[str, str]] = []
            clause_fields = {
                "column", "operator", "test_value", "test_value_kind", "output", "output_kind"
            }
            for clause_index, clause in enumerate(clauses, 1):
                if (
                    not isinstance(clause, dict)
                    or set(clause) != clause_fields
                    or any(not isinstance(value, str) for value in clause.values())
                ):
                    raise TransformationError(
                        f"Clause {clause_index} in step {index} has missing or invalid fields."
                    )
                column = clause["column"].strip()
                operator = clause["operator"].strip()
                test_value = clause["test_value"]
                test_value_kind = clause["test_value_kind"].strip()
                output = clause["output"]
                output_kind = clause["output_kind"].strip()
                if not column:
                    raise TransformationError(
                        f"Clause {clause_index} in step {index} needs a test column."
                    )
                if operator not in _CONDITIONAL_OPERATORS:
                    raise TransformationError(
                        f"Clause {clause_index} in step {index} has an unsupported operator."
                    )
                if test_value_kind not in _CONDITIONAL_VALUE_KINDS:
                    raise TransformationError(
                        f"Clause {clause_index} in step {index} has an invalid comparison-value type."
                    )
                if test_value_kind == "column" and not test_value.strip():
                    raise TransformationError(
                        f"Clause {clause_index} in step {index} needs a comparison column."
                    )
                if test_value_kind == "null" and test_value:
                    raise TransformationError(
                        f"Clause {clause_index} in step {index} must use an empty placeholder for a null comparison."
                    )
                if output_kind not in {"value", "column"}:
                    raise TransformationError(
                        f"Clause {clause_index} in step {index} has an invalid output type."
                    )
                if output_kind == "column" and not output.strip():
                    raise TransformationError(
                        f"Clause {clause_index} in step {index} needs an output column."
                    )
                validated_clauses.append({
                    "column": column,
                    "operator": operator,
                    "test_value": test_value.strip() if test_value_kind == "column" else test_value,
                    "test_value_kind": test_value_kind,
                    "output": output.strip() if output_kind == "column" else output,
                    "output_kind": output_kind,
                })
            if not isinstance(else_value, str) or not isinstance(else_kind, str):
                raise TransformationError(
                    f"Transformation step {index} needs a valid final else value."
                )
            else_kind = else_kind.strip()
            if else_kind not in {"value", "column"}:
                raise TransformationError(
                    f"Transformation step {index} has an invalid final else type."
                )
            if else_kind == "column" and not else_value.strip():
                raise TransformationError(
                    f"Transformation step {index} needs a final else column."
                )
            step = {
                **step,
                "name": name.strip(),
                "clauses": validated_clauses,
                "else_value": else_value.strip() if else_kind == "column" else else_value,
                "else_kind": else_kind,
            }
        elif op == "filter_rows_advanced":
            clauses = step["clauses"]
            if not isinstance(clauses, list) or not clauses:
                raise TransformationError(
                    f"Transformation step {index} needs at least one filter clause."
                )
            if len(clauses) > MAX_FILTER_CLAUSES:
                raise TransformationError(
                    f"An advanced filter may contain at most {MAX_FILTER_CLAUSES} clauses."
                )
            clause_fields = {"column", "operator", "value", "join"}
            parameter_clause_fields = {"column", "operator", "parameter", "join"}
            validated_clauses: list[dict[str, str]] = []
            for clause_index, clause in enumerate(clauses, 1):
                if (
                    not isinstance(clause, dict)
                    or frozenset(clause) not in {
                        frozenset(clause_fields), frozenset(parameter_clause_fields),
                    }
                    or any(not isinstance(value, str) for value in clause.values())
                ):
                    raise TransformationError(
                        f"Filter clause {clause_index} in step {index} has missing or invalid fields."
                    )
                column = clause["column"]
                operator = clause["operator"].strip()
                join = clause["join"].strip()
                parameter_name = clause.get("parameter")
                if not column.strip():
                    raise TransformationError(
                        f"Filter clause {clause_index} in step {index} needs a column."
                    )
                if operator not in _FILTER_OPERATORS:
                    raise TransformationError(
                        f"Filter clause {clause_index} in step {index} has an unsupported operator."
                    )
                if (
                    operator in FILTER_OPERATORS_WITHOUT_VALUE
                    and ("parameter" in clause or clause["value"])
                ):
                    raise TransformationError(
                        f"Filter clause {clause_index} in step {index} does not use a comparison value."
                    )
                if operator in _DATE_FILTER_OPERATORS and (
                    "parameter" in clause
                    or _parse_row_date_or_datetime(clause.get("value")) is None
                ):
                    raise TransformationError(
                        f"Filter clause {clause_index} in step {index} {_DATE_VALUE_REQUIRED_MESSAGE}"
                    )
                if join not in {"and", "or"}:
                    raise TransformationError(
                        f"Filter clause {clause_index} in step {index} must join with 'and' or 'or'."
                    )
                if clause_index == 1 and join != "and":
                    raise TransformationError(
                        f"The first filter clause in step {index} cannot have a join operator."
                    )
                if parameter_name is not None and not parameter_name.strip():
                    raise TransformationError(
                        f"Filter clause {clause_index} in step {index} needs a parameter name."
                    )
                validated_clause = {
                    "column": column,
                    "operator": operator,
                    "join": join,
                }
                if parameter_name is None:
                    validated_clause["value"] = clause["value"]
                else:
                    validated_clause["parameter"] = parameter_name.strip()
                validated_clauses.append(validated_clause)
            step = {**step, "clauses": validated_clauses}
        elif op == "sort_rows_by_columns":
            sorts = step["sorts"]
            if not isinstance(sorts, list) or not sorts or len(sorts) > MAX_COLUMNS:
                raise TransformationError(
                    f"Transformation step {index} needs 1 to {MAX_COLUMNS} sort columns."
                )
            validated_sorts: list[dict[str, str]] = []
            selected_columns: set[str] = set()
            for sort_index, sort in enumerate(sorts, 1):
                if (
                    not isinstance(sort, dict)
                    or set(sort) != {"column", "direction"}
                    or any(not isinstance(value, str) for value in sort.values())
                ):
                    raise TransformationError(
                        f"Sort level {sort_index} in step {index} has missing or invalid fields."
                    )
                column = sort["column"].strip()
                direction = sort["direction"].strip()
                if not column:
                    raise TransformationError(
                        f"Sort level {sort_index} in step {index} needs a column."
                    )
                if direction not in {"asc", "desc"}:
                    raise TransformationError(
                        f"Sort level {sort_index} in step {index} direction must be 'asc' or 'desc'."
                    )
                if column in selected_columns:
                    raise TransformationError(
                        f"Sort column {column!r} appears more than once in step {index}."
                    )
                selected_columns.add(column)
                validated_sorts.append({"column": column, "direction": direction})
            step = {**step, "sorts": validated_sorts}
        elif op not in {"promote_headers", "table_pass_through", "replace_value", "replace_error_values", "transform_column_function", "split_column_by_characters", "date_clock_filter"} and any(
            not isinstance(value, str) for key, value in step.items()
            if not (op == "split_column" and key == "from_end")
        ):
            raise TransformationError(f"Transformation step {index} values must be strings.")
        elif op == "replace_value":
            column_val = step.get("column")
            if not isinstance(column_val, str) or not column_val.strip():
                raise TransformationError(f"Transformation step {index} needs a column name.")
            replacer = step.get("replacer")
            if replacer is not None and replacer not in {"value", "text"}:
                raise TransformationError(f"Transformation step {index} replacer must be 'value' or 'text'.")
            for key in ("value", "replacement"):
                typed = step.get(key)
                if typed is not None and not isinstance(typed, (str, bool, int, float, Decimal)):
                    raise TransformationError(
                        f"Transformation step {index} {key} must be text, a number, true/false or null."
                    )
                if isinstance(typed, (float, Decimal)) and not Decimal(typed).is_finite():
                    raise TransformationError(f"Transformation step {index} {key} must be a finite number.")
            if replacer == "text":
                if not isinstance(step.get("value"), str) or step["value"] == "":
                    raise TransformationError(
                        f"Transformation step {index} ReplaceText needs a non-empty text value to find."
                    )
                if not isinstance(step.get("replacement"), str):
                    raise TransformationError(
                        f"Transformation step {index} ReplaceText needs a text replacement."
                    )

        column = step.get("column")
        if column is not None and not column.strip():
            raise TransformationError(f"Transformation step {index} needs a column name.")
        if op in {
            "extract_text_by_delimiter", "split_column",
            "split_column_by_each_delimiter", "split_column_to_rows",
        }:
            if not step["delimiter"]:
                raise TransformationError(f"Transformation step {index} needs a non-empty delimiter.")
        elif op == "extract_text_between_delimiters":
            if not step["start_delimiter"] or not step["end_delimiter"]:
                raise TransformationError(
                    f"Transformation step {index} needs non-empty start and end delimiters."
                )
        elif op == "rename_column":
            if not step["new_name"].strip():
                raise TransformationError(f"Transformation step {index} needs a new column name.")
        elif op == "filter_rows":
            if step["operator"] not in _FILTER_OPERATORS:
                raise TransformationError(f"Transformation step {index} has an unsupported filter operator.")
            if "parameter" in step:
                if (
                    not isinstance(step["parameter"], str)
                    or not step["parameter"].strip()
                    or step["operator"] in FILTER_OPERATORS_WITHOUT_VALUE
                ):
                    raise TransformationError(
                        f"Transformation step {index} needs a comparison parameter for this filter."
                    )
                step = {**step, "parameter": step["parameter"].strip()}
            if (
                step["operator"] in FILTER_OPERATORS_WITHOUT_VALUE
                and step.get("value")
            ):
                raise TransformationError(
                    f"Transformation step {index} does not use a comparison value for this filter."
                )
            if step["operator"] in _DATE_FILTER_OPERATORS and (
                "parameter" in step
                or _parse_row_date_or_datetime(step.get("value")) is None
            ):
                raise TransformationError(
                    f"Transformation step {index} {_DATE_VALUE_REQUIRED_MESSAGE}"
                )
        elif op == "sort_rows":
            if step["direction"] not in {"asc", "desc"}:
                raise TransformationError(f"Transformation step {index} direction must be 'asc' or 'desc'.")
        elif op == "convert_type":
            if step["type"] not in _CONVERT_TYPES:
                raise TransformationError(f"Transformation step {index} has an unsupported column type.")
        elif op == "convert_type_using_locale":
            if step["type"] not in _LOCALE_CONVERT_TYPES:
                raise TransformationError(
                    f"Transformation step {index} has an unsupported locale-aware column type."
                )
            try:
                culture = _canonical_culture(step["culture"])
            except TransformationError as exc:
                raise TransformationError(f"Transformation step {index}: {exc}") from exc
            step = {**step, "column": step["column"].strip(), "culture": culture}
        validated.append(deepcopy({**step, "cells": mark} if marked else step))
    helper_steps = [
        (index, step) for index, step in enumerate(validated)
        if step["op"] == "m_sparse_boundary_helper"
    ]
    if len(helper_steps) > 1:
        raise TransformationError("Only one sparse-boundary helper binding is supported.")
    if helper_steps:
        helper_index, _helper_step = helper_steps[0]
        if helper_index != 0:
            raise TransformationError(
                "The sparse-boundary helper binding must appear before table steps."
            )
        if not allow_unused_sparse_boundary_helper and not any(
            step["op"] in {"remove_sparse_top_rows", "remove_sparse_bottom_rows"}
            for step in validated
        ):
            raise TransformationError("The sparse-boundary helper binding is unused.")
    return validated


def validate_applied_step_metadata(value: Any, step_count: int) -> list[dict[str, str]]:
    """Normalize display names/descriptions stored beside an applied-step list."""
    if not isinstance(value, list):
        raise TransformationError("Applied-step metadata must be a list.")
    if (
        not isinstance(step_count, int)
        or isinstance(step_count, bool)
        or step_count < 0
        or step_count > MAX_TRANSFORMATION_STEPS
    ):
        raise TransformationError("Applied-step metadata has an invalid step count.")
    if len(value) > MAX_TRANSFORMATION_STEPS:
        raise TransformationError(
            f"Applied-step metadata may contain at most {MAX_TRANSFORMATION_STEPS} items."
        )

    normalized: list[dict[str, str]] = []
    for index in range(step_count):
        item = value[index] if index < len(value) else {}
        if not isinstance(item, dict) or set(item) - {"name", "description"}:
            raise TransformationError(
                f"Applied-step metadata {index + 1} must contain only name and description."
            )
        name = item.get("name", "")
        description = item.get("description", "")
        if (
            not isinstance(name, str)
            or len(name) > 120
            or any(ord(char) < 32 for char in name)
        ):
            raise TransformationError(
                f"The name for applied step {index + 1} must be at most 120 characters and contain no control characters."
            )
        if (
            not isinstance(description, str)
            or len(description) > 4000
            or "\x00" in description
        ):
            raise TransformationError(
                f"The description for applied step {index + 1} must be at most 4,000 characters and contain no null characters."
            )
        clean: dict[str, str] = {}
        if name.strip():
            clean["name"] = name.strip()
        if description.strip():
            clean["description"] = description.strip()
        normalized.append(clean)
    return normalized


class CalculatedInputTypeNotice(str):
    """CALC2: the warning that a calculated table's saved column type was replaced by its input's type."""


def calculated_table_steps(candidate: Any, steps: Any) -> tuple[Any, CalculatedInputTypeNotice | None]:
    """CALC2: the steps to run on the result of a calculated table, and the warning when they differ.

    A calculated table saves a Changed Type step for its column when it is created. When the input column later
    has another type, that step can turn every value into an error, which the model loads as blank. Only then
    (every non-blank value would fail and the input's type differs) the input's type is used for the leading step.
    The saved steps are not changed. A conversion that fails on some values only is left as it is."""
    info = getattr(candidate, "calculated_input", None)
    if info is None or not steps:
        return steps, None
    table, column, input_name, input_type = info
    first = steps[0]
    if first.get("op") != "convert_type" or first.get("column") != column:
        return steps, None
    saved_type = canonical_column_type(first["type"])
    current_type = canonical_column_type(input_type)
    if saved_type == current_type:
        return steps, None
    values = [row.get(column) for row in candidate.rows]
    converted = [{column: value} for value in values]
    _convert_column(converted, column, saved_type)
    outcomes = [
        is_cell_error(result[column])
        for value, result in zip(values, converted)
        if value not in (None, "") and result[column] is not None
    ]
    if not outcomes or not all(outcomes):
        return steps, None
    notice = CalculatedInputTypeNotice(
        f"Calculated table {table!r}: column {column!r} was saved as {saved_type.replace('_', ' ')}, but every value "
        f"from {input_name!r} fails that conversion. The input's type, {current_type.replace('_', ' ')}, is used."
    )
    return [{**first, "type": current_type}, *steps[1:]], notice


# OI-488: the row limit of the table being transformed: a query result (Append, Merge, a reference of one, kind
# ``query``) may be longer than an imported file. Set once at the entry, as ``date_rules`` does.
_ROW_LIMIT: ContextVar[int | None] = ContextVar("row_limit", default=None)


def max_row_count() -> int:
    """OI-645: the largest count, first row or offset of a row step. Inside ``apply_transformations`` it is the row
    limit of the table (an import keeps the import limit); with no table (a dialog, a script, a saved project) it is
    the row limit of a query result. Read when asked: the store diff tool raises the import limit."""
    return _ROW_LIMIT.get() or max(MAX_QUERY_ROWS, MAX_DATA_ROWS)


def row_limit_of(candidate: Any) -> int:
    """OI-726: the row limit of the steps of ``candidate``, by table kind: a query result, else an import."""
    return max(MAX_QUERY_ROWS, MAX_DATA_ROWS) if getattr(candidate, "kind", None) == "query" else MAX_DATA_ROWS


def _row_limit() -> int:
    return _ROW_LIMIT.get() or MAX_DATA_ROWS  # the import limit is read now: the store diff tool raises it


@contextlib.contextmanager
def gc_paused() -> Iterator[None]:
    """OI-728, OI-657: no cycle collection inside one user action. A large table allocates millions of cells and each
    collection walks all of them again; no result depends on it, and the collector is on again when the action ends."""
    was_enabled = gc.isenabled()
    gc.disable()
    try:
        yield
    finally:
        if was_enabled:
            gc.enable()


def apply_transformations(
    candidate: ImportCandidate,
    steps: Any,
    *,
    parameters: dict[str, Any] | None = None,
    initial_types: dict[str, str] | None = None,
) -> ImportCandidate:
    """``_apply_transformations`` under the import rules of ``candidate`` (UX4.1): a Promoted Headers step names a
    repeated header ``Name_1`` for a table imported under rules 2 and ``Name.1`` for any older table."""
    token = _IMPORT_RULES.set(int(getattr(candidate, "import_rules", 1) or 1))
    limit = _ROW_LIMIT.set(row_limit_of(candidate))
    try:
        with date_rules(getattr(candidate, "options", None) or {}):
            result = _apply_transformations(
                candidate, steps, parameters=parameters, initial_types=initial_types
            )
            if (getattr(candidate, "options", None) or {}).get("power_bi_ux28") and isinstance(result, ImportCandidate):
                _note_logical_columns(candidate, steps, initial_types, result)
    finally:
        _IMPORT_RULES.reset(token)
        _ROW_LIMIT.reset(limit)
    if isinstance(result, ImportCandidate):
        result.import_rules = candidate.import_rules  # the table keeps the rules it was imported under
    return result


def _spelled_logical(rows: list[dict[str, Any]], columns: list[str]) -> list[dict[str, Any]]:
    """OI-729, OI-625: ``rows`` with the true/false text of ``columns`` in one spelling, TRUE or FALSE. A row that
    changes is a new one; the given rows are not touched."""
    out = []
    for row in rows:
        new = {name: row[name].upper() for name in columns
               if isinstance(row.get(name), str) and row[name].casefold() in {"true", "false"}
               and row[name] != row[name].upper()}
        out.append(lineaged_row({**row, **new}, row) if new else row)
    return out


def _note_logical_columns(
    candidate: ImportCandidate, steps: Any, initial_types: dict[str, str] | None, result: ImportCandidate,
) -> None:
    """OI-729, OI-625: name the true/false columns of a new import's table as ``result.logical_columns``, for the model
    copy to spell. The cells stay as written."""
    def logical_text(name: str) -> bool:  # cheap test first: most tables need no types at all
        first = next((row[name] for row in result.rows if row.get(name) not in (None, "")), None)
        return isinstance(first, str) and first.casefold() in {"true", "false"}

    columns = [name for name in result.headers if logical_text(name)]
    if not columns:
        return
    try:
        types = column_types_after_steps(
            candidate.headers, steps, output_headers=result.headers,
            initial_types=initial_types or source_column_types(candidate), source_candidate=candidate,
            unpivot_sources=getattr(result, "unpivot_sources", None))
    except TransformationError:  # direct callers without types: the steps ran, so nothing is refused here
        return
    result.logical_columns = [name for name in columns if types.get(name) == "boolean"]


# UX25.B6 OI-644: cell types that cannot change, so a row holding only these needs no deepcopy.
_IMMUTABLE_CELLS = frozenset({str, int, float, bool, type(None), Decimal, date, datetime, time, timedelta})


def copy_rows(rows: list[dict[str, Any]], memo: dict[int, Any] | None = None) -> list[dict[str, Any]]:
    """``deepcopy(rows, memo)``, but quick for rows of immutable cells; any other row is still deep-copied."""
    memo = {} if memo is None else memo
    if type(rows) is not list:
        return deepcopy(rows, memo)
    out: list[dict[str, Any]] = []
    immutable = _IMMUTABLE_CELLS.issuperset
    for row in rows:
        new = memo.get(id(row))
        if new is None:
            kind = type(row)
            if (kind is LineagedRow or kind is dict) and immutable(map(type, row.values())):
                new = dict(row) if kind is dict else LineagedRow(
                    row, source_rows=row.source_rows, source_rows_truncated=row.source_rows_truncated)
                memo[id(row)] = new
            else:
                new = deepcopy(row, memo)
        out.append(new)
    return out


def _apply_transformations(
    candidate: ImportCandidate,
    steps: Any,
    *,
    parameters: dict[str, Any] | None = None,
    initial_types: dict[str, str] | None = None,
) -> ImportCandidate:
    """Return a transformed copy of ``candidate`` after replaying ``steps``.

    ``initial_types`` are the column types of ``candidate`` (the model types of the source). They reach custom
    columns: an M formula sees each cell as a value of its column's type, as after Power BI's Changed Type step.
    When omitted they are inferred from the candidate's own cells, which is how a file import is typed."""
    validated_steps = validate_steps(
        steps, allow_unused_sparse_boundary_helper=True
    )
    validated_steps, input_type_notice = calculated_table_steps(candidate, validated_steps)
    parameter_values = parameters if parameters is not None else {}
    from analytics_studio.query_functions import (
        QueryFunctionError,
        compile_query_functions,
    )
    try:
        compiled_query_functions = compile_query_functions(
            getattr(parameter_values, "query_functions", [])
        )
    except QueryFunctionError as exc:
        raise TransformationError(f"Power Query functions: {exc}") from exc
    resolved_steps: list[dict[str, Any]] = []
    for step in validated_steps:
        resolved = dict(step)
        if step["op"] == "filter_rows" and "parameter" in step:
            name = step["parameter"]
            if name not in parameter_values:
                raise TransformationError(
                    f"Power Query parameter {name!r} has no current value."
                )
            resolved.pop("parameter")
            resolved["value"] = _parameter_filter_text(parameter_values[name])
        elif step["op"] == "filter_rows_advanced":
            clauses = []
            for clause in step["clauses"]:
                resolved_clause = dict(clause)
                if "parameter" in clause:
                    name = clause["parameter"]
                    if name not in parameter_values:
                        raise TransformationError(
                            f"Power Query parameter {name!r} has no current value."
                        )
                    resolved_clause.pop("parameter")
                    resolved_clause["value"] = _parameter_filter_text(parameter_values[name])
                clauses.append(resolved_clause)
            resolved["clauses"] = clauses
        resolved_steps.append(resolved)
    validated_steps = validate_steps(
        resolved_steps, allow_unused_sparse_boundary_helper=True
    )
    _validate_candidate(candidate)

    result = ImportCandidate(
        kind=candidate.kind,
        headers=list(candidate.headers),
        rows=copy_rows(candidate.rows),
        options=deepcopy(candidate.options),
        notices=deepcopy(candidate.notices),
        source_id=candidate.source_id,
    )
    source_types: dict[str, str] | None = None
    unpivot_sources: list[list[str]] = []  # the columns each unpivot read, in step order (UX23.B1 OI-518)

    def column_types_before(step_index: int) -> dict[str, str]:
        """The column types in effect just before step ``step_index`` (the source types followed through the steps)."""
        nonlocal source_types
        if source_types is None:
            source_types = (
                dict(initial_types) if initial_types is not None
                else source_column_types(candidate)
            )
        return column_types_after_steps(
            candidate.headers, validated_steps[:step_index], initial_types=source_types,
            unpivot_sources=unpivot_sources,
        )

    typed_import = bool(candidate.options.get("power_bi_typed"))  # UX25.B1: set by a new import only
    for step_index, step in enumerate(validated_steps):
        op = step["op"]
        if op == "m_sparse_boundary_helper":
            continue
        mode = "power_bi" if typed_import or step.get("cells") in ("power_bi", "pbi_text", "pbi_decimal") else step.get("cells")
        loaded_rows = result.rows
        loaded_of: dict[int, dict[str, Any]] = {}  # id of a read copy -> its loaded row
        if mode == "power_bi" and op in _COMPARE_STEPS:
            result.rows = [dict(row) for row in loaded_rows]
            loaded_of = {id(copy): row for copy, row in zip(result.rows, loaded_rows)}
        if mode:
            _read_imported_cells(
                result.headers, result.rows, step, mode, lambda: column_types_before(step_index))
        if mode == "power_bi" and op in {"filter_rows", "filter_rows_advanced"}:
            types_now = column_types_before(step_index)
            if op == "filter_rows":
                step = _date_filter_value(step, types_now)
            else:
                step = {**step, "clauses": [_date_filter_value(clause, types_now) for clause in step["clauses"]]}
        if op == "count_rows":
            result = ImportCandidate(
                kind=result.kind,
                headers=["Count"],
                rows=[{"Count": len(result.rows)}],
                options=deepcopy(result.options),
                notices=deepcopy(result.notices),
                source_id=result.source_id,
            )
            _check_candidate_limits(result.headers, result.rows)
            continue
        if op in {"remove_duplicates", "keep_duplicates"}:
            if op == "remove_duplicates":
                result.rows = _remove_duplicates(
                    result.headers,
                    result.rows,
                    step.get("columns"),
                )
            else:
                result.rows = _keep_duplicates(
                    result.headers, result.rows, step["columns"]
                )
            result.rows = [loaded_of.get(id(row), row) for row in result.rows]
            _check_candidate_limits(result.headers, result.rows)
            continue
        if op in {"promote_headers", "demote_headers", "transpose_table"}:
            if op == "promote_headers":
                if result.options.get("power_bi_cells") and result.kind == "csv" and result.rows:
                    _name_time_headers(result.rows[0], column_types_before(step_index))
                result = _promote_headers(
                    result, step.get("promote_all_scalars", True), step.get("keep_spaces", False)
                )
            elif op == "demote_headers":
                if result.options.get("power_bi_cells"):
                    _mark_non_text_cells(result, column_types_before(step_index))
                result = _demote_headers(result)
            else:
                result = _transpose_table(result)
            _check_candidate_limits(result.headers, result.rows)
            continue
        if op == "reverse_rows":
            result.rows = list(reversed(result.rows))  # Table.ReverseRows
            continue
        if op == "date_clock_filter":
            result = _date_clock_filter(result, step, column_types_before(step_index))
            _check_candidate_limits(result.headers, result.rows)
            continue
        if op == "column_statistic":
            result = _column_statistic(result, step, column_types_before(step_index))
            _check_candidate_limits(result.headers, result.rows)
            continue
        if op == "remove_blank_rows":
            # Keep whitespace-only text because Power Query's blank-row operation
            # removes null and empty-text cells without trimming text.
            result.rows = [
                loaded_of.get(id(row), row) for row in result.rows
                if any(row[header] is not None and row[header] != "" for header in result.headers)
            ]
            _check_candidate_limits(result.headers, result.rows)
            continue
        if op == "remove_rows_with_errors":
            columns = step.get("columns", result.headers)
            missing = next((column for column in columns if column not in result.headers), None)
            if missing is not None:
                raise TransformationError(
                    f"Error-check column {missing!r} does not exist."
                )
            result.rows = [
                row for row in result.rows
                if not any(is_cell_error(row[column]) for column in columns)
            ]
            _check_candidate_limits(result.headers, result.rows)
            continue
        if op == "keep_rows_with_errors":
            columns = step.get("columns", result.headers)
            missing = next((column for column in columns if column not in result.headers), None)
            if missing is not None:
                raise TransformationError(
                    f"Error-check column {missing!r} does not exist."
                )
            result.rows = [
                row for row in result.rows
                if any(is_cell_error(row[column]) for column in columns)
            ]
            _check_candidate_limits(result.headers, result.rows)
            continue
        if op == "replace_error_values":
            replacements = step["replacements"]
            for col, _val in replacements:
                if col not in result.headers:
                    raise TransformationError(
                        f"Error replacement column {col!r} does not exist."
                    )
            result.rows = loaded_rows  # reading makes no error cell
            for row in result.rows:
                for col, val in replacements:
                    if is_cell_error(row[col]):
                        row[col] = val
            _check_candidate_limits(result.headers, result.rows)
            continue
        if op == "remove_top_rows":
            result.rows = result.rows[step["count"]:]
            _check_candidate_limits(result.headers, result.rows)
            continue
        if op == "remove_bottom_rows":
            keep_count = max(0, len(result.rows) - step["count"])
            result.rows = result.rows[:keep_count]
            _check_candidate_limits(result.headers, result.rows)
            continue
        if op in {"remove_sparse_top_rows", "remove_sparse_bottom_rows"}:
            if op == "remove_sparse_top_rows":
                first = 0
                while first < len(result.rows) and _is_sparse_boundary_row(
                    result.rows[first], result.headers
                ):
                    first += 1
                result.rows = result.rows[first:]
            else:
                end = len(result.rows)
                while end and _is_sparse_boundary_row(
                    result.rows[end - 1], result.headers
                ):
                    end -= 1
                result.rows = result.rows[:end]
            _check_candidate_limits(result.headers, result.rows)
            continue
        if op == "keep_top_rows":
            result.rows = result.rows[:step["count"]]
            _check_candidate_limits(result.headers, result.rows)
            continue
        if op == "keep_bottom_rows":
            count = step["count"]
            result.rows = result.rows[-count:] if count else []
            _check_candidate_limits(result.headers, result.rows)
            continue
        if op == "keep_range_rows":
            start = step["first_row"] - 1
            result.rows = result.rows[start:start + step["count"]]
            _check_candidate_limits(result.headers, result.rows)
            continue
        if op == "remove_alternate_rows":
            source_rows = result.rows
            position = step["first_row_to_remove"] - 1
            remove_count = step["remove_count"]
            keep_count = step["keep_count"]
            retained_rows = source_rows[:position]
            while position < len(source_rows):
                position += remove_count
                if position >= len(source_rows):
                    break
                retained_rows.extend(source_rows[position:position + keep_count])
                position += keep_count
            result.rows = retained_rows
            _check_candidate_limits(result.headers, result.rows)
            continue
        if op == "add_index_column":
            result = _add_index_column(
                result, step["new_name"], step["start"], step["increment"]
            )
            _check_candidate_limits(result.headers, result.rows)
            continue
        if op == "keep_columns":
            result = _keep_columns(result, step["columns"])
            _check_candidate_limits(result.headers, result.rows)
            continue
        if op == "reorder_columns":
            result = _reorder_columns(result, step["columns"])
            _check_candidate_limits(result.headers, result.rows)
            continue
        if op in {"fill_down", "fill_up"}:
            # OI-036: a blank cell of a number, date or logical column is null in Power BI, so Fill fills it; a blank
            # text cell stays. A new CSV import only (the option marks it), so a saved project fills as before.
            blank_is_null: set[str] = set()
            if result.options.get("power_bi_cells") and result.kind == "csv":
                types_now = column_types_before(step_index)
                blank_is_null = {c for c in step["columns"] if types_now.get(c) not in {None, "text", "any"}}
            read_rows, result.rows = result.rows, loaded_rows
            result = _fill_values(
                result, step["columns"], fill_down=op == "fill_down", blank_is_null=blank_is_null,
                read_rows=read_rows,
            )
            _check_candidate_limits(result.headers, result.rows)
            continue
        if op == "duplicate_column":
            result = _duplicate_column(result, step["column"], step["new_name"])
            _check_candidate_limits(result.headers, result.rows)
            continue
        if op in {"expand_record_column", "expand_table_column", "expand_list_to_rows", "extract_list_values"}:
            result = _expand_nested_column(result, step)
            _check_candidate_limits(result.headers, result.rows)
            continue
        if op == "merge_columns":
            result = _merge_columns(
                result,
                step["columns"],
                step["separator"],
                step["new_name"],
                # a column with no type: its number cells are not text to the combiner (oi317_split)
                {c for c in step["columns"] if column_types_before(step_index).get(c) in {None, "any"}}
                # new imports only, and only while the headers are still demoted (a later Promote has no saved answer)
                if result.options.get("power_bi_merge")
                and next((s["op"] for s in reversed(validated_steps[:step_index])
                          if s["op"] in {"demote_headers", "promote_headers"}), None) == "demote_headers" else None,
                power_bi=mode == "power_bi",
            )
            _check_candidate_limits(result.headers, result.rows)
            continue
        if op == "group_by":
            result = _group_by(result, step["columns"], step["aggregations"])
            _check_candidate_limits(result.headers, result.rows)
            continue
        if op in {"unpivot_columns", "unpivot_other_columns"}:
            unpivot_sources.append([
                header for header in result.headers
                if (header in step["columns"]) == (op == "unpivot_columns")
            ])
            result = _unpivot_columns(
                result,
                step["columns"],
                step["attribute_name"],
                step["value_name"],
                unpivot_other=op == "unpivot_other_columns",
            )
            _check_candidate_limits(result.headers, result.rows)
            continue
        if op == "pivot_column":
            result = _pivot_column(
                result,
                step["attribute_column"],
                step["value_column"],
                step["aggregation"],
                value_is_text=column_types_before(step_index).get(step["value_column"]) == "text",
            )
            _check_candidate_limits(result.headers, result.rows)
            continue
        if op == "table_pass_through":
            continue
        if op == "m_script":
            from analytics_studio.m_script_step import run_m_script  # local: m_script_step reads this module's helpers

            result = run_m_script(
                result, step["script"], step["source_binding"], column_types_before(step_index)
            )
            _check_candidate_limits(result.headers, result.rows)
            continue
        if op == "add_custom_column" and step.get("command") in _RIBBON_TRIG:
            from analytics_studio import pq_column_commands as pcc

            key = step["command"]
            types_now = column_types_before(step_index)
            source = next((h for h in result.headers
                           if step["expression"] == pcc.expression(key, pcc.column_reference(h), [])), None)
            values = None if source is None else _ribbon_trig_column(result, key, source, types_now)
            if values is not None:
                # the column is added by the usual path (name and limit checks), then holds the command's numbers
                result = _add_custom_column(
                    result, step["name"], "null", parameter_values,  # "null": a NaN source cell cannot be copied
                    output_type="decimal_number", column_types=types_now,
                )
                for row, value in zip(result.rows, values):
                    row[step["name"]] = value
                _check_candidate_limits(result.headers, result.rows)
                continue
        if op == "add_custom_column" and step.get("command") in _NONFINITE_COMMANDS:
            from analytics_studio import pq_column_commands as pcc

            key = step["command"]
            written = {pcc.expression(key, pcc.column_reference(h), []) for h in result.headers}
            token = m_custom_column.KEEP_NONFINITE.set(step["expression"] in written)
            try:
                result = _add_custom_column(
                    result, step["name"], step["expression"], parameter_values,
                    output_type=step.get("output_type", "text"), column_types=column_types_before(step_index),
                )
            finally:
                m_custom_column.KEEP_NONFINITE.reset(token)
            _check_candidate_limits(result.headers, result.rows)
            continue
        if op == "add_custom_column":
            result = _add_custom_column(
                result,
                step["name"],
                step["expression"],
                parameter_values,
                output_type=step.get("output_type", "text"),
                query_functions=compiled_query_functions,
                column_types=column_types_before(step_index),
            )
            _check_candidate_limits(result.headers, result.rows)
            continue
        if op == "transform_column_function":
            result = _transform_column_function(
                result, step, parameter_values, column_types_before(step_index),
            )
            _check_candidate_limits(result.headers, result.rows)
            continue
        if op == "conditional_column":
            result = _add_conditional_column(
                result,
                step["name"],
                step["clauses"],
                step["else_value"],
                step["else_kind"],
            )
            _check_candidate_limits(result.headers, result.rows)
            continue
        if op == "sort_rows_by_columns":
            result.rows = _sort_rows_by_columns(
                result.rows, result.headers, step["sorts"], column_types_before(step_index)
            )
            result.rows = [loaded_of.get(id(row), row) for row in result.rows]
            _check_candidate_limits(result.headers, result.rows)
            continue
        if op == "filter_rows_advanced":
            result.rows = _filter_rows_advanced(
                result.rows, result.headers, step["clauses"], power_bi=mode == "power_bi",
                column_types=column_types_before(step_index) if mode == "power_bi" and any(
                    clause["operator"] in _NUMERIC_FILTER_OPERATORS for clause in step["clauses"]) else None)
            result.rows = [loaded_of.get(id(row), row) for row in result.rows]
            _check_candidate_limits(result.headers, result.rows)
            continue

        if op == "transform_column_types":
            for type_column, type_name in step["columns"]:
                if type_column not in result.headers:
                    # UX16.3 OI-308: Power BI's text for a Changed Type that names a column the table no longer has
                    raise TransformationError(f"The column '{type_column}' of the table wasn't found.")
                _column_index(result.headers, type_column)
                # UX2.4: a Changed Type that Load generated (``retag``) only labels the column types; the cells stay
                # as the import parsed them, as before the import steps were stored.
                if step.get("retag") is not True:
                    if mode == "power_bi":
                        _values_before_change_type(
                            result.rows, type_column, type_name, step.get("cells") in ("pbi_text", "pbi_decimal"),
                            _new_text_mark(step), _new_text_mark(step) and keeps_file_text(
                                candidate.kind, candidate.headers, validated_steps[:step_index], type_column))
                    _convert_column(result.rows, type_column, type_name)
                    if step.get("cells") == "pbi_decimal" and canonical_column_type(type_name) == "decimal_number":
                        for row in result.rows:  # OI-785
                            row[type_column] = _plain_decimal(row[type_column])
            _check_candidate_limits(result.headers, result.rows)
            continue

        column = step["column"]
        column_index = _column_index(result.headers, column)

        if op in _TEXT_ONLY_OPS and result.options.get("power_bi_cells"):
            # OI-317: the non-text cells become Error cells here; the text functions below skip those.
            _refuse_non_text_cells(
                result, column, column_types_before(step_index).get(column, "text"), power_bi=typed_import)

        if op == "rename_column":
            new_name = step["new_name"].strip()
            if new_name in result.headers and new_name != column:
                raise TransformationError(f"Column {new_name!r} already exists.")
            result.headers[column_index] = new_name
            for row in result.rows:
                rebuilt = {}
                for header in result.headers:
                    key = column if header == new_name and header != column else header
                    if key not in row:
                        key = column if header == new_name else header
                    rebuilt[header] = row[key]
                row.clear()
                row.update(rebuilt)
        elif op == "remove_column":
            if len(result.headers) == 1:
                raise TransformationError("Cannot remove the last column from a table.")
            result.headers.pop(column_index)
            for row in result.rows:
                del row[column]
        elif op == "filter_rows":
            result.rows = _filter_rows(
                result.rows, column, step["operator"], step["value"], power_bi=mode == "power_bi",
                column_type=column_types_before(step_index).get(column)
                if mode == "power_bi" and step["operator"] in _NUMERIC_FILTER_OPERATORS else None)
            result.rows = [loaded_of.get(id(row), row) for row in result.rows]
        elif op == "sort_rows":
            result.rows = _sort_rows(
                result.rows,
                column,
                step["direction"],
                case_sensitive=True,
                empties_first_ascending=True,
                as_text=column_types_before(step_index).get(column) == "text",
            )
            result.rows = [loaded_of.get(id(row), row) for row in result.rows]
        elif op == "convert_type":
            target = canonical_column_type(step["type"])
            # UX24.B2 OI-604: a true/false cell is 1/0 as a number (saved Power BI answers
            # tests/pq_change_type_answers.json c0603, c0621). Only the step itself: the shared converter keeps
            # refusing it, which the out-of-date calculated-table guard (CALC2) relies on.
            if target in {"whole_number", "decimal_number"}:
                for row in result.rows:
                    if isinstance(row[column], bool):
                        row[column] = int(row[column]) if target == "whole_number" else Decimal(int(row[column]))
            if mode == "power_bi":
                _values_before_change_type(
                    result.rows, column, step["type"], step.get("cells") in ("pbi_text", "pbi_decimal"),
                    _new_text_mark(step), _new_text_mark(step) and keeps_file_text(
                        candidate.kind, candidate.headers, validated_steps[:step_index], column))
            _convert_column(result.rows, column, step["type"])
            if step.get("cells") == "pbi_decimal" and target == "decimal_number":  # OI-785: new steps only
                for row in result.rows:
                    row[column] = _plain_decimal(row[column])
        elif op == "convert_type_using_locale":
            if mode == "power_bi" and canonical_column_type(step["type"]) != "text":  # text: the culture's own form
                _values_before_change_type(result.rows, column, step["type"])
            _convert_column_using_locale(
                result.rows, column, step["type"], step["culture"]
            )
        elif op == "replace_value":
            old_value = step["value"]
            replacement = step["replacement"]
            replacer = step.get("replacer", "value")
            if mode == "power_bi" and replacer == "value" and isinstance(old_value, str):
                # UX25.B1: the step's own text (the dialog writes the cell's spelling) is read as the cells were
                source = column_types_before(step_index).get(column, "text")
                if source not in {"text", "any"}:
                    old_value = _read_cell(old_value, source, 1, column)
            if replacer == "text":
                if not isinstance(old_value, str):
                    raise TransformationError("ReplaceText requires a text search value.")
                replacement_str = "" if replacement is None else str(replacement)
                for row, read_row in zip(loaded_rows, result.rows):
                    cell = read_row[column]
                    if is_cell_error(cell) or cell is None:
                        continue
                    if not isinstance(cell, str):
                        raise TransformationError(
                            f"Column {column!r} contains non-text values and cannot use text replacement."
                        )
                    row[column] = cell.replace(old_value, replacement_str)
            else:
                # OI-009: typed text against a number in an Any custom column would change nothing and say nothing
                # Only a number marked by a mixed Custom Column, also when a query inherits it. An append of
                # any with text is typed text and still holds the numbers: refused there if nothing else would change
                kind = column_types_before(step_index).get(column) if isinstance(old_value, str) else None
                mixed = kind == "any" or (kind == "text" and not any(
                    _replace_cell_matches_value(row[column], old_value)
                    for row in result.rows if not is_cell_error(row[column])
                ))
                for row, read_row in zip(loaded_rows, result.rows):
                    cell = read_row[column]
                    if is_cell_error(cell):
                        continue
                    if mixed and isinstance(cell, MixedNumber) and _text_is_number(old_value, cell):
                        raise TransformationError(
                            f"Column {column!r} holds numbers and text. Replacing the number {old_value} in it is not "
                            "available yet; use Change Type to Text first."
                        )
                    if _replace_cell_matches_value(cell, old_value):
                        row[column] = replacement
            result.rows = loaded_rows
        elif op == "extract_text_by_delimiter":
            _extract_text_by_delimiter(
                result,
                column,
                step["side"],
                step["delimiter"],
                step["occurrence"],
            )
        elif op == "extract_text_between_delimiters":
            _extract_text_between_delimiters(
                result,
                column,
                step["start_delimiter"],
                step["end_delimiter"],
                step["start_occurrence"],
                step["end_occurrence"],
            )
        elif op == "split_column":
            _split_column(
                result, column, step["delimiter"],
                from_end=bool(step.get("from_end")),
                missing_part=step.get("missing_part"),
            )
        elif op == "split_column_by_each_delimiter":
            _split_column_by_each_delimiter(
                result, column, step["delimiter"], missing_part=step.get("missing_part"),
            )
        elif op == "split_column_by_positions":
            _split_column_by_positions(result, column, step["positions"])
        elif op == "split_column_by_characters":
            _split_column_by_characters(result, column, step["mode"], step["count"])
        elif op == "split_column_to_rows":
            _split_column_to_rows(result, column, step["delimiter"])
        elif op == "trim_text":
            for row in result.rows:
                value = row[column]
                if value is not None and not is_cell_error(value):
                    row[column] = cell_to_text(value).strip()
        elif op == "clean_text":
            for row in result.rows:
                value = row[column]
                if value is not None and not is_cell_error(value):
                    row[column] = "".join(
                        character for character in cell_to_text(value)
                        if unicodedata.category(character) != "Cc"
                    )
        elif op in {"lowercase_text", "uppercase_text", "proper_case_text", "reverse_text"}:
            operation = {
                "lowercase_text": "Lowercase Text",
                "uppercase_text": "Uppercase Text",
                "proper_case_text": "Capitalize Each Word",
                "reverse_text": "Reverse Text",
            }[op]
            transform_text = {
                "lowercase_text": str.lower,
                "uppercase_text": str.upper,
                "proper_case_text": str.title,
                "reverse_text": lambda value: value[::-1],
            }[op]
            total_output_bytes = 0
            for row in result.rows:
                value = row[column]
                if value is None or is_cell_error(value):
                    continue
                if op == "uppercase_text" and step.get("cells") == "power_bi" and isinstance(value, MixedNumber):
                    row[column] = _not_text_error(value, "text")  # OI-519: Text.Upper refuses a number
                    continue
                converted = transform_text(cell_to_text(value))
                try:
                    total_output_bytes += len(converted.encode("utf-8"))
                except UnicodeEncodeError as exc:
                    raise TransformationError(
                        f"{operation} found a value that cannot be encoded as UTF-8; replace the invalid value first."
                    ) from exc
                if total_output_bytes > MAX_EXPRESSION_OUTPUT_BYTES:
                    raise TransformationError(
                        f"{operation} exceeds the 80 MiB output-column limit."
                    )
                row[column] = converted

        _check_candidate_limits(result.headers, result.rows)
    # Later value transforms can invalidate an earlier conversion. Check the
    # final values too so the persisted model type always describes its cells.
    # A script step reads its input as the source types (see column_types_after_steps); other sequences are as before.
    final_initial_types = None
    if any(step["op"] == "m_script" for step in validated_steps):
        final_initial_types = (
            dict(initial_types) if initial_types is not None
            else source_column_types(candidate)
        )
    # UX2.4b: a Load-generated Changed Type (``retag``) only labels the column types; the final type pass ignores it, so the
    # cells stay as the import parsed them (and as the plain parse plus the same later steps gives them, renames included).
    final_steps = [
        step for step in validated_steps
        if not (step["op"] == "transform_column_types" and step.get("retag") is True)
    ]
    # A script step reads the column types its earlier steps give, a Load-generated Changed Type included.
    for column, target_type in column_types_after_steps(
        candidate.headers, validated_steps if final_initial_types is not None else final_steps,
        output_headers=result.headers, initial_types=final_initial_types, unpivot_sources=unpivot_sources,
    ).items():
        if target_type != "text":
            _convert_column(result.rows, column, target_type)
    if input_type_notice is not None:
        result.notices.append(input_type_notice)
    # UX23.B1 OI-518: the model's type callers pass these to column_types_after_steps, which cannot read the data itself.
    result.unpivot_sources = unpivot_sources
    return result


class MixedAnyType(str):
    """UX28.B2 OI-732: the type "any" of a Custom Column declared "any" (it can hold numbers and text). The text commands
    run on it (a non-text cell is an error cell); on any other "any" column they are refused as before."""


def canonical_column_type(type_name: str) -> str:
    """Return the current model type name for a supported conversion type."""
    return "decimal_number" if type_name == "number" else type_name


_IDENTIFIER_HEADER_WORDS = {
    "account", "code", "customer", "id", "key", "mobile", "no", "phone",
    "postal", "ref", "reference", "serial", "trn", "voucher", "zip",
}
_IDENTIFIER_HEADER_SUFFIXES = ("id", "key", "code", "ref", "reference", "number")
_LONG_INTEGER_TEXT = re.compile(r"^[+-]?\d{16,}$")
_LEADING_ZERO_INTEGER = re.compile(r"^[+-]?0\d+$")
_WHOLE_NUMBER_TEXT = re.compile(r"^[+-]?\d+$")


def script_step_input(
    candidate: ImportCandidate,
    steps: Any,
    index: int,
    parameters: dict[str, Any] | None,
    initial_types: dict[str, str] | None,
) -> tuple[ImportCandidate, dict[str, str]]:
    """The table and column types step ``index`` receives: the steps before it, run as ``apply_transformations`` runs them.

    The types follow ``column_types_before`` inside ``apply_transformations``, including the inference from the cells
    when ``initial_types`` is None. Used by the Applied Steps preview of one script binding.
    """
    before = list(steps[:index])
    table = apply_transformations(
        candidate, before, parameters=parameters, initial_types=initial_types
    )
    source_types = (
        dict(initial_types) if initial_types is not None
        else source_column_types(candidate)
    )
    types = column_types_after_steps(
        candidate.headers,
        validate_steps(before, allow_unused_sparse_boundary_helper=True),
        initial_types=source_types,
    )
    return table, types


def source_column_types(candidate: Any) -> dict[str, str]:
    """The column types of a raw source candidate: its own types when it has them, else the guessed types.

    A candidate with ``column_types`` (an M query's engine types) is never guessed from its values: Power BI keeps
    text as text until a Changed Type step.
    """
    column_types = getattr(candidate, "column_types", None)
    if column_types is not None:
        return dict(column_types)
    with date_rules(getattr(candidate, "options", None) or {}):  # OI-568: open and Refresh type as the import did
        return infer_column_types(
            candidate.headers, candidate.rows, import_rules=int(getattr(candidate, "import_rules", 1) or 1)
        )


def infer_column_types(
    headers: list[str],
    rows: list[dict[str, Any]],
    *,
    sample_size: int = 200,
    import_rules: int = 1,
) -> dict[str, str]:
    """Infer conservative model types from a bounded sample of imported text.

    The first ``sample_size`` rows choose a candidate type. The complete column
    must also convert cleanly before the type is applied, and identifier-like
    fields stay text to preserve leading zeroes and large numeric keys.

    ``import_rules`` is the import-rules version of the table being typed (UX4.1). Rules 1 (a table imported before
    UX4, and every table that has no ``import_rules`` key) is today's behaviour forever, so a saved project keeps its
    column types. Rules 2 (a table imported by this build) also reads en-US grouped numbers ("1,234.50", Power
    Query: tests/pq_audit1_answers.json key 275) as numbers and types a column with no value ``any`` (Power Query,
    from docs, not measured).
    """
    if not isinstance(sample_size, int) or isinstance(sample_size, bool) or sample_size < 1:
        raise ValueError("A type-detection sample must contain at least one row.")
    inferred = {header: "text" for header in headers}
    sample = rows[:sample_size]
    for header in headers:
        column = [row.get(header, "") for row in rows]  # UX25.B6: read once
        if any(map(is_nested_cell, column)):
            inferred[header] = "any"  # UX6.3: a column of Record / List / Table cells (Power Query: type any, from docs)
            continue
        sample_cells = [
            value for value in column[:sample_size]
            if value not in (None, "") and not is_cell_error(value)
        ]
        if not sample_cells:
            if import_rules >= 2 and not any(value not in (None, "") for value in column):
                inferred[header] = "any"  # rules 2: a column of only nulls (from docs, not measured)
            continue
        all_cells = [value for value in column if value not in (None, "") and not is_cell_error(value)]

        native_type = _infer_native_type(sample_cells)
        if native_type is not None and _infer_native_type(all_cells) == native_type:
            # Preserve explicitly typed source columns, including numeric IDs.
            # Text identifiers still use the conservative header/leading-zero
            # checks below because their original type carries no type signal.
            inferred[header] = native_type
            continue
        if _is_identifier_column(header, []):  # the name alone decides: no cell is turned into text
            continue
        # UX28.B2 OI-728: equal text is looked at once (every test below on ``all_values`` is "all" or "any").
        distinct = dict.fromkeys(all_cells) if all(type(value) is str for value in all_cells) else all_cells
        all_values = [cell_to_text(value).strip() for value in distinct]
        if _is_identifier_column(header, all_values):
            continue
        sample_values = [cell_to_text(value).strip() for value in all_cells[:len(sample_cells)]]  # the sample's cells

        lowered = {value.casefold() for value in sample_values}
        if lowered <= {"true", "false"}:
            candidate_type = "boolean"
        else:
            candidate_type = _infer_iso_temporal_type(sample_values)
            if candidate_type == "date" and _infer_iso_temporal_type(all_values) == "datetime":
                candidate_type = "datetime"
            if candidate_type is None:
                grouped = import_rules >= 2
                numeric_values = [_parse_number_for_inference(value, grouped=grouped) for value in sample_values]
                if all(value is not None for value in numeric_values):
                    whole_numbers = all(
                        value == value.to_integral_value()
                        and _WHOLE_NUMBER_TEXT.fullmatch(_inference_text(source, grouped)) is not None
                        for value, source in zip(numeric_values, sample_values)
                    )
                    all_numeric_values = [_parse_number_for_inference(value, grouped=grouped) for value in all_values]
                    if not all(value is not None for value in all_numeric_values):
                        candidate_type = None
                    elif whole_numbers and all(
                        value == value.to_integral_value()
                        and _WHOLE_NUMBER_TEXT.fullmatch(_inference_text(source, grouped)) is not None
                        for value, source in zip(all_numeric_values, all_values)
                    ):
                        candidate_type = "whole_number"
                    else:
                        candidate_type = "decimal_number"
        if candidate_type is None:
            continue
        # Only "no errors" is used, so equal text values are tried once.
        if count_conversion_errors(distinct, candidate_type) == 0:
            inferred[header] = candidate_type
    return inferred


def _infer_native_type(values: list[Any]) -> str | None:
    if not values:
        return None
    if all(isinstance(value, bool) for value in values):
        return "boolean"
    if all(isinstance(value, datetime) for value in values):
        return "datetime"
    if all(isinstance(value, date) and not isinstance(value, datetime) for value in values):
        return "date"
    if all(isinstance(value, time) for value in values):
        return "time"
    if all(isinstance(value, int) and not isinstance(value, bool) for value in values):
        return "whole_number"
    if all(
        isinstance(value, (int, float, Decimal)) and not isinstance(value, bool)
        for value in values
    ):
        return "decimal_number"
    return None


def _is_identifier_column(header: str, values: list[str]) -> bool:
    words = re.findall(r"[a-z0-9]+", header.casefold())
    if _IDENTIFIER_HEADER_WORDS.intersection(words):
        return True
    # UX26.B2 OI-671: a new import does not take an ordinary word ("Paid", "Liquid") for an identifier by its ending.
    # The word is the last one of the header, camelCase starting a word; run-together names ("orderid") still count.
    last = re.findall(r"[a-z0-9]+", re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", " ", header).casefold())
    if "".join(words).endswith(_IDENTIFIER_HEADER_SUFFIXES) and not (
            _PLAIN_WORD_IDS.get() and last and (
                last[-1] in _ORDINARY_HEADER_WORDS or (_UX28_WORDS.get() and last[-1] in _UX28_HEADER_WORDS))):
        return True
    return any(
        _LONG_INTEGER_TEXT.fullmatch(value) or _LEADING_ZERO_INTEGER.fullmatch(value)
        for value in values
    )


def _infer_iso_temporal_type(values: list[str]) -> str | None:
    try:
        for value in values:
            date.fromisoformat(value)
        return "date"
    except ValueError:
        pass
    try:
        parsed = [datetime.fromisoformat(value.replace("Z", "+00:00")) for value in values]
        if any("T" in value or " " in value for value in values):
            return "datetime"
        # Keep a consistently date-only ISO column as a date rather than
        # inferring midnight datetimes from Python's permissive parser.
        return "date" if all(value.date().isoformat() == source for value, source in zip(parsed, values)) else "datetime"
    except ValueError:
        pass
    # ``time.fromisoformat`` accepts compact strings such as ``"10"`` as
    # 10:00. Plain digit-only business values are much more often counts or
    # amounts, so require the hour/minute separator before considering a time.
    if any(":" not in value for value in values):
        return None
    try:
        for value in values:
            time.fromisoformat(value)
        return "time"
    except ValueError:
        return None


_GROUPED_NUMBER_TEXT = re.compile(r"([+-]?)([0-9]+(?:,[0-9]+)+)(\.[0-9]+)?")
_THOUSANDS_NUMBER_TEXT = re.compile(r"([+-]?)([0-9]{1,3}(?:,[0-9]{3})+)(\.[0-9]+)?")


def _without_grouping_commas(text: str, *, thousands_only: bool = False) -> str:
    """Text for a number conversion with the commas of the integer part taken out (UX3.2, DT-004).

    Power BI (en-US) reads "1,000", "1,000.50", "12,34", "1,5" and "5,5,5" as numbers and "1.000,50" and "," as errors
    (measured: tests/pq_convert_answers.json). Only commas between digits of the integer part are dropped; every other
    text is returned as it is. ``thousands_only`` (the type guess on Load) takes only the en-US form, groups of three
    ("1,234.50"), so a column of "12,50" stays text and is not read as 1250."""
    stripped = text.strip()
    if "," not in stripped:
        return text
    match = (_THOUSANDS_NUMBER_TEXT if thousands_only else _GROUPED_NUMBER_TEXT).fullmatch(stripped)
    if match is None:
        return text
    return match.group(1) + match.group(2).replace(",", "") + (match.group(3) or "")


def _inference_text(text: str, grouped: bool) -> str:
    """The text a type guess reads: the en-US grouped form without its commas under rules 2, the text itself under rules 1."""
    return _without_grouping_commas(text, thousands_only=True) if grouped else text


def _parse_number_for_inference(value: str, *, grouped: bool = False) -> Decimal | None:
    if _not_a_number_text(value):
        return None
    try:
        number = Decimal(_inference_text(value, grouped))
    except (DecimalException, ValueError):
        return None
    return number if number.is_finite() else None


def column_types_after_steps(
    headers: list[str],
    steps: Any,
    *,
    output_headers: list[str] | None = None,
    initial_types: dict[str, str] | None = None,
    source_candidate: Any = None,
    unpivot_sources: list[list[str]] | None = None,
) -> dict[str, str]:
    """Return the column types produced by a validated transformation sequence.

    ``source_candidate`` is the candidate the steps run on; for a calculated table it can change the leading
    conversion (see calculated_table_steps).

    ``unpivot_sources`` holds, for each unpivot step in order, the names of the columns it read from the data. Without it,
    an Unpivot Other on an unknown number of columns gives a value column of type any."""
    supplied_types = initial_types or {}
    types = {
        header: canonical_column_type(str(supplied_types.get(header, "text")))  # a child query drops MixedAnyType
        for header in headers
    }
    validated_steps = validate_steps(
        steps, allow_unused_sparse_boundary_helper=True
    )
    validated_steps, _notice = calculated_table_steps(source_candidate, validated_steps)
    header_count: int | None = len(headers)
    header_names_known = True
    known_type_columns = set(supplied_types)
    unpivot_count = 0
    for step_index, step in enumerate(validated_steps):
        op = step["op"]
        if op == "convert_type":
            known_type_columns.add(step["column"])
        elif op == "transform_column_types":
            known_type_columns.update(column for column, _type in step["columns"])
        date_filter_columns: list[str] = []
        if op == "filter_rows" and step["operator"] in (
            _DATE_FILTER_OPERATORS | {"is_earliest", "is_latest"}
        ):
            date_filter_columns = [step["column"]]
        elif op == "filter_rows_advanced":
            date_filter_columns = [
                clause["column"] for clause in step["clauses"]
                if clause["operator"] in _DATE_FILTER_OPERATORS
            ]
        for date_column in date_filter_columns:
            if date_column in known_type_columns and types.get(date_column) == "text":
                raise TransformationError(
                    f"Date filter on column {date_column!r} requires a date or datetime column. "
                    "Place it after a type conversion."
                )
        if op in {"promote_headers", "demote_headers", "transpose_table"}:
            # Schema reshaping changes the fields; rebuilt columns default to text.
            types = {}
            header_names_known = False
            if op == "transpose_table":
                header_count = None
        elif op == "count_rows":
            types = {"Count": "whole_number"}
            header_count = 1
            header_names_known = True
        elif op == "column_statistic":
            from analytics_studio import pq_column_commands as pcc

            types = {pcc.STATISTICS[step["function"]].column_name:
                     pcc.statistic_output_type(step["function"], [types.get(step["column"])])}
            header_count = 1
            header_names_known = True
        elif op == "rename_column":
            column_type = types.pop(step["column"], "text")
            types[step["new_name"].strip()] = column_type
        elif op == "remove_column":
            types.pop(step["column"], None)
        elif op == "keep_columns":
            selected = set(step["columns"])
            types = {header: value for header, value in types.items() if header in selected}
        elif op == "reorder_columns":
            known_order = [column for column in step["columns"] if column in types]
            reordered_headers = _reordered_headers(list(types), known_order)
            types = {header: types[header] for header in reordered_headers}
        elif op == "duplicate_column":
            types[step["new_name"]] = types.get(step["column"], "text")
        elif op in {"expand_record_column", "expand_table_column"}:
            # Power Query: the expanded columns are type any until a Changed Type step (from docs, not measured).
            position = list(types).index(step["column"]) if step["column"] in types else len(types)
            items = [(key, value) for key, value in types.items() if key != step["column"]]
            items[position:position] = [(name, "any") for name in step["new_names"]]
            types = dict(items)
        elif op == "expand_list_to_rows":
            types[step["column"]] = "any"
        elif op == "extract_list_values":
            types[step["column"]] = "text"
        elif op == "add_index_column":
            types[step["new_name"]] = "whole_number"
        elif op == "merge_columns":
            selected = set(step["columns"]) & set(types)
            new_types: dict[str, str] = {}
            first_index = (
                min(list(types).index(column) for column in selected)
                if selected else len(types)
            )
            for index, (header, column_type) in enumerate(types.items()):
                if index == first_index:
                    new_types[step["new_name"]] = "text"
                if header not in selected:
                    new_types[header] = column_type
            if not selected:
                new_types[step["new_name"]] = "text"
            types = new_types
        elif op in {"convert_type", "convert_type_using_locale"}:
            types[step["column"]] = canonical_column_type(step["type"])
        elif op == "transform_column_types":
            for type_column, type_name in step["columns"]:
                types[type_column] = canonical_column_type(type_name)
        elif op in {"clean_text", "lowercase_text", "uppercase_text", "proper_case_text", "reverse_text"} and types.get(step["column"], "text") != "text" and not isinstance(
                types.get(step["column"]), MixedAnyType):
            operation = {
                "clean_text": "Clean Text",
                "lowercase_text": "Lowercase Text",
                "uppercase_text": "Uppercase Text",
                "proper_case_text": "Capitalize Each Word",
                "reverse_text": "Reverse Text",
            }[op]
            raise TransformationError(
                f"{operation} requires a text-typed column. Place it before a type conversion."
            )
        elif op == "extract_text_by_delimiter" and types.get(step["column"], "text") != "text":
            raise TransformationError(
                "Extract Text Before/After Delimiter requires a text-typed column. "
                "Place it before a type conversion."
            )
        elif op == "extract_text_between_delimiters" and types.get(step["column"], "text") != "text":
            raise TransformationError(
                "Extract Text Between Delimiters requires a text-typed column. "
                "Place it before a type conversion."
            )
        elif op == "split_column":
            types.pop(step["column"], None)
            types[f"{step['column']}.1"] = "text"
            types[f"{step['column']}.2"] = "text"
        elif op == "split_column_by_each_delimiter":
            types.pop(step["column"], None)
            types[f"{step['column']}.1"] = "text"
            types[f"{step['column']}.2"] = "text"
        elif op == "split_column_by_characters":
            types.pop(step["column"], None)
            types[f"{step['column']}.1"] = "text"
            types[f"{step['column']}.2"] = "text"
        elif op == "split_column_by_positions":
            source_column = step["column"]
            split_types: dict[str, str] = {}
            for header, column_type in types.items():
                if header == source_column:
                    split_types.update({
                        f"{source_column}.{index}": "text"
                        for index in range(1, len(step["positions"]) + 1)
                    })
                else:
                    split_types[header] = column_type
            types = split_types
        elif op == "split_column_to_rows":
            types[step["column"]] = "text"
        elif op == "group_by":
            previous_types = types
            types = {column: previous_types.get(column, "text") for column in step["columns"]}
            for aggregate in step["aggregations"]:
                operation = aggregate["operation"]
                if operation in _GROUP_ROW_OPERATIONS or operation == "count_distinct_values":
                    aggregate_type = "whole_number"
                elif operation in {"sum", "average", "median"}:
                    # Task 216: Power BI's Sum/Average/Median give a Decimal Number column.
                    aggregate_type = "decimal_number"
                else:
                    aggregate_type = previous_types.get(aggregate["column"], "text")
                types[aggregate["new_name"]] = aggregate_type
        elif op in {"unpivot_columns", "unpivot_other_columns"}:
            selected = set(step["columns"])
            if op == "unpivot_columns":
                retained = [header for header in types if header not in selected]
                unpivoted = [header for header in types if header in selected]
            else:
                retained = [header for header in types if header in selected]
                unpivoted = [header for header in types if header not in selected]
            source_names = None
            if unpivot_sources is not None and unpivot_count < len(unpivot_sources):
                source_names = unpivot_sources[unpivot_count]
            unpivot_count += 1
            unpivoted_types = {types[header] for header in unpivoted}
            # UX23.B1 OI-518: the value column takes a type only when every source column is known to have it. A source
            # with no entry (after Promoted Headers, the pass over the final values lists none) is unknown, never skipped.
            # After Transpose, Pivot or a split by each delimiter the column count is unknown: only the names the replay
            # read from the data can show that every source has a type; without them the value column is any.
            if source_names is not None:
                unknown = bool(set(source_names) - set(types))
                unpivoted_types = {types[header] for header in source_names if header in types}
            elif op == "unpivot_columns":
                unknown = bool(selected - set(types))
            else:
                unknown = header_count is None or len(unpivoted) < header_count - len(selected)
            if unknown:
                unpivoted_types.add("any")
            types = {header: types[header] for header in retained}
            types[step["attribute_name"]] = "text"
            types[step["value_name"]] = (
                next(iter(unpivoted_types))
                if len(unpivoted_types) == 1 else "any"
            )
        elif op == "pivot_column":
            attribute_column = step["attribute_column"]
            value_column = step["value_column"]
            types = {
                header: column_type
                for header, column_type in types.items()
                if header not in {attribute_column, value_column}
            }
            if (
                output_headers is not None
                and step["aggregation"] in {"count_all", "count_non_blank"}
            ):
                if header_names_known:
                    # Data-derived category fields are the new names absent
                    # from the retained key-column type map.
                    for header in output_headers:
                        if header not in types:
                            types[header] = "whole_number"
                elif (
                    header_count is not None
                    and all(
                        following["op"] in {
                            "filter_rows", "filter_rows_advanced", "remove_blank_rows",
                            "sort_rows", "sort_rows_by_columns", "keep_top_rows",
                            "keep_bottom_rows", "keep_range_rows", "remove_top_rows",
                            "remove_bottom_rows", "remove_alternate_rows", "convert_type",
                            "transform_column_types", "convert_type_using_locale", "fill_down", "fill_up",
                            "trim_text", "clean_text", "lowercase_text", "uppercase_text",
                            "proper_case_text", "reverse_text", "replace_value", "replace_error_values",
                            "extract_text_by_delimiter", "extract_text_between_delimiters",
                            "split_column_to_rows", "transform_column_function",
                        }
                        for following in validated_steps[step_index + 1:]
                    )
                ):
                    # After header promotion the key names are not known here.
                    # Pivot always appends its data-derived categories after
                    # its retained key columns, so only that output suffix is
                    # safe to type.
                    key_count = max(0, header_count - 2)
                    for header in output_headers[key_count:]:
                        types[header] = "whole_number"
        elif op == "add_custom_column":
            declared = step.get("output_type", "text")
            types[step["name"]] = MixedAnyType(declared) if declared == "any" else declared
        elif op == "transform_column_function":
            from analytics_studio import pq_column_commands as pcc

            reason = pcc.disabled_reason(step["function"], types.get(step["column"], "text"), column_name=step["column"])
            if reason:
                raise TransformationError(reason)
            types[step["column"]] = pcc.resolved_output_type(step["function"], step["args"], types.get(step["column"]))
        elif op == "conditional_column":
            types[step["name"]] = "text"
        elif op == "m_script":
            from analytics_studio.m_script_step import output_types  # local: see apply_transformations

            types = output_types(list(types), types, step["script"], step["source_binding"])
            header_count = None

        # Keep a conservative schema width so a Pivot after Promote Headers can
        # distinguish retained keys from appended data-derived categories.
        if op == "keep_columns":
            header_count = len(step["columns"])
        elif op == "count_rows":
            header_count = 1
        elif op == "remove_column" and header_count is not None:
            header_count = max(0, header_count - 1)
        elif op in {"duplicate_column", "add_index_column", "add_custom_column", "conditional_column"}:
            if header_count is not None:
                header_count += 1
        elif op == "merge_columns" and header_count is not None:
            header_count += 1 - len(step["columns"])
        elif op == "split_column" and header_count is not None:
            header_count += 1
        elif op == "split_column_by_positions" and header_count is not None:
            header_count += len(step["positions"]) - 1
        elif op in {"split_column_by_each_delimiter", "split_column_by_characters"}:
            header_count = None
        elif op in {"expand_record_column", "expand_table_column"} and header_count is not None:
            header_count += len(step["new_names"]) - 1
        elif op == "group_by":
            header_count = len(step["columns"]) + len(step["aggregations"])
        elif op == "unpivot_columns" and header_count is not None:
            header_count += 2 - len(step["columns"])
        elif op == "unpivot_other_columns":
            header_count = len(step["columns"]) + 2
        elif op == "pivot_column":
            header_count = None
    if output_headers is not None:
        return {header: types.get(header, "text") for header in output_headers}
    return types


def _merge_columns(
    candidate: ImportCandidate,
    columns: list[str],
    separator: str,
    new_name: str,
    untyped: set[str] | None = None,
    *,
    power_bi: bool = False,
) -> ImportCandidate:
    """Combine selected text columns, preserving their displayed order."""
    positions = [_column_index(candidate.headers, column) for column in columns]
    selected = set(columns)
    first_position = min(positions)
    collision = next(
        (header for header in candidate.headers if header == new_name and header not in selected),
        None,
    )
    if collision is not None:
        raise TransformationError(
            f"Cannot merge columns: output column {new_name!r} already exists."
        )

    try:
        separator_bytes = len(separator.encode("utf-8"))
    except UnicodeEncodeError as exc:
        raise TransformationError("The merge separator must be valid UTF-8 text.") from exc
    headers: list[str] = []
    for index, header in enumerate(candidate.headers):
        if index == first_position:
            headers.append(new_name)
        if header not in selected:
            headers.append(header)

    rows: list[dict[str, Any]] = []
    total_output_bytes = 0
    for row in candidate.rows:
        values = [row[column] for column in columns]
        existing_error = next((value for value in values if is_cell_error(value)), None)
        if existing_error is None and untyped is not None:  # OI-317 (oi317_split): the combiner takes no number that Demote Headers left
            existing_error = next((
                _not_text_error(v, getattr(v, "kind", "")) for c, v in zip(columns, values)
                if isinstance(v, _NonTextCell) or (c in untyped and isinstance(v, (bool, int, float, Decimal, date)))
            ), None)
        text_values = [
            "" if value is None or value == "" else _column_text(value, power_bi)
            for value in values
            if not is_cell_error(value)
        ]
        merged_value: Any = existing_error if existing_error is not None else separator.join(text_values)
        try:
            merged_bytes = len(cell_to_text(merged_value).encode("utf-8"))
        except UnicodeEncodeError as exc:
            raise TransformationError(
                f"A value in the merged columns cannot be encoded as UTF-8 in row {len(rows) + 1}."
            ) from exc
        if existing_error is None:
            merged_bytes = sum(len(value.encode("utf-8")) for value in text_values)
            merged_bytes += separator_bytes * (len(values) - 1)
        total_output_bytes += merged_bytes
        if total_output_bytes > MAX_EXPRESSION_OUTPUT_BYTES:
            raise TransformationError("The merged column exceeds the 80 MiB output limit.")
        rebuilt: dict[str, Any] = {}
        for index, header in enumerate(candidate.headers):
            if index == first_position:
                rebuilt[new_name] = merged_value
            if header not in selected:
                rebuilt[header] = row[header]
        rows.append(lineaged_row(rebuilt, row))

    return ImportCandidate(
        kind=candidate.kind,
        headers=headers,
        rows=rows,
        options=candidate.options,
        notices=candidate.notices,
        source_id=candidate.source_id,
    )


def _split_column(
    candidate: ImportCandidate,
    column: str,
    delimiter: str,
    *,
    from_end: bool = False,
    missing_part: Any = None,
) -> None:
    """Split at the leftmost or rightmost delimiter, replacing the source with two text columns.

    A missing second part is null (Task 209, Power BI answer); only scripts that kept the old explicit ""
    default pass missing_part="".
    """
    column_index = _column_index(candidate.headers, column)
    first_name = f"{column}.1"
    second_name = f"{column}.2"
    remaining_headers = [header for header in candidate.headers if header != column]
    collision = next(
        (name for name in (first_name, second_name) if name in remaining_headers),
        None,
    )
    if collision is not None:
        raise TransformationError(
            f"Cannot split {column!r}: output column {collision!r} already exists."
        )

    headers = list(candidate.headers)
    headers[column_index:column_index + 1] = [first_name, second_name]
    rows: list[dict[str, Any]] = []
    for row in candidate.rows:
        value = row[column]
        if value is None or is_cell_error(value):
            first, second = value, value
        elif from_end:
            left, found, right = cell_to_text(value).rpartition(delimiter)
            first = left if found else right
            second = right if found else missing_part
        else:
            first, found, remainder = cell_to_text(value).partition(delimiter)
            second = remainder if found else missing_part
        rebuilt: dict[str, Any] = {}
        for header in candidate.headers:
            if header == column:
                rebuilt[first_name] = first
                rebuilt[second_name] = second
            else:
                rebuilt[header] = row[header]
        rows.append(lineaged_row(rebuilt, row))
    candidate.headers = headers
    candidate.rows = rows


def _find_delimiter_occurrence(
    value: str, delimiter: str, occurrence: int, start_from: int = 0
) -> int:
    """Return the requested non-overlapping delimiter position, or -1."""
    delimiter_index = -1
    search_from = start_from
    for _ in range(occurrence + 1):
        delimiter_index = value.find(delimiter, search_from)
        if delimiter_index < 0:
            return -1
        search_from = delimiter_index + len(delimiter)
    return delimiter_index


def _extract_text_by_delimiter(
    candidate: ImportCandidate,
    column: str,
    side: str,
    delimiter: str,
    occurrence: int,
) -> None:
    """Keep text before or after one zero-based delimiter occurrence."""
    _column_index(candidate.headers, column)
    for row in candidate.rows:
        value = row[column]
        if value is None or value == "" or is_cell_error(value):
            continue
        value = cell_to_text(value)

        delimiter_index = _find_delimiter_occurrence(value, delimiter, occurrence)
        if delimiter_index < 0:
            # Power BI never refuses a missing occurrence (measured, tests/pq_text2_answers.json tx2_84, tx2_83, tx2_112;
            # tests/pq_text_answers.json tx1_287, tx1_249): Text.BeforeDelimiter keeps the whole text, Text.AfterDelimiter gives "".
            row[column] = value if side == "before" else ""
            continue

        if side == "before":
            row[column] = value[:delimiter_index]
        else:
            row[column] = value[delimiter_index + len(delimiter):]


def _extract_text_between_delimiters(
    candidate: ImportCandidate,
    column: str,
    start_delimiter: str,
    end_delimiter: str,
    start_occurrence: int,
    end_occurrence: int,
) -> None:
    """Keep text between selected start and following end delimiter occurrences."""
    _column_index(candidate.headers, column)
    for row in candidate.rows:
        value = row[column]
        if value is None or value == "" or is_cell_error(value):
            continue
        value = cell_to_text(value)

        start_index = _find_delimiter_occurrence(
            value, start_delimiter, start_occurrence
        )
        if start_index < 0:
            # Text.BetweenDelimiters gives "" when the start delimiter is missing (measured, tests/pq_text2_answers.json
            # tx2_365, tests/pq_text_answers.json tx1_273, tx1_472).
            row[column] = ""
            continue
        content_start = start_index + len(start_delimiter)
        end_index = _find_delimiter_occurrence(
            value, end_delimiter, end_occurrence, content_start
        )
        # A missing end delimiter gives the rest of the text (measured, tests/pq_ux18_answers.json ux18_1, ux18_2).
        row[column] = value[content_start:] if end_index < 0 else value[content_start:end_index]


def _split_column_by_each_delimiter(
    candidate: ImportCandidate, column: str, delimiter: str, *, missing_part: Any = None
) -> None:
    """Split at every delimiter into numbered text columns, replacing the source.

    Parts a row does not have are null (Task 209); missing_part="" keeps the old blank-text script behaviour.
    """
    column_index = _column_index(candidate.headers, column)
    # Keep at least two outputs, matching the standard split-column operation;
    # rows with fewer segments receive blank values in the remaining columns.
    output_count = max(
        2,
        max((
            cell_to_text(row[column]).count(delimiter) + 1
            for row in candidate.rows
            if row[column] is not None and not is_cell_error(row[column])
        ), default=1),
    )
    if output_count > MAX_COLUMNS - len(candidate.headers) + 1:
        raise TransformationError(
            f"Splitting {column!r} exceeds the {MAX_COLUMNS}-column import limit."
        )
    final_column_count = len(candidate.headers) - 1 + output_count
    if len(candidate.rows) * final_column_count > MAX_CELLS:
        raise TransformationError(
            f"Splitting {column!r} exceeds the {MAX_CELLS:,}-cell import limit."
        )

    output_names = [f"{column}.{index}" for index in range(1, output_count + 1)]
    remaining_headers = [header for header in candidate.headers if header != column]
    collision = next((name for name in output_names if name in remaining_headers), None)
    if collision is not None:
        raise TransformationError(
            f"Cannot split {column!r}: output column {collision!r} already exists."
        )

    headers = list(candidate.headers)
    headers[column_index:column_index + 1] = output_names
    rows: list[dict[str, Any]] = []
    for row in candidate.rows:
        value = row[column]
        if value is None or is_cell_error(value):
            parts = [value] * output_count
        else:
            parts = cell_to_text(value).split(delimiter)
            parts.extend([missing_part] * (output_count - len(parts)))
        rebuilt: dict[str, Any] = {}
        for header in candidate.headers:
            if header == column:
                rebuilt.update(zip(output_names, parts))
            else:
                rebuilt[header] = row[header]
        rows.append(lineaged_row(rebuilt, row))

    candidate.headers = headers
    candidate.rows = rows


def _split_column_by_positions(
    candidate: ImportCandidate, column: str, positions: list[int]
) -> None:
    """Split a text column into fixed-start text segments, replacing its field."""
    column_index = _column_index(candidate.headers, column)
    output_names = [f"{column}.{index}" for index in range(1, len(positions) + 1)]
    remaining_headers = [header for header in candidate.headers if header != column]
    collision = next((name for name in output_names if name in remaining_headers), None)
    if collision is not None:
        raise TransformationError(
            f"Cannot split {column!r}: output column {collision!r} already exists."
        )

    headers = list(candidate.headers)
    headers[column_index:column_index + 1] = output_names
    if len(headers) > MAX_COLUMNS:
        raise TransformationError(
            f"Splitting {column!r} exceeds the {MAX_COLUMNS}-column import limit."
        )
    if len(candidate.rows) * len(headers) > MAX_CELLS:
        raise TransformationError(
            f"Splitting {column!r} exceeds the {MAX_CELLS:,}-cell import limit."
        )

    rows: list[dict[str, Any]] = []
    for row in candidate.rows:
        value = row[column]
        if value is None or is_cell_error(value):
            parts = [value] * (len(positions) + 1)
            rebuilt: dict[str, Any] = {}
            for header in candidate.headers:
                if header == column:
                    rebuilt.update(zip(output_names, parts))
                else:
                    rebuilt[header] = row[header]
            rows.append(lineaged_row(rebuilt, row))
            continue
        value = cell_to_text(value)
        parts = [
            value[start:end]
            for start, end in zip(positions, positions[1:])
        ]
        parts.append(value[positions[-1]:])
        rebuilt: dict[str, Any] = {}
        for header in candidate.headers:
            if header == column:
                rebuilt.update(zip(output_names, parts))
            else:
                rebuilt[header] = row[header]
        rows.append(lineaged_row(rebuilt, row))

    candidate.headers = headers
    candidate.rows = rows


SPLIT_CHARACTER_MODES = ("right", "repeat", "lower_upper", "upper_lower", "digit_nondigit", "nondigit_digit")
# Power BI's own M for the character-transition splits is written with these lists (from docs, not measured).
_TRANSITION_TESTS: dict[str, tuple[Any, Any]] = {
    "lower_upper": (lambda c: "a" <= c <= "z", lambda c: "A" <= c <= "Z"),
    "upper_lower": (lambda c: "A" <= c <= "Z", lambda c: "a" <= c <= "z"),
    "digit_nondigit": (lambda c: "0" <= c <= "9", lambda c: not "0" <= c <= "9"),
    "nondigit_digit": (lambda c: not "0" <= c <= "9", lambda c: "0" <= c <= "9"),
}


def split_text_by_characters(text: str, mode: str, count: int) -> list[str]:
    """The parts of one text for a "Split Column by Number of Characters / Character Transition" command."""
    if mode == "right":
        cut = max(0, len(text) - count)
        return [text[:cut], text[cut:]]
    if mode == "repeat":
        return [text[i:i + count] for i in range(0, len(text), count)]
    before, after = _TRANSITION_TESTS[mode]
    cuts = [i + 1 for i in range(len(text) - 1) if before(text[i]) and after(text[i + 1])]
    bounds = [0, *cuts, len(text)]
    return [text[bounds[k]:bounds[k + 1]] for k in range(len(bounds) - 1)]


def _split_column_by_characters(candidate: ImportCandidate, column: str, mode: str, count: int) -> None:
    """Split into numbered text columns (Code.1, Code.2 ...) by length or by a character transition, replacing the source.

    At least two outputs (as the delimiter split); a part a row does not have is null."""
    column_index = _column_index(candidate.headers, column)
    split_rows: list[list[str] | None] = []
    for row in candidate.rows:
        value = row[column]
        split_rows.append(
            None if value is None or is_cell_error(value)
            else split_text_by_characters(cell_to_text(value), mode, count)
        )
    output_count = max(2, max((len(parts) for parts in split_rows if parts is not None), default=1))
    if output_count > MAX_COLUMNS - len(candidate.headers) + 1:
        raise TransformationError(f"Splitting {column!r} exceeds the {MAX_COLUMNS}-column import limit.")
    if len(candidate.rows) * (len(candidate.headers) - 1 + output_count) > MAX_CELLS:
        raise TransformationError(f"Splitting {column!r} exceeds the {MAX_CELLS:,}-cell import limit.")
    output_names = [f"{column}.{index}" for index in range(1, output_count + 1)]
    remaining = [header for header in candidate.headers if header != column]
    collision = next((name for name in output_names if name in remaining), None)
    if collision is not None:
        raise TransformationError(f"Cannot split {column!r}: output column {collision!r} already exists.")
    headers = list(candidate.headers)
    headers[column_index:column_index + 1] = output_names
    rows: list[dict[str, Any]] = []
    for row, parts in zip(candidate.rows, split_rows):
        if parts is None:
            parts = [row[column]] * output_count
        else:
            parts = [*parts, *([None] * (output_count - len(parts)))]
        rebuilt: dict[str, Any] = {}
        for header in candidate.headers:
            if header == column:
                rebuilt.update(zip(output_names, parts))
            else:
                rebuilt[header] = row[header]
        rows.append(lineaged_row(rebuilt, row))
    candidate.headers = headers
    candidate.rows = rows


def _split_column_to_rows(
    candidate: ImportCandidate, column: str, delimiter: str
) -> None:
    """Split at every delimiter, repeating the other cell values on each row."""
    _column_index(candidate.headers, column)
    rows: list[dict[str, Any]] = []
    for row in candidate.rows:
        value = row[column]
        if value is None or is_cell_error(value):
            parts = [value]
        else:
            parts = cell_to_text(value).split(delimiter)
        part_count = len(parts)
        expanded_count = len(rows) + part_count
        if expanded_count > _row_limit():
            raise TransformationError(
                f"Splitting into rows exceeds the {_row_limit():,}-row limit."
            )
        if expanded_count * len(candidate.headers) > MAX_CELLS:
            raise TransformationError(
                f"Splitting into rows exceeds the {MAX_CELLS:,}-cell limit."
            )
        for part in parts:
            expanded = lineaged_row(row, row)
            expanded[column] = part
            rows.append(expanded)
    candidate.rows = rows


def _group_by(
    candidate: ImportCandidate,
    columns: list[str],
    aggregations: list[dict[str, str]],
) -> ImportCandidate:
    """Group rows by exact keys and calculate flat scalar aggregate columns."""
    for column in columns:
        _column_index(candidate.headers, column)
    result_headers = [*columns, *(aggregate["new_name"] for aggregate in aggregations)]
    if len(result_headers) > MAX_COLUMNS:
        raise TransformationError(f"Grouping exceeds the {MAX_COLUMNS}-column import limit.")
    for aggregate in aggregations:
        if "column" in aggregate:
            _column_index(candidate.headers, aggregate["column"])

    grouped: dict[
        tuple[tuple[Any, ...], ...], list[tuple[int, dict[str, Any]]]
    ] = {}
    key_values_by_key: dict[tuple[tuple[Any, ...], ...], tuple[Any, ...]] = {}
    for row_index, row in enumerate(candidate.rows, 1):
        key_values = tuple(row[column] for column in columns)
        error_column = next(
            (column for column, value in zip(columns, key_values) if is_cell_error(value)),
            None,
        )
        if error_column is not None:
            raise TransformationError(
                f"Cannot group: row {row_index} of group key column {error_column!r} contains an error."
            )
        key = tuple(cell_key(value) for value in key_values)
        key_values_by_key.setdefault(key, key_values)
        grouped.setdefault(key, []).append((row_index, row))
    if len(grouped) * len(result_headers) > MAX_CELLS:
        raise TransformationError(f"Grouping exceeds the {MAX_CELLS:,}-cell import limit.")

    result_rows: list[dict[str, Any]] = []
    for key, members in grouped.items():
        result = {
            column: value
            for column, value in zip(columns, key_values_by_key[key])
        }
        for aggregate in aggregations:
            result[aggregate["new_name"]] = _aggregate_group(
                aggregate, members, candidate.headers
            )
        result_rows.append(lineaged_row(result, *(row for _, row in members)))

    return ImportCandidate(
        kind=candidate.kind,
        headers=result_headers,
        rows=result_rows,
        options=candidate.options,
        notices=candidate.notices,
        source_id=candidate.source_id,
    )


def _unpivot_columns(
    candidate: ImportCandidate,
    columns: list[str],
    attribute_name: str,
    value_name: str,
    *,
    unpivot_other: bool,
) -> ImportCandidate:
    """Convert selected columns (or all but selected columns) into attribute/value rows."""
    selected = set(columns)
    for column in columns:
        _column_index(candidate.headers, column)
    if unpivot_other:
        retained_headers = [header for header in candidate.headers if header in selected]
        pivot_headers = [header for header in candidate.headers if header not in selected]
    else:
        pivot_headers = [header for header in candidate.headers if header in selected]
        retained_headers = [header for header in candidate.headers if header not in selected]
    if not pivot_headers:
        raise TransformationError("Select at least one column to unpivot.")
    collisions = [
        name for name in (attribute_name, value_name) if name in retained_headers
    ]
    if collisions:
        raise TransformationError(
            f"Cannot unpivot: output column {collisions[0]!r} already exists."
        )
    result_headers = [*retained_headers, attribute_name, value_name]
    if len(result_headers) > MAX_COLUMNS:
        raise TransformationError(f"Unpivoting exceeds the {MAX_COLUMNS}-column import limit.")
    result_row_count = sum(
        1
        for row in candidate.rows
        for column in pivot_headers
        if row[column] is not None
    )
    if result_row_count > _row_limit():
        raise TransformationError(
            f"Unpivoting exceeds the {_row_limit():,}-row import limit."
        )
    if result_row_count * len(result_headers) > MAX_CELLS:
        raise TransformationError(
            f"Unpivoting exceeds the {MAX_CELLS:,}-cell import limit."
        )

    result_rows: list[dict[str, Any]] = []
    for row in candidate.rows:
        for column in pivot_headers:
            value = row[column]
            if value is None:
                continue
            unpivoted = {header: row[header] for header in retained_headers}
            unpivoted[attribute_name] = column
            unpivoted[value_name] = value
            result_rows.append(lineaged_row(unpivoted, row))
    return ImportCandidate(
        kind=candidate.kind,
        headers=result_headers,
        rows=result_rows,
        options=candidate.options,
        notices=candidate.notices,
        source_id=candidate.source_id,
    )


def _pivot_column(
    candidate: ImportCandidate,
    attribute_column: str,
    value_column: str,
    aggregation: str,
    *,
    value_is_text: bool = False,
) -> ImportCandidate:
    """Pivot an attribute column into first-seen scalar columns.

    ``value_is_text``: the value column's type is text, so Sum gives an error cell (measured, UX18.1 typed_3)."""
    _column_index(candidate.headers, attribute_column)
    _column_index(candidate.headers, value_column)
    key_headers = [
        header for header in candidate.headers
        if header not in {attribute_column, value_column}
    ]

    pivot_values: list[str] = []
    seen_values: dict[str, tuple[Any, ...]] = {}
    for row_index, row in enumerate(candidate.rows, 1):
        value = row[attribute_column]
        if is_cell_error(value):
            raise TransformationError(
                f"Cannot pivot: row {row_index} of {attribute_column!r} contains an error."
            )
        value_text = cell_to_text(value)
        if not value_text.strip():
            raise TransformationError(
                f"Cannot pivot: row {row_index} has a blank value in {attribute_column!r}."
            )
        value_key = cell_key(value)
        previous_key = seen_values.get(value_text)
        if previous_key is not None and previous_key != value_key:
            raise TransformationError(
                f"Cannot pivot: distinct typed categories in {attribute_column!r} "
                f"produce the same output column {value_text!r}; convert the column to text first."
            )
        if previous_key is None:
            seen_values[value_text] = value_key
            pivot_values.append(value_text)
    if not pivot_values and not key_headers:
        raise TransformationError("Cannot pivot an empty table without remaining key columns.")

    collisions = [value for value in pivot_values if value in key_headers]
    if collisions:
        raise TransformationError(
            f"Cannot pivot: output column {collisions[0]!r} conflicts with an existing key column."
        )
    result_headers = [*key_headers, *pivot_values]
    if len(result_headers) > MAX_COLUMNS:
        raise TransformationError(f"Pivoting exceeds the {MAX_COLUMNS}-column import limit.")

    grouped: dict[
        tuple[tuple[Any, ...], ...],
        dict[str, list[tuple[int, dict[str, Any]]]],
    ] = {}
    key_values_by_key: dict[tuple[tuple[Any, ...], ...], tuple[Any, ...]] = {}
    for row_index, row in enumerate(candidate.rows, 1):
        key_values = tuple(row[header] for header in key_headers)
        error_column = next(
            (header for header, value in zip(key_headers, key_values) if is_cell_error(value)),
            None,
        )
        if error_column is not None:
            raise TransformationError(
                f"Cannot pivot: row {row_index} of key column {error_column!r} contains an error."
            )
        key = tuple(cell_key(value) for value in key_values)
        key_values_by_key.setdefault(key, key_values)
        group = grouped.setdefault(key, {})
        group.setdefault(cell_to_text(row[attribute_column]), []).append((row_index, row))
    if len(grouped) > _row_limit():
        raise TransformationError(f"Pivoting exceeds the {_row_limit():,}-row import limit.")
    if len(grouped) * len(result_headers) > MAX_CELLS:
        raise TransformationError(f"Pivoting exceeds the {MAX_CELLS:,}-cell import limit.")

    result_rows: list[dict[str, Any]] = []
    for key, cells in grouped.items():
        result = {
            header: value
            for header, value in zip(key_headers, key_values_by_key[key])
        }
        for pivot_value in pivot_values:
            members = cells.get(pivot_value, [])
            if not members:
                result[pivot_value] = None
            elif aggregation == "none":
                if len(members) != 1:
                    # Task 215b: Power BI keeps a repeated row-key/category pair as an
                    # error cell (Expression.Error) instead of failing the step.
                    origin = lineaged_row({}, *(row for _, row in members))
                    result[pivot_value] = PowerQueryCellError(
                        reason="Expression.Error",
                        message=(
                            "There were too many elements in the enumeration to "
                            "complete the operation."
                        ),
                        row=None,
                        source_rows=tuple(origin.source_rows),
                        source_rows_truncated=bool(origin.source_rows_truncated),
                    )
                    continue
                result[pivot_value] = members[0][1][value_column]
            elif aggregation == "count_all":
                result[pivot_value] = len(members)
            elif aggregation == "count_non_blank":
                result[pivot_value] = sum(
                    row[value_column] is not None and row[value_column] != ""
                    for _, row in members
                )
            elif aggregation == "sum" and value_is_text and any(
                isinstance(row[value_column], str) for _, row in members
            ):
                origin = lineaged_row({}, *(row for _, row in members))
                result[pivot_value] = PowerQueryCellError(
                    reason="Expression.Error",
                    message="Text values cannot be added.",
                    row=None,
                    source_rows=tuple(origin.source_rows),
                    source_rows_truncated=bool(origin.source_rows_truncated),
                )
            else:
                result[pivot_value] = _aggregate_group(
                    {"operation": aggregation, "column": value_column},
                    members,
                    candidate.headers,
                )
        result_rows.append(lineaged_row(
            result,
            *(row for cells_for_value in cells.values() for _, row in cells_for_value),
        ))

    if key_headers:
        result_rows = _sort_rows(result_rows, key_headers[0], "asc")
        # an empty TEXT key goes first (measured, UX18.1 typed_3); a null key is not measured and stays last
        result_rows.sort(key=lambda row: not (isinstance(row[key_headers[0]], str) and row[key_headers[0]] == ""))
    return ImportCandidate(
        kind=candidate.kind,
        headers=result_headers,
        rows=result_rows,
        options=candidate.options,
        notices=candidate.notices,
        source_id=candidate.source_id,
    )


def _add_conditional_column(
    candidate: ImportCandidate,
    name: str,
    clauses: list[dict[str, str]],
    else_value: str,
    else_kind: str,
) -> ImportCandidate:
    """Append the first matching literal or source-column value for every row."""
    if name in candidate.headers:
        raise TransformationError(f"Column {name!r} already exists.")
    if len(candidate.headers) >= MAX_COLUMNS:
        raise TransformationError(
            f"Adding a conditional column exceeds the {MAX_COLUMNS}-column limit."
        )
    if len(candidate.rows) * (len(candidate.headers) + 1) > MAX_CELLS:
        raise TransformationError(
            f"Adding a conditional column exceeds the {MAX_CELLS:,}-cell limit."
        )

    required_columns: set[str] = set()
    for clause in clauses:
        required_columns.add(clause["column"])
        if clause["test_value_kind"] == "column":
            required_columns.add(clause["test_value"])
        if clause["output_kind"] == "column":
            required_columns.add(clause["output"])
    if else_kind == "column":
        required_columns.add(else_value)
    missing = sorted(required_columns - set(candidate.headers))
    if missing:
        raise TransformationError(
            f"Conditional column refers to missing column {missing[0]!r}."
        )

    for row in candidate.rows:
        result = (
            else_value
            if else_kind == "value"
            else _conditional_output_text(row[else_value])
        )
        for clause in clauses:
            left = row[clause["column"]]
            right = (
                row[clause["test_value"]]
                if clause["test_value_kind"] == "column"
                else None
                if clause["test_value_kind"] == "null"
                else clause["test_value"]
            )
            if is_cell_error(left) or is_cell_error(right):
                result = left if is_cell_error(left) else right
                break
            if _conditional_clause_matches(left, right, clause["operator"]):
                result = (
                    _conditional_output_text(row[clause["output"]])
                    if clause["output_kind"] == "column"
                    else clause["output"]
                )
                break
        if is_cell_error(result):
            row[name] = result
            continue
        row[name] = result
    return ImportCandidate(
        kind=candidate.kind,
        headers=[*candidate.headers, name],
        rows=candidate.rows,
        options=candidate.options,
        notices=candidate.notices,
        source_id=candidate.source_id,
    )


def _conditional_output_text(value: Any) -> Any:
    """Return text at the conditional-column boundary without flattening Null or Error."""
    if value is None or is_cell_error(value):
        return value
    try:
        return cell_to_text(value)
    except TypeError as exc:
        raise TransformationError(str(exc)) from exc


def _conditional_clause_matches(left: Any, right: Any, operator: str) -> bool:
    if is_cell_error(left) or is_cell_error(right):
        error = left if is_cell_error(left) else right
        raise TransformationError(f"Conditional Column encountered a cell error: {error.message}")
    if isinstance(left, bool) and isinstance(right, str):
        boolean_literal = right.casefold()
        if boolean_literal in {"true", "false"}:
            right = boolean_literal == "true"
    if operator in {"equals", "not_equals"}:
        if left is None or right is None:
            matched = left is None and right is None
        elif isinstance(left, (int, float, Decimal)) and not isinstance(left, bool):
            try:
                matched = _parse_number(left) == _parse_number(right)
            except TransformationError:
                matched = left == right
        else:
            matched = left == right
        return matched if operator == "equals" else not matched
    if left is None or right is None:
        return operator in {"does_not_contain", "does_not_begin_with", "does_not_end_with"}
    if operator == "equals":
        return left == right
    if operator == "not_equals":
        return left != right
    if operator in {"contains", "does_not_contain"}:
        matched = cell_to_text(right) in cell_to_text(left)
        return matched if operator == "contains" else not matched
    if operator in {"begins_with", "does_not_begin_with"}:
        matched = cell_to_text(left).startswith(cell_to_text(right))
        return matched if operator == "begins_with" else not matched
    if operator in {"ends_with", "does_not_end_with"}:
        matched = cell_to_text(left).endswith(cell_to_text(right))
        return matched if operator == "ends_with" else not matched

    try:
        left_number, right_number = _parse_number(left), _parse_number(right)
    except TransformationError:
        left_value, right_value = cell_to_text(left), cell_to_text(right)
    else:
        left_value, right_value = left_number, right_number
    if operator == "greater_than":
        return left_value > right_value
    if operator == "greater_than_or_equal":
        return left_value >= right_value
    if operator == "less_than":
        return left_value < right_value
    if operator == "less_than_or_equal":
        return left_value <= right_value
    raise TransformationError(f"Unsupported conditional operator {operator!r}.")


def _add_custom_column(
    candidate: ImportCandidate,
    name: str,
    expression: str,
    parameters: dict[str, Any] | None = None,
    *,
    output_type: str = "text",
    query_functions: dict[str, tuple[dict[str, str], tuple[Any, ...]]] | None = None,
    column_types: dict[str, str] | None = None,
) -> ImportCandidate:
    """Evaluate one bounded M-style formula against each row and append its result.

    ``column_types`` are the types of the candidate's columns at this step. Each cell is converted to its type
    first (the rules of the model's typed columns), so the formula sees numbers, dates and logicals, as after
    Power BI's Changed Type step. A cell that does not convert is refused when the formula reads it."""
    if name in candidate.headers:
        raise TransformationError(f"Column {name!r} already exists.")
    if len(candidate.headers) >= MAX_COLUMNS:
        raise TransformationError(f"Adding a custom column exceeds the {MAX_COLUMNS}-column limit.")
    if len(candidate.rows) * (len(candidate.headers) + 1) > MAX_CELLS:
        raise TransformationError(f"Adding a custom column exceeds the {MAX_CELLS:,}-cell limit.")
    parameter_values = parameters if parameters is not None else {}
    function_map = query_functions or {}
    # The M engine answers first (it is checked against Power BI Desktop); the small evaluator only runs for a
    # formula the engine cannot compile or run yet, which keeps its behaviour for those formulas as it was.
    m_formula = usable_m_formula(expression, app_names={*parameter_values, *function_map})
    formula = None
    old_error: PowerQueryExpressionError | None = None
    try:
        formula = compile_expression(
            expression,
            allowed_symbols=set(parameter_values),
            function_names=set(function_map),
        )
    except PowerQueryExpressionError as exc:
        old_error = exc
    if formula is None and m_formula is None:
        raise TransformationError(f"Custom column formula: {old_error}") from old_error
    if formula is not None:
        missing = sorted(referenced_columns(formula) - set(candidate.headers))
        if missing:
            raise TransformationError(
                f"Custom column formula refers to missing column {missing[0]!r}."
            )
    if formula is not None and function_map:
        from analytics_studio.query_functions import wrong_argument_count
        mismatch = wrong_argument_count(formula, {name: entry[0] for name, entry in function_map.items()})
        if mismatch:
            raise TransformationError(f"Custom column formula: {mismatch}")
    # Both evaluators see the same typed cells; the text rows are kept for the stored row objects.
    # OI-688: the M engine gets only the columns the formula reads; the small evaluator gets every column.
    needed = _columns_for_formula(m_formula, candidate, column_types or {})
    typed_rows = _typed_rows_for_formula(candidate.rows, column_types or {}, needed)
    m_values: list[Any] | None = None
    if m_formula is not None:
        try:
            with C.begin_evaluation(), B.limit(input_rows=len(typed_rows), input_cells=len(typed_rows) * len(candidate.headers),
                         input_chars=B.text_chars(candidate.rows)):  # LIM1: one budget for the whole row loop
                m_values = [evaluate_m_formula(m_formula, typed) for typed in typed_rows]
        except B.EvaluationLimit as stop:
            # Not MFormulaRefused: that falls back to the small evaluator, which could give a different value
            raise TransformationError(B.refusal_text(stop)) from None
        except MStorageRefused as exc:
            # The engine has Power BI's answer but a cell cannot hold it, or a cell cannot be read as its type:
            # the other evaluator would differ, so the step is refused.
            raise TransformationError(f"Custom column formula: {exc}") from exc
        except MFormulaRefused as exc:
            if formula is None:
                raise TransformationError(f"Custom column formula: {exc}") from exc
            m_values = None
    if m_values is None and needed is not None:
        typed_rows = _typed_rows_for_formula(candidate.rows, column_types or {})
    if m_values is not None and output_type != "duration" and any(isinstance(value, timedelta) for value in m_values):
        # UX8.3 B: a duration result is stored only in a column typed Duration; any other output type is refused as before (old steps keep their result)
        raise TransformationError(
            "Custom column formula: A duration value cannot be stored in a custom column that is not typed Duration."
        )
    if m_values is None and formula is not None and any(
        isinstance(cell, UnconvertedCell) for typed in typed_rows for cell in typed.values()
    ):
        # The small evaluator cannot read a cell that did not convert to its column's type: refuse, do not guess.
        message = next(
            cell.message for typed in typed_rows for cell in typed.values() if isinstance(cell, UnconvertedCell)
        )
        raise TransformationError(f"Custom column formula: {message}")

    total_output_bytes = 0
    for row_index, row in enumerate(candidate.rows, 1):
        try:
            if m_values is not None:
                value = m_values[row_index - 1]
            else:
                value = evaluate_expression(
                    formula, typed_rows[row_index - 1], parameter_values, function_map
                )
            if output_type not in ("text", "any") and not is_cell_error(value):  # OI-009: "any" keeps each value as it is
                from analytics_studio.query_functions import (
                    QueryFunctionError,
                    validate_typed_scalar,
                )
                try:
                    value = validate_typed_scalar(output_type, value)
                except QueryFunctionError as exc:
                    raise PowerQueryExpressionError(str(exc)) from exc
        except PowerQueryExpressionError as exc:
            if "exceeds the 80 MiB" in str(exc):
                raise TransformationError(
                    f"Custom column {name!r}, row {row_index}: {exc}"
                ) from exc
            row[name] = PowerQueryCellError(
                reason="Expression.Error",
                message=str(exc) or "The custom-column expression failed.",
                target_type=output_type,
                row=row_index,
                source_rows=tuple(getattr(row, "source_rows", ())),
                source_rows_truncated=bool(
                    getattr(row, "source_rows_truncated", False)
                ),
            )
            continue
        if is_cell_error(value):
            if m_values is not None and value.row is None:
                value = dataclasses.replace(
                    value,
                    target_type=output_type,
                    row=row_index,
                    source_rows=tuple(getattr(row, "source_rows", ())),
                    source_rows_truncated=bool(
                        getattr(row, "source_rows_truncated", False)
                    ),
                )
            row[name] = value
            continue
        if is_nonfinite_cell(value):
            row[name] = value  # UX18.2 OI-333: already checked above; it has no number text of the range-checked kind
            continue
        try:
            result_text = expression_value_to_text(value)
        except PowerQueryExpressionError as exc:
            if "exceeds the 80 MiB" in str(exc):
                raise TransformationError(
                    f"Custom column {name!r}, row {row_index}: {exc}"
                ) from exc
            row[name] = PowerQueryCellError(
                reason="Expression.Error",
                message=str(exc) or "The custom-column expression failed.",
                target_type=output_type,
                row=row_index,
                source_rows=tuple(getattr(row, "source_rows", ())),
                source_rows_truncated=bool(
                    getattr(row, "source_rows_truncated", False)
                ),
            )
            continue
        if output_type == "any" and type(value) is Decimal:
            value = MixedNumber(value)  # OI-009
        total_output_bytes += len(result_text.encode("utf-8"))
        if total_output_bytes > MAX_EXPRESSION_OUTPUT_BYTES:
            raise TransformationError(
                f"Custom column {name!r} exceeds the 80 MiB total output limit."
            )
        row[name] = (
            None if value is None else result_text
        ) if output_type == "text" else value
    return ImportCandidate(
        kind=candidate.kind,
        headers=[*candidate.headers, name],
        rows=candidate.rows,
        options=candidate.options,
        notices=candidate.notices,
        source_id=candidate.source_id,
    )


def _date_clock_filter(
    candidate: ImportCandidate, step: dict[str, Any], column_types: dict[str, str],
) -> ImportCandidate:
    """UX7.3 D: keep the rows whose date is in the next / previous N units, this year / quarter / month / week, today ...

    The M engine decides (``Table.SelectRows`` with ``Date.IsIn*``, measured in tests/pq_clock_answers.json), with one clock
    sample for the whole step."""
    from analytics_studio import pq_date_filters as pdf
    from analytics_studio.m_script_step import run_m_script

    column = step["column"]
    if column not in candidate.headers:
        raise TransformationError(f"Column {column!r} does not exist.")
    column_type = column_types.get(column, "text")
    if column_type not in {"date", "datetime"}:
        raise TransformationError(
            f"{pdf.FILTERS[step['filter']].label} needs a date or date/time column; column {column!r} is {column_type.replace('_', ' ')}."
        )
    script = (
        'let Source = null, Result = Table.SelectRows(Source, each '
        f'{pdf.predicate(step["filter"], column, step["count"])}) in Result'
    )
    return run_m_script(candidate, script, "Source", column_types)


def _column_statistic(
    candidate: ImportCandidate, step: dict[str, Any], column_types: dict[str, str],
) -> ImportCandidate:
    """UX7.3 B: Transform > Statistics. The query becomes one value, the M engine's ``List.*`` answer for the column.

    The value is a one-row table with one column named after the statistic (as Count Rows gives ``Count``)."""
    from analytics_studio import pq_column_commands as pcc
    from analytics_studio.m_custom_column import (
        MFormulaRefused, cell_to_m, compile_m_formula, m_to_cell,
    )
    from analytics_studio.m_engine import values as MV
    from analytics_studio.m_custom_column import apply_function

    column = step["column"]
    if column not in candidate.headers:
        raise TransformationError(f"Column {column!r} does not exist.")
    reason = pcc.statistic_disabled_reason([column_types.get(column, "text")], [column])
    if reason:
        raise TransformationError(reason)
    statistic = pcc.STATISTICS[step["function"]]
    typed = _typed_rows_for_formula(candidate.rows, {column: column_types.get(column, "text")})
    compiled = compile_m_formula(statistic.template.format(l="[Values]"))
    try:
        with C.begin_evaluation(), B.limit(input_rows=len(typed), input_cells=len(typed), input_chars=B.text_chars(candidate.rows)):
            items = tuple(cell_to_m(row[column]) for row in typed)
            record = MV.Record((("Values", MV.List(items)),))
            gaps_before = MV.engine_gap_count()
            try:
                value = m_to_cell(apply_function(compiled.function, [record]))
            except MV.MError as err:
                raise TransformationError(f"{statistic.label}: {err.message or err.reason}") from err
            if MV.engine_gap_count() != gaps_before:
                raise TransformationError(f"{statistic.label}: the engine has no measured answer for this column.")
    except B.EvaluationLimit as stop:
        raise TransformationError(B.refusal_text(stop)) from None
    except MFormulaRefused as exc:
        raise TransformationError(f"{statistic.label}: {exc}") from exc
    return ImportCandidate(
        kind=candidate.kind, headers=[statistic.column_name], rows=[{statistic.column_name: value}],
        options=deepcopy(candidate.options), notices=deepcopy(candidate.notices), source_id=candidate.source_id,
    )


# UX18.2 OI-334, DECIDED (plan 29.3 point 4): the ribbon trigonometry commands give Python's math result for inputs up
# to this size (Arctangent: every finite input). A typed formula and m_engine/number.py are not changed.
# UX19.B1 OI-333: Arcsine and Arccosine the same way (NaN outside -1 to 1, as Power BI; inside, at most 1 ulp apart).
_RIBBON_TRIG = {
    "number_sin": math.sin, "number_cos": math.cos, "number_tan": math.tan, "number_atan": math.atan,
    "number_asin": lambda x: math.asin(x) if abs(x) <= 1 else math.nan,
    "number_acos": lambda x: math.acos(x) if abs(x) <= 1 else math.nan,
}
_RIBBON_ARC = {"number_asin", "number_acos"}  # defined for every input, so no size limit and no engine fallback
_RIBBON_TRIG_LIMIT = 2 ** 30
# UX18.2 OI-333: these commands keep every row and show NaN / Infinity where the result is one (Power BI).
_NONFINITE_COMMANDS = {
    "number_exp", "number_factorial", "number_log10", "number_ln", "number_sqrt", "number_acos", "number_asin",
}


def _ribbon_trig_column(
    candidate: ImportCandidate, key: str, column: str, column_types: dict[str, str]
) -> list[Any] | None:
    """The command's cells for ``column``, or None: not a case the rule covers, so the M engine answers as before."""
    if column_types.get(column) not in {"whole_number", "decimal_number"}:
        return None
    values: list[Any] = []
    for raw, row in zip(candidate.rows, _typed_rows_for_formula(candidate.rows, column_types)):
        value = row.get(column)
        if key in _RIBBON_ARC and is_nonfinite_cell(raw.get(column)):
            values.append(NAN_CELL)  # measured: the arc commands give NaN for NaN and both infinities
            continue
        if value is None or value == "" or is_cell_error(value):
            values.append(value if is_cell_error(value) else None)
            continue
        if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
            return None
        number = float(value)
        if key not in _RIBBON_ARC and (
            not math.isfinite(number) or (key != "number_atan" and abs(number) > _RIBBON_TRIG_LIMIT)
        ):
            return None
        result = _RIBBON_TRIG[key](number)
        values.append(NAN_CELL if math.isnan(result) else Decimal(repr(result)))
    return values


def _transform_column_function(
    candidate: ImportCandidate,
    step: dict[str, Any],
    parameters: dict[str, Any] | None,
    column_types: dict[str, str],
) -> ImportCandidate:
    """UX5.4: replace one column in place with a column command's result (Table.TransformColumns).

    The formula is the one Add Column writes, run on the same M engine; only the place of the result differs."""
    from analytics_studio import pq_column_commands as pcc

    column = step["column"]
    if column not in candidate.headers:
        raise TransformationError(f"Column {column!r} does not exist.")
    reason = pcc.disabled_reason(step["function"], column_types.get(column, "text"), column_name=column)
    if reason:
        raise TransformationError(reason)
    out_type = pcc.resolved_output_type(step["function"], step["args"], column_types.get(column))
    temp = "\u0001transform_column_function"
    formula = pcc.expression(step["function"], pcc.column_reference(column), step["args"])
    if step["function"] == "json_parse":
        return _parse_json_column(candidate, column, formula)
    if step["function"] in _RIBBON_TRIG:
        values = _ribbon_trig_column(candidate, step["function"], column, column_types)
        if values is not None:
            rows = copy_rows(candidate.rows)
            for row, value in zip(rows, values):
                row[column] = value
            return ImportCandidate(
                kind=candidate.kind, headers=list(candidate.headers), rows=rows, options=candidate.options,
                notices=candidate.notices, source_id=candidate.source_id,
            )
    token = m_custom_column.KEEP_NONFINITE.set(step["function"] in _NONFINITE_COMMANDS)
    try:
        widened = _add_custom_column(
            candidate, temp, formula, parameters, output_type=out_type, column_types=column_types,
        )
    finally:
        m_custom_column.KEEP_NONFINITE.reset(token)
    for row in widened.rows:
        row[column] = row.pop(temp)
    return ImportCandidate(
        kind=candidate.kind, headers=list(candidate.headers), rows=widened.rows, options=candidate.options,
        notices=candidate.notices, source_id=candidate.source_id,
    )


def _parse_json_column(candidate: ImportCandidate, column: str, formula: str) -> ImportCandidate:
    """UX8.3 C: Transform > JSON. Json.Document on each text cell (the M engine; measured, see pq_column_commands json_parse) gives a
    Record / List / scalar cell; a cell that is not valid JSON holds the engine's own error (Expression.Error / DataFormat.Error text)."""
    compiled = usable_m_formula(formula)
    if compiled is None:
        raise TransformationError("Transform > JSON is not available for this column.")
    rows: list[dict[str, Any]] = []
    for row_index, row in enumerate(candidate.rows, 1):
        new_row = dict(row)
        try:
            value = evaluate_m_formula(compiled, {column: row.get(column)}, nested=True)
        except MStorageRefused as exc:
            raise TransformationError(f"Transform > JSON, row {row_index}: {exc}") from exc
        except MFormulaRefused as exc:
            raise TransformationError(f"Transform > JSON, row {row_index}: {exc}") from exc
        if is_cell_error(value):
            value = dataclasses.replace(value, target_type="any", row=row_index)
        new_row[column] = value
        rows.append(new_row)
    return ImportCandidate(
        kind=candidate.kind, headers=list(candidate.headers), rows=rows, options=candidate.options,
        notices=candidate.notices, source_id=candidate.source_id,
    )


# Column types whose cells, converted or not, the M engine never refuses before the formula reads them.
_SKIPPABLE_FORMULA_TYPES = {"whole_number", "decimal_number", "boolean", "date"}


def _columns_for_formula(
    m_formula: Any, candidate: ImportCandidate, column_types: dict[str, str]
) -> list[str] | None:
    """The columns a custom-column row must carry, or None for all of them.

    A column the formula does not read is left out only when it could not have refused the step: the M engine reads
    every cell of the row record, so a date/time (it may have a time zone) or a non-text cell of an untyped column stays."""
    if m_formula is None or m_formula.row_fields is None or not m_formula.row_fields <= set(candidate.headers):
        return None
    needed = []
    for column in candidate.headers:
        kind = canonical_column_type(column_types.get(column, "text"))
        if column not in m_formula.row_fields and (
            kind in _SKIPPABLE_FORMULA_TYPES
            or (kind == "text" and all(
                value is None or isinstance(value, (str, PowerQueryCellError))
                for value in (row.get(column) for row in candidate.rows)
            ))
        ):
            continue
        needed.append(column)
    return needed


def _typed_rows_for_formula(
    rows: list[dict[str, Any]], column_types: dict[str, str], columns: list[str] | None = None
) -> list[dict[str, Any]]:
    """Each row with its typed columns converted to their column type, the way Power BI's Changed Type step does.

    A blank text cell in a typed column is a null (the model counts it as blank, not as an error). A cell that does
    not convert becomes an ``UnconvertedCell``, which refuses the formula only when the formula reads it."""
    typed_columns = [
        (column, canonical_column_type(column_type))
        for column, column_type in column_types.items()
        if canonical_column_type(column_type) != "text"
    ]
    if columns is not None:
        kept = set(columns)
        typed_columns = [pair for pair in typed_columns if pair[0] in kept]

    def cells(row: dict[str, Any]) -> dict[str, Any]:
        return dict(row) if columns is None else {name: row[name] for name in columns if name in row}

    if not typed_columns:
        return [cells(row) for row in rows]
    typed_rows: list[dict[str, Any]] = []
    for row_index, row in enumerate(rows, 1):
        typed = cells(row)
        for column, target_type in typed_columns:
            if column not in row:
                continue
            value = row[column]
            if value is None or value == "" or (
                isinstance(value, str) and _convert_null_cell(value, target_type)
            ):
                typed[column] = None
                continue
            try:
                typed[column] = _convert_value(value, target_type, row_index, column)
            except TransformationError as exc:
                typed[column] = UnconvertedCell(str(exc))
        typed_rows.append(typed)
    return typed_rows


def _parameter_filter_text(value: Any) -> str:
    """Normalize a typed parameter to the table model's comparison text."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (date, datetime, time)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    return str(value)


def _aggregate_group(
    aggregate: dict[str, str],
    members: list[tuple[int, dict[str, Any]]],
    headers: list[str],
) -> Any:
    operation = aggregate["operation"]
    if operation == "count_rows":
        return len(members)
    if operation in {
        "count_distinct_rows", "count_distinct_values", "sum", "average",
        "median", "min", "max",
    }:
        checked_columns = headers if operation == "count_distinct_rows" else [aggregate["column"]]
        first_error = next(
            (
                row[column]
                for _, row in members
                for column in checked_columns
                if is_cell_error(row[column])
            ),
            None,
        )
        if first_error is not None:
            return first_error
    if operation == "count_distinct_rows":
        return len({
            tuple(cell_key(row[header]) for header in headers)
            for _, row in members
        })
    column = aggregate["column"]
    if operation == "count_distinct_values":
        return len({cell_key(row[column]) for _, row in members})
    if operation in {"sum", "average", "median"}:
        values = [
            _parse_row_number(row[column], row_index, column)
            for row_index, row in members
            if row[column] is not None and row[column] != ""
        ]
        if not values:
            return None
        with localcontext() as context:
            context.prec = _aggregate_precision(values)
            context.Emax = MAX_EMAX
            context.Emin = MIN_EMIN
            try:
                if operation == "sum":
                    result = sum(values, Decimal(0))
                elif operation == "average":
                    result = sum(values, Decimal(0)) / Decimal(len(values))
                else:
                    ordered = sorted(values)
                    middle = len(ordered) // 2
                    if len(ordered) % 2:
                        result = ordered[middle]
                    else:
                        result = (ordered[middle - 1] + ordered[middle]) / Decimal(2)
            except DecimalException as exc:
                raise TransformationError(
                    "The numeric aggregation result exceeds the supported range."
                ) from exc
        return result

    non_empty = [
        row[column] for _, row in members
        if row[column] is not None and row[column] != ""
    ]
    if not non_empty:
        return None
    numeric_values: list[tuple[Any, Decimal]] = []
    for value in non_empty:
        try:
            numeric_values.append((value, _parse_number(value)))
        except TransformationError:
            numeric_values = []
            break
    if numeric_values:
        selected = min(numeric_values, key=lambda item: item[1]) if operation == "min" else max(
            numeric_values, key=lambda item: item[1]
        )
        return selected[0]
    return min(non_empty, key=lambda value: cell_to_text(value).casefold()) if operation == "min" else max(
        non_empty, key=lambda value: cell_to_text(value).casefold()
    )


def _aggregate_precision(values: list[Decimal]) -> int:
    non_zero = [value for value in values if value]
    if not non_zero:
        return 28
    required = max(value.adjusted() for value in non_zero) - min(
        value.as_tuple().exponent for value in non_zero
    ) + len(str(len(values))) + 2
    if required > MAX_GROUP_DECIMAL_PRECISION:
        raise TransformationError(
            "The numeric range is too large to aggregate safely at the supported precision."
        )
    return max(28, required)


def _remove_duplicates(
    headers: list[str],
    rows: list[dict[str, Any]],
    columns: list[str] | None = None,
) -> list[dict[str, Any]]:
    key_columns = _duplicate_key_columns(headers, columns)
    seen: set[tuple[tuple[Any, ...], ...]] = set()
    unique: list[dict[str, Any]] = []
    for row in rows:
        key = tuple(cell_key(row[header]) for header in key_columns)
        if key not in seen:
            seen.add(key)
            unique.append(row)
    return unique


def _keep_duplicates(
    headers: list[str],
    rows: list[dict[str, Any]],
    columns: list[str],
) -> list[dict[str, Any]]:
    key_columns = _duplicate_key_columns(headers, columns)
    key_for_row = lambda row: tuple(cell_key(row[column]) for column in key_columns)
    counts = Counter(key_for_row(row) for row in rows)
    return [
        row for row in rows
        if counts[key_for_row(row)] > 1
    ]


def _duplicate_key_columns(
    headers: list[str],
    columns: list[str] | None,
) -> list[str]:
    key_columns = columns if columns is not None else headers
    missing = next((column for column in key_columns if column not in headers), None)
    if missing is not None:
        raise TransformationError(f"Column {missing!r} does not exist.")
    return key_columns


def _keep_columns(candidate: ImportCandidate, columns: list[str]) -> ImportCandidate:
    selected = set(columns)
    missing = next((column for column in columns if column not in candidate.headers), None)
    if missing is not None:
        raise TransformationError(f"Column {missing!r} does not exist.")
    headers = [header for header in candidate.headers if header in selected]
    return ImportCandidate(
        kind=candidate.kind,
        headers=headers,
        rows=[lineaged_row({header: row[header] for header in headers}, row) for row in candidate.rows],
        options=candidate.options,
        notices=candidate.notices,
        source_id=candidate.source_id,
    )


def _is_sparse_boundary_row(row: dict[str, Any], headers: list[str]) -> bool:
    """Match the captured M helper's at-most-one-nonblank row predicate.

    Cell errors make the M predicate fail inside ``try ... otherwise false``,
    so those rows stop boundary trimming and remain in the table.
    """
    meaningful = 0
    for header in headers:
        value = row[header]
        if is_cell_error(value):
            return False
        if value is None or (isinstance(value, str) and not value.strip()):
            continue
        meaningful += 1
        if meaningful > 1:
            return False
    return True


def _promote_headers(
    candidate: ImportCandidate,
    promote_all_scalars: bool = True,
    keep_spaces: bool = False,
) -> ImportCandidate:
    """Use the first data row's values as unique column names."""
    if not candidate.rows:
        raise TransformationError(
            "Cannot use the first row as headers because the table has no data rows."
        )
    first_row_values = [candidate.rows[0][header] for header in candidate.headers]
    header_error = next((value for value in first_row_values if is_cell_error(value)), None)
    if header_error is not None:
        raise TransformationError(
            f"Cannot promote headers because the first row contains an error: {header_error.message}"
        )
    header_values = [
        (
            "true" if value is True else "false" if value is False
            else cell_to_text(value)
        )
        if (
            promote_all_scalars
            or isinstance(value, str)
            or (
                isinstance(value, (int, float, Decimal))
                and not isinstance(value, bool)
            )
        )
        else f"Column{index + 1}"
        for index, value in enumerate(first_row_values)
    ]
    promoted = normalize_promoted_headers(header_values, len(candidate.headers), keep_spaces=keep_spaces)
    rows = [
        lineaged_row({
            new_header: row[old_header]
            for old_header, new_header in zip(candidate.headers, promoted)
        }, row)
        for row in candidate.rows[1:]
    ]
    return ImportCandidate(
        kind=candidate.kind,
        headers=promoted,
        rows=rows,
        options=candidate.options,
        notices=candidate.notices,
        source_id=candidate.source_id,
    )


_TEXT_ONLY_OPS = frozenset(
    {"trim_text", "clean_text", "lowercase_text", "uppercase_text", "proper_case_text", "reverse_text"}
)


class _NonTextCell(str):
    """A number, date or true/false cell that Demote Headers moved into a column with no type (OI-317)."""

    kind = ""  # the column type it came from


def _mark_non_text_cells(candidate: ImportCandidate, types: dict[str, str]) -> None:
    typed = [c for c in candidate.headers if types.get(c, "text") not in {"text", "any"}]
    for row in candidate.rows:
        for column in typed:
            if isinstance(row[column], str) and row[column].strip(" "):
                row[column] = _NonTextCell(row[column])
                row[column].kind = types[column]


def _not_text_error(value: Any, column_type: str, power_bi: bool = False) -> PowerQueryCellError:
    shown = cell_to_text(value)
    if power_bi and isinstance(value, bool):  # UX25.B1: a read cell is quoted as its imported text was
        shown = value = "true" if value else "false"
    elif power_bi and isinstance(value, datetime):
        shown = value = value.isoformat(sep=" ")
    if column_type == "date":  # Power BI writes the M literal (oi317_Trim answer)
        try:
            day = date.fromisoformat(shown)
            shown = f"#date({day.year}, {day.month}, {day.day})"
        except ValueError:
            pass
    return PowerQueryCellError("Expression.Error", f"We cannot convert the value {shown} to type Text.", value=str(value))


def _refuse_non_text_cells(
    candidate: ImportCandidate, column: str, column_type: str, *, power_bi: bool = False
) -> None:
    """Power BI (oi317_* answers): a text function gives an Error cell for a number, date or true/false; null stays."""
    typed = column_type not in {"text", "any"}
    for row in candidate.rows:
        value = row[column]
        if value is None or is_cell_error(value):
            continue
        if typed and value == "":
            row[column] = None
        elif typed or not isinstance(value, str) or isinstance(value, _NonTextCell):
            row[column] = _not_text_error(
                value, value.kind if isinstance(value, _NonTextCell) else column_type, power_bi)


def _name_time_headers(first_row: dict[str, Any], types: dict[str, str]) -> None:
    """OI-406 (tests/pq_ribbon_hunt_answers.json R059): a time value names its column "8:30 AM". Only whole minutes
    of the morning hours 01-11 are measured; any other time keeps its text."""
    for column, column_type in types.items():
        match = re.fullmatch(r"(0?[1-9]|1[01]):([0-5][0-9])(:00)?", str(first_row.get(column, "")))
        if column_type == "time" and match:
            first_row[column] = f"{int(match[1])}:{match[2]} AM"


def _demote_headers(candidate: ImportCandidate) -> ImportCandidate:
    """Move column names into a new first row and assign default names."""
    headers = [f"Column{index}" for index in range(1, len(candidate.headers) + 1)]
    rows = [
        lineaged_row({
            header: old_header
            for header, old_header in zip(headers, candidate.headers)
        }),
        *(
            lineaged_row({
                new_header: row[old_header]
                for old_header, new_header in zip(candidate.headers, headers)
            }, row)
            for row in candidate.rows
        ),
    ]
    return ImportCandidate(
        kind=candidate.kind,
        headers=headers,
        rows=rows,
        options=candidate.options,
        notices=candidate.notices,
        source_id=candidate.source_id,
    )


def _transpose_table(candidate: ImportCandidate) -> ImportCandidate:
    """Transpose table cells, dropping the original headers like Table.Transpose."""
    if not candidate.rows:
        raise TransformationError("Cannot transpose a table with no data rows.")
    output_column_count = len(candidate.rows)
    if output_column_count > MAX_COLUMNS:
        raise TransformationError(
            f"Transposing exceeds the {MAX_COLUMNS}-column import limit."
        )
    if len(candidate.headers) * output_column_count > MAX_CELLS:
        raise TransformationError(
            f"Transposing exceeds the {MAX_CELLS:,}-cell import limit."
        )

    headers = [f"Column{index}" for index in range(1, output_column_count + 1)]
    rows = []
    for old_header in candidate.headers:
        values = [row[old_header] for row in candidate.rows]
        rows.append(lineaged_row(
            dict(zip(headers, values)), *candidate.rows
        ))
    return ImportCandidate(
        kind=candidate.kind,
        headers=headers,
        rows=rows,
        options=candidate.options,
        notices=candidate.notices,
        source_id=candidate.source_id,
    )


def _reorder_columns(candidate: ImportCandidate, columns: list[str]) -> ImportCandidate:
    """Reorder named columns within their existing header positions."""
    headers = _reordered_headers(candidate.headers, columns)
    return ImportCandidate(
        kind=candidate.kind,
        headers=headers,
        rows=[lineaged_row({header: row[header] for header in headers}, row) for row in candidate.rows],
        options=candidate.options,
        notices=candidate.notices,
        source_id=candidate.source_id,
    )


def _reordered_headers(headers: list[str], columns: list[str]) -> list[str]:
    """Apply Power Query's partial column-order semantics to a header list."""
    for column in columns:
        _column_index(headers, column)
    selected = set(columns)
    slots = [index for index, header in enumerate(headers) if header in selected]
    reordered = list(headers)
    for index, column in zip(slots, columns):
        reordered[index] = column
    return reordered


def _fill_values(
    candidate: ImportCandidate, columns: list[str], *, fill_down: bool, blank_is_null: set[str] = frozenset(),
    read_rows: list[dict[str, Any]] | None = None,
) -> ImportCandidate:
    """Propagate adjacent non-empty values through selected columns.

    A blank is decided on ``read_rows`` (the same rows as values); the cell that is copied is the candidate's own."""
    for column in columns:
        _column_index(candidate.headers, column)
        source_value = None
        has_source_value = False
        pairs = list(zip(candidate.rows, candidate.rows if read_rows is None else read_rows))
        for row, read_row in pairs if fill_down else reversed(pairs):
            value = read_row[column]
            if value is not None and not (value == "" and column in blank_is_null):
                source_value = row[column]
                has_source_value = True
            elif has_source_value:
                row[column] = source_value
    return candidate


def _expand_nested_column(candidate: ImportCandidate, step: dict[str, Any]) -> ImportCandidate:
    """UX6.3: Table.ExpandRecordColumn / ExpandTableColumn / ExpandListColumn and the list "Extract Values" over nested cells.

    Rules follow the measured engine (analytics_studio/m_engine/table_fns.py): a null cell gives null in every new
    column; a record field the record lacks is null; a null or empty table or list keeps the row once with nulls; a
    nested table with n rows gives n rows. The new columns take the place of the expanded one.
    """
    op = step["op"]
    column = step["column"]
    position = _column_index(candidate.headers, column)

    def refuse(value: Any, wanted: str) -> TransformationError:
        return TransformationError(f"Column {column!r} holds a value that is not a {wanted}; it cannot be expanded.")

    def check_size(count: int, width: int) -> None:
        if count > _row_limit():
            raise TransformationError(f"Expanding {column!r} exceeds the {_row_limit():,}-row limit.")
        if count * width > MAX_CELLS:
            raise TransformationError(f"Expanding {column!r} exceeds the {MAX_CELLS:,}-cell limit.")

    if op in {"expand_list_to_rows", "extract_list_values"}:
        rows: list[dict[str, Any]] = []
        for row in candidate.rows:
            cell = row[column]
            if cell is not None and not is_cell_error(cell) and not isinstance(cell, NestedList):
                raise refuse(cell, "list")
            if op == "extract_list_values":
                joined = lineaged_row(row, row)
                if isinstance(cell, NestedList):
                    if any(is_nested_cell(item) for item in cell):
                        raise TransformationError(
                            f"Column {column!r} holds lists of lists or records; Extract Values needs plain values."
                        )
                    joined[column] = step["delimiter"].join(cell_to_text(item) for item in cell)
                rows.append(joined)
                continue
            items = list(cell) if isinstance(cell, NestedList) and cell else [cell if cell is not None else None]
            if isinstance(cell, NestedList) and not cell:
                items = [None]  # measured (engine): an empty list keeps the row once with null
            check_size(len(rows) + len(items), len(candidate.headers))
            for item in items:
                expanded = lineaged_row(row, row)
                expanded[column] = item
                rows.append(expanded)
        return ImportCandidate(
            kind=candidate.kind, headers=list(candidate.headers), rows=rows, options=candidate.options,
            notices=candidate.notices, source_id=candidate.source_id,
        )

    fields, new_names = step["fields"], step["new_names"]
    others = [header for header in candidate.headers if header != column]
    clash = [name for name in new_names if name in others]
    if clash:
        raise TransformationError(f"Cannot expand {column!r}: column {clash[0]!r} already exists.")
    headers = [*candidate.headers[:position], *new_names, *candidate.headers[position + 1:]]
    rows = []
    for row in candidate.rows:
        cell = row[column]
        if cell is None:
            pieces: list[list[Any]] = [[None] * len(fields)]
        elif is_cell_error(cell):
            pieces = [[cell] * len(fields)]
        elif op == "expand_record_column":
            if not isinstance(cell, NestedRecord):
                raise refuse(cell, "record")
            pieces = [[cell.get(field) for field in fields]]
        else:
            if not isinstance(cell, NestedTable):
                raise refuse(cell, "table")
            pieces = [[nested.get(field) for field in fields] for nested in cell] or [[None] * len(fields)]
        check_size(len(rows) + len(pieces), len(headers))
        for piece in pieces:
            values = {key: value for key, value in row.items() if key != column}
            values.update(zip(new_names, piece))
            ordered = {header: values[header] for header in headers}
            rows.append(lineaged_row(ordered, row))
    return ImportCandidate(
        kind=candidate.kind, headers=headers, rows=rows, options=candidate.options,
        notices=candidate.notices, source_id=candidate.source_id,
    )


def _duplicate_column(
    candidate: ImportCandidate, column: str, new_name: str
) -> ImportCandidate:
    """Append a copy of a column, retaining its values in row order."""
    _column_index(candidate.headers, column)
    if new_name in candidate.headers:
        raise TransformationError(
            f"Cannot duplicate {column!r}: output column {new_name!r} already exists."
        )
    headers = [*candidate.headers, new_name]
    rows = [
        lineaged_row({**row, new_name: row[column]}, row)
        for row in candidate.rows
    ]
    return ImportCandidate(
        kind=candidate.kind,
        headers=headers,
        rows=rows,
        options=candidate.options,
        notices=candidate.notices,
        source_id=candidate.source_id,
    )


def _add_index_column(
    candidate: ImportCandidate,
    new_name: str,
    start: int,
    increment: int,
) -> ImportCandidate:
    """Append a replayable whole-number index to the current row order."""
    if new_name in candidate.headers:
        raise TransformationError(
            f"Cannot add index column: output column {new_name!r} already exists."
        )
    if len(candidate.headers) >= MAX_COLUMNS:
        raise TransformationError(
            f"Adding an index column exceeds the {MAX_COLUMNS}-column limit."
        )
    if len(candidate.rows) * (len(candidate.headers) + 1) > MAX_CELLS:
        raise TransformationError(
            f"Adding an index column exceeds the {MAX_CELLS:,}-cell limit."
        )
    if candidate.rows:
        last_value = start + (len(candidate.rows) - 1) * increment
        if not MIN_INDEX_VALUE <= last_value <= MAX_INDEX_VALUE:
            raise TransformationError(
                "Index column values must stay within the signed 64-bit whole-number range."
            )

    rows = [
        lineaged_row({**row, new_name: start + row_index * increment}, row)
        for row_index, row in enumerate(candidate.rows)
    ]
    return ImportCandidate(
        kind=candidate.kind,
        headers=[*candidate.headers, new_name],
        rows=rows,
        options=candidate.options,
        notices=candidate.notices,
        source_id=candidate.source_id,
    )


# Every cell check in this module is on a step's result, so it uses the step limit; the file readers keep the import limit.
MAX_CELLS = MAX_STEP_CELLS
# always supported: no need to look at each value (UX26.B3: a date column no longer costs a call per cell)
_PLAIN_CELL_TYPES = frozenset({str, int, bool, type(None), date, datetime, time, timedelta})


def _validate_candidate(candidate: ImportCandidate) -> None:
    if not isinstance(candidate, ImportCandidate):
        raise TransformationError("A parsed import candidate is required.")
    if not isinstance(candidate.kind, str) or not candidate.kind:
        raise TransformationError("The import candidate has an invalid source kind.")
    if not isinstance(candidate.options, dict) or not isinstance(candidate.notices, list):
        raise TransformationError("The import candidate metadata is invalid.")
    if any(not isinstance(notice, str) for notice in candidate.notices):
        raise TransformationError("The import candidate notices must be text.")
    _check_candidate_limits(candidate.headers, candidate.rows)


def _check_candidate_limits(headers: Any, rows: Any, max_cells: int | None = None) -> None:
    if not isinstance(headers, list) or not headers or any(
        not isinstance(header, str) or not header.strip() for header in headers
    ):
        raise TransformationError("The import candidate must have non-empty column names.")
    if len(headers) > MAX_COLUMNS:
        raise TransformationError(f"The table exceeds the {MAX_COLUMNS}-column import limit.")
    if len(set(headers)) != len(headers):
        raise TransformationError("The import candidate has duplicate column names.")
    if not isinstance(rows, list):
        raise TransformationError("The import candidate rows must be a list.")
    limit = _row_limit()
    if len(rows) > limit:
        kind = "import" if limit == MAX_DATA_ROWS else "query result"
        raise TransformationError(f"The table exceeds the {limit:,}-row {kind} limit.")
    max_cells = MAX_CELLS if max_cells is None else max_cells
    if len(rows) * len(headers) > max_cells:
        raise TransformationError(f"The table exceeds the {max_cells:,}-cell import limit.")
    expected = set(headers)
    for row_index, row in enumerate(rows, 1):
        if not isinstance(row, dict) or row.keys() != expected:
            raise TransformationError(f"Import candidate row {row_index} does not match its columns.")
        if _PLAIN_CELL_TYPES.issuperset(map(type, row.values())):
            continue
        if any(
            not is_supported_cell_value(value) for value in row.values()
            if type(value) not in _PLAIN_CELL_TYPES and not (type(value) is Decimal and value.is_finite())
        ):
            raise TransformationError(
                f"Import candidate row {row_index} contains an unsupported cell value "
                "of a kind this app cannot store."
            )


def _column_index(headers: list[str], column: str) -> int:
    try:
        return headers.index(column)
    except ValueError as exc:
        raise TransformationError(f"Column {column!r} does not exist.") from exc


def _parse_row_date_or_datetime(v: Any) -> date | datetime | None:
    if v is None or v == "":
        return None
    if isinstance(v, (datetime, date)):
        return v
    s = str(v).strip()
    if not s:
        return None
    try:
        return date.fromisoformat(s)
    except ValueError:
        pass
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        pass
    return None


def _to_comparable_datetime(val: date | datetime) -> datetime:
    if isinstance(val, datetime):
        return val
    return datetime.combine(val, datetime.min.time())


_TEMPORAL_TYPES = frozenset({"date", "datetime", "time"})


def _temporal_key(value: Any, column_type: str) -> datetime | time | None:
    """What an ordered filter compares on a date, date/time or time column; None for a cell that is no such value."""
    if isinstance(value, str):
        value = _read_cell(value, column_type, 1, "")
    if column_type == "time":
        return value if isinstance(value, time) else None
    if isinstance(value, date):
        value = value if isinstance(value, datetime) else datetime.combine(value, time.min)
        return _to_comparable_datetime(value)
    return None


def _ordered_expected(value: Any, column_type: str | None) -> Any:
    """The bound of Greater than / Less than: a date or time on such a ``power_bi`` column (OI-641), else a number."""
    if column_type in _TEMPORAL_TYPES:
        key = _temporal_key(value, column_type)
        if key is not None:
            return key
    return _parse_number(value)


def _filter_rows(
    rows: list[dict[str, str]], column: str, operator: str, expected: str, *, power_bi: bool = False,
    column_type: str | None = None,
) -> list[dict[str, str]]:
    if operator in {"is_earliest", "is_latest"}:
        parsed_items: list[tuple[datetime, dict[str, str]]] = []
        for row in rows:
            val = row[column]
            if is_cell_error(val):
                continue
            parsed = _parse_row_date_or_datetime(val)
            if parsed is not None:
                parsed_items.append((_to_comparable_datetime(parsed), row))
        if not parsed_items:
            return []
        if operator == "is_earliest":
            target_dt = min(item[0] for item in parsed_items)
        else:
            target_dt = max(item[0] for item in parsed_items)
        return [row for dt, row in parsed_items if dt == target_dt]

    if operator in _DATE_FILTER_OPERATORS:
        parsed_expected = _parse_row_date_or_datetime(expected)
        prepared_expected = _to_comparable_datetime(parsed_expected) if parsed_expected is not None else None
    elif operator in _NUMERIC_FILTER_OPERATORS:
        prepared_expected = _ordered_expected(expected, column_type)
    else:
        prepared_expected = expected

    return [
        row
        for row_index, row in enumerate(rows, 1)
        if _filter_value_matches(
            row[column], column, operator, prepared_expected, row_index, power_bi
        )
    ]


def _filter_rows_advanced(
    rows: list[dict[str, str]],
    headers: list[str],
    clauses: list[dict[str, str]],
    *,
    power_bi: bool = False,
    column_types: dict[str, str] | None = None,
) -> list[dict[str, str]]:
    prepared_clauses: list[tuple[str, str, Any, str]] = []
    for clause in clauses:
        column = clause["column"]
        _column_index(headers, column)
        operator = clause["operator"]
        value = clause["value"]
        if operator in _DATE_FILTER_OPERATORS:
            parsed_dt = _parse_row_date_or_datetime(value)
            expected: Any = _to_comparable_datetime(parsed_dt) if parsed_dt is not None else None
        elif operator in _NUMERIC_FILTER_OPERATORS:
            expected = _ordered_expected(value, (column_types or {}).get(column))
        else:
            expected = value
        prepared_clauses.append((column, operator, expected, clause["join"]))

    filtered: list[dict[str, str]] = []
    for row_index, row in enumerate(rows, 1):
        completed_or_groups: list[bool] = []
        current_and_group: list[bool] = []
        for clause_index, (column, operator, expected, join) in enumerate(prepared_clauses):
            matched = _filter_value_matches(
                row[column], column, operator, expected, row_index, power_bi
            )
            if clause_index == 0 or join == "and":
                current_and_group.append(matched)
            else:
                completed_or_groups.append(all(current_and_group))
                current_and_group = [matched]
        completed_or_groups.append(all(current_and_group))
        if any(completed_or_groups):
            filtered.append(row)
    return filtered


def _filter_value_matches(
    value: Any,
    column: str,
    operator: str,
    expected: Any,
    row_index: int,
    power_bi: bool = False,
) -> bool:
    if is_cell_error(value):
        if operator in _DATE_FILTER_OPERATORS:
            return False
        raise TransformationError(
            f"Cannot evaluate row {row_index} of column {column!r}: {value.message}"
        )
    if operator in _DATE_FILTER_OPERATORS:
        if value is None or value == "":
            return False
        parsed_val = _parse_row_date_or_datetime(value)
        if parsed_val is None or expected is None:
            return False
        val_dt = _to_comparable_datetime(parsed_val)
        if operator == "date_before":
            return val_dt < expected
        if operator == "date_after":
            return val_dt > expected
        if operator == "date_on_or_after":
            return val_dt >= expected
        if operator == "date_on_or_before":
            return val_dt <= expected
    if operator in _NUMERIC_FILTER_OPERATORS:
        if value is None or value == "":
            return False
        if isinstance(expected, (datetime, time)):
            number = _temporal_key(value, "time" if isinstance(expected, time) else "datetime")
            if number is None:
                raise TransformationError(
                    f"Value {value_in_words(value)} in row {row_index} of column {column!r} is not a valid date or time."
                )
        else:
            number = _parse_row_number(value, row_index, column)
        if not isinstance(expected, (Decimal, datetime, time)):
            raise TransformationError(f"Unsupported filter operator {operator!r}.")
        if operator == "greater_than":
            return number > expected
        if operator == "greater_than_or_equal":
            return number >= expected
        if operator == "less_than":
            return number < expected
        if operator == "less_than_or_equal":
            return number <= expected
    elif operator == "equals":
        return _filter_values_equal(value, expected)
    elif operator == "not_equals":
        return not _filter_values_equal(value, expected)
    elif operator == "is_null":
        return value is None
    elif operator == "is_not_null":
        return value is not None
    elif operator == "is_blank":
        return value is None or value == ""
    elif operator == "is_not_blank":
        return value is not None and value != ""
    elif operator == "contains":
        return str(expected) in _column_text(value, power_bi)
    elif operator == "does_not_contain":
        return str(expected) not in _column_text(value, power_bi)
    elif operator == "begins_with":
        return _column_text(value, power_bi).startswith(str(expected))
    elif operator == "does_not_begin_with":
        return not _column_text(value, power_bi).startswith(str(expected))
    elif operator == "ends_with":
        return _column_text(value, power_bi).endswith(str(expected))
    elif operator == "does_not_end_with":
        return not _column_text(value, power_bi).endswith(str(expected))
    raise TransformationError(f"Unsupported filter operator {operator!r}.")


def _text_is_number(text: str, number: Decimal) -> bool:
    try:
        return _parse_number(text) == number
    except TransformationError:
        return False


def _replace_cell_matches_value(cell: Any, expected: Any) -> bool:
    """Exact-kind equality matching for replace_value with replacer='value'."""
    if expected is None:
        return cell is None
    if cell is None:
        return False
    # None never matches non-null
    if isinstance(expected, bool):
        return isinstance(cell, bool) and cell == expected
    if isinstance(cell, bool):
        return False
    if isinstance(expected, (int, float, Decimal)):
        if not isinstance(cell, (int, float, Decimal)):
            return False
        try:
            return _parse_number(cell) == _parse_number(expected)
        except TransformationError:
            return False
    if isinstance(expected, str):
        if isinstance(cell, str):
            return cell == expected
        if isinstance(cell, (date, datetime)):
            # If expected is ISO string, compare against cell's string representation
            cell_iso = cell_to_text(cell)
            if cell_iso == expected:
                return True
            parsed_expected = _parse_row_date_or_datetime(expected)
            if parsed_expected is not None:
                if isinstance(cell, datetime) and isinstance(parsed_expected, datetime):
                    return cell == parsed_expected
                if isinstance(cell, date) and not isinstance(cell, datetime) and isinstance(parsed_expected, date) and not isinstance(parsed_expected, datetime):
                    return cell == parsed_expected
            return False
        return False
    if isinstance(cell, (date, datetime)) and isinstance(expected, (date, datetime)):
        return cell == expected
    return cell == expected


def _filter_values_equal(value: Any, expected: str | Decimal) -> bool:
    if value is None:
        return False
    if is_cell_error(value):
        return False
    if isinstance(value, bool):
        if not isinstance(expected, str) or expected.strip().casefold() not in {"true", "false"}:
            return False
        return value == (expected.strip().casefold() == "true")
    if isinstance(value, (int, float, Decimal)):
        try:
            return _parse_number(value) == _parse_number(expected)
        except TransformationError:
            return False
    if isinstance(value, (date, datetime, time)):
        return cell_to_text(value) == expected
    return value == expected


def _sort_rows(
    rows: list[dict[str, Any]],
    column: str,
    direction: str,
    *,
    case_sensitive: bool = False,
    empties_first_ascending: bool = False,
    as_text: bool = False,
) -> list[dict[str, Any]]:
    """Sort rows by one column; error cells always go last.

    ``as_text`` (the column's type is text): text cells are compared as text even when they all look like numbers
    (measured, tests/pq_ux18_answers.json ux18_4). Cells that are not text are ordered as before.

    Empty cells (None or "") keep their original order. Power BI's Sort Rows step puts
    them FIRST when ascending and LAST when descending (measured, TASK 80). The pivot keeps
    the default (empties last in both directions) and is not changed by that rule.
    Power BI fails the whole step on error cells; that is not handled here.
    """
    non_empty = [
        row for row in rows
        if row[column] is not None and row[column] != "" and not is_cell_error(row[column])
    ]
    empty = [row for row in rows if row[column] is None or row[column] == ""]
    errors = [row for row in rows if is_cell_error(row[column])]
    values = [row[column] for row in non_empty]
    keys: list[Any] | None = None
    if not (as_text and all(isinstance(value, str) for value in values)):
        try:
            keys = [_parse_number(value) for value in values]
        except TransformationError:
            keys = None
    if keys is None:
        keys = (
            [cell_to_text(value) for value in values]
            if case_sensitive
            else [cell_to_text(value).casefold() for value in values]
        )
    order = sorted(range(len(keys)), key=keys.__getitem__, reverse=direction == "desc")
    ordered = [non_empty[index] for index in order]
    if empties_first_ascending and direction == "asc":
        return empty + ordered + errors
    return ordered + empty + errors


def _sort_rows_by_columns(
    rows: list[dict[str, str]],
    headers: list[str],
    sorts: list[dict[str, str]],
    types: dict[str, str],
) -> list[dict[str, str]]:
    """Apply stable sorts from the lowest-priority key up to the primary key."""
    ordered = rows
    for sort in reversed(sorts):
        column = sort["column"]
        _column_index(headers, column)
        ordered = _sort_rows(
            ordered,
            column,
            sort["direction"],
            case_sensitive=True,
            empties_first_ascending=True,
            as_text=types.get(column) == "text",
        )
    return ordered


# Whitespace-only text that Power BI turns into null for whole and decimal numbers (measured in Power BI, TASK 69):
# U+0009-U+000D, U+0085, U+00A0, U+1680, U+2000-U+200A, U+2028, U+2029, U+202F, U+205F, U+3000 and U+0020.
# Written out on purpose: str.isspace() also takes U+001C-U+001F, which Power BI does not treat as whitespace.
_POWER_BI_NULL_WHITESPACE = frozenset(
    "\t\n\x0b\x0c\r\x85\xa0 "
    + "".join(chr(code) for code in range(0x2000, 0x200B))
    + "    　 "
)
_POWER_BI_NULL_TEXT_TYPES = frozenset(
    {"whole_number", "decimal_number", "boolean", "date", "datetime"}
)
_POWER_BI_NULL_WHITESPACE_TYPES = frozenset({"whole_number", "decimal_number"})


def _convert_null_cell(source: str, target_type: str) -> bool:
    """Return True when a text cell becomes null (not an error cell) in a typed column.

    Power BI (measured, TASK 69): the empty text, text of only U+0020 spaces, and ``null`` in any letter case with
    U+0020 spaces around it give null for whole, decimal, boolean, date and datetime. Whole and decimal numbers also
    take text made only of the whitespace set above. Other padding (tab, no-break space, newline) around ``null`` is an
    error, and so is whitespace-only text for boolean, date and datetime. Text, any and time never use this rule."""
    if target_type not in _POWER_BI_NULL_TEXT_TYPES:
        return False
    core = source.strip(" ")
    if core == "" or core.casefold() == "null":
        return True
    if target_type in _POWER_BI_NULL_WHITESPACE_TYPES:
        return all(character in _POWER_BI_NULL_WHITESPACE for character in source)
    return False



def _convert_column(rows: list[dict[str, Any]], column: str, target_type: str) -> None:
    target_type = canonical_column_type(target_type)
    converted_values: list[Any] = []
    done: dict[str, Any] = {}  # UX25.B6: an equal text converts to the same value; failures are never kept
    for row_index, row in enumerate(rows, 1):
        value = row[column]
        if type(value) is str and value in done:
            converted_values.append(done[value])
            continue
        # UX26.B3: a finite non-zero Decimal is its own decimal number (zero and overflow take the long way below)
        if type(value) is Decimal and target_type == "decimal_number" and value.is_finite() and 0.0 < abs(float(value)) < math.inf:
            converted_values.append(value)
            continue
        # UX26.B3: a value that already is a whole number or a date of that step's type converts to itself
        if (type(value) is int and target_type == "whole_number" and -(1 << 63) <= value < (1 << 63)) or (
                type(value) is date and target_type == "date"):
            converted_values.append(value)
            continue
        if is_nonfinite_cell(value) and target_type == "decimal_number":
            converted_values.append(value)  # OI-051: stays the NaN cell
            continue
        if is_nonfinite_cell(value) and target_type != "any":
            raise UnsupportedTextConversion(
                f"Column {column} holds NaN or Infinity. Changing it to another "
                "type is not measured yet, so this step is not applied.")
        if isinstance(value, str) and (
            _convert_null_cell(value, target_type)
            or (target_type == "time" and not value.strip(" "))  # OI-392: oi392_change, a blank text cell is null
        ):
            converted_values.append(None)
            continue
        try:
            converted = _convert_value(value, target_type, row_index, column)
            converted_values.append(converted)
            if type(value) is str:
                done[value] = converted
        except UnsupportedTextConversion:
            raise  # UX7.3 C: a value the engine has no measured answer for refuses the step
        except TransformationError as exc:
            converted_values.append(PowerQueryCellError(
                reason="DataFormat.Error",
                message=str(exc),
                value=value,
                target_type=target_type,
                row=row_index,
                source_rows=tuple(getattr(row, "source_rows", ())),
                source_rows_truncated=bool(
                    getattr(row, "source_rows_truncated", False)
                ),
            ))
    for row, value in zip(rows, converted_values):
        row[column] = value


def _conversion_diagnostics_error(
    column: str,
    target_type: str,
    diagnostics: list[dict[str, Any]],
    error_count: int,
    culture: str | None = None,
) -> TransformationError:
    first = diagnostics[0]
    culture_text = f" using culture {culture}" if culture else ""
    message = (
        f"Cannot convert value {_conversion_diagnostic_value(first['value'])} "
        f"in row {first['row']} "
        f"of column {_conversion_diagnostic_value(column)} "
        f"to {target_type}{culture_text}."
    )
    if error_count > 1:
        other_errors = diagnostics[1:]
        message += f" {error_count} conversion errors total."
        if other_errors:
            examples = "; ".join(
                f"row {item['row']} value {_conversion_diagnostic_value(item['value'])}"
                for item in other_errors
            )
            message += f" Other failing rows: {examples}."
        if error_count > len(diagnostics):
            message += (
                f" Showing the first {len(diagnostics)} of {error_count} errors."
            )
    message += " Row numbers are 1-based in the input to this step."
    return TransformationError(
        message,
        row_diagnostics=diagnostics,
        error_count=error_count,
    )


def _conversion_diagnostic_value(value: str) -> str:
    if len(value) <= MAX_CONVERSION_DIAGNOSTIC_VALUE_CHARS:
        return repr(value)
    prefix = value[:MAX_CONVERSION_DIAGNOSTIC_VALUE_CHARS - 1]
    return f"{prefix!r}…"


def _canonical_culture(culture: str) -> str:
    """Validate and store a Babel/CLDR locale as a stable BCP-47-like ID."""
    normalized = culture.strip().replace("_", "-")
    try:
        locale = Locale.parse(normalized, sep="-")
    except (UnknownLocaleError, ValueError) as exc:
        raise TransformationError(
            f"Culture {culture!r} is not recognized. Use a locale ID such as en-US, en-GB, or de-DE."
        ) from exc
    return str(locale).replace("_", "-")


def _locale_period_tokens(locale: Locale) -> list[tuple[str, str]]:
    tokens = {"am": "am", "pm": "pm"}
    for period in ("am", "pm"):
        label = locale.periods.get(period)
        if label:
            tokens[" ".join(label.split()).casefold()] = period
    return sorted(tokens.items(), key=lambda item: len(item[0]), reverse=True)


def _locale_datetime_time_match(value: str, locale: Locale) -> re.Match[str] | None:
    marker_patterns = [
        r"\s*".join(re.escape(part) for part in token.split())
        for token, _period in _locale_period_tokens(locale)
    ]
    marker_suffix = rf"(?:\s*(?:{'|'.join(marker_patterns)}))?"
    return re.search(
        rf"{_LOCALE_CLOCK_PATTERN}{marker_suffix}\s*$",
        value,
        flags=re.IGNORECASE,
    )


def _parse_locale_time(value: str, locale: Locale) -> time:
    normalized = " ".join(value.strip().split())
    period = None
    folded = normalized.casefold()
    for token, period_kind in _locale_period_tokens(locale):
        if not folded.endswith(token):
            continue
        prefix = normalized[:-len(token)].rstrip()
        if prefix and not prefix[-1].isalpha():
            normalized, period = prefix, period_kind
            break

    microsecond = 0
    fraction = re.search(r"(?<=\d)[.,](\d+)$", normalized)
    if fraction is not None:
        digits = fraction.group(1)
        if len(digits) > 6:
            raise ValueError
        microsecond = int((digits + "000000")[:6])
        normalized = normalized[:fraction.start()]

    parsed = parse_time(normalized, locale=locale)
    if period is not None:
        if not 1 <= parsed.hour <= 12:
            raise ValueError
        hour = parsed.hour % 12 + (12 if period == "pm" else 0)
        parsed = parsed.replace(hour=hour)
    if fraction is not None:
        parsed = parsed.replace(microsecond=microsecond)
    return parsed


def _convert_column_using_locale(
    rows: list[dict[str, Any]], column: str, target_type: str, culture: str
) -> None:
    target_type = canonical_column_type(target_type)
    locale = Locale.parse(culture.replace("-", "_"))
    converted_values: list[Any] = []
    for row_index, row in enumerate(rows, 1):
        value = row[column]
        try:
            converted_values.append(
                _convert_value_using_locale(value, target_type, locale)
            )
        except UnsupportedTextConversion:
            raise
        except (DecimalException, IndexError, OverflowError, ValueError):
            converted_values.append(PowerQueryCellError(
                reason="DataFormat.Error",
                message=(
                    f"Cannot convert value {_conversion_diagnostic_value(cell_to_text(value))} "
                    f"in row {row_index} of column "
                    f"{_conversion_diagnostic_value(column)} to {target_type} "
                    f"using culture {culture}."
                ),
                value=value,
                target_type=target_type,
                culture=culture,
                row=row_index,
                source_rows=tuple(getattr(row, "source_rows", ())),
                source_rows_truncated=bool(
                    getattr(row, "source_rows_truncated", False)
                ),
            ))
    for row, value in zip(rows, converted_values):
        row[column] = value


def _decimal_number_text(number: Decimal) -> str:
    double_value = float(number)
    if not math.isfinite(double_value):
        raise ValueError
    if double_value == 0.0:
        return "-0" if number.is_signed() else "0"
    return str(number)


def _int64_number_text(number: Decimal) -> str:
    rounded = number.to_integral_value(rounding=ROUND_HALF_EVEN)
    if rounded < -(1 << 63) or rounded > (1 << 63) - 1:
        raise ValueError
    return str(int(rounded))


# --- Text to number, logical, date, datetime and time (LOC1: measured Power BI answers) ---
# Five cultures are measured (en-US, en-GB, en-IN, de-DE, fr-FR). Plain Changed Type reads text as en-US, as the
# Power BI answers do. A text shape the answers do not settle is refused (UnsupportedTextConversion); a value Power BI
# rejects is a cell error (plain ValueError inside the converter, a DataFormat.Error cell in the column).


class UnsupportedTextConversion(TransformationError):
    """Text the Power BI answers do not settle. The whole Changed Type step is refused, never guessed."""


def _refuse_text(text: str, target_type: str) -> UnsupportedTextConversion:
    return UnsupportedTextConversion(
        f"Value {_conversion_diagnostic_value(text)} for {target_type} is not supported by this engine yet."
    )


_EN_MONTH_NAMES = ("january", "february", "march", "april", "may", "june", "july", "august", "september",
                   "october", "november", "december")
_EN_MONTH_ABBREVIATIONS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
_DE_MONTH_NAMES = ("januar", "februar", "märz", "april", "mai", "juni", "juli", "august", "september", "oktober",
                   "november", "dezember")
_DE_MONTH_ABBREVIATIONS = ("jan", "feb", "mär", "apr", "mai", "jun", "jul", "aug", "sep", "okt", "nov", "dez")
_FR_MONTH_NAMES = ("janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre",
                   "novembre", "décembre")
_FR_MONTH_ABBREVIATIONS = ("janv", "févr", "mars", "avr", "mai", "juin", "juil", "août", "sept", "oct", "nov", "déc")
_EN_WEEKDAYS = {"monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3, "friday": 4, "saturday": 5, "sunday": 6,
                "mon": 0, "tue": 1, "tues": 1, "wed": 2, "thu": 3, "thur": 3, "thurs": 3, "fri": 4, "sat": 5,
                "sun": 6}
# Two-digit years Power BI answered: 30 is 2030, 50 is 1950. Other two-digit years are unmeasured: refused.
_MEASURED_TWO_DIGIT_YEARS = {"00": 2000, "24": 2024, "29": 2029, "30": 2030, "50": 1950, "99": 1999}
_TEXT_TIME_PATTERN = r"[0-9]{1,2}:[0-9]{2}(?::[0-9]{2}(?:\.[0-9]+)?)?(?:\s*(?:AM|PM))?"
_TEXT_DATETIME_RE = re.compile(
    rf"(?:(?P<date>.+?)(?:\s*,\s*|\s+|(?<=[0-9])(?-i:T)))?(?P<time>{_TEXT_TIME_PATTERN})"
    r"(?P<zone>Z|[+-][0-9]{2}(?::?[0-9]{2})?)?",
    re.IGNORECASE,
)
_TEXT_ISO_HOUR_RE = re.compile(r"([0-9]{4}-[0-9]{2}-[0-9]{2})(?-i:T)([0-9]{2})")
_TEXT_TIME_PARTS_RE = re.compile(
    r"([0-9]{1,2}):([0-9]{2})(?::([0-9]{2})(?:\.([0-9]+))?)?(?:\s*(AM|PM))?", re.IGNORECASE
)
_TEXT_YMD_RE = re.compile(r"([0-9]{4})([-/.])([0-9]{1,2})\2([0-9]{1,2})")
_TEXT_YMD8_RE = re.compile(r"([0-9]{4})([0-9]{2})([0-9]{2})")
_TEXT_DMY_RE = re.compile(r"([0-9]{1,2})([-/. ])([0-9]{1,2})\2([0-9]{2}|[0-9]{4})")


@dataclasses.dataclass(frozen=True)
class _TextCulture:
    day_first: bool
    decimal: str
    group: str
    currency: str
    month_words: tuple[tuple[str, int], ...]


def _month_word_table(*name_lists: tuple[str, ...]) -> tuple[tuple[str, int], ...]:
    words: dict[str, int] = {}
    for names in name_lists:
        for number, name in enumerate(names, 1):
            words.setdefault(name.casefold(), number)
    return tuple(sorted(words.items(), key=lambda item: -len(item[0])))


_TEXT_CULTURES = {
    "en_US": _TextCulture(False, ".", ",", "$", _month_word_table(_EN_MONTH_NAMES, _EN_MONTH_ABBREVIATIONS)),
    "en_GB": _TextCulture(True, ".", ",", "£", _month_word_table(_EN_MONTH_NAMES, _EN_MONTH_ABBREVIATIONS)),
    "en_IN": _TextCulture(True, ".", ",", "₹", _month_word_table(_EN_MONTH_NAMES, _EN_MONTH_ABBREVIATIONS)),
    "de_DE": _TextCulture(True, ",", ".", "€", _month_word_table(
        _EN_MONTH_NAMES, _EN_MONTH_ABBREVIATIONS, _DE_MONTH_NAMES, _DE_MONTH_ABBREVIATIONS)),
    "fr_FR": _TextCulture(True, ",", " ", "€", _month_word_table(
        _EN_MONTH_NAMES, _EN_MONTH_ABBREVIATIONS, _FR_MONTH_NAMES, _FR_MONTH_ABBREVIATIONS)),
}


def _text_number(text: str, culture: _TextCulture, target_type: str) -> Decimal | float:
    """Text to a number as Power BI reads it. Raises ValueError for an error cell, refusal for unmeasured text."""
    value = unicodedata.normalize("NFC", text).strip()
    if value == "NaN":
        raise _refuse_text(text, target_type)
    if value == "Infinity":
        raise ValueError
    negative = False
    if len(value) >= 2 and value[0] == "(" and value[-1] == ")":
        negative, value = True, value[1:-1]
    if value.count(culture.currency) > 1 or value.count("%") > 1:
        raise ValueError
    # Measured symbols sit before or after the digits only; a symbol between digits is unmeasured.
    symbols = f"[{re.escape(culture.currency)}%]"
    if re.search(rf"[0-9].*{symbols}.*[0-9]", value, re.DOTALL):
        raise _refuse_text(text, target_type)
    percent = "%" in value
    value = value.replace(culture.currency, "", 1).replace("%", "", 1).strip()
    leading = value[:1] if value[:1] in ("+", "-") else ""
    trailing = value[-1:] if value[-1:] in ("+", "-") else ""
    if int(negative) + bool(leading) + bool(trailing) > 1:
        raise ValueError
    value = value[len(leading):len(value) - len(trailing)] if trailing else value[len(leading):]
    if leading == "-" or trailing == "-":
        negative = True
    if re.search(r"nan|inf", value, re.IGNORECASE):
        raise _refuse_text(text, target_type)
    match = re.fullmatch(r"([^eE]*)(?:[eE]([+-]?[0-9]+))?", value)
    if match is None:
        raise ValueError
    mantissa, exponent = match.group(1), match.group(2) or "0"
    if mantissa.count(culture.decimal) > 1:
        raise ValueError
    whole, _, fraction = mantissa.partition(culture.decimal)
    group = re.escape(culture.group)
    if whole and not re.fullmatch(rf"[0-9]+(?:{group}[0-9]+)*{group}?", whole):
        raise ValueError
    if fraction and not re.fullmatch(r"[0-9]+", fraction):
        raise ValueError
    digits = whole.replace(culture.group, "")
    if not digits and not fraction:
        raise ValueError
    body = digits or "0"
    if fraction:
        body = f"{body}.{fraction}"
    number = Decimal(f"{body}e{exponent}")
    if percent:
        number = number / 100
    return -number if negative else number


def _text_year(year_text: str, text: str) -> int:
    if len(year_text) == 4:
        return int(year_text)
    if year_text in _MEASURED_TWO_DIGIT_YEARS:
        return _MEASURED_TWO_DIGIT_YEARS[year_text]
    raise _refuse_text(text, "date")


def _checked_date(year: int, month: int, day: int) -> date:
    try:
        return date(year, month, day)
    except ValueError as exc:
        raise ValueError from exc


def _text_date_parts(
    date_text: str, culture: _TextCulture, text: str, *, timed: bool, year_only: bool
) -> date:
    # year_only: a date-only target, where "2024" and "January 2024" are measured; timed: a time part follows.
    """Date part of measured text. Raises ValueError for an invalid calendar date, refusal otherwise."""
    value = date_text.strip()
    match = _TEXT_YMD_RE.fullmatch(value)
    if match:
        return _checked_date(int(match[1]), int(match[3]), int(match[4]))
    match = _TEXT_YMD8_RE.fullmatch(value)
    if match and year_only:
        return _checked_date(int(match[1]), int(match[2]), int(match[3]))
    match = _TEXT_DMY_RE.fullmatch(value)
    if match:
        first, second = int(match[1]), int(match[3])
        year = _text_year(match[4], text)
        day, month = (first, second) if culture.day_first else (second, first)
        return _checked_date(year, month, day)
    if year_only and not timed and re.fullmatch(r"[0-9]{4}", value):
        return date(int(value), 1, 1)
    words = "|".join(re.escape(word) for word, _number in culture.month_words)
    english_days = "|".join(sorted((re.escape(name) for name in _EN_WEEKDAYS), key=len, reverse=True))
    named = re.fullmatch(
        rf"(?:(?P<wd>{english_days})\.?,?\s+)?(?:"
        rf"(?P<dm_day>[0-9]{{1,2}})(?:\.\s*|[\s\-]+)(?P<dm_mon>{words})(?:\.\s*|[\s,\-]+)(?P<dm_year>[0-9]{{2}}|[0-9]{{4}})"
        rf"|(?P<md_mon>{words})(?:\.\s*|[\s\-]+)(?P<md_day>[0-9]{{1,2}}),?\s+(?P<md_year>[0-9]{{2}}|[0-9]{{4}})"
        rf"|(?P<my_mon>{words})(?:\.\s*|[\s,\-]+)(?P<my_year>[0-9]{{4}})"
        r")",
        value,
        flags=re.IGNORECASE,
    )
    if named and timed:
        raise _refuse_text(text, "datetime")
    if named:
        lookup = dict(culture.month_words)
        if named.group("dm_day"):
            month, day, year_text = named["dm_mon"], int(named["dm_day"]), named["dm_year"]
        elif named.group("md_day"):
            month, day, year_text = named["md_mon"], int(named["md_day"]), named["md_year"]
        else:
            if not year_only:
                raise _refuse_text(text, "datetime")
            month, day, year_text = named["my_mon"], 1, named["my_year"]
        # IGNORECASE also matches letters such as dotless i that casefold does not map back to the word.
        number = lookup.get(month.casefold())
        if number is None:
            raise _refuse_text(text, "date")
        if named.group("wd"):
            weekday = _EN_WEEKDAYS.get(named["wd"].casefold())
            year = _text_year(year_text, text)
            if _checked_date(year, number, day).weekday() != weekday:
                raise _refuse_text(text, "date")
            return date(year, number, day)
        return _checked_date(_text_year(year_text, text), number, day)
    if not re.search(r"[0-9]", value) and not re.search(
        rf"(?i)\b(?:{words}|{english_days})\b", value
    ):
        raise ValueError
    raise _refuse_text(text, "date")


def _text_clock(time_text: str, text: str) -> time:
    match = _TEXT_TIME_PARTS_RE.fullmatch(time_text.strip())
    if match is None:
        raise _refuse_text(text, "time")
    hour, minute, second = int(match[1]), int(match[2]), int(match[3] or 0)
    fraction = match[4] or ""
    if len(fraction) > 6:
        raise _refuse_text(text, "time")
    microsecond = int(fraction.ljust(6, "0"))
    period = (match[5] or "").upper()
    if period:
        if 1 <= hour <= 12:
            hour = hour % 12 + (12 if period == "PM" else 0)
        elif not (period == "PM" and 13 <= hour <= 23):
            raise _refuse_text(text, "time")
    elif hour > 23:
        raise ValueError
    if minute > 59 or second > 59:
        raise _refuse_text(text, "time")
    return time(hour, minute, second, microsecond)


def _text_temporal(text: str, culture: _TextCulture, target_type: str) -> date | datetime | time:
    """Text to date, datetime or time for the five measured cultures."""
    value = unicodedata.normalize("NFC", text).strip()
    if target_type == "time":
        if ":" not in value:
            if re.search(r"(?i)[0-9]\s*[ap]\.?m\.?$", value):
                raise _refuse_text(text, target_type)  # an hour with AM/PM and no minutes is unmeasured
            raise ValueError
        return _text_clock(value, text)
    match = _TEXT_DATETIME_RE.fullmatch(value)
    iso_hour = _TEXT_ISO_HOUR_RE.fullmatch(value)
    if iso_hour:
        date_text, time_text, zone = iso_hour.group(1), f"{iso_hour.group(2)}:00", None
    elif match:
        date_text, time_text, zone = match["date"], match["time"], match["zone"]
    else:
        date_text, time_text, zone = value, None, None
    if zone is not None:
        raise _refuse_text(text, target_type)
    if time_text is None:
        if target_type == "datetime" and ":" in value:
            raise _refuse_text(text, target_type)
        return _text_date_parts(date_text, culture, text, timed=False, year_only=target_type == "date")
    if date_text is None:
        raise _refuse_text(text, target_type)
    if target_type == "date":
        if re.fullmatch(r"[0-9-/. ]+", date_text.strip()) or _TEXT_YMD_RE.fullmatch(date_text.strip()):
            raise ValueError
        raise _refuse_text(text, target_type)
    parsed_date = _text_date_parts(date_text, culture, text, timed=True, year_only=False)
    parsed = datetime.combine(parsed_date, _text_clock(time_text, text))
    return parsed


def _measured_text_to_type(text: str, target_type: str, culture: _TextCulture) -> Any:
    if _convert_null_cell(text, target_type):
        return None
    if target_type in {"whole_number", "decimal_number"}:
        number = _text_number(text, culture, target_type)
        if isinstance(number, float):
            return number
        if target_type == "whole_number":
            return int(_int64_number_text(number))
        return Decimal(_decimal_number_text(number))
    if target_type in {"date", "datetime", "time"}:
        return _text_temporal(text, culture, target_type)
    raise ValueError


def _measured_non_text_to_type(value: Any, target_type: str) -> Any:
    if isinstance(value, bool):
        raise _refuse_text(str(value), target_type)
    if target_type in {"whole_number", "decimal_number"} and isinstance(value, (int, float, Decimal)):
        number = Decimal(str(value))
        if not number.is_finite():
            raise ValueError
        if target_type == "whole_number":
            return int(_int64_number_text(number))
        return Decimal(_decimal_number_text(number))
    if target_type == "date" and isinstance(value, date):  # OI-398: a date/time value gives its date (c0599)
        return value.date() if isinstance(value, datetime) else value
    if target_type == "datetime" and isinstance(value, datetime):
        return value
    if target_type == "time" and isinstance(value, time):
        return value
    raise _refuse_text(cell_to_text(value), target_type)


_UNMEASURED_CULTURE_ZONE_RE = re.compile(r"[0-9]{1,2}:[0-9]{2}(?::[0-9]{2}(?:\.[0-9]+)?)?\s*(?:Z|[+-][0-9]{2}(?::?[0-9]{2})?)$")
_UNMEASURED_CULTURE_TWO_DIGIT_YEAR_RE = re.compile(
    r"(?<![0-9])[0-9]{1,2}[/. \-][0-9]{1,2}[/. \-][0-9]{2}(?![0-9])"
    r"|(?<![0-9])[0-9]{1,2}[\s.\-]+[A-Za-z.]+[\s.,\-]+[0-9]{2}(?![0-9])"
)


def _en_ae_number(text: str, target_type: str) -> int | Decimal | None:
    """OI-824: "AED 1,200" and "(AED 500)" with the culture en-AE, by the M engine's measured en-AE rules
    (tests/test_fix18.py EN_AE_CASES). A form the engine has no answer for raises UnsupportedTextConversion (the caller
    reads it as before); a value it rejects is a cell error."""
    from analytics_studio.m_engine import values as V
    from analytics_studio.m_engine.column_types import convert_cell

    if _convert_null_cell(text, target_type):
        return None
    gaps_before = V.engine_gap_count()
    try:
        number = convert_cell(V.Text(text), "Number.Type", "en-AE")
    except V.MError as err:
        if V.engine_gap_count() != gaps_before or is_gap_message(err.message or ""):
            raise _refuse_text(text, target_type) from err
        raise ValueError from err
    exact = Decimal(getattr(number, "exact", None) or repr(number.value))
    if not exact.is_finite():
        raise ValueError  # NaN stays an error, as before
    if target_type == "whole_number":
        return int(_int64_number_text(exact))
    if exact == exact.to_integral_value() and exact.adjusted() < 28:
        exact = exact.quantize(Decimal(1))  # "500", never "500.0"
    return Decimal(_decimal_number_text(exact))


def _convert_value_using_locale(value: Any, target_type: str, locale: Locale) -> Any:
    """Locale-aware conversion. Measured cultures follow the Power BI answers; other cultures keep the old reader."""
    if is_cell_error(value) or value is None:
        return value
    culture = _TEXT_CULTURES.get(str(locale))
    if culture is None:
        if (str(locale) == "en_AE" and _STRICT_VALUE_TEXT.get() and isinstance(value, str)
                and target_type in {"whole_number", "decimal_number"}):
            try:
                return _en_ae_number(value, target_type)  # OI-824: a new import only
            except UnsupportedTextConversion:
                pass  # a form with no measured answer ("AED (500)") is read as before: a saved step must still open
        if isinstance(value, str) and (
            _UNMEASURED_CULTURE_ZONE_RE.search(value.strip()) or _UNMEASURED_CULTURE_TWO_DIGIT_YEAR_RE.search(value)
        ):
            raise _refuse_text(value, target_type)
        return _legacy_convert_value_using_locale(value, target_type, locale)
    if isinstance(value, str):
        if target_type == "date" and str(locale) in {"en_US", "en_GB", "de_DE"}:  # OI-405: the cultures asked
            month_year = _month_dot_year(value.strip())
            if month_year is not None:
                return month_year
        return _measured_text_to_type(value, target_type, culture)
    return _measured_non_text_to_type(value, target_type)


def _legacy_convert_value_using_locale(value: Any, target_type: str, locale: Locale) -> Any:
    source = cell_to_text(value)
    if source == "":
        raise ValueError
    if target_type in {"whole_number", "decimal_number"}:
        number = parse_decimal(
            source.strip(), locale=locale, strict=True, numbering_system="default"
        )
        if not number.is_finite():
            raise ValueError
        if target_type == "whole_number":
            return int(_int64_number_text(number))
        return Decimal(_decimal_number_text(number))
    if target_type == "date":
        stripped = source.strip()
        try:
            return date.fromisoformat(stripped)
        except ValueError:
            try:
                return datetime.fromisoformat(
                    stripped.replace("Z", "+00:00")
                ).date()
            except ValueError:
                parsed = parse_date(stripped, locale=locale)
                return date(parsed.year, parsed.month, parsed.day)
    if target_type == "time":
        try:
            return time.fromisoformat(source.strip())
        except ValueError:
            return _parse_locale_time(source, locale)
    if target_type == "datetime":
        stripped = source.strip()
        try:
            return datetime.fromisoformat(stripped.replace("Z", "+00:00"))
        except ValueError:
            pass
        match = _locale_datetime_time_match(stripped, locale)
        if match is not None:
            date_text = stripped[:match.start()].strip()
            if not date_text:
                raise ValueError
            parsed_date = parse_date(date_text, locale=locale)
            parsed_time = _parse_locale_time(match.group(0).strip(), locale)
            return datetime.combine(parsed_date, parsed_time)
        parsed_date = parse_date(stripped, locale=locale)
        return datetime.combine(parsed_date, time.min)
    raise ValueError


def count_conversion_errors(values: list[Any], target_type: str) -> int:
    """Count values that fail a model type without changing the supplied values."""
    target_type = canonical_column_type(target_type)
    errors = 0
    for row_index, value in enumerate(values, 1):
        if is_cell_error(value):
            errors += 1
            continue
        if value is None or value == "":
            continue
        try:
            _convert_value(value, target_type, row_index, "column")
        except TransformationError:
            errors += 1
    return errors


_ENGINE_NUMBER_TYPES = {"fixed_decimal": "Currency.Type", "percentage": "Percentage.Type", "duration": "Duration.Type"}


def _convert_with_engine(value: Any, source: str, target_type: str, row_index: int, column: str) -> Any:
    """UX7.3 C: Change Type to Fixed decimal number (Currency.Type) or Percentage (Percentage.Type), by the M engine's
    ``convert_cell`` (checked against Power BI answers: tests/pq_change_type_answers.json, tests/pq_corpus_a_answers*.json).
    An answer the engine does not have refuses the step (UnsupportedTextConversion); a value Power BI rejects is a cell error."""
    from analytics_studio.m_custom_column import m_to_cell
    from analytics_studio.m_engine import values as V
    from analytics_studio.m_engine.column_types import convert_cell

    gaps_before = V.engine_gap_count()
    try:
        if isinstance(value, bool):
            raise _refuse_text(source, target_type)
        if isinstance(value, (int, Decimal)) and not isinstance(value, bool):
            from analytics_studio.m_custom_column import cell_to_m
            source_value = cell_to_m(value)
        else:
            source_value = V.Text(source)
        result = convert_cell(source_value, _ENGINE_NUMBER_TYPES[target_type], None)
        if V.engine_gap_count() != gaps_before:
            raise _refuse_text(source, target_type)
        cell = m_to_cell(result)
    except UnsupportedTextConversion:
        raise
    except V.MError as err:
        if V.engine_gap_count() != gaps_before or is_gap_message(err.message or ""):
            raise _refuse_text(source, target_type) from err
        raise TransformationError(
            f"Cannot convert value {_conversion_diagnostic_value(source)} in row {row_index} "
            f"of column {_conversion_diagnostic_value(column)} to {target_type}."
        ) from err
    except Exception as exc:  # noqa: BLE001 - a value the engine cannot hold is refused, never guessed
        raise _refuse_text(source, target_type) from exc
    return cell


_DEFAULT_DATE_SLASH_RE = re.compile(r"([0-9]{1,2})/([0-9]{1,2})/([0-9]{4})", re.ASCII)
_DEFAULT_DATE_MON_RE = re.compile(r"([A-Za-z]{3})([ -])([0-9]{1,2})\2([0-9]{4})", re.ASCII)  # "Jan 5 2026", "Jan-05-2026"
_DEFAULT_DATE_MONTHS = {name.casefold(): number for number, name in enumerate(_EN_MONTH_ABBREVIATIONS, 1)}
# OI-322: more shapes Power BI read (saved answers, tests/pq_convert_answers.json).
_DEFAULT_DATE_YMD_RE = re.compile(r"([0-9]{4})([-/. ])([0-9]{1,2})\2([0-9]{1,2})", re.ASCII)
_DEFAULT_DATE_MDY_RE = re.compile(r"([0-9]{1,2})([-/.])([0-9]{1,2})\2([0-9]{4}|[0-9]{2})", re.ASCII)
_DEFAULT_DATE_YM_RE = re.compile(r"([0-9]{4})-([0-9]{2})", re.ASCII)
# OI-374: "1,2,3" and "5.5.5" are month, day and a one-digit year (the only year length measured with . or , repeated)
_DEFAULT_DATE_SHORT_RE = re.compile(r"([0-9]{1,2})([.,])([0-9]{1,2})\2([0-9])", re.ASCII)


# OI-375: set for a table whose import options hold power_bi_dates (new CSV and Excel imports)
_POWER_BI_DATES: ContextVar[bool] = ContextVar("power_bi_dates", default=False)
# UX26.B2 OI-671: set for a new import (power_bi_word_ids): these words end like an identifier header and are none
_PLAIN_WORD_IDS: ContextVar[bool] = ContextVar("plain_word_ids", default=False)
_UX28_WORDS: ContextVar[bool] = ContextVar("ux28_words", default=False)  # OI-686
# OI-570: set for a new import (power_bi_numbers): "1_000", a digit that is not ASCII and "falſe" are not values
_STRICT_VALUE_TEXT: ContextVar[bool] = ContextVar("strict_value_text", default=False)
_UX28_HEADER_WORDS = frozenset(("bid", "amountpaid"))  # OI-686: read with _ORDINARY_HEADER_WORDS by a new import
_ORDINARY_HEADER_WORDS = frozenset((
    "paid unpaid prepaid repaid postpaid overpaid underpaid liquid valid invalid void avoid fluid solid rapid squid said "
    "laid aid braid android grid humid acid monkey turkey donkey hockey jockey whiskey barcode pref").split())
# ... for such a table these Date/Time texts are errors, as the saved answers say: hour 24, and eight digits
_POWER_BI_DATETIME_ERROR_RE = re.compile(
    r"[0-9]{8}|[0-9]{4}-[0-9]{2}-[0-9]{2}[ T]24:00(?::00(?:\.0+)?)?", re.ASCII)


@contextlib.contextmanager
def date_rules(options: Mapping[str, Any]) -> Iterator[None]:
    """Read date text under the rules of the import ``options`` of a table."""
    token = _POWER_BI_DATES.set(bool(options.get("power_bi_dates")))
    words = _PLAIN_WORD_IDS.set(bool(options.get("power_bi_word_ids")))
    more = _UX28_WORDS.set(bool(options.get("power_bi_ux28")))
    strict = _STRICT_VALUE_TEXT.set(bool(options.get("power_bi_numbers")))
    try:
        yield
    finally:
        _POWER_BI_DATES.reset(token)
        _PLAIN_WORD_IDS.reset(words)
        _UX28_WORDS.reset(more)
        _STRICT_VALUE_TEXT.reset(strict)


def _not_a_number_text(text: str) -> bool:
    """OI-570: a spelling Python reads as a number and Power BI does not (new imports only)."""
    return _STRICT_VALUE_TEXT.get() and ("_" in text or any(c.isdigit() and not c.isascii() for c in text))


# OI-375: Date/Time text the saved answers settle beyond ISO: AM/PM and one-digit time parts after a date and one space
_DEFAULT_CLOCK_RE = re.compile(
    r"([0-9]{4}-[0-9]{2}-[0-9]{2}|[0-9]{1,2}/[0-9]{1,2}/[0-9]{4}) ([0-9]{1,2})"
    r"(?::([0-9]{1,2})(?::([0-9]{1,2})(?:\.([0-9]{1,6}))?)?)? ?([AaPp][Mm])?", re.ASCII)
# OI-375: saved answers where Python's ISO reader differs: these texts are errors in Power BI ...
_DEFAULT_CLOCK_ERROR_RE = re.compile(
    r"[0-9]{4}-W[0-9]{2}-[0-9]|[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}(?::[0-9]{2}:[0-9]{2},[0-9]+)?", re.ASCII)
# ... and these are values: two spaces before the time, or one dot after the seconds (both dropped before reading)
_DEFAULT_CLOCK_LOOSE_RE = re.compile(
    r"([0-9]{4}-[0-9]{2}-[0-9]{2}) (?: ([0-9]{2}:[0-9]{2}:[0-9]{2})|([0-9]{2}:[0-9]{2}:[0-9]{2})\.)", re.ASCII)


def _default_culture_clock(text: str) -> datetime | None:
    """The Date/Time of "date h:m[:s] [AM|PM]" text, or None when the text is not in that shape."""
    match = _DEFAULT_CLOCK_RE.fullmatch(text)
    if not match or (match[3] is None and match[6] is None):  # an hour alone needs AM or PM
        return None
    day = date.fromisoformat(match[1]) if "-" in match[1] else _default_culture_text_date(match[1], date_only=False)
    hour, period = int(match[2]), (match[6] or "").upper()
    if hour == 24 and not period:
        return None  # hour 24 keeps the old reading (the next day); Power BI's error is what is left of OI-375
    if period == "AM" and hour <= 12:
        hour %= 12
    elif period == "PM" and 1 <= hour <= 12:
        hour = hour % 12 + 12
    elif period and not (period == "PM" and 13 <= hour <= 23):
        raise ValueError
    return datetime.combine(day, time(hour, int(match[3] or 0), int(match[4] or 0), int((match[5] or "").ljust(6, "0"))))


def date_text_read_before_oi322(text: str, target_type: str) -> bool:
    """True for the date text shapes that were read before OI-322. The large-table planner keeps its refusal for those
    it cannot convert itself; for the newer shapes it writes the engine's own answers."""
    stripped = text.strip()
    if target_type == "date" and not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}|[0-9]{8}", stripped):
        match = _DEFAULT_DATE_MON_RE.fullmatch(stripped)
        return bool(match and match[2] == " ")  # OI-400: slash text is month/day on a large table too
    try:
        datetime.fromisoformat(stripped.replace("Z", "+00:00"))
    except ValueError:
        return False
    return True


def _month_dot_year(text: str) -> date | None:
    """OI-405: "3.2024" is 2024-03-01 and "1.4999" is 4999-01-01 (Power BI answers, oi405_date and pq_convert_answers)."""
    match = re.fullmatch(r"([0-9]{1,2})\.([0-9]{4})", text)
    if match is None or not 1 <= int(match[1]) <= 12 or int(match[2]) == 0:
        return None
    return date(int(match[2]), int(match[1]), 1)


def _default_culture_text_date(text: str, *, date_only: bool = True) -> date:
    """A text date read without a culture argument, in the shapes measured in Power BI beyond ISO. ``date_only`` is
    False for a Date/Time target (a year alone is an error there). A date without a year is not read.
    Raises ValueError (or a refusal) for any other text and for an impossible date."""
    month_year = _month_dot_year(text)
    if month_year is not None:
        return month_year
    match = _DEFAULT_DATE_SLASH_RE.fullmatch(text)
    if match:
        return _checked_date(int(match[3]), int(match[1]), int(match[2]))
    match = _DEFAULT_DATE_MON_RE.fullmatch(text)
    if match and match[1].casefold() in _DEFAULT_DATE_MONTHS:
        return _checked_date(int(match[4]), _DEFAULT_DATE_MONTHS[match[1].casefold()], int(match[3]))
    match = _DEFAULT_DATE_YMD_RE.fullmatch(text)
    if match:
        return _checked_date(int(match[1]), int(match[3]), int(match[4]))
    match = _DEFAULT_DATE_MDY_RE.fullmatch(text)
    if match:
        if len(match[4]) == 2 and match[4] != "26":  # without a culture argument only "26" is measured
            raise ValueError
        year = 2026 if match[4] == "26" else int(match[4])
        return _checked_date(year, int(match[1]), int(match[3]))
    match = _DEFAULT_DATE_YM_RE.fullmatch(text)
    if match:
        return _checked_date(int(match[1]), int(match[2]), 1)
    match = _DEFAULT_DATE_SHORT_RE.fullmatch(text)
    if match:
        return _checked_date(2000 + int(match[4]), int(match[1]), int(match[3]))
    if date_only and re.fullmatch(r"[0-9]{4}", text):
        return _checked_date(int(text), 1, 1)
    english = _TEXT_CULTURES["en_US"]
    # NEEDS-PBI-CHECK: does a date text without a year take the current year, or a fixed one? Until then it is an error.
    if re.search(r"[A-Za-z]", text) and re.search(r"[0-9]{4}", text):  # month names, with or without a weekday
        return _text_date_parts(text, english, text, timed=False, year_only=date_only)
    raise ValueError


def _amount_text(value: Any, target_type: str) -> int | Decimal | None:
    """OI-824: "(500)", "$1,200", "5-", "5%": the number Power BI's en-US Change Type gives, by the reader Using Locale
    has. Only a new import (power_bi_numbers), and only for text the plain reader could not read. NaN stays an error."""
    if not isinstance(value, str) or not _STRICT_VALUE_TEXT.get():
        return None
    try:
        number = _measured_text_to_type(value, target_type, _TEXT_CULTURES["en_US"])
    except (TransformationError, ValueError, OverflowError, DecimalException):
        return None
    return None if isinstance(number, float) else number


def _convert_value(value: Any, target_type: str, row_index: int, column: str) -> Any:
    if is_cell_error(value) or value is None:
        return value
    if target_type == "any":
        return value
    if target_type == "text":
        return str.__str__(cell_to_text(value))  # a demoted number cell (_NonTextCell) is plain text from here
    source = cell_to_text(value)
    if isinstance(value, timedelta):  # UX8.3 B: a duration to Duration stays; to any other type has no measured answer here
        if target_type == "duration":
            return value
        raise _refuse_text(source, target_type)
    if target_type in _ENGINE_NUMBER_TYPES:
        return _convert_with_engine(value, source, target_type, row_index, column)
    try:
        if target_type == "decimal_number":
            return Decimal(_decimal_number_text(_parse_number(_without_grouping_commas(source))))
        if target_type == "whole_number":
            return int(_int64_number_text(_parse_number(_without_grouping_commas(source))))
        if target_type == "boolean":
            lowered = source.strip().casefold()
            if lowered not in {"true", "false"} or (_STRICT_VALUE_TEXT.get() and not source.strip().isascii()):
                raise ValueError
            return lowered == "true"
        if target_type == "date":
            if isinstance(value, datetime):  # OI-398: a date/time value gives its date (c0599); text does not
                return value.date()
            stripped = source.strip()
            # Power BI (TASK 69): a date is YYYY-MM-DD or YYYYMMDD only; text with a time part is an error.
            if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}|[0-9]{8}", stripped):
                # UX16.3 OI-305 (Power BI answers, UX16_pbi_answers.md rows 1-4, default en-US): month/day/year with
                # slashes and "Mon d yyyy" read as dates; day over 12 in the first place ("28/01/2026") stays an error.
                if not isinstance(value, str):
                    raise ValueError
                return _default_culture_text_date(stripped)
            return date.fromisoformat(stripped)
        if target_type == "datetime":
            stripped = source.strip()
            if isinstance(value, str):
                if _DEFAULT_CLOCK_ERROR_RE.fullmatch(stripped) or (
                    _POWER_BI_DATES.get() and _POWER_BI_DATETIME_ERROR_RE.fullmatch(stripped)
                ):
                    raise ValueError
                loose = _DEFAULT_CLOCK_LOOSE_RE.fullmatch(stripped)
                if loose:
                    stripped = f"{loose[1]} {loose[2] or loose[3]}"
                clock = _default_culture_clock(stripped)
                if clock is not None:
                    return clock
            try:
                return datetime.fromisoformat(stripped.replace("Z", "+00:00"))
            except ValueError:
                if not isinstance(value, str):
                    raise
                return datetime.combine(_default_culture_text_date(stripped, date_only=False), time.min)
        if target_type == "time":
            return time.fromisoformat(source.strip())
        raise ValueError
    except (TransformationError, ValueError, OverflowError) as exc:
        if target_type in {"whole_number", "decimal_number"}:
            number = _amount_text(value, target_type)
            if number is not None:
                return number
        raise TransformationError(
            f"Cannot convert value {_conversion_diagnostic_value(source)} in row {row_index} "
            f"of column {_conversion_diagnostic_value(column)} to {target_type}."
        ) from exc


def _parse_row_number(value: Any, row_index: int, column: str) -> Decimal:
    try:
        return _parse_number(value)
    except TransformationError as exc:
        raise TransformationError(
            f"Value {value_in_words(value)} in row {row_index} of column {column!r} is not a valid number."
        ) from exc


def _parse_number(value: Any) -> Decimal:
    if isinstance(value, bool):
        raise TransformationError("A boolean value is not a numeric cell.")
    try:
        if isinstance(value, Decimal):
            number = value
        elif isinstance(value, int):
            number = Decimal(value)
        elif isinstance(value, float):
            number = Decimal(str(value))
        elif isinstance(value, str) and not _not_a_number_text(value):
            number = Decimal(value.strip())
        else:
            raise ValueError
    except (DecimalException, ValueError):
        raise TransformationError("Expected a finite number.") from None
    if not number.is_finite():
        raise TransformationError("Expected a finite number.")
    return number
