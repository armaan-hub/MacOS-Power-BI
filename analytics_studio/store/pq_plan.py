from __future__ import annotations

import copy
import re
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from types import SimpleNamespace
from typing import Any, Collection, Sequence

from analytics_studio.store.duck_store import FAILED_MARK_PREFIX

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
    "filter_rows",
    "remove_duplicates",
    "remove_blank_rows",
    "trim_text",
    "clean_text",
    "replace_value",
    "sort_rows",
    "convert_type",
    "fill_down",
    "fill_up",
}
# Ops the plan and the proof tool know but the project file does not yet (a test keeps _SUPPORTED_OPS equal to the
# project validator's list). Empty since convert_type joined both (project format 92).
_PLAN_ONLY_OPS: set[str] = set()

# Ops of slice E2a-1 part A: planned from the engine's own step validator, no column facts.
_VALUE_OPS = {
    "filter_rows",
    "remove_duplicates",
    "remove_blank_rows",
    "trim_text",
    "clean_text",
    "replace_value",
    "sort_rows",
}

# Filter operators the plan can write as SQL on text cells (no column facts needed).
TEXT_FILTER_OPERATORS = (
    "equals",
    "not_equals",
    "contains",
    "does_not_contain",
    "begins_with",
    "does_not_begin_with",
    "ends_with",
    "does_not_end_with",
    "is_blank",
    "is_not_blank",
    "is_null",
    "is_not_null",
)
# Filter operators that need a typed column (the engine decides numeric or date from the whole column).
NUMERIC_FILTER_OPERATORS = (
    "greater_than",
    "greater_than_or_equal",
    "less_than",
    "less_than_or_equal",
)
DATE_FILTER_OPERATORS = (
    "date_before",
    "date_after",
    "date_on_or_after",
    "date_on_or_before",
    "is_earliest",
    "is_latest",
)
NEEDS_TYPED_COLUMN_TEXT = "needs a typed column; coming later"
NULL_REPLACEMENT_TEXT = (
    "A null search value or replacement is not available for large tables yet "
    "(NULL versus the empty string is not checked)."
)
TYPED_REPLACEMENT_TEXT = (
    "A number, boolean or decimal replacement keeps its type in the engine; large-table cells are text."
)
REPLACE_DIGITS_TEXT = "The value has more digits than the store compares exactly yet."
REPLACE_ZONE_TEXT = "A date and time with a time zone cannot be written into this column."
REPLACE_DATE_TIME_TEXT = "Replace With has a time of day, which a date column cannot hold."
EXOTIC_NUMBER_TEXT = "The column holds numbers in a form the store cannot compare exactly yet."
SORT_EXOTIC_NUMBER_TEXT = "The column holds numbers in a form the store cannot order exactly yet."
VALUE_DIGITS_TEXT = "The filter value has more digits than the store compares exactly yet."
RUN_CAP_TEXT = "The column holds too many numbers in unusual forms for the store to check yet."
FACTS_MISMATCH_TEXT = "The column facts given to the plan are for a different table or column, or do not fit the cells."
# The exact comparison of the store: a number written with at most 18 fraction digits and 20 integer digits.
NUMERIC_COMPARE_SYMBOL = {
    "greater_than": ">",
    "greater_than_or_equal": ">=",
    "less_than": "<",
    "less_than_or_equal": "<=",
}
# Slice E2a-2 S5a: the date filters.
DATE_EXOTIC_TEXT = "The column holds dates in a form the store cannot compare exactly yet."
DATE_EXTREME_TEXT = "The column holds dates in a form the store cannot pick the earliest or latest of exactly yet."
DATE_RUN_CAP_TEXT = "The column holds too many dates in unusual forms for the store to check yet."
# The text of the TypeError the engine raises (not wrapped) when it compares a time-zone-aware datetime with a naive one.
DATE_TYPE_ERROR_TEXT = "can't compare offset-naive and offset-aware datetimes"
DATE_COMPARE_SYMBOL = {
    "date_before": "<",
    "date_after": ">",
    "date_on_or_after": ">=",
    "date_on_or_before": "<=",
}
# Slice E2b-1: convert_type to text (the cell text never changes; only the model type).
CONVERT_TYPE_TEXT = "text"
# Slice E2b-2a: the five types whose conversion rewrites the cells (and writes the engine's error cells).
CONVERT_PLANNED_TYPES = ("date", "datetime", "whole_number", "decimal_number", "boolean", "duration")
# OI-102: [d.]hh:mm:ss with at most 999 days (ticks < 2^53, so the days as a double give the ticks back exactly). The
# engine's answers for fractions of a second and signs are not regular: such a cell is left to the facts scan, which
# refuses the column in words unless the engine says the cell is unreadable (then it is empty).
_CONVERT_DURATION_PATTERN = r"(?:[0-9]{1,3}\.)?(?:[01][0-9]|2[0-3]):[0-5][0-9]:[0-5][0-9]"
CONVERT_UNUSUAL_TEXT = "The column holds values in a form the store cannot convert exactly yet."
CONVERT_RUN_CAP_TEXT = "The column holds too many values in unusual forms for the store to check yet."
CONVERT_AGAIN_TEXT = "The column already holds conversion error cells; the store cannot convert it again exactly yet."
# Slice E2b-2b-2 (controller): refusals that depend on the step log or on the facts, each written once.
CONVERT_ALREADY_CONVERTED_TEXT = (
    "The column was already converted; converting it again is not available for large tables yet."
)
DEDUPE_CONVERTED_DECIMAL_TEXT = (
    "Removing duplicates on a converted decimal column is not available for large tables yet."
)
NUMERIC_FILTER_CONVERTED_TEXT = (
    "A number comparison on a converted date, date and time or true/false column is not available for large "
    "tables yet; the engine would report an error for it."
)
# OI-474: a converted column with cells the conversion could not read has one hidden BOOLEAN column beside it, TRUE at
# those cells and NULL elsewhere. The visible cell stays NULL. The name starts with "__", which no step can create.
FAILED_FILTER_TEXT = (
    "This filter is not available for {column!r}: it holds cells that could not be converted, and the filter reports "
    "an error for them. Undo the type change first, then filter the column as text."
)
# OI-616: Power BI gives an error for a sort or a distinct over error cells (ep1_8, ep1_55), so both are refused
FAILED_SORT_TEXT = (
    "Sorting is not available for {column!r}: it holds cells that could not be converted. "
    "Replace or remove the errors first."
)
FAILED_DEDUPE_TEXT = (
    "Removing duplicates is not available for {column!r}: it holds cells that could not be converted. "
    "Replace or remove the errors first."
)
FAILED_DEDUPE_FILLED_TEXT = (
    "Removing duplicates is not available for large tables after Fill on {column!r}, which holds cells that could not "
    "be converted."
)
FILL_UNKNOWN_FAILURES_TEXT = (
    "{column} was converted by an earlier version of the app, which did not keep failed cells apart from empty ones. "
    "Import the file again and change the type to use Fill."
)
# The start of every error cell text the engine writes ("Error: Cannot convert value 'x' in row 3 of column 'c' to date.").
CONVERT_ERROR_PREFIX = "Error: Cannot convert value"
# The safe grammars, used with regexp_full_match (never a "$"-style test).
# UX3.2 (DT-004): the whole part may be written with en-US thousands groups ("1,234.50"); Power BI converts it
# (measured: tests/pq_convert_answers.json "1,000"). Odd comma forms ("12,34") are not safe: the engine converts them,
# so the facts count them as unusual and the plan refuses by name.
_CONVERT_WHOLE_PATTERN = r"^[ ]*[+-]?([0-9]{1,18}|[0-9]{1,3}(,[0-9]{3}){1,5})[ ]*$"
_CONVERT_DECIMAL_PATTERN = r"^[ ]*[+-]?([0-9]{1,30}|[0-9]{1,3}(,[0-9]{3}){1,9})(\.[0-9]{1,30})?[ ]*$"
# A non-zero decimal below 0.000001: Python's Decimal writes it in scientific form ("1E-7"), the store would not.
_CONVERT_DECIMAL_TINY_PATTERN = r"^[ ]*[+-]?(0+|0{1,3}(,0{3})+)\.0{6}[0-9]*[1-9][0-9]*[ ]*$"
_CONVERT_BOOLEAN_PATTERN = r"^[ ]*([Tt][Rr][Uu][Ee]|[Ff][Aa][Ll][Ss][Ee])[ ]*$"


# M2: the words the user reads for a model type (the Change-type list in DataView.qml uses the same words). The step
# log keeps the id; every sentence that shows a type uses this one mapping.
CONVERT_TYPE_LABELS = {
    "text": "Text", "whole_number": "Whole number", "decimal_number": "Decimal number", "fixed_decimal": "Fixed decimal number", "percentage": "Percentage",
    "boolean": "True/False",
    "date": "Date", "datetime": "Date/time", "time": "Time", "any": "Any",
}


def convert_type_label(type_name: str) -> str:
    """The human name of a model type id (an unknown id is shown as it is)."""
    return CONVERT_TYPE_LABELS.get(type_name, type_name)


def convert_type_refusal_text(type_name: str) -> str:
    """The named refusal of a convert_type to a type other than text (the one place the sentence is written)."""
    return f"Convert to {convert_type_label(type_name)} is not available for large tables yet."


PARAMETER_FILTER_TEXT = "A filter that uses a query parameter is not available for large tables yet."
UNSAFE_TEXT_VALUE_TEXT = (
    "A text value with a NUL character or a lone surrogate cannot be written into a large-table plan."
)

# Every character str.strip() removes (str.isspace()), written out; a test compares it with Python for all code points.
PY_WHITESPACE = (
    "\t\n\x0b\x0c\r\x1c\x1d\x1e\x1f \x85\xa0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007"
    "\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000"
)
# Unicode category Cc (the engine's Clean text set): U+0000-001F and U+007F-009F, as an RE2 character class.
CLEAN_CC_REGEX = "[\\x00-\\x1f\\x7f-\\x{9f}]"

_STEP_FIELDS: dict[str, set[str]] = {
    "rename_column": {"op", "column", "new_name"},
    "remove_column": {"op", "column"},
    "keep_columns": {"op", "columns"},
    "reorder_columns": {"op", "columns"},
    "duplicate_column": {"op", "column", "new_name"},
    "keep_top_rows": {"op", "count"},
    "remove_top_rows": {"op", "count"},
    "fill_down": {"op", "columns"},
    "fill_up": {"op", "columns"},
}


@dataclass(frozen=True)
class PlanSql:
    select_sql: str
    out_headers: list[str]
    facts: Any = None  # the column facts the plan was built from (numeric filters), else None


@dataclass(frozen=True)
class PlanRefusal:
    reason: str
    expected_error: str | None = None


@dataclass(frozen=True)
class PlanNeedsFacts(PlanRefusal):
    """The step is fine so far but needs facts about one column of ``table``: run
    ``pq_facts.numeric_facts_query(table, column)`` on that table and plan again with ``facts=``. When ``kind`` is
    ``"date_column"`` (the six date filter operators) the facts are ``pq_facts.date_facts_query(table, column)``.
    When ``kind`` is ``"convert_column"`` (convert_type to date, datetime, whole_number, decimal_number or boolean)
    the facts are ``pq_facts.convert_facts_query(table, column, target)`` for the ``target`` named here.

    It is a PlanRefusal (with the older "needs a typed column" reason and no engine text) so that a caller which
    does not know about facts yet keeps refusing the step; a caller that does checks for this class first.
    """

    table: str = ""
    column: str = ""
    kind: str = "numeric_column"
    target: str = ""  # kind "convert_column": the canonical type the column is converted to
    grouped: bool = False  # kind "numeric_column": a number column, so "1,234.50" is a number


# UX31 (OI-755): digits with well-formed thousands commas ("1,234.50", never "1,23"), as number_rule.py reads them
_GROUPED_NUMBER = r"\s*[+-]?[0-9]{1,3}(,[0-9]{3})+(\.[0-9]*)?([eE][+-]?[0-9]+)?\s*"


def grouped_cell_sql(col: str) -> str:
    return f"(strpos({col}, ',') > 0 AND regexp_full_match({col}, '{_GROUPED_NUMBER}'))"


def number_cell_sql(col: str) -> str:
    """The text of a number cell ready to cast: its thousands commas out. Every cast of a stored number cell uses it."""
    # OI-755: only a cell with a character outside ASCII (a no-break space) is stripped first, as the small table's
    # str.strip() reads it; a strip of every cell makes the cast of a large column slow.
    bare = f"trim({col}, {_text_literal(PY_WHITESPACE)})"
    return (f"CASE WHEN strlen({col}) > length({col}) THEN CASE WHEN {grouped_cell_sql(bare)} "
            f"THEN replace({bare}, ',', '') ELSE {bare} END "
            f"WHEN {grouped_cell_sql(col)} THEN replace({col}, ',', '') ELSE {col} END")


def _number_typed(column: str, types: dict[str, str] | None) -> bool:
    """A column of a number type: its cells are read with their thousands commas taken out (number_cell_sql)."""
    return (types or {}).get(column) in ("whole_number", "decimal_number")


def quote_identifier(name: str) -> str:
    """Quote an identifier using doubled quotes."""
    return '"' + name.replace('"', '""') + '"'


def cell_sql(column: str, types: dict[str, str] | None = None) -> str:
    """THE reader of an imported cell on a large table: the SQL value of ``column`` that every planned step uses.

    A column of a typed model type (one of ``CONVERT_PLANNED_TYPES``) reads its blank / null text as a real NULL (the
    rule is ``convert_null_sql``); text, any and unknown types, and ``types`` None, read the cell as it is. A step runs
    once and its table is stored, so no mark is needed and tables saved before keep their cells.
    """
    column_q = quote_identifier(column)
    kind = (types or {}).get(column, "text")
    if kind not in CONVERT_PLANNED_TYPES:
        return column_q
    return f"CASE WHEN {convert_null_sql(kind, column_q)} THEN NULL ELSE {column_q} END"


def _cell_item(column: str, types: dict[str, str] | None, out_name: str | None = None) -> str:
    """The select item of ``column`` read by ``cell_sql``, named ``out_name`` (default: its own name)."""
    value = cell_sql(column, types)
    name = quote_identifier(column if out_name is None else out_name)
    return name if value == name else f"{value} AS {name}"


def _duplicate_key_sql(column: str, types: dict[str, str] | None = None) -> str:
    """The Remove Duplicates key of ``column``: on a typed column the VALUE of the cell, so two spellings of one value
    are one key. A cell its type cannot read keeps its text; a blank cell is NULL. No cell is cast to a float.
    """
    cell = quote_identifier(column)
    kind = (types or {}).get(column, "text")
    if kind in ("whole_number", "decimal_number"):
        # the text of the number without "+", grouping commas, leading zeros or trailing zeros of the fraction
        value = _convert_value_sql("decimal_number", cell)
        pattern = _CONVERT_WHOLE_PATTERN if kind == "whole_number" else _CONVERT_DECIMAL_PATTERN
        readable = f"regexp_full_match({cell}, '{pattern}')"
        key = (
            f"CASE WHEN {value} = '-0' THEN '0' WHEN contains({value}, '.') "
            f"THEN rtrim(rtrim({value}, '0'), '.') ELSE {value} END"
        )
    elif kind == "boolean":
        readable, key = convert_safe_sql(kind, cell), _convert_value_sql(kind, cell)
    elif kind == "date":
        readable, key = convert_safe_sql(kind, cell), _convert_value_sql(kind, f"trim({cell})")
    elif kind == "datetime":
        readable, key = convert_safe_sql(kind, cell), _convert_value_sql(kind, cell)
    else:
        return cell_sql(column, types)
    return f"CASE WHEN {readable} THEN {key} ELSE {cell_sql(column, types)} END"


def failed_mark_name(column: str) -> str:
    """The name of the hidden column that marks the failed cells of ``column``."""
    return FAILED_MARK_PREFIX + column


def _passengers(columns: Sequence[str], marks: dict[str, str]) -> list[str]:
    """The quoted mark columns of ``columns``, to be carried through a row step unchanged."""
    return [quote_identifier(marks[name]) for name in columns if name in marks]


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


def _check_out_headers(out_headers: list[str]) -> PlanRefusal | None:
    """Store-only named refusals on the headers a step would leave (no engine text)."""
    # - More than 512 headers after the step
    if len(out_headers) > MAX_COLUMNS:
        return PlanRefusal(f"The table exceeds the {MAX_COLUMNS}-column import limit.")

    # - Header name checks on all output headers: control characters, empty or space-only, starts with '__'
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
    return None


def _engine_validate(step: dict[str, Any]) -> tuple[dict[str, Any] | None, PlanRefusal | None]:
    """Run the engine's own step validator on one step (no rows involved). An engine error becomes a refusal that
    carries the engine's exact text; otherwise the validated, normalised copy of the step is returned."""
    from analytics_studio import transformations as engine

    try:
        validated = engine.validate_steps([copy.deepcopy(step)])
    except Exception as exc:  # the engine's own text is the reference, whatever the exception class
        text = str(exc)
        return None, PlanRefusal(text, expected_error=text)
    return validated[0], None


CONVERT_JOIN_ABOVE = 1_000  # more engine answers than this are joined from one text (OI-221)
CONVERT_CELL_SEPARATOR = "\x1f"


def _text_literal(value: str) -> str | None:
    """A SQL string literal for ``value``, or None when it cannot be written (NUL, lone surrogate)."""
    if "\x00" in value:
        return None
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        return None
    return "'" + value.replace("'", "''") + "'"


def _row_select(select_items: list[str], source_sql: str) -> str:
    """Select ``select_items`` from ``source_sql`` (a table or a filtered sub-select of the columns and "__rn"),
    with "__rn" renumbered dense from 0 in the original row order."""
    return (
        f'SELECT {", ".join(select_items)}, CAST(row_number() OVER (ORDER BY "__rn") - 1 AS BIGINT) AS "__rn" '
        f'FROM {source_sql} ORDER BY "__rn"'
    )


def _filter_condition(column_q: str, operator: str, literal: str | None) -> str:
    """The WHERE condition of a text filter operator (engine ``_filter_value_matches`` on a text cell:
    case-sensitive, no trimming; a NULL cell reads as the empty text for contains, begins and ends)."""
    if operator == "equals":
        return f"{column_q} = {literal}"
    if operator == "not_equals":
        return f"({column_q} IS NULL OR {column_q} != {literal})"
    if operator == "is_null":
        return f"{column_q} IS NULL"
    if operator == "is_not_null":
        return f"{column_q} IS NOT NULL"
    if operator == "is_blank":
        return f"({column_q} IS NULL OR {column_q} = '')"
    if operator == "is_not_blank":
        return f"({column_q} IS NOT NULL AND {column_q} != '')"
    cell = f"COALESCE({column_q}, '')"
    if operator == "contains":
        return f"contains({cell}, {literal})"
    if operator == "does_not_contain":
        return f"NOT contains({cell}, {literal})"
    if operator == "begins_with":
        return f"starts_with({cell}, {literal})"
    if operator == "does_not_begin_with":
        return f"NOT starts_with({cell}, {literal})"
    if operator == "ends_with":
        return f"ends_with({cell}, {literal})"
    if operator == "does_not_end_with":
        return f"NOT ends_with({cell}, {literal})"
    raise ValueError(f"not a text filter operator: {operator!r}")


def refusal_words(reason: str, step: dict[str, Any], facts: Any = None, failed_rn: int | None = None) -> str:
    """OI-763: a sort or number filter refusal names the column, the first such cell and what to do."""
    first = getattr(facts, "first_exotic", None)
    if reason in (EXOTIC_NUMBER_TEXT, SORT_EXOTIC_NUMBER_TEXT) and first is not None:
        return f"{reason} Column {facts.column!r}, row {first[0] + 1} holds {first[1]!r}: remove or replace it first."
    if failed_rn is not None and reason == FAILED_SORT_TEXT.format(column=step.get("column")):
        return f"{reason} The first one is in row {failed_rn + 1}."
    return reason


def _exact_exponents(column: str, facts: Any, types: dict[str, str] | None) -> bool:
    """OI-763: every unusual cell of a Decimal number column is exponent text that the DECIMAL cast reads exactly."""
    return (types or {}).get(column) == "decimal_number" and facts.exotic == getattr(facts, "exponent", 0)


def _decimal_literal(number: Decimal) -> str | None:
    """The digits-only text of a filter value that the store compares exactly, or None when it has more than 18
    fraction digits (after trailing zeros are dropped) or more than 20 integer digits. The size is decided from the
    digits and the exponent BEFORE anything is formatted, so a value such as 1e999999999 never builds a long string."""
    if number == 0:
        return "0"  # also -0, and zero with any exponent
    sign, digit_tuple, exponent = number.as_tuple()
    digits = list(digit_tuple)
    while exponent < 0 and len(digits) > 1 and digits[-1] == 0:
        digits.pop()
        exponent += 1
    if exponent < -18 or len(digits) + exponent - 1 > 19:
        return None
    return format(Decimal((sign, tuple(digits), exponent)), "f")


def _plan_numeric_filter(
    table_name: str, hdrs: list[str], column: str, operator: str, value: Any, facts: Any,
    marks: dict[str, str] | None = None, types: dict[str, str] | None = None,
) -> PlanSql | PlanRefusal:
    """A numeric filter (greater than and so on) on a text cell. Order of rules, as the engine evaluates them:
    (a) the value must be a number (engine text, even on an empty table); header refusals; no facts yet: ask for
    them; (b) the first non-empty cell, in row order, that is no number: the engine's text with its row;
    (c) a column with numbers in an unusual form, or a run of them over the cap: named refusal; a filter value
    with more digits than the store compares exactly: named refusal; (d) SQL that casts every non-empty cell
    (a stale fact makes the cast fail loudly, never a silent NULL)."""
    from analytics_studio import transformations as engine

    try:
        number = engine._parse_number(value)
    except Exception as exc:  # the engine's own text is the reference
        text = str(exc)
        return PlanRefusal(text, expected_error=text)
    header_refusal = _check_out_headers(hdrs)
    if header_refusal is not None:
        return header_refusal
    if facts is None:
        return PlanNeedsFacts(
            f"Filter operator {operator!r} {NEEDS_TYPED_COLUMN_TEXT}", None, table=table_name, column=column,
            grouped=_number_typed(column, types),
        )
    if getattr(facts, "table", None) != table_name or getattr(facts, "column", None) != column:
        return PlanRefusal(FACTS_MISMATCH_TEXT)
    if facts.first_bad_cell is not None:
        if facts.first_bad_rn is None:
            return PlanRefusal(FACTS_MISMATCH_TEXT)  # a bad cell without its row: the facts are wrong, never a TypeError
        try:
            engine._parse_row_number(facts.first_bad_cell, int(facts.first_bad_rn) + 1, column)
        except Exception as exc:
            text = str(exc)
            return PlanRefusal(text, expected_error=text)
        return PlanRefusal(FACTS_MISMATCH_TEXT)  # the cell the facts call bad parses: the facts are wrong
    if facts.run_capped:
        return PlanRefusal(RUN_CAP_TEXT)
    if facts.non_empty - facts.safe != facts.exotic:
        # No bad cell and no cap: every non-empty cell that is not safe must be one of the counted unusual forms,
        # else the SQL below would silently drop a row (a cell the cast does not read as the engine does).
        return PlanRefusal(FACTS_MISMATCH_TEXT)
    if facts.exotic > 0 and not _exact_exponents(column, facts, types):
        return PlanRefusal(EXOTIC_NUMBER_TEXT)
    literal = _decimal_literal(number)
    if literal is None:
        return PlanRefusal(VALUE_DIGITS_TEXT)
    column_q = cell_sql(column, types)
    if _number_typed(column, types):
        column_q = number_cell_sql(column_q)
    condition = (
        f"CASE WHEN {column_q} IS NULL OR {column_q} = '' THEN false "
        f"ELSE CAST(trim({column_q}) AS DECIMAL(38,18)) {NUMERIC_COMPARE_SYMBOL[operator]} "
        f"CAST('{literal}' AS DECIMAL(38,18)) END"
    )
    return _row_filter(table_name, hdrs, condition, marks or {}, types, facts)


def _row_filter(
    table_name: str, hdrs: list[str], condition: str, marks: dict[str, str], types: dict[str, str] | None,
    facts: Any = None,
) -> PlanSql:
    """The plan of a step that keeps the rows matching ``condition`` (written over ``cell_sql`` values)."""
    inner = [*(_cell_item(h, types) for h in hdrs), *_passengers(hdrs, marks)]
    source = f'(SELECT {", ".join(inner)}, "__rn" FROM {quote_identifier(table_name)} WHERE {condition})'
    outer = [*(quote_identifier(h) for h in hdrs), *_passengers(hdrs, marks)]
    return PlanSql(select_sql=_row_select(outer, source), out_headers=hdrs, facts=facts)


# The safe grammar of the date filters (see pq_facts.py for the reasoning).
_YEAR = r"(000[1-9]|00[1-9][0-9]|0[1-9][0-9]{2}|[1-9][0-9]{3})"
_HOUR = r"([01][0-9]|2[0-3])"
# Year 0001 to 9999, hour 00 to 23, a fraction of exactly 3 or 6 digits, the separator one space or an uppercase T,
# plain spaces around. Used with regexp_full_match (never a "$"-style test). Measured equal to Python 3.9, 3.11, 3.14
# and 3.15 for every cell it accepts (the calendar test is separate: see ``date_cell_ok_sql``).
SAFE_DATE_PATTERN = (
    rf"^[ ]*{_YEAR}-[0-9]{{2}}-[0-9]{{2}}([ T]{_HOUR}:[0-9]{{2}}(:[0-9]{{2}}(\.([0-9]{{3}}|[0-9]{{6}}))?)?)?[ ]*$"
)


def date_cell_ok_sql(column_q: str) -> str:
    """The SQL test "this cell is a safe date": the safe form AND the store's own calendar test (an invalid date such
    as 2026-02-30 or a minute of 60 does not cast, exactly as the engine does not parse it). NULL for an empty cell."""
    pattern = "'" + SAFE_DATE_PATTERN.replace("'", "''") + "'"
    return f"(regexp_full_match({column_q}, {pattern}) AND TRY_CAST(trim({column_q}) AS TIMESTAMP) IS NOT NULL)"


# Slice F1: the safe form of a convert to DATE is the date-only part of the safe form (no time of day): text with a
# time part is converted by the engine but Power BI reports an error for it, so the store refuses it by name.
SAFE_DATE_ONLY_PATTERN = rf"^[ ]*{_YEAR}-[0-9]{{2}}-[0-9]{{2}}[ ]*$"


def date_only_cell_ok_sql(column_q: str) -> str:
    """The SQL test "this cell is a safe date with no time part": the date-only form AND the store's calendar test."""
    pattern = "'" + SAFE_DATE_ONLY_PATTERN.replace("'", "''") + "'"
    return f"(regexp_full_match({column_q}, {pattern}) AND TRY_CAST(trim({column_q}) AS TIMESTAMP) IS NOT NULL)"


def _date_facts_ok(facts: Any, table_name: str, column: str) -> bool:
    """True when ``facts`` is date facts for this table and column whose numbers fit together."""
    if getattr(facts, "table", None) != table_name or getattr(facts, "column", None) != column:
        return False
    counts = []
    for name in ("safe_ok", "odd_naive", "odd_aware"):
        value = getattr(facts, name, None)
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            return False
        counts.append(value)
    if not isinstance(getattr(facts, "capped", None), bool):
        return False
    non_empty = getattr(facts, "non_empty", None)
    if non_empty is not None and (
        not isinstance(non_empty, int) or isinstance(non_empty, bool) or sum(counts) > non_empty
    ):
        return False
    return True


def _plan_date_filter(
    table_name: str, hdrs: list[str], column: str, operator: str, vstep: dict[str, Any], facts: Any,
    marks: dict[str, str] | None = None, types: dict[str, str] | None = None,
) -> PlanSql | PlanRefusal:
    """A date filter (before, after, on or after, on or before a value; earliest; latest) on a text cell.

    The engine's step validator has already run (bad value, a value on earliest/latest, a parameter: its own text) and
    the column exists. Order of rules: header refusals; no facts yet: ask for them; facts for another table or column,
    or numbers that do not fit: named mismatch. Then, from the facts of the whole column (the engine compares EVERY
    parsed cell, so the answer depends on all of them):

    * naive and aware datetimes cannot be compared: that is an ENGINE ERROR (a raw TypeError). A naive value (or
      earliest/latest) meets any aware cell; an aware value meets any naive cell. The plan carries the engine's text.
      It is known from the cells scanned so far, so it is given even when the scan hit the cap;
    * otherwise a scan that hit the cap, or a column with an unusual naive form (week dates, "20260105", "T10", hour 24,
      ...), or with aware cells only: named refusal, because the store compares only the safe forms;
    * otherwise SQL: CASE on the safe test (the safe form plus the store's calendar test) and a CAST, never TRY_CAST in
      the comparison. The literal is the engine's own parsed value, never the text of the filter.
    """
    from analytics_studio import transformations as engine

    value_operator = operator in DATE_COMPARE_SYMBOL
    literal = None
    value_aware = False
    if value_operator:
        parsed = engine._parse_row_date_or_datetime(vstep["value"])
        if parsed is None:  # the validator accepted it, so it parses; never reached unless the engine changes
            text = f"Transformation step 1 {engine._DATE_VALUE_REQUIRED_MESSAGE}"
            return PlanRefusal(text, expected_error=text)
        comparable = engine._to_comparable_datetime(parsed)
        value_aware = comparable.tzinfo is not None
        literal = comparable.isoformat(sep=" ", timespec="microseconds")
    header_refusal = _check_out_headers(hdrs)
    if header_refusal is not None:
        return header_refusal
    if facts is None:
        return PlanNeedsFacts(
            f"Filter operator {operator!r} {NEEDS_TYPED_COLUMN_TEXT}", None,
            table=table_name, column=column, kind="date_column",
        )
    if not _date_facts_ok(facts, table_name, column):
        return PlanRefusal(FACTS_MISMATCH_TEXT)
    naive_total = facts.safe_ok + facts.odd_naive
    aware_total = facts.odd_aware
    type_error = PlanRefusal(DATE_TYPE_ERROR_TEXT, expected_error=DATE_TYPE_ERROR_TEXT)
    column_q = cell_sql(column, types)
    ok = date_cell_ok_sql(column_q)
    if value_operator:
        if value_aware:
            if naive_total > 0:
                return type_error
        elif aware_total > 0:
            return type_error
        if facts.capped:
            return PlanRefusal(DATE_RUN_CAP_TEXT)
        if value_aware:
            if aware_total > 0:
                return PlanRefusal(DATE_EXOTIC_TEXT)
            condition = "false"  # nothing in the column parses: the engine drops every row and raises nothing
        else:
            if facts.odd_naive > 0:
                return PlanRefusal(DATE_EXOTIC_TEXT)
            condition = (
                f"CASE WHEN {ok} THEN CAST(trim({column_q}) AS TIMESTAMP) {DATE_COMPARE_SYMBOL[operator]} "
                f"CAST('{literal}' AS TIMESTAMP) ELSE false END"
            )
    else:
        if naive_total > 0 and aware_total > 0:
            return type_error
        if facts.capped:
            return PlanRefusal(DATE_RUN_CAP_TEXT)
        if facts.odd_naive > 0 or aware_total > 0:
            return PlanRefusal(DATE_EXTREME_TEXT)
        aggregate = "min" if operator == "is_earliest" else "max"
        table_q = quote_identifier(table_name)
        extreme = f"(SELECT {aggregate}(CASE WHEN {ok} THEN CAST(trim({column_q}) AS TIMESTAMP) END) FROM {table_q})"
        condition = f"CASE WHEN {ok} THEN CAST(trim({column_q}) AS TIMESTAMP) = {extreme} ELSE false END"
    return _row_filter(table_name, hdrs, condition, marks or {}, types, facts)


def _sort_select(
    hdrs: list[str], table_name: str, column: str, numeric: bool, direction: str, marks: dict[str, str],
    types: dict[str, str] | None = None,
) -> str:
    """The SQL of a sort step. Its own template: the new ``__rn`` is the position in the SORTED order, so the window
    orders by (empty flag, key, source ``__rn``), never by the source order alone.

    * the empty flag is ASC for both directions and is set by direction: empty cells (NULL or the empty text; a cell
      of spaces is not empty) go FIRST when ascending and LAST when descending, as Power BI's Sort Rows step does
      (measured, TASK 80), and keep their original order (the key of an empty cell is NULL, so NULL and '' tie);
    * the key is the number on the numeric path (CASE on non-empty plus CAST, so a stale fact fails loudly; never
      TRY_CAST, which would turn a cell it cannot read into a silent NULL) and the cell text on the text path (the
      store's default ordering is plain code-point order, the engine's order for ``case_sensitive=True``);
    * the source ``__rn`` ascending is the tie break for BOTH directions: Python's stable sort with reverse=True keeps
      equal keys in their original order;
    * hardened against the connection's settings (``default_collation``, ``default_order``): every direction is spelled
      out (the empty flag, the ``__rn`` tie break and the outer order are ``ASC``) and the text key is compared with
      the ``BINARY`` collation, so a connection set to ``nocase`` or ``DESC`` still gives the engine's order. The
      controller's job also refuses to run when the settings are not the defaults (a first line of defence).
    """
    column_q = cell_sql(column, types)
    if numeric and _number_typed(column, types):
        column_q = number_cell_sql(column_q)
    empty = f"{column_q} IS NULL OR {column_q} = ''"
    if numeric:
        key = f"CASE WHEN {empty} THEN NULL ELSE CAST(trim({column_q}) AS DECIMAL(38,18)) END"
    elif (types or {}).get(column) == "datetime":  # OI-769: by its moment, not as written (a space or a T)
        cell = quote_identifier(column)
        readable = f"{convert_safe_sql('datetime', cell)} OR {convert_safe_sql('text_datetime', cell)}"  # .5 too
        written = f"regexp_replace({column_q}, '^([0-9]{{4}}-[0-9]{{2}}-[0-9]{{2}}) ', '\\1T')"  # 7 digits: not readable
        moment = f"CASE WHEN {readable} THEN {_convert_value_sql('datetime', cell)} ELSE {written} END"
        key = f'CASE WHEN {empty} THEN NULL ELSE ({moment}) COLLATE "BINARY" END'
    else:
        key = f'CASE WHEN {empty} THEN NULL ELSE {column_q} COLLATE "BINARY" END'
    word = "DESC" if direction == "desc" else "ASC"
    empty_flag = "1" if direction == "desc" else "0"  # ascending: empties first (0); descending: last (1)
    other_flag = "0" if direction == "desc" else "1"
    items = ", ".join([*(_cell_item(h, types) for h in hdrs), *_passengers(hdrs, marks)])
    # OI-474: a failed cell goes last in both directions, as an error cell does in the engine's sort
    failed = f"WHEN {quote_identifier(marks[column])} THEN 2 " if column in marks else ""
    return (
        f"SELECT {items}, CAST(row_number() OVER (ORDER BY (CASE {failed}WHEN {empty} THEN {empty_flag} ELSE {other_flag} END) ASC, "
        f'{key} {word}, "__rn" ASC) - 1 AS BIGINT) AS "__rn" '
        f'FROM {quote_identifier(table_name)} ORDER BY "__rn" ASC'
    )


def _plan_sort(
    table_name: str, hdrs: list[str], column: str, direction: str, facts: Any,
    text_sort: bool = False, marks: dict[str, str] | None = None, types: dict[str, str] | None = None,
) -> PlanSql | PlanRefusal:
    """sort_rows. The engine sorts numerically when EVERY non-empty cell of the column is a number for its own
    ``_parse_number``, else as plain text. Whether that holds is a fact about the whole column: no facts yet: ask for
    them; a cell that is no number: the column is TEXT; else any unusual number form (or a run of them over the cap):
    named refusal; else the NUMERIC path (a column with no non-empty cell is numeric vacuously: the order is the
    original order). ``text_sort`` (the column's type is text): the TEXT path, no facts needed (UX18.1)."""
    from analytics_studio import transformations as engine

    marks = marks or {}
    header_refusal = _check_out_headers(hdrs)
    if header_refusal is not None:
        return header_refusal
    if text_sort:
        return PlanSql(select_sql=_sort_select(hdrs, table_name, column, False, direction, marks, types), out_headers=hdrs)
    if facts is None:
        return PlanNeedsFacts(
            f"Sort rows {NEEDS_TYPED_COLUMN_TEXT}", None, table=table_name, column=column,
            grouped=_number_typed(column, types),
        )
    if getattr(facts, "table", None) != table_name or getattr(facts, "column", None) != column:
        return PlanRefusal(FACTS_MISMATCH_TEXT)
    if facts.first_bad_cell is not None:
        if facts.first_bad_rn is None or facts.first_bad_cell == "":
            return PlanRefusal(FACTS_MISMATCH_TEXT)  # a bad cell without its row, or an empty one: the facts are wrong
        try:
            engine._parse_number(facts.first_bad_cell)
        except Exception:  # the engine rejects the cell: the column is text
            return PlanSql(
                select_sql=_sort_select(hdrs, table_name, column, False, direction, marks, types), out_headers=hdrs,
                facts=facts,
            )
        return PlanRefusal(FACTS_MISMATCH_TEXT)  # the cell the facts call bad parses: the facts are wrong
    if facts.run_capped:
        return PlanRefusal(RUN_CAP_TEXT)
    if facts.non_empty - facts.safe != facts.exotic:
        return PlanRefusal(FACTS_MISMATCH_TEXT)
    if facts.exotic > 0 and not _exact_exponents(column, facts, types):
        return PlanRefusal(SORT_EXOTIC_NUMBER_TEXT)
    return PlanSql(
        select_sql=_sort_select(hdrs, table_name, column, True, direction, marks, types), out_headers=hdrs, facts=facts
    )


def _plan_value_op(
    table_name: str, headers: Sequence[str], step: dict[str, Any], op: str, facts: Any = None,
    text_sort: bool = False, marks: dict[str, str] | None = None, failed: Collection[str] | None = None,
    types: dict[str, str] | None = None,
) -> PlanSql | PlanRefusal:
    """Plan filter_rows (text operators), remove_duplicates, remove_blank_rows, trim_text, clean_text and
    replace_value. Order of checks follows the engine: step validator, the column limit of the table, the column,
    the operator's own value; then the store-only named refusals; then the SQL. No facts about the data are used."""
    vstep, refusal = _engine_validate(step)
    if refusal is not None:
        return refusal
    assert vstep is not None

    hdrs = list(headers)
    if len(hdrs) > MAX_COLUMNS:
        return PlanRefusal(
            f"The table exceeds the {MAX_COLUMNS}-column import limit.",
            expected_error=f"The table exceeds the {MAX_COLUMNS}-column import limit.",
        )

    def missing(column: str) -> PlanRefusal:
        text = f"Column {column!r} does not exist."
        return PlanRefusal(text, expected_error=text)

    marks = marks or {}
    q_table = quote_identifier(table_name)
    all_items = [*(quote_identifier(h) for h in hdrs), *_passengers(hdrs, marks)]
    sql: str

    if op == "remove_blank_rows":
        header_refusal = _check_out_headers(hdrs)
        if header_refusal is not None:
            return header_refusal
        cells = [cell_sql(h, types) for h in hdrs]
        keep = " OR ".join(
            [*(f"({c} IS NOT NULL AND {c} != '')" for c in cells), *_passengers(hdrs, marks)]  # a failed cell is not blank
        )
        return _row_filter(table_name, hdrs, keep, marks, types)

    if op == "remove_duplicates":
        key_columns = vstep.get("columns")
        if key_columns is None:
            key_columns = hdrs
        for column in key_columns:
            if column not in hdrs:
                return missing(column)
        header_refusal = _check_out_headers(hdrs)
        if header_refusal is not None:
            return header_refusal
        # OI-616: a key column that holds failed cells is refused (``failed`` None: the caller has not looked yet)
        for column in key_columns:
            if failed is not None and column in failed:
                return PlanRefusal(FAILED_DEDUPE_TEXT.format(column=column))
        # a mark column can outlive its failed cells; one that is still carried makes no two rows differ
        keys = ", ".join(
            [*(_duplicate_key_sql(c, types) for c in key_columns),
             *(f'CASE WHEN {m} THEN "__rn" END' for m in _passengers(key_columns, marks))]
        )
        first_rows = f'SELECT min("__rn") FROM {q_table} GROUP BY {keys}'
        return _row_filter(table_name, hdrs, f'"__rn" IN ({first_rows})', marks, types)

    column = vstep["column"]
    if column not in hdrs:
        return missing(column)
    column_q = quote_identifier(column)

    if op == "sort_rows":
        if failed is not None and column in failed:
            return PlanRefusal(FAILED_SORT_TEXT.format(column=column))
        return _plan_sort(table_name, hdrs, column, vstep["direction"], facts, text_sort, marks, types)

    if op == "filter_rows":
        if "parameter" in vstep:
            return PlanRefusal(PARAMETER_FILTER_TEXT)
        operator = vstep["operator"]
        # OI-474: the small table reports an error for every filter but a date filter once it meets a failed cell
        if column in (marks if failed is None else failed) and operator not in DATE_FILTER_OPERATORS:
            return PlanRefusal(FAILED_FILTER_TEXT.format(column=column))
        if operator in NUMERIC_FILTER_OPERATORS:
            return _plan_numeric_filter(table_name, hdrs, column, operator, vstep["value"], facts, marks, types)
        if operator in DATE_FILTER_OPERATORS:
            return _plan_date_filter(table_name, hdrs, column, operator, vstep, facts, marks, types)
        if operator not in TEXT_FILTER_OPERATORS:
            return PlanRefusal(f"Filter operator {operator!r} {NEEDS_TYPED_COLUMN_TEXT}")
        literal = None
        if operator not in ("is_blank", "is_not_blank", "is_null", "is_not_null"):
            literal = _text_literal(vstep["value"])
            if literal is None:
                return PlanRefusal(UNSAFE_TEXT_VALUE_TEXT)
        header_refusal = _check_out_headers(hdrs)
        if header_refusal is not None:
            return header_refusal
        value_q = cell_sql(column, types)
        if operator == "equals" and (types or {}).get(column) == "boolean":
            # OI-611: a true/false cell is compared as its value (engine ``_filter_values_equal``)
            wanted = vstep["value"].strip().casefold()
            where = f"lower(trim({value_q})) = '{wanted}'" if wanted in ("true", "false") else "false"
        else:
            where = _filter_condition(value_q, operator, literal)
        return _row_filter(table_name, hdrs, where, marks, types)

    header_refusal = _check_out_headers(hdrs)
    if op in ("trim_text", "clean_text"):
        if header_refusal is not None:
            return header_refusal
        if op == "trim_text":
            literal = _text_literal(PY_WHITESPACE)
            expr = f"trim({column_q}, {literal})"
        else:
            expr = f"regexp_replace({column_q}, '{CLEAN_CC_REGEX}', '', 'g')"
    else:  # replace_value
        kind = (types or {}).get(column, "text")
        old, new = vstep["value"], vstep["replacement"]
        if kind in CONVERT_PLANNED_TYPES and isinstance(old, str) and vstep.get("replacer") != "text":
            return _plan_typed_replace(table_name, hdrs, column, kind, old, new, facts, marks, types)
        if new is None or old is None:
            return PlanRefusal(NULL_REPLACEMENT_TEXT)
        if vstep.get("replacer") == "text":
            old_literal, new_literal = _text_literal(old), _text_literal(new)
            if old_literal is None or new_literal is None:
                return PlanRefusal(UNSAFE_TEXT_VALUE_TEXT)
            expr = f"replace({column_q}, {old_literal}, {new_literal})"
        elif isinstance(old, str):
            if not isinstance(new, str):
                return PlanRefusal(TYPED_REPLACEMENT_TEXT)
            old_literal, new_literal = _text_literal(old), _text_literal(new)
            if old_literal is None or new_literal is None:
                return PlanRefusal(UNSAFE_TEXT_VALUE_TEXT)
            expr = f"CASE WHEN {column_q} = {old_literal} THEN {new_literal} ELSE {column_q} END"
        else:
            expr = column_q  # a number or boolean search value never equals a text cell
        if header_refusal is not None:
            return header_refusal
    select_items = [f"{expr} AS {quote_identifier(h)}" if h == column else _cell_item(h, types) for h in hdrs]
    select_items += _passengers(hdrs, marks)
    sql = f'SELECT {", ".join(select_items)}, "__rn" FROM {q_table} ORDER BY "__rn"'
    return PlanSql(select_sql=sql, out_headers=hdrs)


def _replace_value_of(raw: str, kind: str, field_name: str) -> Any:
    """``raw`` as a value of the type ``kind``, by the rules and sentences of the in-memory Replace Values dialog."""
    from analytics_studio.local_table_dialogs import ReplaceValuesDialog

    return ReplaceValuesDialog._parse_field_value(SimpleNamespace(_column_type=kind), raw, field_name)


def _plan_typed_replace(
    table_name: str, hdrs: list[str], column: str, kind: str, search: str, replacement: str, facts: Any,
    marks: dict[str, str], types: dict[str, str] | None,
) -> PlanSql | PlanRefusal:
    """replace_value on a number, date or true/false column: a cell matches when its VALUE equals the search value and
    the new cell is written in the stored form of the type. A failed cell never matches and stays. The facts are those
    of the column's own type (a cell in a form only the engine reads takes the engine's answer, or the step is refused).
    """
    from analytics_studio import transformations as engine

    try:
        old = _replace_value_of(search, kind, "Value To Find")
        new = _replace_value_of(replacement, kind, "Replace With")
    except engine.TransformationError as exc:
        return PlanRefusal(str(exc), expected_error=str(exc))

    number = kind in ("whole_number", "decimal_number")
    wanted = written = None
    if old is not None:
        if number:
            wanted = _decimal_literal(Decimal(search.strip()))
            if wanted is None:
                return PlanRefusal(REPLACE_DIGITS_TEXT)
        elif kind == "boolean":
            wanted = "TRUE" if old else "FALSE"
        else:
            wanted = engine._to_comparable_datetime(engine._parse_row_date_or_datetime(old))
    if new is not None:
        if kind == "whole_number":
            if not -(2 ** 63) <= new < 2 ** 63:
                return PlanRefusal("Replace With must be a valid number.")
            written = str(new)
        elif kind == "decimal_number":
            exact = Decimal(replacement.strip())
            if _decimal_literal(exact) is None:
                return PlanRefusal(REPLACE_DIGITS_TEXT)
            written = format(exact, "f")
        elif kind == "boolean":
            written = "TRUE" if new else "FALSE"
        else:
            moment = engine._to_comparable_datetime(engine._parse_row_date_or_datetime(new))
            if moment.tzinfo is not None:
                return PlanRefusal(REPLACE_ZONE_TEXT)
            if kind == "date":
                if moment.time() != datetime.min.time():
                    return PlanRefusal(REPLACE_DATE_TIME_TEXT)
                written = moment.date().isoformat()
            else:
                written = moment.isoformat()

    header_refusal = _check_out_headers(hdrs)
    if header_refusal is not None:
        return header_refusal
    if facts is None:
        return PlanNeedsFacts(
            f"Replace values {NEEDS_TYPED_COLUMN_TEXT}", None,
            table=table_name, column=column, kind="convert_column", target=kind,
        )
    if not _convert_facts_ok(facts, table_name, column, kind):
        return PlanRefusal(FACTS_MISMATCH_TEXT)
    if facts.capped:
        return PlanRefusal(CONVERT_RUN_CAP_TEXT)
    column_q = quote_identifier(column)
    built = _converted_cell_sql(column_q, kind, facts)
    if isinstance(built, PlanRefusal):
        return built
    value, join, _ = built
    cell = cell_sql(column, types)
    if old is None:
        matches = f"{cell} IS NULL"
    elif number:  # the digits of the value: 1.50 is 1.5, -0 is 0
        key = f"CASE WHEN contains({value}, '.') THEN rtrim(rtrim({value}, '0'), '.') ELSE {value} END"
        matches = f"CASE WHEN ({key}) = '-0' THEN '0' ELSE ({key}) END = '{wanted}'"
    elif kind == "boolean":
        matches = f"({value}) = '{wanted}'"
    elif wanted.tzinfo is not None:
        matches = "false"  # a time with a zone equals no time without one
    else:
        literal = wanted.isoformat(sep=" ", timespec="microseconds")
        matches = f"CAST(({value}) AS TIMESTAMP) = CAST('{literal}' AS TIMESTAMP)"
    if column in marks:
        matches = f"({matches}) AND {quote_identifier(marks[column])} IS NOT TRUE"
    out = "NULL" if written is None else _text_literal(written)
    if kind == "datetime" and written is not None:
        # OI-630, OI-718: beside imported "date time" cells the new cell has their space (as the dialog writes it on a
        # small table), else "T"
        spaced = written.replace("T", " ")
        out = (f"CASE WHEN (SELECT bool_or(substr({cell}, 11, 1) = ' ') FROM {quote_identifier(table_name)}) "
               f"THEN {_text_literal(spaced)} ELSE {out} END")
    replaced = f"CASE WHEN {matches} THEN {out} ELSE {cell} END AS {column_q}"
    items = [replaced if h == column else _cell_item(h, types) for h in hdrs]
    items += _passengers(hdrs, marks)
    sql = f'SELECT {", ".join(items)}, "__rn" FROM {quote_identifier(table_name)}{join} ORDER BY "__rn"'
    return PlanSql(select_sql=sql, out_headers=hdrs, facts=facts)


# Slice F2-2: the whitespace that Power BI turns into null for whole and decimal numbers (the engine's
# _POWER_BI_NULL_WHITESPACE: U+0009-U+000D, U+0085, U+00A0, U+1680, U+2000-U+200A, U+2028, U+2029, U+202F, U+205F,
# U+3000 and U+0020). An RE2 class with \x{..} escapes: RE2's \s is ASCII only, so it is not used.
_CONVERT_NULL_WHITESPACE_PATTERN = (
    r"[\x{9}-\x{d}\x{20}\x{85}\x{a0}\x{1680}\x{2000}-\x{200a}\x{2028}\x{2029}\x{202f}\x{205f}\x{3000}]+"
)


def convert_null_sql(target: str, column_q: str) -> str:
    """The SQL test "this text cell becomes null in a convert to ``target``" (a boolean for a non-NULL cell; the caller
    tests SQL NULL cells itself). It is the SQL form of the engine's ``_convert_null_cell``: the empty text, text of only
    U+0020 spaces and ``null`` in any letter case with U+0020 spaces around it, for every planned type; and for
    whole_number and decimal_number also text made only of the measured whitespace set. Python's ``strip()`` is not
    used (it takes more characters than Power BI does)."""
    # Change Type to Text of a typed column: the null cells of its own type
    target = target.removeprefix("text_").removesuffix(FILE_TEXT_SUFFIX)
    if target not in CONVERT_PLANNED_TYPES:
        raise ValueError(f"No null-cell rule for the type {target!r}.")
    core = f"trim({column_q}, ' ')"
    text_null = f"({core} = '' OR lower({core}) = 'null')"
    if target == "duration":
        return f"({column_q} = '')"  # the engine makes only the empty text null here; "null" or spaces are its to answer
    if target in ("whole_number", "decimal_number"):
        pattern = "'" + _CONVERT_NULL_WHITESPACE_PATTERN.replace("'", "''") + "'"
        return f"({text_null} OR regexp_full_match({column_q}, {pattern}))"
    return text_null


def _tiny_text_ok_sql(column_q: str) -> str:
    """OI-743: a number below 0.0001 whose 15 digits give the same double: the small table writes those digits."""
    number = f"TRY_CAST({column_q} AS DOUBLE)"
    return (
        f"(regexp_full_match({column_q}, '-?[0-9]+([.][0-9]+)?([eE][+-]?[0-9]+)?') "
        f"AND abs({number}) < CAST('0.0001' AS DOUBLE) AND abs({number}) > CAST('1e-300' AS DOUBLE) "
        f"AND CAST(printf('%.15g', {number}) AS DOUBLE) = {number})"
    )


# OI-767: the facts target "text_decimal_number_file": a number column that keeps the file's text (keeps_file_text)
FILE_TEXT_SUFFIX = "_file"
FILE_TEXT_NUMBER = "text_decimal_number" + FILE_TEXT_SUFFIX


def _long_digits_sql(text: str) -> str:
    """More than 15 significant digits: leading and closing zeros, the sign, dot and commas not counted."""
    return f"length(trim(regexp_replace({text}, '[^0-9]', '', 'g'), '0')) > {_TEXT_DECIMAL_DIGITS}"


def _long_plain_sql(column_q: str) -> str:
    """OI-767: a plain number below 1e16 with more than 15 significant digits; SQL writes its digits itself."""
    core = f"trim({column_q}, ' ')"
    shape = r"[+-]?([0-9]+|[0-9]{1,3}(,[0-9]{3})+)([.][0-9]+)?"
    whole = f"ltrim(regexp_replace(split_part({core}, '.', 1), '[^0-9]', '', 'g'), '0')"
    return (f"(regexp_full_match({core}, '{shape}') AND {_long_digits_sql(core)} AND length({whole}) <= 16)")


def _long_plain_text_sql(column_q: str) -> str:
    """The text of a ``_long_plain_sql`` cell, as ``format(Decimal(cell), "f")`` writes it."""
    body = f"regexp_replace(trim({column_q}, ' '), '[+,-]', '', 'g')"
    whole = f"ltrim(split_part({body}, '.', 1), '0')"
    return (
        f"CASE WHEN trim({column_q}, ' ') LIKE '-%' THEN '-' ELSE '' END || "
        f"CASE WHEN {whole} = '' THEN '0' ELSE {whole} END || "
        f"CASE WHEN contains({body}, '.') THEN '.' || split_part({body}, '.', 2) ELSE '' END"
    )


def convert_safe_sql(target: str, column_q: str) -> str:
    """The SQL test "this cell is written in the safe form of ``target``" (a boolean for a non-NULL cell). The date and
    datetime forms are the date filters' safe form plus the store's calendar test; the others are one regular
    expression each, matched with regexp_full_match."""
    if target == "text_datetime":  # OI-743: "2026-01-05 08:30:00[.ffffff]", years SQL and Python write alike
        shape = "[1-9][0-9]{3}-[0-9]{2}-[0-9]{2}[ T]([01][0-9]|2[0-3]):[0-9]{2}:[0-9]{2}([.][0-9]{1,6})?"
        return f"(regexp_full_match({column_q}, '{shape}') AND TRY_CAST({column_q} AS TIMESTAMP) IS NOT NULL)"
    if target == FILE_TEXT_NUMBER:  # a long number in another form (an exponent) takes the engine's text
        mantissa = f"regexp_replace({column_q}, '[eE].*', '')"
        return (f"({_long_plain_sql(column_q)} OR ({convert_safe_sql('text_decimal_number', column_q)} "
                f"AND NOT {_long_digits_sql(mantissa)}))")
    if target == "text_decimal_number":  # OI-743: plain digits from 0.0001 to below 1e15, an unsigned zero, or tiny
        number = f"abs(TRY_CAST({column_q} AS DOUBLE))"
        return (
            f"((regexp_full_match({column_q}, '-?[0-9]+([.][0-9]+)?') AND (regexp_full_match({column_q}, '0+([.]0+)?') "
            f"OR ({number} >= CAST('0.0001' AS DOUBLE) AND {number} < CAST('1e15' AS DOUBLE)))) "
            f"OR {_tiny_text_ok_sql(column_q)})"
        )
    if target == "date":
        return date_only_cell_ok_sql(column_q)
    if target == "datetime":
        return date_cell_ok_sql(column_q)

    def lit(pattern: str) -> str:
        return "'" + pattern.replace("'", "''") + "'"

    if target == "whole_number":
        return f"regexp_full_match({column_q}, {lit(_CONVERT_WHOLE_PATTERN)})"
    if target == "decimal_number":
        return (
            f"(regexp_full_match({column_q}, {lit(_CONVERT_DECIMAL_PATTERN)}) "
            f"AND NOT regexp_full_match({column_q}, {lit(_CONVERT_DECIMAL_TINY_PATTERN)}))"
        )
    if target == "boolean":
        return f"regexp_full_match({column_q}, {lit(_CONVERT_BOOLEAN_PATTERN)})"
    if target == "duration":
        return f"regexp_full_match({column_q}, {lit(_CONVERT_DURATION_PATTERN)})"
    raise ValueError(f"No safe form for the type {target!r}.")


def _convert_value_sql(target: str, column_q: str) -> str:
    """The SQL text of a safe cell after the conversion to ``target``: exactly the text the engine's converted value
    has under ``cell_to_text``. Only evaluated for cells that pass ``convert_safe_sql`` (inside one CASE)."""
    if target == "text_datetime":  # the text of ``transformations._new_step_text`` for a cell of this shape
        return f"strftime(TRY_CAST(substr({column_q}, 1, 19) AS TIMESTAMP), '%-m/%-d/%Y %-I:%M:%S %p')"
    if target == FILE_TEXT_NUMBER:
        return (f"CASE WHEN {_long_plain_sql(column_q)} THEN {_long_plain_text_sql(column_q)} "
                f"ELSE {_convert_value_sql('text_decimal_number', column_q)} END")
    if target == "text_decimal_number":  # the same for a number: the value's digits, else the double's
        value = _convert_value_sql("decimal_number", column_q)
        short = f"CASE WHEN contains({value}, '.') THEN rtrim(rtrim({value}, '0'), '.') ELSE {value} END"
        digits = f"length(trim(replace(replace({value}, '-', ''), '.', ''), '0'))"
        number = f"CAST({column_q} AS DOUBLE)"
        fifteen = f"printf('%.15g', {number})"
        return (
            f"CASE WHEN {_tiny_text_ok_sql(column_q)} THEN replace({fifteen}, 'e', 'E') "
            f"WHEN {digits} <= {_TEXT_DECIMAL_DIGITS} OR ({digits} = 17 AND abs({number}) < 1) THEN {short} "
            f"WHEN CAST({fifteen} AS DOUBLE) = {number} THEN {fifteen} ELSE printf('%.17g', {number}) END"
        )
    t = f"trim({column_q})"
    if target == "duration":  # the days, as the in-memory model holds them: ticks / 864e9 (correctly rounded)
        clock = "([0-9]{2}):([0-9]{2}):([0-9]{2})$"
        part = lambda group: f"CAST(regexp_extract({t}, '{clock}', {group}) AS BIGINT)"
        days = f"CAST('0' || regexp_extract({t}, '^([0-9]+)\\.', 1) AS BIGINT)"
        seconds = f"({days} * 86400 + {part(1)} * 3600 + {part(2)} * 60 + {part(3)})"
        return f"CAST(CAST({seconds} AS DOUBLE) / CAST('86400' AS DOUBLE) AS VARCHAR)"
    if target in ("whole_number", "decimal_number"):
        t = f"replace({t}, ',', '')"  # the safe form has commas only as thousands groups
    if target == "date":
        return f"substr({t}, 1, 10)"
    if target == "datetime":
        ts = f"CAST({t} AS TIMESTAMP)"
        text = (
            f"CASE WHEN microsecond({ts}) % 1000000 = 0 THEN strftime({ts}, '%Y-%m-%dT%H:%M:%S') "
            f"ELSE strftime({ts}, '%Y-%m-%dT%H:%M:%S.%f') END"
        )
        # strftime does not pad a year below 1000 to four digits; the engine's isoformat does.
        return f"lpad(split_part({text}, '-', 1), 4, '0') || substr({text}, length(split_part({text}, '-', 1)) + 1)"
    if target == "whole_number":
        return f"CAST(CAST({t} AS BIGINT) AS VARCHAR)"
    if target == "boolean":
        return f"CASE upper({t}) WHEN 'TRUE' THEN 'TRUE' ELSE 'FALSE' END"
    if target == "decimal_number":
        sign = f"CASE WHEN {t} LIKE '-%' THEN '-' ELSE '' END"
        body = f"regexp_replace({t}, '^[+-]', '')"
        whole = f"regexp_extract({body}, '^([0-9]+)', 1)"
        fraction = f"regexp_extract({body}, '\\.([0-9]+)$', 1)"
        whole_text = f"CASE WHEN ltrim({whole}, '0') = '' THEN '0' ELSE ltrim({whole}, '0') END"
        all_zero = f"(ltrim({whole}, '0') = '' AND ltrim({fraction}, '0') = '')"
        return (
            f"CASE WHEN {all_zero} THEN {sign} || '0' "
            f"ELSE {sign} || {whole_text} || CASE WHEN {fraction} = '' THEN '' ELSE '.' || {fraction} END END"
        )
    raise ValueError(f"No conversion for the type {target!r}.")


def _convert_facts_ok(facts: Any, table_name: str, column: str, target: str) -> bool:
    """True when ``facts`` is convert facts for this table, column and target whose numbers fit together."""
    if (
        getattr(facts, "table", None) != table_name or getattr(facts, "column", None) != column
        or getattr(facts, "target", None) != target
    ):
        return False
    values = {}
    for name in ("non_empty", "empty", "safe_ok", "already_error", "unusual", "fails", "inexact"):
        value = getattr(facts, name, None)
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            return False
        values[name] = value
    if not isinstance(getattr(facts, "capped", None), bool):
        return False
    if values["safe_ok"] > values["non_empty"] or values["already_error"] > values["non_empty"]:
        return False
    if values["inexact"] > values["fails"]:
        return False
    # Every distinct odd cell is a cell that is neither empty nor safe, so there are at most that many of them.
    if values["unusual"] + values["fails"] > values["non_empty"] - values["safe_ok"]:
        return False
    # ... and when the scan was not cut short, every non-empty cell that is not safe is an odd cell, so there is at
    # least one of them (a cell the engine converts or one it fails on).
    if not facts.capped and values["non_empty"] > values["safe_ok"] and values["unusual"] + values["fails"] < 1:
        return False
    return True


def _change_type_decimals(answers: Sequence[tuple[str, str]], plain: bool = False) -> tuple[tuple[str, str], ...]:
    """OI-714: the odd cells of a Change Type to decimal number with the small table's own text ("1e-3" is "0.001",
    "1e3" is "1E+3", "0.0000001" is "1E-7")."""
    from analytics_studio.power_query_values import cell_to_text
    from analytics_studio.transformations import _convert_value, _plain_decimal

    spell = _plain_decimal if plain else (lambda value: value)  # OI-785: a step marked pbi_decimal
    return tuple((cell, cell_to_text(spell(_convert_value(cell, "decimal_number", 1, "")))) for cell, _digits in answers)


def _converted_cell_sql(
    column_q: str, target: str, facts: Any, *, keep_unreadable: bool = False, exponents: bool = False,
    whole: bool = False, plain: bool = False,
) -> tuple[str, str, Sequence[tuple[str, int | str]]] | PlanRefusal:
    """(the SQL value of a cell converted to ``target``, the join it needs, the engine answers it uses).

    A blank or null cell is NULL; a safe cell is converted in SQL; an odd cell the engine reads takes the engine's
    answer (``facts.answers``). Any other cell is NULL, or stays as it is with ``keep_unreadable``; without that flag
    odd cells that have no answer are a named refusal.
    """
    # OI-221: a Duration cell in another form that the engine converts is written out with the engine's own answer
    # OI-322: the same for a date text in a shape only the engine reads
    # OI-629: ``exponents`` (decimal number to Whole number) takes the facts' exact digits of an exponent cell
    # OI-703: ``whole`` (Change Type on text) takes the engine's whole number of a cell such as "2.5" or "1e3"
    wanted = (target in ("duration", "date", "datetime", "text_datetime", "text_decimal_number", FILE_TEXT_NUMBER) or (exponents and target == "decimal_number")
              or (whole and target in ("whole_number", "decimal_number", "boolean")))
    answers = facts.answers if facts is not None and wanted else ()
    if whole and target == "decimal_number":
        answers = _change_type_decimals(answers, plain)
    elif exponents and target == "decimal_number":
        answers = tuple(answer for answer in answers if answer[1])  # OI-629: only a cell with exact plain digits
    if facts is not None and facts.unusual > len(answers) and not keep_unreadable:
        return PlanRefusal(CONVERT_UNUSUAL_TEXT)
    if any(_text_literal(cell) is None for cell, _ in answers):
        return PlanRefusal(CONVERT_UNUSUAL_TEXT)
    join = ""
    if len(answers) > CONVERT_JOIN_ABOVE:
        # OI-221: the engine's answers go in as ONE text each (cells, microseconds) and are joined: no line per cell
        if any(CONVERT_CELL_SEPARATOR in cell for cell, _ in answers):
            return PlanRefusal(CONVERT_UNUSUAL_TEXT)
        cells = _text_literal(CONVERT_CELL_SEPARATOR.join(cell for cell, _ in answers))
        micros = _text_literal(",".join(str(micro) for _, micro in answers))  # or date texts, which hold no comma
        join = (
            f' LEFT JOIN (SELECT unnest(string_split({cells}, chr({ord(CONVERT_CELL_SEPARATOR)}))) AS "__odd_cell", '
            f'unnest(string_split({micros}, \',\')) AS "__odd_us") AS "__odd" ON {column_q} = "__odd"."__odd_cell"'
        )
        odd = (
            f'WHEN "__odd"."__odd_cell" IS NOT NULL THEN '
            f'CAST(CAST(CAST("__odd"."__odd_us" AS DOUBLE) / CAST(\'1000000\' AS DOUBLE) / CAST(\'86400\' AS DOUBLE) AS VARCHAR) AS VARCHAR) '
        )
        if target != "duration":
            odd = 'WHEN "__odd"."__odd_cell" IS NOT NULL THEN "__odd"."__odd_us" '
    elif target != "duration":
        odd = "".join(f"WHEN {column_q} = {_text_literal(cell)} THEN {_text_literal(text)} " for cell, text in answers)
    else:
        odd = "".join(  # microseconds / 86400000000 is the in-memory days (total_seconds() / 86400)
            f"WHEN {column_q} = {_text_literal(cell)} THEN "
            f"CAST(CAST(CAST('{micro}' AS DOUBLE) / CAST('1000000' AS DOUBLE) / CAST('86400' AS DOUBLE) AS VARCHAR) AS VARCHAR) "
            for cell, micro in answers
        )
    other = column_q if keep_unreadable else "NULL"
    value = (
        f"CASE WHEN {column_q} IS NULL OR {convert_null_sql(target, column_q)} THEN NULL "
        f"{odd}WHEN {convert_safe_sql(target, column_q)} THEN {_convert_value_sql(target, column_q)} "
        f"ELSE {other} END"
    )
    return value, join, answers


# The most significant digits of a decimal whose text is the measured form (the value as it is; Power BI holds a
# double); a longer one keeps the text of the file (NEEDS-PBI-CHECK: very large and very small numbers as text).
_TEXT_DECIMAL_DIGITS = 15


def _is_value_convert(source: str, target: str) -> bool:
    """True for the pairs whose conversion reads the value of the source cell, not its text."""
    return (
        target == CONVERT_TYPE_TEXT
        or (source == "boolean" and target in ("whole_number", "decimal_number"))
        or (source == "datetime" and target == "date")
        or (source == "date" and target == "datetime")  # OI-755: the typed date at midnight, as the small table
        or (source == "decimal_number" and target == "whole_number")
    )


def _rounded_whole_sql(value: str) -> tuple[str, str]:
    """(the whole number of the decimal text ``value``, the test "it does not fit 64 bits"). Half to even on the exact
    digits (saved answer c0609): no float and no DECIMAL, so no digit is lost."""
    whole = f"CAST(regexp_extract({value}, '([0-9]+)', 1) AS HUGEINT)"
    fraction = f"rtrim(regexp_extract({value}, '\\.([0-9]+)$', 1), '0')"
    up = f"({fraction} > '5' OR ({fraction} = '5' AND {whole} % 2 = 1))"
    size = f"({whole} + CASE WHEN {up} THEN 1 ELSE 0 END)"
    negative = f"{value} LIKE '-%'"
    over = f"{size} > CAST(9223372036854775807 AS HUGEINT) + CASE WHEN {negative} THEN 1 ELSE 0 END"
    text = f"CASE WHEN {negative} AND {size} <> 0 THEN '-' ELSE '' END || CAST({size} AS VARCHAR)"
    return f"CASE WHEN {over} THEN NULL ELSE {text} END", over


def _iso_date_sql(value: str) -> str:
    return f"regexp_full_match({value}, '[0-9]{{4}}-[0-9]{{2}}-[0-9]{{2}}')"


def _typed_convert_sql(source: str, target: str, value: str, cell: str) -> str:
    """The SQL of a value convert. ``value`` is the cell in the normal form of ``source`` (``_convert_value_sql``);
    ``cell`` is the cell itself, kept where the normal form is not one a saved answer covers."""
    if source == "decimal_number" and target == "whole_number":
        return _rounded_whole_sql(value)[0]
    if target == "date":
        return f"substr({value}, 1, 10)"
    if source == "date" and target == "datetime":  # a cell that is no date stays without a value (and is marked)
        return f"CASE WHEN {_iso_date_sql(value)} THEN {value} || 'T00:00:00' END"
    if source == "boolean" and target != CONVERT_TYPE_TEXT:
        return f"CASE {value} WHEN 'TRUE' THEN '1' WHEN 'FALSE' THEN '0' END"
    # target text: the en-US text of the value (saved answers c0501 to c0561)
    if source == "date":
        return (
            f"CASE WHEN regexp_full_match({value}, '[0-9]{{4}}-[0-9]{{2}}-[0-9]{{2}}') "
            # OI-789: four digits of the year, as the small table writes a new step; a large step is not replayed
            f"THEN strftime(CAST({value} AS DATE), '%-m/%-d/%Y') ELSE {cell} END"
        )
    if source == "datetime":  # a fraction of a second has no saved answer: the cell keeps its text
        return (
            f"CASE WHEN regexp_full_match({value}, '[0-9]{{4}}-[0-9]{{2}}-[0-9]{{2}}T[0-9]{{2}}:[0-9]{{2}}:[0-9]{{2}}') "
            f"THEN strftime(CAST({value} AS TIMESTAMP), '%-m/%-d/%Y %-I:%M:%S %p') ELSE {cell} END"
        )
    if source == "boolean":
        text = f"CASE {value} WHEN 'TRUE' THEN 'true' ELSE 'false' END"
    elif source == "decimal_number":
        digits = f"length(trim(replace(replace({value}, '-', ''), '.', ''), '0'))"
        short = f"CASE WHEN contains({value}, '.') THEN rtrim(rtrim({value}, '0'), '.') ELSE {value} END"
        text = (
            f"CASE WHEN {digits} > {_TEXT_DECIMAL_DIGITS} THEN {cell} WHEN {value} = '-0' THEN '0' ELSE {short} END"
        )
    else:  # a whole number
        text = value
    return f"CASE WHEN {convert_safe_sql(source, cell)} THEN {text} ELSE {cell} END"


def _plan_typed_convert(
    table_name: str, hdrs: list[str], column: str, source: str, target: str, facts: Any,
    marks: dict[str, str], types: dict[str, str] | None, new_text: bool = False, file_text: bool = False,
) -> PlanSql | PlanRefusal:
    """A value convert from a typed column (decimal number to whole number rounds). The facts, when needed, are those of the SOURCE type: is every cell a
    readable value of its own type? Text needs them only for dates (the engine's answers for other date shapes) and
    keeps a cell it cannot read; a number or date target refuses such a column in words.

    OI-743: a step marked ``cells: pbi_text`` (``new_text``) on a number or date/time column writes the small table's
    text. SQL writes the plain cells; every other distinct cell takes the text of ``_new_step_text`` from the facts."""
    to_text = target == CONVERT_TYPE_TEXT
    if column in marks and not to_text:
        return PlanRefusal(CONVERT_ALREADY_CONVERTED_TEXT)
    if new_text and to_text and source in ("decimal_number", "datetime"):
        source = f"text_{source}"
        if file_text and source == "text_decimal_number":
            source = FILE_TEXT_NUMBER
    needs_facts = not to_text or source in ("date", "datetime", "text_datetime", "text_decimal_number", FILE_TEXT_NUMBER)
    if needs_facts:
        if facts is None:
            return PlanNeedsFacts(
                convert_type_refusal_text(target), None,
                table=table_name, column=column, kind="convert_column", target=source,
            )
        if not _convert_facts_ok(facts, table_name, column, source):
            return PlanRefusal(FACTS_MISMATCH_TEXT)
        if facts.capped:
            return PlanRefusal(CONVERT_RUN_CAP_TEXT)
        if facts.already_error > 0 and source not in ("text_decimal_number", FILE_TEXT_NUMBER):
            return PlanRefusal(CONVERT_AGAIN_TEXT)
        dated = source == "date" and target == "datetime"  # its unreadable cells are marked below
        if facts.fails > 0 and not to_text and not dated:
            return PlanRefusal(CONVERT_UNUSUAL_TEXT)
    column_q = quote_identifier(column)
    dated = source == "date" and target == "datetime"
    built = _converted_cell_sql(column_q, source, facts if needs_facts else None, keep_unreadable=to_text or dated,
                                exponents=target == "whole_number")
    if isinstance(built, PlanRefusal):
        return built
    value, join, _ = built
    converted = value if source.startswith("text_") else (
        f"CASE WHEN {column_q} IS NULL OR {convert_null_sql(source, column_q)} THEN NULL "
        f"ELSE {_typed_convert_sql(source, target, value, column_q)} END"
    )
    items = [f"{converted} AS {column_q}" if h == column else _cell_item(h, types) for h in hdrs]
    items += _passengers(hdrs, marks)
    if dated and facts.fails > 0:
        items.append(
            f"CASE WHEN {column_q} IS NOT NULL AND NOT {convert_null_sql(source, column_q)} AND NOT "
            f"{_iso_date_sql(value)} THEN TRUE END AS {quote_identifier(failed_mark_name(column))}"
        )
    if source == "decimal_number" and target == "whole_number":
        # a number too large for a whole number is an error cell in the small table: mark it
        over = _rounded_whole_sql(value)[1]
        items.append(
            f"CASE WHEN {column_q} IS NOT NULL AND NOT {convert_null_sql(source, column_q)} AND {over} "
            f"THEN TRUE END AS {quote_identifier(failed_mark_name(column))}"
        )
    sql = f'SELECT {", ".join(items)}, "__rn" FROM {quote_identifier(table_name)}{join} ORDER BY "__rn"'
    return PlanSql(select_sql=sql, out_headers=hdrs, facts=facts)


def _plan_convert_type(
    table_name: str, headers: Sequence[str], step: dict[str, Any], facts: Any = None,
    marks: dict[str, str] | None = None, types: dict[str, str] | None = None, file_text: bool = False,
) -> PlanSql | PlanRefusal:
    """convert_type. Order: the engine's own step validation (missing or extra keys, a missing or non-text column or
    type, an unknown type), the column limit, the column, the store header refusals, then the type.

    * text keeps every cell as it is (the engine's text conversion is the identity on a text cell): a plain row select;
    * date, datetime, whole_number, decimal_number, boolean rewrite the cells: a blank, null or unconvertible cell
      becomes a real NULL (plan 13.11, option B: no error text is written). They need the facts of the column
      (``PlanNeedsFacts`` of kind "convert_column" first). When a non-empty cell cannot be converted, a hidden mark
      column (``failed_mark_name``) is added that is TRUE at those cells (OI-474). The plan cannot see the step log, so it does not know
      whether the column was converted before (the controller will check that); it does refuse a column that holds
      the engine's error cell texts (``already_error``), a column in unusual forms, and a column over the run cap;
    * every other type (time, any, number) is a named refusal (the engine succeeds on them).

    With ``types``, a typed source column converted to text, a true/false column converted to a number and a date/time
    column converted to a date convert the VALUE of the cell
    (``_plan_typed_convert``).
    """
    from analytics_studio import transformations as engine

    vstep, refusal = _engine_validate(step)
    if refusal is not None:
        return refusal
    assert vstep is not None
    hdrs = list(headers)
    if len(hdrs) > MAX_COLUMNS:
        return PlanRefusal(
            f"The table exceeds the {MAX_COLUMNS}-column import limit.",
            expected_error=f"The table exceeds the {MAX_COLUMNS}-column import limit.",
        )
    column = vstep["column"]
    if column not in hdrs:
        text = f"Column {column!r} does not exist."
        return PlanRefusal(text, expected_error=text)
    header_refusal = _check_out_headers(hdrs)
    if header_refusal is not None:
        return header_refusal
    target = engine.canonical_column_type(vstep["type"])
    marks = marks or {}
    q_table = quote_identifier(table_name)
    source = (types or {}).get(column, "text")
    if source in CONVERT_PLANNED_TYPES and _is_value_convert(source, vstep["type"]):
        return _plan_typed_convert(table_name, hdrs, column, source, vstep["type"], facts, marks, types,
                                   vstep.get("cells") in ("pbi_text", "pbi_decimal"),
                                   file_text)
    select_items = [*(_cell_item(h, types) for h in hdrs), *_passengers(hdrs, marks)]
    if vstep["type"] == CONVERT_TYPE_TEXT:
        sql = f'SELECT {", ".join(select_items)}, "__rn" FROM {q_table} ORDER BY "__rn"'
        return PlanSql(select_sql=sql, out_headers=hdrs)
    if vstep["type"] not in CONVERT_PLANNED_TYPES:
        return PlanRefusal(convert_type_refusal_text(target))
    if column in marks:
        return PlanRefusal(CONVERT_ALREADY_CONVERTED_TEXT)
    if facts is None:
        return PlanNeedsFacts(
            convert_type_refusal_text(target), None,
            table=table_name, column=column, kind="convert_column", target=target,
        )
    if not _convert_facts_ok(facts, table_name, column, target):
        return PlanRefusal(FACTS_MISMATCH_TEXT)
    if facts.already_error > 0:
        return PlanRefusal(CONVERT_AGAIN_TEXT)
    if facts.capped:
        return PlanRefusal(CONVERT_RUN_CAP_TEXT)
    # Option B (plan 13.11): the store never writes error text. Blank and null cells are NULL, and so is every cell
    # that cannot be converted (Power BI's model and the small table show those cells as blank).
    column_q = quote_identifier(column)
    built = _converted_cell_sql(column_q, target, facts, whole=True, plain=vstep.get("cells") == "pbi_decimal")
    if isinstance(built, PlanRefusal):
        return built
    value, join, answers = built
    converted = f"{value} AS {column_q}"
    items = [converted if h == column else _cell_item(h, types) for h in hdrs]
    items += _passengers(hdrs, marks)
    if facts.fails > 0:
        # OI-474: TRUE exactly where the CASE above reaches its ELSE; NULL elsewhere, never FALSE
        answered = ""
        if join:
            answered = ' AND "__odd"."__odd_cell" IS NULL'
        elif answers:
            listed = ", ".join(_text_literal(cell) for cell, _ in answers)
            answered = f" AND {column_q} NOT IN ({listed})"
        items.append(
            f"CASE WHEN {column_q} IS NOT NULL AND NOT {convert_null_sql(target, column_q)} "
            f"AND NOT {convert_safe_sql(target, column_q)}{answered} "
            f"THEN TRUE END AS {quote_identifier(failed_mark_name(column))}"
        )
    sql = f'SELECT {", ".join(items)}, "__rn" FROM {q_table}{join} ORDER BY "__rn"'
    return PlanSql(select_sql=sql, out_headers=hdrs, facts=facts)


def _plan_fill(
    table_name: str, hdrs: list[str], step: dict[str, Any], *, down: bool, blank_fill: bool,
    marks: dict[str, str] | None = None, types: dict[str, str] | None = None,
) -> PlanSql | PlanRefusal:
    """fill_down / fill_up: each null cell (and, with ``blank_fill``, each empty one) takes the nearest value above it
    (below it for fill_up) in row order; cells before the first value stay as they are (engine: ``_fill_values``)."""
    columns = step.get("columns")
    if not isinstance(columns, list) or not columns or any(not isinstance(c, str) for c in columns):
        return PlanRefusal("Transformation step 1 needs a column name.",
                           expected_error="Transformation step 1 needs a column name.")
    for column in columns:
        if column not in hdrs:
            text = f"Column {column!r} does not exist."
            return PlanRefusal(text, expected_error=text)
    header_refusal = _check_out_headers(hdrs)
    if header_refusal is not None:
        return header_refusal
    window = f'OVER (ORDER BY "__rn" {"ASC" if down else "DESC"} ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW)'
    marks = marks or {}
    items = []
    mark_items = []
    for name in hdrs:
        out = quote_identifier(name)
        cell = cell_sql(name, types)
        mark = quote_identifier(marks[name]) if name in marks else None
        value = f"CASE WHEN CAST({cell} AS VARCHAR) = '' THEN NULL ELSE {cell} END" if blank_fill else cell
        if name not in columns:
            items.append(_cell_item(name, types))
            if mark is not None:
                mark_items.append(mark)
        elif mark is None:
            items.append(f"coalesce(last_value({value} IGNORE NULLS) {window}, {cell}) AS {out}")
        else:
            # OI-474: a failed cell is a value. An empty cell takes the nearest value, and when that is a failed cell
            # it stays visibly empty and is marked.
            source = f"last_value(CASE WHEN {mark} THEN TRUE WHEN {value} IS NOT NULL THEN FALSE END IGNORE NULLS) {window}"
            empty = f"({mark} IS NOT TRUE AND {value} IS NULL)"
            items.append(
                f"CASE WHEN {empty} AND NOT coalesce({source}, TRUE) "
                f"THEN last_value({value} IGNORE NULLS) {window} ELSE {cell} END AS {out}"
            )
            mark_items.append(f"CASE WHEN {mark} OR ({empty} AND {source}) THEN TRUE END AS {mark}")
    items += mark_items
    sql = f'SELECT {", ".join(items)}, "__rn" FROM {quote_identifier(table_name)} ORDER BY "__rn"'
    return PlanSql(select_sql=sql, out_headers=hdrs)


def plan_step(
    table_name: str,
    headers: Sequence[str],
    step: dict[str, Any],
    *,
    max_count: int | None = None,
    row_count: int | None = None,
    facts: Any = None,
    text_sort: bool = False,
    blank_fill: bool = False,
    marks: dict[str, str] | None = None,
    failed: Collection[str] | None = None,
    types: dict[str, str] | None = None,
    file_text: bool = False,
) -> PlanSql | PlanRefusal:
    """Plan a single Power Query transformation step against a store table.

    ``types`` ({column: model type}) makes every op read the cells of a typed column as values (``cell_sql``); None
    keeps the cell text as it is.

    ``blank_fill`` (fill_down / fill_up of a number, date or True/False column): an empty cell is filled like a null
    one; without it only a null cell is filled, so a text column keeps its blank cells.

    ``marks`` ({column: mark column}, from ``DuckStore.failed_marks``) are the hidden failed-cell columns of the
    table: every step carries them with their columns, and they are never named in ``out_headers``. ``failed`` names the
    columns whose mark has at least one TRUE cell (a filter on them may be refused); None means every marked column.

    Returns PlanSql on success or PlanRefusal on engine error / store refusal.

    ``max_count`` raises the largest count that Keep top rows and Remove top rows accept (default: the engine's
    100,000). A count above it is refused by name, with the limit and ``row_count`` (the table's rows, when known)
    in the text; a negative or non-integer count keeps the engine's text, which names the limit in force.

    ``facts`` (a ``pq_facts.NumericFacts``; ``pq_facts.DateFacts`` for the six date filter operators) is needed only by
    the numeric and date filter operators and by sort_rows. Without it such a
    step returns ``PlanNeedsFacts`` (after every check that needs no facts); with it the plan is final. The
    function never reads the store.
    """
    if not isinstance(step, dict) or any(not isinstance(k, str) for k in step):
        return PlanRefusal("Transformation step 1 must be an object with string keys.",
                           expected_error="Transformation step 1 must be an object with string keys.")

    op = step.get("op")
    if not isinstance(op, str) or (op not in _SUPPORTED_OPS and op not in _PLAN_ONLY_OPS):
        return PlanRefusal("Transformation step 1 has an unsupported operation.",
                           expected_error="Transformation step 1 has an unsupported operation.")

    if op in _VALUE_OPS:
        return _plan_value_op(table_name, headers, step, op, facts, text_sort, marks, failed, types)
    if op == "convert_type":
        return _plan_convert_type(table_name, headers, step, facts, marks, types, file_text)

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

    if op in ("fill_down", "fill_up"):
        return _plan_fill(table_name, hdrs, step, down=op == "fill_down", blank_fill=blank_fill, marks=marks, types=types)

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

    # 2. Store-only named refusals (no expected_error) on the output headers
    header_refusal = _check_out_headers(out_headers)
    if header_refusal is not None:
        return header_refusal

    # 3. SQL generation
    q_table = quote_identifier(table_name)
    marks = marks or {}
    carried = _passengers(hdrs, marks)

    if op == "rename_column":
        column = step["column"]
        new_name = step["new_name"].strip()
        select_items = [
            _cell_item(h, types, new_name if h == column else h)
            for h in hdrs
        ]
        if column in marks:
            carried[carried.index(quote_identifier(marks[column]))] += (
                f" AS {quote_identifier(failed_mark_name(new_name))}"
            )
        select_items += carried
        select_sql = f'SELECT {", ".join(select_items)}, "__rn" FROM {q_table} ORDER BY "__rn"'

    elif op == "remove_column":
        column = step["column"]
        select_items = [_cell_item(h, types) for h in hdrs if h != column] + _passengers(out_headers, marks)
        select_sql = f'SELECT {", ".join(select_items)}, "__rn" FROM {q_table} ORDER BY "__rn"'

    elif op == "duplicate_column":
        column = step["column"].strip()
        new_name = step["new_name"].strip()
        select_items = [_cell_item(h, types) for h in hdrs]
        select_items.append(_cell_item(column, types, new_name))
        select_items += carried
        if column in marks:
            select_items.append(f"{quote_identifier(marks[column])} AS {quote_identifier(failed_mark_name(new_name))}")
        select_sql = f'SELECT {", ".join(select_items)}, "__rn" FROM {q_table} ORDER BY "__rn"'

    elif op == "keep_columns":
        select_items = [_cell_item(h, types) for h in out_headers] + _passengers(out_headers, marks)
        select_sql = f'SELECT {", ".join(select_items)}, "__rn" FROM {q_table} ORDER BY "__rn"'

    elif op == "reorder_columns":
        select_items = [_cell_item(h, types) for h in out_headers] + _passengers(out_headers, marks)
        select_sql = f'SELECT {", ".join(select_items)}, "__rn" FROM {q_table} ORDER BY "__rn"'

    elif op == "keep_top_rows":
        k = step["count"]
        select_items = [_cell_item(h, types) for h in hdrs] + carried
        select_sql = (
            f'SELECT {", ".join(select_items)}, "__rn" FROM {q_table} '
            f'WHERE "__rn" < {k} ORDER BY "__rn"'
        )

    elif op == "remove_top_rows":
        k = step["count"]
        select_items = [_cell_item(h, types) for h in hdrs] + carried
        select_sql = (
            f'SELECT {", ".join(select_items)}, "__rn" - {k} AS "__rn" FROM {q_table} '
            f'WHERE "__rn" >= {k} ORDER BY "__rn"'
        )

    # Lint: ensure ORDER BY carries __rn
    if "ORDER BY" in select_sql and '"__rn"' not in select_sql.split("ORDER BY", 1)[1]:
        raise ValueError("Generated SQL contains ORDER BY without __rn tie-break.")

    return PlanSql(select_sql=select_sql, out_headers=out_headers)
