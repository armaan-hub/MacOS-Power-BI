"""The one door between the app and the large-table DAX path (Stage C2a).

`route_measure` is the ONLY function the controller calls to get a measure value from a store table. It builds
every input fresh from the project and the store on each call (no cache of a plan, its stamps or a result),
plans the measure with dax_sql, runs it under a time budget and returns either a `StoreAnswer` or a
`RouteRefusal` with one plain sentence for the user.

Rule for the whole stage: a store table is answered by the store, or refused with a reason. It is never
answered by the in-memory engine (a store table has no rows in memory), and this module never imports that
engine.
"""

from __future__ import annotations

import base64
import copy
import dataclasses
import itertools
import contextlib
import json
import logging
import re
import sys
import threading
import time
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from types import MappingProxyType
from typing import Any, Callable, Mapping, Sequence

from analytics_studio import dax_dates, number_rule
from analytics_studio.large_table_error import LargeTableError
from analytics_studio.measures import MeasureError, _bare_result, _binary_value, _int64_wrap, parse_expression
from analytics_studio.store import dax_sql, dax_whitelist, pq_plan, star
from analytics_studio.store.base import StoreBusyError, StoreError
from analytics_studio.store.dax_sql import (
    ColumnMeta,
    Refusal,
    column_decimal_meta,
    RowCondition,
    plan_group_by,
    plan_measure,
)

# Codes of a RouteRefusal
CODE_SHAPE = "shape"
CODE_WHITELIST = "whitelist"
CODE_PLAN = "plan"
CODE_STALE = "stale"
CODE_BUSY = "busy"
CODE_TIMEOUT = "timeout"
CODE_CLOSED = "closed"
CODE_FILTER = "filter"
CODE_TOO_MANY = "too_many"
CODE_CANCELED = "canceled"

# Time caps. DEFAULT_BUDGET_S is what a caller that names no cap gets; every caller names its own:
#   GUI_LIST_BUDGET_S    slicer, page-filter and region lists, which QML reads synchronously (cannot be asynchronous
#                        without a QML change);
#   VALIDATE_BUDGET_S    create / edit / delete measure validation: user-initiated, needs the answer before saving,
#                        runs on the GUI thread through a reader, so it never blocks the data grid and is bounded;
#   BACKGROUND_BUDGET_S  every background request: long enough for 1,000,000 rows with many groups, short enough that
#                        a runaway query ends by itself (the user can cancel earlier).
# The shared page deadlines (DEFAULT_REFRESH_BUDGET_S, DEFAULT_VISUAL_REFRESH_BUDGET_S) are for the synchronous
# callers that still exist (lists); background requests pass deadline=None and each has its own cap.
DEFAULT_BUDGET_S = 0.5
GUI_LIST_BUDGET_S = 2.0
VALIDATE_BUDGET_S = 5.0
BACKGROUND_BUDGET_S = 30.0
DEFAULT_REFRESH_BUDGET_S = 1.5
DEFAULT_VISUAL_REFRESH_BUDGET_S = 2.0
# Source kinds a store table can come from; the planner takes the first, and refuses the second on its own.
S1_SOURCE_KINDS = frozenset({"csv", "parquet"})

GENERIC_SENTENCE = "This measure cannot be computed on a large table yet."
MIXED_MODEL_REASON = "The large table cannot be combined with the other tables like this."
BUSY_MESSAGE = "The large table is busy with another operation; try again when it finishes."
DEADLINE_MESSAGE = (
    "Not computed: the refresh took too long. Large-table calculations run in the background in a later release."
)
CANCELED_MESSAGE = "Canceled."
CANCELED_REASON = "canceled by the user"
_RE_REINTERRUPT_S = 0.05
_CANCEL_POLL_S = 0.05  # how often a budget with a cancel event looks at it (an Event cannot be waited on together with another)
MAX_GROUPS = 2000
logger = logging.getLogger(__name__)
DISTINCT_LIMIT = 1000
GROUP_TYPE_MESSAGE = "Large tables can only group by text, date or yes/no columns for now."


@dataclass(frozen=True)
class StoreAnswer:
    """What the store computed. kind is "scalar" (value) or "grouped" (rows, SQL order, not yet app order)."""

    kind: str
    value: Decimal | dax_dates.DaxDateTime | None = None
    rows: list[tuple[str, Decimal | dax_dates.DaxDateTime | None]] = field(default_factory=list)
    elapsed_s: float = 0.0
    table: str = ""


@dataclass(frozen=True)
class RouteRefusal:
    """The store cannot answer. `message` is one plain sentence for the user; `reason` is for tests and logs."""

    message: str
    reason: str
    code: str


@dataclass(frozen=True)
class StoreShape:
    """The project shape. ok is True for S1 (see `store_shape`); otherwise `reason` says why not, in one sentence."""

    ok: bool
    reason: str = ""
    table: str = ""


# ---------------------------------------------------------------------------------------------------------
# Reason text to one plain fragment. The message is "<measure> cannot be computed on a large table yet: <fragment>."
# Every REASON_* constant of dax_sql and dax_whitelist has an entry in FRAGMENTS (tests/test_dax_route.py checks).
# ---------------------------------------------------------------------------------------------------------
_W = dax_whitelist
_S = dax_sql
FRAGMENTS: dict[str, str] = {
    _W.REASON_DEFAULT_REFUSE: "this kind of formula is not available for large tables",
    _W.REASON_MAX_DEPTH_EXCEEDED: "its measures refer to each other too many levels deep",
    _W.REASON_NESTED_CALCULATE: "it nests one CALCULATE inside another",
    _W.REASON_DISTINCTCOUNTNOBLANK: "it uses DISTINCTCOUNTNOBLANK",
    _W.REASON_LOGICAL_AND: "it combines filters with &&",
    _W.REASON_ARITHMETIC: "it does arithmetic that large tables do not support yet",
    _W.REASON_ARITH_LEAF: "one part of its arithmetic is not a total, count or number that large tables can compute",
    _W.REASON_ARITH_DATE: "it does arithmetic on a date total, which large tables do not support yet",
    _W.REASON_ARITH_LITERAL: "it uses a number that is too large for the arithmetic of large tables",
    _W.REASON_ARITH_DIVIDE_ALT: "the third argument of DIVIDE must be a plain number",
    _W.REASON_ARITH_CAP_LEAVES: "its arithmetic combines more than 8 different totals",
    _W.REASON_ARITH_CAP_NODES: "its arithmetic has more than 24 parts",
    _W.REASON_ARITH_CAP_DEPTH: "its arithmetic has more than 8 terms in a row or is nested more than 8 levels deep",
    _W.REASON_ARITH_IN_CALCULATE: "it puts CALCULATE filters around a measure that does arithmetic",
    _W.REASON_ARITH_WHOLE_BEYOND_64: "a whole-number total is too large for the arithmetic of large tables",
    _W.REASON_ARITH_DIVIDE_NON_FINITE: "DIVIDE meets a number that is infinite or not a number",
    _W.REASON_ARITH_SIGNED_ZERO_DIVISOR: "it divides by a minimum or maximum that is zero, and the sign of that zero may differ from Power BI",
    _W.REASON_ARITH_DIVIDE_SUBNORMAL: "it uses a number too small to be a normal number",
    _W.REASON_IF_ARITY: "it uses IF without a condition and one or two results",
    _W.REASON_IF_CONDITION: "the condition of IF is not a comparison or a numeric total",
    _W.REASON_IF_NON_NUMERIC_BRANCH: "IF returns text or a true/false value, which large tables do not support yet",
    _W.REASON_VAR_IN_CALCULATE: "it uses a VAR variable inside CALCULATE",
    _W.REASON_VAR_SHADOW: "a VAR variable has the same name as a column, measure or outer variable",
    _W.REASON_ITERATOR_TABLE: "it iterates over a table or table expression that large tables do not support yet",
    _W.REASON_ITERATOR_ARITY: "it uses SUMX or AVERAGEX without a table and a row formula",
    _W.REASON_ITERATOR_ROW_CAP_NODES: "its row formula has more than 24 parts",
    _W.REASON_ITERATOR_ROW_CAP_DEPTH: "its row formula is nested more than 8 levels deep",
    _W.REASON_ITERATOR_RISKY_ZERO_NAN: "a row formula produces a non-number value next to a zero product",
    _W.REASON_LET: "it uses VAR and RETURN",
    _W.REASON_TWO_COLUMNS: "it compares one column with another column",
    _W.REASON_BLANK_COMPARISON: "it compares a value with BLANK()",
    _W.REASON_BOOLEAN_LITERAL: "it uses TRUE or FALSE inside a filter",
    _W.REASON_NO_TABLES: "it does not refer to any table",
    _W.REASON_LITERAL_LEFT: "a filter must have the column on the left and the value on the right",
    _W.REASON_TEXT_ORDERING: "it compares text with < or >, whose order may differ from Power BI",
    _W.REASON_COMPOSITE: "it uses NOT or || in a filter that is not a whole-number comparison",
    _W.REASON_OR_SAME_COLUMN: "the parts of an || filter are not all on the same column",
    _W.REASON_TOO_DEEP: "it is nested too deeply",
    _W.REASON_CAP_OR_TERMS: "it has a very long || chain",
    _W.REASON_CAP_PREDICATES: "it has too many filter arguments in one CALCULATE",
    _W.REASON_CAP_IN_ITEMS: "an IN list holds too many items",
    _W.REASON_CAP_NESTING: "its brackets are nested too deeply",
    _W.REASON_CAP_TOKENS: "the formula is too long",
    _W.REASON_TEXT_IN_FOLD: "a text IN list holds accented or special letters that may be compared differently from Power BI",
    _W.REASON_TEXT_NON_ASCII_SPACE: "a text value holds a special space character that may be compared differently from Power BI",
    _W.REASON_FILTER_CONTEXT_OTHER_TABLE: "a slicer or filter belongs to another table",
    _W.REASON_FILTER_CONTEXT_EMPTY: "a slicer or filter is empty",
    _W.REASON_SLICER_SAME_COLUMN: "a slicer filters the same column as the formula, which is not checked yet",
    _W.REASON_CLEAR_FORM: "ALL or REMOVEFILTERS is used in a form the store does not support yet",
    _W.REASON_CLEAR_CONTEXT_MIX: "a slicer mixes a column that ALL or REMOVEFILTERS clears with another column",
    _W.REASON_CLEAR_VIA_REFERENCE: "ALL or REMOVEFILTERS inside a referenced formula, with outer filters, is not checked yet",
    _W.REASON_CLEAR_GROUPED: "ALL or REMOVEFILTERS in a grouped visual is not checked yet",
    _W.REASON_IN_NUMERIC_MIX: "it mixes a text IN list with a comparison on a number column",
    _W.REASON_IN_FOLD_EQ_MIX: "it mixes a text IN list with an equality on special letters",
    _W.REASON_UNEXPECTED: "the formula could not be checked",
    _W.REASON_DISTINCTCOUNT_NUMERIC: "it counts distinct values of a number column, which may differ from Power BI",
    _W.REASON_PARQUET_COUNTA: "COUNTA on a Parquet table may differ from Power BI",
    _W.REASON_DECIMAL_DIGITS: "a number column holds more than 38 digits",
    _S.PARQUET_PLAN_REASON: "tables loaded from Parquet files cannot compute measures yet",
    _S.PARQUET_COUNTA_REFUSAL_REASON: "COUNTA on a Parquet table may differ from Power BI",
    _S.REASON_IN_NON_ASCII_COLUMN: "a column used in a text IN list holds accented or special letters",
    _S.REASON_DATE_UNREADABLE: "a date column holds text that is not a plain date",
    _S.REASON_DATE_BEFORE_1900: "a date column holds a date before the year 1900, which large tables do not show the way Power BI does yet",
    _S.REASON_PLAN_STALE: "the table changed while the value was prepared",
    _S.REASON_DECIMAL_LITERAL_FIT: "a number in a filter does not fit the column's precision",
    _S.REASON_DECIMAL_NOT_EXACT: "a decimal column holds numbers that large tables cannot read with full precision yet",
    _S.REASON_DECIMAL_PRECISION: "a decimal column's whole and fractional digits together exceed 38 digits",
    _S.REASON_DECIMAL_28_DIGITS: "the total of a decimal column could need more than 28 significant digits, which large tables do not round the way Power BI does yet",
    _S.REASON_DECIMAL_OVERFLOW: "the total of a column overflows the 38-digit range that large tables sum in",
    _W.REASON_COUNTROWS_FILTER_TABLE: "COUNTROWS(FILTER) on large tables can only filter the table the measure is on",
    _W.REASON_FILTER_ARITY: "FILTER needs a table and a condition",
    _S.REASON_GROUP_NON_ASCII_SPACE: "the grouping column holds a special space character",
    _S.REASON_GROUP_BY_SHAPE: "the grouping must be one column",
    _S.REASON_GROUP_OWN_FILTER: "it has a CALCULATE filter of its own on the column the results are grouped by, which large tables cannot combine with grouping yet",
    _S.REASON_GROUP_BY_TYPE: "results can only be grouped by a text, date or true/false column",
    CANCELED_REASON: "the calculation was canceled",
}

_PLAIN_WORDS = {
    "whole_number": "whole number", "decimal_number": "decimal number", "string": "text", "text": "text",
    "number": "number", "date": "date", "boolean": "true/false", "datetime": "date and time", "fixed": "fixed decimal",
}


def _plain(word: str) -> str:
    """An internal type name in plain words (the user never sees whole_number, decimal_number, string)."""
    return _PLAIN_WORDS.get(word, word.replace("_", " "))


# Reasons that say what is WRONG with the formula (a missing column, a syntax error): a full sentence, not worded
# as "cannot be computed on a large table yet", because a large table is not the cause.
_PROBLEMS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"^unknown column '(.*)' in table '(.*)'$"), "Column '{0}' was not found in table {1}."),
    (re.compile(r"^unknown column '(.*)'$"), "Column '{0}' was not found."),
    (re.compile(r"^unknown column or measure '(.*)'$"), "'{0}' is not a column or a measure of this model."),
    (re.compile(r"^unknown measure '(.*)'$"), "Measure '{0}' was not found."),
    (re.compile(r"^unknown table '(.*)'$"), "Table '{0}' was not found."),
    (re.compile(r"^unknown home table '(.*)'$"), "Table '{0}' was not found."),
    (re.compile(r"^cycle detected in measure reference '(.*)'$"), "Measure '{0}' refers to itself, directly or through other measures."),
    (re.compile(r"^The DAX expression ends unexpectedly\.?$"), "The formula is not finished: it ends unexpectedly."),
    (re.compile(r"^Unexpected token '(.*)'\.?$"), "The formula has an unexpected '{0}'."),
    (re.compile(r"^(\S+) needs one column reference, such as .*$"), "{0} needs one column, such as {0}([Amount])."),
    (re.compile(r"^CALCULATE needs an expression\.?$"), "CALCULATE needs an expression to calculate."),
    (re.compile(r"^COUNTROWS needs no argument or one loaded table"), "COUNTROWS needs a table, such as COUNTROWS(Sales)."),
    (re.compile(r"^(\S+) needs a loaded table or ALL table expression and one scalar expression\.?$"), "{0} needs a table and a formula, such as {0}(Sales, Sales[Amount])."),
    (re.compile(r"^Enter a DAX expression\.?$"), "Enter a formula."),
    (re.compile(r"^IN needs a table or at least one value"), "IN needs at least one value; an empty list is not allowed."),
    (re.compile(r"^NOT needs one logical expression\.?$"), "NOT needs exactly one condition."),
    (re.compile(r"^Unsupported character at position (\d+)\.?$"), "The formula has a character that is not allowed (position {0})."),
    (re.compile(r"^an empty table constructor \{\} is not accepted\.?$"), "IN needs at least one value; an empty list is not allowed."),
    (re.compile(r"^DIVIDE needs a numerator, denominator, and optional alternate result\.?$"), "DIVIDE needs two or three arguments: DIVIDE(numerator, denominator, alternate)."),
    (re.compile(r"^DIVIDE alternate result must be a constant numeric value or BLANK\(\)\.?$"), "The third argument of DIVIDE must be a plain number, such as -1 or 0."),
]

# Reasons that carry a name or a number: (pattern, fragment template). First match wins.
_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"^function (\S+) is not on the store whitelist$"), "it uses the function {0}, which large tables do not support yet"),
    (re.compile(r"^operator (\S+) is not on the store whitelist for (\S+) columns$"), "it uses the operator {0} on a {1} column"),
    (re.compile(r"^operator (\S+) is not on the store whitelist$"), "it uses the operator {0}"),
    (re.compile(r"^node kind (\S+) is not on the store whitelist$"), "it uses a formula part ({0}) that large tables do not support yet"),
    (re.compile(r"^measure references multiple tables: (.*)$"), "it refers to more than one table ({0})"),
    (re.compile(r"^reference to '(.*)' is not a valid measure expression$"), "it uses {0} in a way large tables do not support yet"),
    (re.compile(r"^(\S+) not supported on (\S+) column$"), "{0} does not work on a {1} column"),
    (re.compile(r"^(\S+) requires exactly one argument$"), "{0} needs exactly one argument"),
    (re.compile(r"^(\S+) argument must be a column reference$"), "{0} must be given a column"),
    (re.compile(r"^COUNTROWS argument must be a table$"), "COUNTROWS must be given a table"),
    (re.compile(r"^CALCULATE requires at least one argument$"), "CALCULATE needs at least one argument"),
    (re.compile(r"^comparison must involve a column reference$"), "a filter must compare a column with a value"),
    (re.compile(r"^literal type (\S+) does not fit (\S+) column$"), "a filter compares a {1} column with a {0} value"),
    (re.compile(r"^unexpected error while classifying(?:: .*)?$"), "the formula could not be checked"),
    (re.compile(r"^ALL is supported only"), "it uses ALL in a way large tables do not support yet"),
    (re.compile(r"^BLANK\(\) is supported only"), "it uses BLANK() in a place large tables do not support yet"),
    (re.compile(r"^CALCULATE filters must be column comparisons"), "a CALCULATE filter must compare a column with a value"),
    (re.compile(r"^FILTER is supported only"), "it uses FILTER in a way large tables do not support yet"),
    (re.compile(r"^Engine bug: date IN filter"), "an IN filter on a date column meets blank cells, which Power BI treats as an error"),
    (re.compile(r"^Engine bug: numeric IN"), "an IN or && filter on a number column meets blank cells, which Power BI treats as an error"),
    (re.compile(r"^not a column reference$"), "a filter must name a column"),
    (re.compile(r"^operator (\S+) is not supported$"), "it uses the operator {0}"),
    (re.compile(r"^predicate on a (\S+) column is not supported$"), "a filter on a {0} column is not supported"),
    (re.compile(r"^text literal cannot be sent to the store$"), "a text value in a filter cannot be used"),
    (re.compile(r"^text literal contains U\+0000$"), "a text value in a filter holds a character that cannot be used"),
    (re.compile(r"^unsupported (?:IN |date |decimal |text |whole-number )?predicate$"), "a filter of this kind is not supported"),
    (re.compile(r"^unary operator on non-number literal"), "a minus sign is used on something that is not a number"),
    (re.compile(r"^invalid literal node$"), "a filter value is not valid"),
    (re.compile(r"^node kind (\S+) is not a valid literal$"), "a filter value must be a plain number, text or date"),
    (re.compile(r"^measure names '.*' and '.*' collide"), "two measure names differ only by letter case"),
    (re.compile(r"^measure reference '.*' not expected in column context$"), "a measure is used where a column is expected"),
    (re.compile(r"^boolean column comparison not supported on store$"), "it compares a true/false column"),
    (re.compile(r"^(?:unknown )?column type '(.*?)' is not on the store whitelist.*$"), "a column has the type '{0}', which large tables do not support yet"),
    (re.compile(r"^unknown column type"), "a column has a type that large tables do not support yet"),
    (re.compile(r"^call NOT requires exactly one argument$"), "NOT needs exactly one argument"),
    (re.compile(r"^left side of IN must be a column reference$"), "the left side of IN must be a column"),
    (re.compile(r"^IN filter not supported on (\S+) column$"), "IN does not work on a {0} column"),
    (re.compile(r"^right side of IN must be a table constructor"), "the right side of IN must be a list of text values"),
    (re.compile(r"^IN (?:needs at least one|values must be) string literal"), "IN must list text values"),
    (re.compile(r"^numeric literal"), "a number in a filter is not valid or too long"),
    (re.compile(r"^whole-number (?:column needs|literal is outside)"), "a number in a filter does not fit a whole-number column"),
    (re.compile(r"^DATE "), "a date in a filter is not a valid date"),
    (re.compile(r"^table names '.*' collide"), "two table names differ only by letter case"),
    (re.compile(r"^column names '.*' collide"), "two column names differ only by letter case"),
    (re.compile(r"^unknown source kind"), "the table comes from a source that large tables do not support yet"),
    (re.compile(r"^a filter context is a tuple"), "a slicer or filter is not in a readable form"),
    (re.compile(r"^max_digits for "), "a column's digit count is not readable"),
    (re.compile(r"^no decimal metadata for column '(.*)'$"), "the number column '{0}' could not be read"),
    (re.compile(r"^no store table for '(.*)'$"), "the table '{0}' is not in the large-data store"),
    (re.compile(r"^no SQL for (\S+)$"), "{0} is not available for large tables yet"),
    (re.compile(r"^no group-by SQL for (\S+)$"), "{0} cannot be grouped on a large table yet"),
    (re.compile(r"^unsupported base expression$"), "the formula is not a single total over a column"),
    (re.compile(r"^unsupported iterator row expression$"), "the row formula of SUMX or AVERAGEX is not supported on large tables yet"),
    (re.compile(r"^the whitelist gave no table$"), "the formula does not refer to a table"),
    (re.compile(r"^refused by the whitelist$"), "this kind of formula is not available for large tables"),
    (re.compile(r"^filter context refused by the whitelist$"), "a slicer or filter is not available for large tables"),
    (re.compile(r"^the group-by column is on table '(.*)', the measure on '(.*)'$"), "the grouping column and the formula are on different tables"),
]

# Reasons that come from the planner or the data checks (not from the whitelist): code "plan".
_PLAN_CODE_REASONS = frozenset({
    _S.PARQUET_PLAN_REASON,
    _S.REASON_IN_NON_ASCII_COLUMN,
    _S.REASON_DATE_UNREADABLE,
    _S.REASON_DATE_BEFORE_1900,
    _S.REASON_DECIMAL_LITERAL_FIT,
    _S.REASON_DECIMAL_NOT_EXACT,
    _S.REASON_DECIMAL_PRECISION,
    _S.REASON_DECIMAL_28_DIGITS,
    _S.REASON_DECIMAL_OVERFLOW,
    _S.REASON_GROUP_NON_ASCII_SPACE,
    _S.REASON_GROUP_BY_SHAPE,
    _S.REASON_GROUP_OWN_FILTER,
    _S.REASON_GROUP_BY_TYPE,
    _W.REASON_IN_FOLD_EQ_MIX,
    _W.REASON_ARITH_WHOLE_BEYOND_64,
    _W.REASON_ARITH_DIVIDE_NON_FINITE,
    _W.REASON_ARITH_SIGNED_ZERO_DIVISOR,  # found at execute, from the values
    _W.REASON_ITERATOR_RISKY_ZERO_NAN,
})
_PLAN_CODE_PATTERNS = (
    re.compile(r"^no decimal metadata for column"),
    re.compile(r"^no store table for"),
    re.compile(r"^no SQL for"),
    re.compile(r"^no group-by SQL for"),
    re.compile(r"^unsupported base expression$"),
    re.compile(r"^unsupported iterator row expression$"),
    re.compile(r"^the group-by column is on table"),
)


_TYPE_NAMES = frozenset({"whole_number", "decimal_number", "string"})


def problem_for_reason(reason: str) -> str | None:
    """The full sentence for a reason that says what is wrong with the formula, or None."""
    text = reason.strip()
    for pattern, template in _PROBLEMS:
        match = pattern.match(text)
        if match is not None:
            return template.format(*match.groups())
    return None


def fragment_for_reason(reason: str) -> str | None:
    """The plain fragment for ONE reason text, or None when the reason has no entry."""
    text = reason.strip()
    fixed = FRAGMENTS.get(text)
    if fixed is not None:
        return fixed
    for pattern, template in _PATTERNS:
        match = pattern.match(text)
        if match is not None:
            return template.format(*(_plain(g) if g in _TYPE_NAMES else g for g in match.groups()))
    return None


def reason_is_mapped(reason: str) -> bool:
    return fragment_for_reason(reason) is not None or problem_for_reason(reason) is not None


def _split_reasons(reason: str) -> list[str]:
    """Split Refusal.reason into its reasons, in order. The reasons are joined with '; '.

    A known reason text that itself holds '; ' (the text-ordering reason) is taken whole first, longest first;
    everything else is cut at '; ' and each part is mapped on its own, so one reason never hides another.
    """
    joined = sorted((text for text in FRAGMENTS if "; " in text), key=len, reverse=True)
    parts: list[str] = []
    rest = reason.strip()
    while rest:
        for text in joined:
            if rest.startswith(text):
                parts.append(text)
                rest = rest[len(text):]
                break
        else:
            head, _, rest = rest.partition("; ")
            parts.append(head.strip())
            continue
        rest = rest[2:] if rest.startswith("; ") else rest.lstrip()
    return [part for part in parts if part] or [reason]


def message_for_reason(name: str, reason: str) -> str:
    """One plain sentence for the user, every distinct reason once, in order.

    A reason that says what is wrong (missing column, syntax error) gives that sentence. A reason that the large
    table cannot handle gives '<name> cannot be computed on a large table yet: <fragment>.'. An unknown reason
    gives the generic sentence and the raw reason after a dash.
    """
    fragments: list[str] = []
    problems: list[str] = []
    unknown: list[str] = []
    for item in _split_reasons(reason):
        problem = problem_for_reason(item)
        fragment = None if problem is not None else fragment_for_reason(item)
        if problem is not None:
            if problem not in problems:
                problems.append(problem)
        elif fragment is None:
            if item not in unknown:
                unknown.append(item)
        elif fragment not in fragments:
            fragments.append(fragment)
    sentences: list[str] = []
    if problems:
        sentences.append(" ".join(problems) if name == "This measure" else f"{name}: {' '.join(problems)}")
    if fragments:
        joined = fragments[0] if len(fragments) == 1 else f"{', '.join(fragments[:-1])} and {fragments[-1]}"
        sentences.append(f"{name} cannot be computed on a large table yet: {joined}.")
    if sentences and not unknown:
        return " ".join(sentences)
    raw = "; ".join(unknown) if sentences else reason.strip()
    raw = raw.rstrip(".")
    if sentences:
        return " ".join(sentences + [f"{name} also has: {raw}."])
    if name == "This measure":
        return f"{GENERIC_SENTENCE} - {raw}."
    return f"{name} cannot be computed on a large table yet - {raw}."


def _code_for_reason(reason: str) -> str:
    if reason == _S.REASON_PLAN_STALE:
        return CODE_STALE
    if reason in _PLAN_CODE_REASONS:
        return CODE_PLAN
    if any(pattern.match(reason) for pattern in _PLAN_CODE_PATTERNS):
        return CODE_PLAN
    return CODE_WHITELIST


def _refusal(name: str, reason: str, code: str | None = None) -> RouteRefusal:
    return RouteRefusal(message_for_reason(name, reason), reason, code or _code_for_reason(reason))


# ---------------------------------------------------------------------------------------------------------
# Project shape
# ---------------------------------------------------------------------------------------------------------
def _model(project: Mapping[str, Any]) -> Mapping[str, Any]:
    model = project.get("model", {}) if isinstance(project, Mapping) else {}
    return model if isinstance(model, Mapping) else {}


# ---------------------------------------------------------------------------------------------------------
# Plain data for a worker thread (Stage C3)
# ---------------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class SnapshotTable:
    """One model table as the route reads it: ids, name and column types, in the project's order."""

    id: str | None
    source_id: str | None
    name: str
    column_types: tuple[tuple[str, str], ...]
    has_calculated_columns: bool
    wide_columns: tuple[str, ...] = ()


@dataclass(frozen=True)
class SnapshotSource:
    """One store-backed source: the store table name and the source kind (what a StoreCandidate says)."""

    source_id: str
    store_table: str
    kind: str
    is_store_backed: bool = True
    wide_error: str = ""  # why the wide copy could not be built (a duplicate key)


@dataclass(frozen=True)
class RouteSnapshot:
    """A deep copy of exactly what `route_*` read from the project and the candidates, and nothing else.

    A worker thread given a snapshot never reads the live project dict or a live StoreCandidate, so the GUI thread
    may change them while the worker runs. Nothing in it is shared with the live objects: `measures` is a read-only
    mapping of {name: expression}, the rest is tuples of frozen values.
    """

    tables: tuple[SnapshotTable, ...]
    measures: Mapping[str, str]
    relationships: tuple[Any, ...]
    sources: tuple[SnapshotSource, ...]

    def project_view(self) -> dict[str, Any]:
        """A fresh plain project mapping with the same answers as the live project (new dicts on every call)."""
        tables: list[dict[str, Any]] = []
        for table in self.tables:
            record: dict[str, Any] = {"name": table.name, "column_types": dict(table.column_types)}
            if table.id is not None:
                record["id"] = table.id
            if table.source_id is not None:
                record["source_id"] = table.source_id
            if table.wide_columns:
                record["wide_columns"] = list(table.wide_columns)
            if table.has_calculated_columns:
                record["calculated_columns"] = [{"name": "calculated column"}]
            tables.append(record)
        return {
            "model": {
                "tables": tables,
                "measures": [{"name": name, "expression": body} for name, body in self.measures.items()],
                "relationships": copy.deepcopy(list(self.relationships)),
            },
        }

    def candidate_view(self) -> dict[str, SnapshotSource]:
        return {source.source_id: source for source in self.sources}


def snapshot_for_route(project: Mapping[str, Any], candidates: Mapping[str, Any] | None = None) -> RouteSnapshot:
    """Copy what `route_*` read from `project` (and `candidates`) into a `RouteSnapshot`. Call it on the GUI thread."""
    if not isinstance(project, Mapping):
        raise TypeError("project must be a mapping")
    project, candidates = star.view(project, candidates)
    model = _model(project)
    tables: list[SnapshotTable] = []
    for table in model.get("tables", []):
        if not isinstance(table, Mapping):
            continue
        ident, source_id = table.get("id"), table.get("source_id")
        tables.append(SnapshotTable(
            id=None if ident is None else str(ident),
            source_id=None if source_id is None else str(source_id),
            name=str(table.get("name", "")),
            column_types=tuple((str(c), str(t)) for c, t in dict(table.get("column_types", {}) or {}).items()),
            has_calculated_columns=bool(table.get("calculated_columns")),
            wide_columns=tuple(table.get("wide_columns") or ()),
        ))
    sources = tuple(
        SnapshotSource(source_id, physical, kind, wide_error=getattr((candidates or {}).get(source_id), "wide_error", ""))
        for source_id, (physical, kind) in _store_info_by_source(project, candidates).items()
    )
    return RouteSnapshot(
        tables=tuple(tables),
        measures=MappingProxyType(_measure_map(project, None)),
        relationships=tuple(copy.deepcopy(list(model.get("relationships") or []))),
        sources=sources,
    )


def _resolve_inputs(
    project: Any, candidates: Mapping[str, Any] | None
) -> tuple[Any, Mapping[str, Any] | None]:
    """(project mapping, candidates) for the helpers: a RouteSnapshot becomes plain views, anything else is unchanged."""
    if isinstance(project, RouteSnapshot):
        if candidates is not None:
            raise TypeError("candidates must be None when the project is a RouteSnapshot")
        return project.project_view(), project.candidate_view()
    return star.view(project, candidates)


def _store_info_by_source(project: Mapping[str, Any], candidates: Mapping[str, Any] | None) -> dict[str, tuple[str, str]]:
    """{source_id: (physical store table, source kind)} for every store-backed source.

    With `candidates` (the controller's loaded candidates) the store-backed ones are those that say
    `is_store_backed`; without, the sources whose project record carries a `store` entry.
    """
    out: dict[str, tuple[str, str]] = {}
    if candidates is not None:
        for source_id, candidate in candidates.items():
            if getattr(candidate, "is_store_backed", False):
                out[str(source_id)] = (str(getattr(candidate, "store_table", "")), str(getattr(candidate, "kind", "")))
        return out
    for source in project.get("data_sources", []) if isinstance(project, Mapping) else []:
        if not isinstance(source, Mapping):
            continue
        store = source.get("store")
        if isinstance(store, Mapping) and store.get("table"):
            out[str(source.get("id", ""))] = (str(store["table"]), str(source.get("kind", "")))
    return out


def route_is_available(project: Mapping[str, Any], candidates: Mapping[str, Any] | None = None) -> bool:
    """True when the project has at least one store table: the controller then takes the store path or refuses.

    There is no third outcome: a project with a store table never reaches the in-memory engine.
    """
    project, candidates = _resolve_inputs(project, candidates)
    return bool(_store_info_by_source(project, candidates))


def store_shape(project: Mapping[str, Any], candidates: Mapping[str, Any] | None = None) -> StoreShape:
    """Decide the project shape. Only S1 is wired: ALL of

    (i) every model table is a store table, or the model has exactly one table and it is a store table (these are
        one rule: "no ordinary in-memory table sits beside a store table");
    (ii) the model has no relationships;
    (iii) the table has no calculated columns (the store drops them);
    (iv) the table's source kind is one the planner takes (csv, parquet).
    Anything else with a store table is refused whole.
    """
    project, candidates = _resolve_inputs(project, candidates)
    store_info = _store_info_by_source(project, candidates)
    if not store_info:
        return StoreShape(False, "The project has no large table.")
    model = _model(project)
    tables = [t for t in model.get("tables", []) if isinstance(t, Mapping)]
    if not tables:
        return StoreShape(False, "The project has no large table.")
    if len(tables) != 1 or model.get("relationships"):
        # a star that has its wide copy was turned into one table above; what is left says what is not supported
        _fact, links, reason = star.analyze(tables, list(model.get("relationships") or []), set(store_info))
        if not reason:
            reason = next((
                text for text in (getattr(c, "wide_error", "") for c in (candidates or {}).values()) if text
            ), "") or ("The related tables could not be combined with the large table." if links else star.REASON_UNRELATED)
        return StoreShape(False, f"{MIXED_MODEL_REASON} {reason}")
    if str(tables[0].get("source_id") or tables[0].get("id") or "") not in store_info:
        return StoreShape(False, MIXED_MODEL_REASON)
    table = tables[0]
    if table.get("calculated_columns"):
        return StoreShape(False, "Large tables cannot have calculated columns yet.")
    source_id = str(table.get("source_id") or table.get("id") or "")
    physical, kind = store_info[source_id]
    if not physical or kind not in S1_SOURCE_KINDS:
        return StoreShape(False, "This kind of large table cannot compute measures yet.")
    return StoreShape(True, "", str(table.get("name", "")))


# ---------------------------------------------------------------------------------------------------------
# Inputs, rebuilt on every call
# ---------------------------------------------------------------------------------------------------------
def _measure_map(project: Mapping[str, Any], override: Mapping[str, str] | None) -> dict[str, str]:
    if override is not None:
        return {str(k): str(v) for k, v in override.items()}
    out: dict[str, str] = {}
    for measure in _model(project).get("measures", []):
        if isinstance(measure, Mapping) and "name" in measure and "expression" in measure:
            out[str(measure["name"])] = str(measure["expression"])
    return out


def _foreign_column(expression: str, measures: Mapping[str, str], table: str, added: Sequence[str]) -> str:
    """The first `table[column]` (in the expression or a measure it uses) that names a column the wide copy added."""
    folded = {key.casefold(): body for key, body in measures.items()}
    wanted = {str(column).strip().casefold() for column in added}
    pending: list[Any] = [expression]
    seen: set[str] = set()
    while pending:
        try:
            node = parse_expression(pending.pop())
        except Exception:
            continue  # the planner reports a syntax error in its own words
        refs: set[tuple[str, str]] = set()
        _column_references(node, refs)
        for owner, column in sorted(refs):
            if not owner and column.casefold() in folded:
                continue
            if owner.casefold() in {"", table.casefold()} and column.strip().casefold() in wanted:
                return f"{table}[{column.strip().rstrip(star._INVISIBLE)}]"
        found: set[str] = set()
        _referenced_measure_names(node, found)
        for reference in found:
            if reference in folded and reference not in seen:
                seen.add(reference)
                pending.append(folded[reference])
    return ""


def _beside_table(expression: str, measures: Mapping[str, str], table: str, others: Sequence[str]) -> str:
    """OI-192: the first table of the project, other than the large one, that the expression (or a measure it uses) names."""
    folded = {key.casefold(): body for key, body in measures.items()}
    wanted = {str(name).strip().casefold() for name in others} - {table.casefold()}
    pending: list[Any] = [expression]
    seen: set[str] = set()
    while pending:
        try:
            node = parse_expression(pending.pop())
        except Exception:
            continue
        refs: set[tuple[str, str]] = set()
        _column_references(node, refs)
        for owner, _column in sorted(refs):
            if owner and owner.strip().casefold() in wanted:
                return owner.strip()
        found: set[str] = set()
        _referenced_measure_names(node, found)
        for reference in found:
            if reference in folded and reference not in seen:
                seen.add(reference)
                pending.append(folded[reference])
    named = (tables_named(expression, measures) or set()) & wanted  # a whole table named by itself: COUNTROWS(cust)
    return next((str(name).strip() for name in others if str(name).strip().casefold() in named), "")


_SPLIT_AGGREGATES = frozenset({"SUM", "AVERAGE", "MIN", "MAX", "COUNT", "COUNTA", "DISTINCTCOUNT"})


def split_by_table(
    expression: str, measures: Mapping[str, str], large: str, tables: Mapping[str, tuple[str, Mapping[str, str]]],
) -> tuple[Any, list[tuple[str, str]]] | None:
    """OI-192: a measure over the large table AND small tables beside it, split into (tree, parts). Each part is (table,
    expression) and names that one table; `combine_parts` puts the answers of the parts together. None: not such a measure.

    Only plain aggregates of one column (SUM, AVERAGE, MIN, MAX of a number column; COUNT, COUNTA, DISTINCTCOUNT),
    COUNTROWS of a table, + - * /, DIVIDE of two, unary minus, numbers and measures made of these are split. Anything
    else keeps the refusal in words. `tables` is {casefolded name: (name, column types)} of the large and small tables.
    """
    folded = {key.casefold(): body for key, body in measures.items()}
    parts: list[tuple[str, str]] = []

    def part(owner: str, text: str, whole: bool) -> tuple[str, int, bool]:
        parts.append((owner, text))
        return ("part", len(parts) - 1, whole)  # `whole`: the answer is an Int64 to the engine

    def walk(node: Any, seen: tuple[str, ...]) -> Any:
        kind = node[0]
        if kind == "number":
            return ("number", node[1], all(mark not in str(node[2]) for mark in ".eE"))
        if kind == "binary" and node[1] in {"+", "-", "*", "/"}:
            return (node[1], walk(node[2], seen), walk(node[3], seen))
        if kind == "unary" and node[1] == "-":
            return ("negate", walk(node[2], seen))
        if kind == "reference" and not node[1]:  # a measure used by name is opened up
            name = str(node[2]).casefold()
            if name not in folded or name in seen:
                raise ValueError(name)
            return walk(parse_expression(folded[name]), (*seen, name))
        if kind == "call" and node[1] == "DIVIDE" and len(node[2]) == 2:
            return ("DIVIDE", walk(node[2][0], seen), walk(node[2][1], seen))
        if kind == "call" and node[1] == "COUNTROWS" and len(node[2]) == 1 and node[2][0][0] == "table":
            owner = tables[str(node[2][0][1]).strip().casefold()][0]
            return part(owner, f"COUNTROWS({_dax_name(owner)})", True)
        if kind == "call" and node[1] in _SPLIT_AGGREGATES and len(node[2]) == 1 and node[2][0][0] == "reference":
            owner, types = tables[str(node[2][0][1]).strip().casefold()]
            column = next(c for c in types if c.casefold() == str(node[2][0][2]).strip().casefold())
            if node[1] in {"SUM", "AVERAGE", "MIN", "MAX"} and types[column] not in {"whole_number", "decimal_number"}:
                raise ValueError(column)
            whole = node[1].startswith(("COUNT", "DISTINCTCOUNT")) or (node[1] != "AVERAGE" and types[column] == "whole_number")
            return part(owner, f"{node[1]}({_dax_column(owner, column)})", whole)
        raise ValueError(kind)

    try:
        tree = walk(parse_expression(expression), ())
    except (MeasureError, KeyError, StopIteration, ValueError, RecursionError):
        return None
    owners = {owner.casefold() for owner, _text in parts}
    return (tree, parts) if large.casefold() in owners and owners - {large.casefold()} else None


def combine_parts(tree: Any, answers: Sequence[Decimal | None]) -> Decimal | None:
    """OI-192: the tree of `split_by_table` over the answers of its parts, with the in-memory engine's own arithmetic:
    + - * of two Int64 wrap at 64 bits, and + - * / with a Double are computed in IEEE doubles, as there."""

    def walk(node: Any) -> tuple[Decimal | None, bool]:
        kind = node[0]
        if kind == "number":
            return node[1], node[2]
        if kind == "part":
            return answers[node[1]], node[2]
        if kind == "negate":
            value, whole = walk(node[1])
            return None if value is None else Decimal(0) if whole and value == 0 else value.copy_negate(), whole
        (left, left_whole), (right, right_whole) = walk(node[1]), walk(node[2])
        if kind == "DIVIDE":
            return None if right is None or right == 0 else _binary_value("/", left, right), False
        result = _binary_value(kind, left, right)
        whole = kind != "/" and left_whole and right_whole
        if left is not None and right is not None and result is not None and result.is_finite():
            if whole:
                result = _int64_wrap(kind, left, right)
            elif not (kind == "/" and right == 0):
                a, b = float(left), float(right)
                result = Decimal(a + b if kind == "+" else a - b if kind == "-" else a * b if kind == "*" else a / b)
        return result, whole

    return _bare_result(walk(tree)[0])  # a zero of either sign reads 0


def tables_named(expression: str, measures: Mapping[str, str]) -> set[str] | None:
    """OI-192: the casefolded names of every table whose column the expression, or a measure it uses, names (None: it cannot be read)."""
    folded = {key.casefold(): body for key, body in measures.items()}
    owners: set[str] = set()
    pending: list[str] = [expression]
    seen: set[str] = set()
    while pending:
        try:
            node = parse_expression(pending.pop())
        except Exception:
            return None
        refs: set[tuple[str, str]] = set()
        _column_references(node, refs)
        owners |= {owner.strip().casefold() for owner, _column in refs if owner and owner.strip()}
        stack: list[Any] = [node]
        while stack:  # a whole table named by itself: COUNTROWS(cust)
            item = stack.pop()
            if isinstance(item, tuple):
                if len(item) == 2 and item[0] == "table" and isinstance(item[1], str):
                    owners.add(item[1].strip().casefold())
                stack.extend(child for child in item if isinstance(child, (tuple, list)))
            elif isinstance(item, list):
                stack.extend(child for child in item if isinstance(child, (tuple, list)))
        found: set[str] = set()
        _referenced_measure_names(node, found)
        for reference in found:
            if reference in folded and reference not in seen:
                seen.add(reference)
                pending.append(folded[reference])
    return owners


def _column_references(node: Any, found: set[tuple[str, str]]) -> None:
    if isinstance(node, tuple):
        if len(node) == 3 and node[0] == "reference":
            found.add((str(node[1]), str(node[2])))
        for part in node:
            _column_references(part, found)
    elif isinstance(node, (list, frozenset)):
        for part in node:
            _column_references(part, found)


def _closure_text(expression: str, measures: Mapping[str, str], filter_context: tuple[str, ...]) -> str:
    """The expression, the measures it uses (through other measures too) and the filter text, case-folded.

    Only these: a call for one measure must not read the decimal metadata of columns that other measures use.
    """
    folded = {key.casefold(): body for key, body in measures.items()}
    texts = [expression]
    seen: set[str] = set()
    pending = [expression]
    while pending:
        found: set[str] = set()
        try:
            _referenced_measure_names(parse_expression(pending.pop()), found)
        except Exception:
            continue  # the planner reports a syntax error in its own words
        for reference in found:
            if reference in folded and reference not in seen:
                seen.add(reference)
                texts.append(folded[reference])
                pending.append(folded[reference])
    return "\n".join([*texts, *filter_context]).casefold()


def _decimal_meta(
    store: Any, table_name: str, physical: str, column_types: Mapping[str, str], text: str
) -> dict[tuple[str, str], ColumnMeta]:
    """Decimal scale and digits of the decimal columns the formulas may read (a column whose name is absent is skipped)."""
    wanted = [
        column for column, ctype in column_types.items()
        if ctype == "decimal_number" and (column.casefold() in text or column.casefold().replace("]", "]]") in text)
    ]
    found = column_decimal_meta(store, physical, wanted) if wanted else {}
    return {(table_name, column): meta for column, meta in found.items()}


class _Budget:
    """Interrupts the reader when the budget runs out or when `cancel` is set. Re-fires until cancelled: an interrupt
    that lands between two queries of one execute would otherwise be lost.

    One watcher thread. It always sleeps on the internal done event, so `cancel()` wakes it at once and can join
    it: no thread is left when the budget ends. Without a cancel event it sleeps until the budget ends, so it never
    polls; with one it wakes in short steps to look at that event (an Event cannot be waited on together with
    another one), so a cancel reaches the query within `_CANCEL_POLL_S`.
    """

    def __init__(self, interrupt: Any, budget_s: float, cancel: threading.Event | None = None) -> None:
        self._interrupt = interrupt
        self._budget_s = max(0.0, budget_s)
        self._cancel_event = cancel
        self._done = threading.Event()
        self.fired = threading.Event()  # the time budget ran out
        self.canceled = threading.Event()  # the cancel event was seen
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()

    def start(self) -> None:
        self._thread = threading.Thread(target=self._watch, name="dax-route-budget", daemon=True)
        self._thread.start()

    def _watch(self) -> None:
        end = time.monotonic() + self._budget_s
        cancel = self._cancel_event
        while not self._done.is_set():
            is_canceled = cancel is not None and cancel.is_set()
            expired = time.monotonic() >= end
            if is_canceled or expired:
                # The lock is held while interrupting, so cancel() returns only when no interrupt can still arrive
                # (a late interrupt must never hit the next query). StoreReader.interrupt takes no store lock.
                with self._lock:
                    if self._done.is_set():
                        return
                    (self.canceled if is_canceled else self.fired).set()
                    self._interrupt()
                self._done.wait(_RE_REINTERRUPT_S)
                continue
            remaining = end - time.monotonic()
            self._done.wait(remaining if cancel is None else min(remaining, _CANCEL_POLL_S))

    def cancel(self) -> None:
        """End the budget: after this returns no interrupt can arrive any more and the watcher has ended."""
        with self._lock:
            self._done.set()
        watcher = self._thread
        if watcher is not None and watcher is not threading.current_thread():
            watcher.join()  # outside the lock: the watcher takes it to interrupt


def _is_interrupt(exc: BaseException) -> bool:
    return "interrupt" in str(exc).casefold()


def _canceled_refusal() -> RouteRefusal:
    return RouteRefusal(CANCELED_MESSAGE, CANCELED_REASON, CODE_CANCELED)


def route_measure(
    project: Mapping[str, Any] | RouteSnapshot,
    measure_name_or_expression: str,
    *,
    project_store: Any,
    filter_context: tuple[str, ...] = (),
    group_by: tuple[str, str] | None = None,
    budget_s: float = DEFAULT_BUDGET_S,
    deadline: float | None = None,
    candidates: Mapping[str, Any] | None = None,
    measures: Mapping[str, str] | None = None,
    reader: Any = None,
    cancel: threading.Event | None = None,
    visual_nonblank: bool = False,
    internal: bool = False,
    shape_plan: Callable[[Any, Any], Any] | None = None,
) -> StoreAnswer | RouteRefusal:
    """Answer one measure on the store, or refuse with a plain sentence. Never raises for a bad measure.

    `measure_name_or_expression` is a measure name of the project, or a DAX expression (a draft). `measures`
    (optional) replaces the project's measures {name: expression}, used to check a measure before it is saved.
    `deadline` is an absolute time.monotonic() value shared by a refresh: a measure started after it is not run.
    `candidates` is the controller's loaded candidates (see `_store_info_by_source`). `project` is the live project
    mapping (with `candidates`) or a `RouteSnapshot` (then `candidates` must be None).

    Every query runs on a StoreReader, never on the main connection and never under the store's busy flag. With
    `reader` (a StoreReader the caller leased) the route uses it and takes no lease of its own; without, it opens
    `project_store.read_lease()` for the call. `cancel` (a threading.Event) set before or during the call gives a
    RouteRefusal with code "canceled" and never a value. Refusals win in this order: canceled, timeout, stale.
    It raises only for programmer errors (wrong argument types).
    `internal` is for the app's own queries of a grouping column, which may be a related small table's.
    """
    named_tables = [str(t.get("name", "")) for t in _model(project)["tables"] if isinstance(t, Mapping)] \
        if isinstance(project, Mapping) else []  # before the snapshot: it holds the store table only
    project, candidates = _resolve_inputs(project, candidates)
    if not isinstance(project, Mapping):
        raise TypeError("project must be a mapping")
    if not isinstance(measure_name_or_expression, str):
        raise TypeError("measure_name_or_expression must be text")
    if project_store is None or not hasattr(project_store, "read_lease"):
        raise TypeError("project_store must be a ProjectStore")
    if reader is not None and not (hasattr(reader, "execute") and hasattr(reader, "interrupt")):
        raise TypeError("reader must be a StoreReader")
    if cancel is not None and not isinstance(cancel, threading.Event):
        raise TypeError("cancel must be a threading.Event")
    if not isinstance(filter_context, tuple):
        raise TypeError("filter_context must be a tuple of predicate texts")
    if group_by is not None and not (isinstance(group_by, tuple) and (
        len(group_by) == 2 or all(isinstance(item, tuple) and len(item) == 3 for item in group_by)
    )):
        raise TypeError("group_by must be a (table, column) tuple or None")

    if cancel is not None and cancel.is_set():
        return _canceled_refusal()

    measure_map = _measure_map(project, measures)
    name = "This measure"
    expression = measure_name_or_expression
    for known, body in measure_map.items():
        if known.casefold() == measure_name_or_expression.strip().casefold():
            name, expression = known, body
            break

    shape = store_shape(project, candidates)
    if not shape.ok:
        return RouteRefusal(f"{name}: {shape.reason}" if name != "This measure" else shape.reason, shape.reason, CODE_SHAPE)

    filter_context = resolve_pending(
        project, filter_context, project_store=project_store, reader=reader, cancel=cancel, deadline=deadline,
        candidates=candidates, budget_s=budget_s)
    if isinstance(filter_context, RouteRefusal):
        return filter_context

    started = time.monotonic()
    effective = float(budget_s)
    if deadline is not None:
        remaining = deadline - started
        if remaining <= 0:
            return RouteRefusal(DEADLINE_MESSAGE, "refresh deadline passed", CODE_TIMEOUT)
        effective = min(effective, remaining)

    info = _store_info_by_source(project, candidates)
    model_table = next(t for t in _model(project)["tables"] if isinstance(t, Mapping))
    table_name = str(model_table.get("name", ""))
    added = model_table.get("wide_columns")
    if added and not internal:
        foreign = _foreign_column(expression, measure_map, table_name, added)
        if foreign:
            sentence = (
                f"{foreign} is not a column of {table_name}; a measure beside a large table can use only "
                f"{table_name}'s own columns."
            )
            return RouteRefusal(f"{name} cannot be computed on a large table: {sentence}", sentence, CODE_PLAN)
    beside = _beside_table(expression, measure_map, table_name, named_tables)
    if beside and not internal:
        sentence = (f"it uses table {beside}, which sits beside the large table {table_name}; a measure that uses "
                    f"{beside} is not available while a large table is loaded yet")
        return RouteRefusal(f"{name} cannot be computed on a large table: {sentence}.", sentence, CODE_PLAN)
    physical, kind = info[str(model_table.get("source_id") or model_table.get("id") or "")]
    column_types = {str(c): str(t) for c, t in dict(model_table.get("column_types", {})).items()}
    tables = {table_name: column_types}
    store_tables = {table_name: physical}
    text = _closure_text(expression, measure_map, filter_context)
    if kind == "parquet":
        # The planner does not take Parquet tables yet: say it first, in its own sentence, before any other reason.
        return _refusal(name, dax_sql.PARQUET_PLAN_REASON)

    def run(on: Any) -> StoreAnswer | RouteRefusal:
        return _run_on_reader(
            on, project_store, name, expression, effective, started, cancel,
            table_name, physical, kind, column_types, tables, store_tables, text, measure_map, filter_context, group_by,
            visual_nonblank, shape_plan,
        )

    if reader is not None:
        return run(reader)
    try:
        with project_store.read_lease() as leased:
            return run(leased)
    except StoreBusyError:
        return RouteRefusal(BUSY_MESSAGE, "store busy", CODE_BUSY)
    except StoreError as exc:
        return RouteRefusal(f"{name} cannot be computed: the large table is closed.", str(exc), CODE_CLOSED)


def _run_on_reader(
    reader: Any, project_store: Any, name: str, expression: str, effective: float, started: float,
    cancel: threading.Event | None, table_name: str, physical: str, kind: str, column_types: dict[str, str],
    tables: dict[str, dict[str, str]], store_tables: dict[str, str], text: str, measure_map: dict[str, str],
    filter_context: tuple[str, ...], group_by: tuple[str, str] | None, visual_nonblank: bool = False,
    shape_plan: Callable[[Any, Any], Any] | None = None,
) -> StoreAnswer | RouteRefusal:
    """Plan and run one measure on `reader` under the time budget and the cancel event. Nothing escapes as an exception."""

    def is_canceled() -> bool:
        return cancel is not None and cancel.is_set()

    # The budget covers everything that touches the store: the decimal metadata, the guards and the SELECT.
    budget = _Budget(reader.interrupt, effective, cancel)
    budget.start()
    try:
        try:
            column_meta = _decimal_meta(reader, table_name, physical, column_types, text)
            kwargs: dict[str, Any] = dict(
                home_table=table_name,
                tables=tables,
                store_tables=store_tables,
                column_meta=column_meta,
                measures=measure_map,
                source_kind=kind,
                filter_context=filter_context,
            )
            # OI-180: the app's own route counts the distinct numbers of a column (1 and 1.0 are one, a blank is one)
            kwargs["overrides"] = {"numeric_distinct": True, **({"visual_nonblank": True} if visual_nonblank else {})}
            if group_by is None:
                plan: Any = plan_measure(expression, **kwargs)
            else:
                plan = plan_group_by(expression, group_by=group_by, **kwargs)
            if shape_plan is not None and not isinstance(plan, Refusal):
                plan = shape_plan(plan, reader)  # UX23.A3: the store drops the groups that cannot be in the answer
            result = plan if isinstance(plan, Refusal) else plan.execute(reader)
        except StoreBusyError:
            if is_canceled():
                return _canceled_refusal()
            return RouteRefusal(BUSY_MESSAGE, "store busy", CODE_BUSY)
        except StoreError as exc:
            if is_canceled():
                return _canceled_refusal()
            if budget.fired.is_set() and _is_interrupt(exc):
                return _timeout(name, effective)
            if project_store.closed or "closed" in str(exc).casefold():
                return RouteRefusal(
                    f"{name} cannot be computed: the large table is closed.", str(exc), CODE_CLOSED
                )
            return RouteRefusal(
                f"{name} cannot be computed: the large table could not be read.", str(exc), CODE_PLAN
            )
        except (MeasureError, LargeTableError) as exc:
            if is_canceled():
                return _canceled_refusal()
            return RouteRefusal(f"{name} cannot be computed on a large table: {exc}", str(exc), CODE_PLAN)
        except Exception as exc:  # nothing may escape into a card refresh, a save or a preview
            if is_canceled():
                return _canceled_refusal()
            return RouteRefusal(
                f"{name} could not be computed ({type(exc).__name__}).", f"{type(exc).__name__}: {exc}", CODE_PLAN
            )
        if is_canceled():
            return _canceled_refusal()
        if isinstance(result, Refusal):
            # An interrupt that lands inside a guard query is swallowed there and comes back as a stale or
            # missing-metadata refusal: when the budget fired, the honest answer is the timeout.
            if budget.fired.is_set():
                return _timeout(name, effective)
            return _refusal(name, result.reason)
    finally:
        budget.cancel()
    if is_canceled():
        return _canceled_refusal()
    elapsed = time.monotonic() - started
    if plan.grouped:  # a GroupByPlan or a GroupedArithPlan
        return StoreAnswer("grouped", None, list(result), elapsed, table_name)
    return StoreAnswer("scalar", result, [], elapsed, table_name)


# ---------------------------------------------------------------------------------------------------------
# Visuals, slicers and filters (Stage C2b)
# ---------------------------------------------------------------------------------------------------------
_DATE_KEY = re.compile(r"^(\d{1,2})/(\d{1,2})/(\d{4})$")


def label_for_key(key: str, column_type: str) -> str:
    """The text the in-memory path shows for a group key of the store: a date key `m/d/yyyy` reads `yyyy-mm-dd`.

    Every other key is shown as it is (the blank key is the empty text, as for the in-memory path).
    """
    if column_type == "date":
        match = _DATE_KEY.match(key)
        if match is not None:
            month, day, year = (int(part) for part in match.groups())
            return f"{year:04d}-{month:02d}-{day:02d}"
    return key


def _filter_columns(node: Any, found: set[tuple[str, str]]) -> None:
    """The (table, column) pairs a parsed predicate refers to, case-folded."""
    if isinstance(node, tuple):
        if len(node) == 3 and node[0] == "reference" and node[1] != "":
            found.add((str(node[1]).casefold(), str(node[2]).casefold()))
        for part in node:
            _filter_columns(part, found)
    elif isinstance(node, (list, frozenset)):
        for part in node:
            _filter_columns(part, found)


def _predicates_use_column(predicates: Sequence[str], table: str, column: str) -> bool:
    wanted = (table.casefold(), column.casefold())
    for text in predicates:
        found: set[tuple[str, str]] = set()
        try:
            _filter_columns(parse_expression(text), found)
        except Exception:
            continue
        if wanted in found:
            return True
    return False


def _all_blank(reader: Any, physical: str, column: str, column_type: str) -> bool:
    """OI-362: a typed (not text) column without one value. In memory its cells are Null after the type change, not the
    empty text, so a visual says `(null)` / `(Blank)` for them."""
    if column_type == "text":
        return False
    cell = dax_sql.quote_identifier(column)
    return not dax_sql.table_fact(
        reader, physical,
        f"SELECT 1 FROM {dax_sql.quote_identifier(physical)} WHERE CAST({cell} AS VARCHAR) <> '' LIMIT 1")


def route_grouped(
    project: Mapping[str, Any] | RouteSnapshot,
    measure_name_or_expression: str,
    group_by: tuple[str, str],
    *,
    project_store: Any,
    filter_context: tuple[str, ...] = (),
    budget_s: float = DEFAULT_BUDGET_S,
    deadline: float | None = None,
    candidates: Mapping[str, Any] | None = None,
    measures: Mapping[str, str] | None = None,
    max_groups: int | None | str = "default",
    reader: Any = None,
    cancel: threading.Event | None = None,
) -> StoreAnswer | RouteRefusal:
    """One measure grouped by one text, date or yes/no column of the store table (kind "grouped").

    Built on `route_measure` (same shape check, fresh inputs, timer interrupt, busy policy). The rows come back in
    SQL order with the planner's keys; the app applies its own order and drops blank values afterwards. More than
    `max_groups` rows is refused, because a chart that silently shows the first groups is a wrong chart.
    `reader` and `cancel` are those of `route_measure`; `project` may be a `RouteSnapshot`.
    """
    project, candidates = _resolve_inputs(project, candidates)
    if not (isinstance(group_by, tuple) and len(group_by) == 2 and all(isinstance(x, str) for x in group_by)):
        raise TypeError("group_by must be a (table, column) tuple")
    answer = route_measure(
        project, measure_name_or_expression, project_store=project_store, filter_context=filter_context,
        group_by=group_by, budget_s=budget_s, deadline=deadline, candidates=candidates, measures=measures,
        reader=reader, cancel=cancel,
    )
    if isinstance(answer, RouteRefusal):
        return _grouped_refusal(answer, group_by, filter_context)
    cap = MAX_GROUPS if max_groups == "default" else max_groups
    if cap is not None and len(answer.rows) > cap:
        return RouteRefusal(
            f"{group_by[1]} has more than {cap:,} groups; choose a column with fewer groups or filter first.",
            f"{len(answer.rows)} groups", CODE_TOO_MANY,
        )
    return answer


def _grouped_refusal(
    refusal: RouteRefusal, group_by: tuple[str, str], filter_context: tuple[str, ...]
) -> RouteRefusal:
    """The two refusals of a grouped answer that have their own sentence (grouping type, slicer on the grouping column)."""
    reasons = _split_reasons(refusal.reason)
    if _S.REASON_GROUP_BY_TYPE in reasons:
        return RouteRefusal(GROUP_TYPE_MESSAGE, refusal.reason, CODE_PLAN)
    if _W.REASON_SLICER_SAME_COLUMN in reasons and _predicates_use_column(filter_context, group_by[0], group_by[1]):
        return RouteRefusal(
            f"A slicer on {group_by[1]} cannot be used with a visual grouped by the same column on a large table yet.",
            refusal.reason, CODE_PLAN,
        )
    return refusal


MAX_ROWS = 10_000


@dataclass(frozen=True)
class RowsAnswer:
    """UX11.2: a visual's data grouped at its own grain.

    `rows` is one (labels, values) pair per group: `labels` one text (or None for a blank date) per grouping column,
    a date as `yyyy-mm-dd` (the first day of its period), `values` {alias: Decimal or None}.
    """

    rows: tuple[tuple[tuple[Any, ...], dict[str, Any]], ...]
    grains: tuple[str | None, ...]
    total: int = 0  # how many groups there are (more than len(rows) when `keep` cut them)
    extra: tuple[tuple[tuple[str, ...], tuple[Any, ...]], ...] = ()  # (columns, rows) of each further grain (totals)


_ONE_ROW_PER_GROUP = ("scalar", "whole_sum", "average", "decimal_sum", "decimal_average", "median")


class _FirstGroups:
    """OI-182: the first `keep` groups of a Table and the number of all groups, both asked of the store.

    `shape` changes the SQL of each value's plan in turn: the first is cut after `keep` groups (its ORDER BY is the order
    of first appearance), the others are limited to those keys, and with the last the groups of all values are counted.
    """

    first = ""  # the SQL of the first value's groups, when it is not its first `keep`

    def __init__(self, keep: int, values: int) -> None:
        self.keep, self.values = keep, values
        self.queries: list[str] = []
        self.total = 0
        self.gave_up = False

    def shape(self, plan: Any, reader: Any) -> Any:
        if not (isinstance(plan, dax_sql.GroupByPlan) and plan.kind in _ONE_ROW_PER_GROUP and not plan.refuse_fold_keys):
            self.gave_up = True
            return Refusal("this value needs every group")  # never shown: route_rows asks again without the cut
        self.queries.append(plan.sql)
        first = self.first or f"{self.queries[0]} LIMIT {self.keep}"
        sql = first if len(self.queries) == 1 else (
            f"SELECT * FROM ({plan.sql}) AS q WHERE k IN (SELECT k FROM ({first}) AS f)")
        if len(self.queries) == self.values:
            every = " UNION ".join(f"SELECT k FROM ({query}) AS g{i}" for i, query in enumerate(self.queries))
            self.total = int(reader.execute(f"SELECT COUNT(*) FROM ({every}) AS a")[0][0])
        return dataclasses.replace(plan, sql=sql)


# OI-547: printable ASCII and letters of any script, starting with a letter or holding one that is not the "e" of an
# exponent: `_casefold_sql` and byte order are Python's casefold order, and no such cell reads as a number (which would
# sort the column by numbers)
_PLAIN_TEXT = r" *(\p{L}[ -~\p{L}\p{M}]*|[ -~\p{L}\p{M}]*[a-df-zA-DF-Z][ -~\p{L}\p{M}]*)"


class SortedKeep(int):
    """OI-547: the `keep` of a Table sorted by its first value, or (`text_key`: its place among the grain columns) by a
    text column. As a number it keeps every group (the fallback); the store may first drop the groups that cannot be in
    the first `shown` rows of the sort."""

    def __new__(cls, shown: int, descending: bool, text_key: int = -1) -> "SortedKeep":
        made = super().__new__(cls, sys.maxsize)
        made.shown, made.descending, made.text_key = shown, descending, text_key
        return made

    def __getnewargs__(self) -> tuple[int, bool, int]:
        return (self.shown, self.descending, self.text_key)

    def __eq__(self, other: object) -> bool:
        return isinstance(other, SortedKeep) and self.__getnewargs__() == other.__getnewargs__()

    def __ne__(self, other: object) -> bool:  # int has its own, which would not ask __eq__
        return not self == other

    def __hash__(self) -> int:
        return hash(("sorted", *self.__getnewargs__()))


class _SortedGroups(_FirstGroups):
    """OI-547: as `_FirstGroups`, but the first value is cut to the first `keep` groups of the sort (blank last, equal
    values in order of first appearance, compared as the floats Python sorts by). The rows stay in order of first
    appearance, so Python sorts them as it sorts all. By value only an exact whole-number sum is cut; by a text column
    only where the store's order is Python's (`_PLAIN_TEXT`)."""

    def __init__(self, keep: int, values: int, descending: bool, text_key: int = -1) -> None:
        super().__init__(keep, values)
        self.order = "DESC" if descending else "ASC"
        self.text_key = text_key

    def shape(self, plan: Any, reader: Any) -> Any:
        if self.queries:
            return super().shape(plan, reader)
        text = f"COALESCE(json_extract_string(k, '$.c{self.text_key}'), '')"
        kinds = _ONE_ROW_PER_GROUP if self.text_key >= 0 else ("whole_sum",)
        if not (isinstance(plan, dax_sql.GroupByPlan) and plan.kind in kinds and not plan.refuse_fold_keys) or (
                self.text_key >= 0 and reader.execute(
                    f"SELECT 1 FROM ({plan.sql}) AS q(k, v) WHERE NOT (regexp_full_match({text}, ' *') OR ("
                    f"regexp_full_match({text}, '{_PLAIN_TEXT}') AND NOT regexp_matches({text}, 'AED|USD|EUR|GBP'))) "
                    "LIMIT 1")):
            self.gave_up = True
            return Refusal("this sort needs every group")
        folded = ""
        if self.text_key >= 0:
            found = reader.execute(f"SELECT DISTINCT unnest(regexp_extract_all({text}, '[^\\x00-\\x7f]')) "
                                   f"FROM ({plan.sql}) AS q(k, v)")
            folded = _casefold_sql(text, {row[0] for row in found})
        by = (f"regexp_full_match({text}, ' *'), {folded} {self.order}, {text} {self.order}" if self.text_key >= 0
              else f"CAST(v AS DOUBLE) {self.order} NULLS LAST")
        # every column of the value's plan stays: a decimal sum and an average hand their count and guard beside v
        numbered = f"SELECT q.*, row_number() OVER () AS __n FROM ({plan.sql}) AS q(k, v)"
        cut = (f"WITH r AS MATERIALIZED ({numbered}) SELECT * EXCLUDE (__n) FROM r WHERE __n IN (SELECT __n FROM r ORDER BY "
               f"{by}, __n LIMIT {self.keep}) ORDER BY __n")
        self.queries.append(plan.sql)
        self.first = cut
        if self.values == 1:
            self.total = int(reader.execute(f"SELECT COUNT(*) FROM ({plan.sql}) AS a")[0][0])
        return dataclasses.replace(plan, sql=cut)


def _first_groups(keep: int | None, items: Sequence[Any], values: int) -> _FirstGroups | None:
    """None where every group is needed: no cut asked (or a sort, which asks for more than MAX_ROWS), or a total row."""
    if isinstance(keep, SortedKeep) and items:
        return _SortedGroups(keep.shown, values, keep.descending, keep.text_key)
    if keep is None or not (0 < keep <= MAX_ROWS) or not items:
        return None
    return _FirstGroups(keep, values)


def _spelling_book(reader: Any, physical: str, sql: str, members: set[str]) -> dict[str, str]:
    """(folded member, spelling) of one text column, only for the members on show when they are few (OI-266)."""
    if len(members) <= _CELL_FILTER_LITERALS:
        literals = [pq_plan._text_literal(member) for member in sorted(members)]
        if not literals:
            return {}
        if all(literal is not None for literal in literals):
            sql = f"SELECT * FROM ({sql}) AS d WHERE g IN ({', '.join(literals)})"
    return dict(dax_sql.table_fact(reader, physical, sql))


def route_rows(
    project: Mapping[str, Any] | RouteSnapshot,
    groups: Sequence[tuple[str, str, str | None]],
    values: Sequence[tuple[str, str]],
    *,
    project_store: Any,
    filter_context: tuple[str, ...] = (),
    reader: Any = None,
    cancel: threading.Event | None = None,
    budget_s: float = DEFAULT_BUDGET_S,
    limit: int = MAX_ROWS,
    deadline: float | None = None,
    candidates: Mapping[str, Any] | None = None,
    keep: int | None = None,
    plain_sums: tuple[str, ...] = (),
    nonblank: tuple[str, ...] = (),
    shape_plan: Callable[[Any, Any], Any] | None = None,
) -> RowsAnswer | RouteRefusal:
    """Every value of `values` (alias, measure name or expression) grouped by `groups` (table, column, grain).

    One planned query per value on the SAME reader, merged by group (first appearance in the table). Grain "auto" on
    a date column means year when the filtered days lie in different years, else month (the in-memory axis rule).
    No groups: one total row. Never raises for a bad measure.
    """
    project, candidates = _resolve_inputs(project, candidates)
    if reader is None:
        try:
            with project_store.read_lease() as leased:
                return route_rows(
                    project, groups, values, project_store=project_store, filter_context=filter_context,
                    reader=leased, cancel=cancel, budget_s=budget_s, limit=limit, deadline=deadline, candidates=candidates,
                    keep=keep, plain_sums=plain_sums, nonblank=nonblank, shape_plan=shape_plan,
                )
        except StoreBusyError:
            return RouteRefusal(BUSY_MESSAGE, "store busy", CODE_BUSY)
        except StoreError as exc:
            return RouteRefusal("The large table is closed.", str(exc), CODE_CLOSED)
    shape = store_shape(project, candidates)
    if not shape.ok:
        return RouteRefusal(shape.reason, shape.reason, CODE_SHAPE)
    filter_context = resolve_pending(
        project, filter_context, project_store=project_store, reader=reader, cancel=cancel, deadline=deadline,
        candidates=candidates, budget_s=budget_s)
    if isinstance(filter_context, RouteRefusal):
        return filter_context
    model_table = next(t for t in _model(project)["tables"] if isinstance(t, Mapping))
    info = _store_info_by_source(project, candidates)
    physical = info[str(model_table.get("source_id") or model_table.get("id") or "")][0]
    own_types = dict(model_table.get("column_types", {}))
    graded = []
    for table, column, grain in groups:  # UX30: a number column is grouped by its number (number_rule)
        if grain == "raw" and own_types.get(column) in ("whole_number", "decimal_number"):
            try:
                found = dax_sql.number_grain(reader, physical, column)
            except StoreError as exc:
                return RouteRefusal("The large table could not be read.", str(exc), CODE_PLAN)
            except ValueError as exc:
                return RouteRefusal(str(exc), "too many odd number cells", CODE_TOO_MANY)
            grain = grain if found is None else found
        graded.append((table, column, grain))
    groups = graded
    for _table, column, _grain in groups:
        # OI-780: an untyped column without one value is grouped as text (one blank member), as in memory
        if own_types.get(column) == "any" and _all_blank(reader, physical, column, "any"):
            project = _with_column_type(project, column, "text")
    for _table, column, _grain in groups:  # OI-361: in memory a date/time or time cell groups by its own text
        if own_types.get(column) in ("datetime", "time"):
            project = _with_column_type(project, column, "text")
    model_table = next(t for t in _model(project)["tables"] if isinstance(t, Mapping))
    call: dict[str, Any] = dict(
        project_store=project_store, filter_context=filter_context, reader=reader, cancel=cancel,
        budget_s=budget_s, deadline=deadline, candidates=candidates,
    )

    def stamp() -> tuple[Any, ...]:
        writing = getattr(reader, "writing", None)
        return (reader.table_version(physical), bool(writing(physical)) if writing is not None else False)

    try:
        before = stamp()
        items: list[tuple[str, str, str | None]] = []
        for table, column, grain in groups:
            if grain == "auto":
                years = []
                blanks = route_measure(project, f"COUNTBLANK({_dax_column(table, column)})", internal=True, **call)
                if isinstance(blanks, RouteRefusal):
                    return _grouped_refusal(blanks, (table, column), filter_context)
                for function in ("MIN", "MAX"):
                    answer = route_measure(project, f"{function}({_dax_column(table, column)})", internal=True, **call)
                    if isinstance(answer, RouteRefusal):
                        return _grouped_refusal(answer, (table, column), filter_context)
                    if isinstance(answer.value, Decimal):
                        years.append((date(1899, 12, 30) + timedelta(days=int(answer.value))).year)
                # OI-451: in memory one blank cell keeps the axis on its own days (when the column has a day at all)
                grain = "day" if years and blanks.value else "year" if len(set(years)) > 1 else "month"
            items.append((table, column, grain))
        head = None if shape_plan is not None else _first_groups(keep, items, len(values))
        while True:
            merged: dict[str, dict[str, Any]] = {}
            for alias, expression in values:
                answer = route_measure(project, expression, group_by=tuple(items) if items else None,
                                       visual_nonblank=alias in nonblank,
                                       shape_plan=head.shape if head else shape_plan, **call)
                if head is not None and head.gave_up:
                    break
                if isinstance(answer, RouteRefusal):
                    for table, column, _grain in items:
                        answer = _grouped_refusal(answer, (table, column), filter_context)
                    return answer
                for key, value in (answer.rows if items else [("", answer.value)]):
                    merged.setdefault(key, {})[alias] = value
                if keep is None and len(merged) > limit:
                    return RouteRefusal(
                        f"This visual has more than {limit:,} groups; choose fields with fewer values or filter first.",
                        f"over {limit} groups", CODE_TOO_MANY,
                    )
                # fewer first groups than shown: a later value may have groups of its own, so ask for every group
                if head is not None and len(values) > 1 and len(merged) < head.keep:
                    head.gave_up = True
                    break
            if head is None or not head.gave_up:
                break
            head = None
        column_types = dict(model_table.get("column_types", {}))
        shown = [(key, found, list(json.loads(key).values()) if items else [])
                 for key, found in itertools.islice(merged.items(), keep)]
        spellings: list[dict[str, str] | None] = []
        for index, (_table, column, grain) in enumerate(items):
            kind = column_types.get(column, "text")
            spellings.append(
                _spelling_book(reader, physical, dax_sql.group_dictionary_sql(physical, column),
                               {members[index] or "" for _key, _found, members in shown})
                if kind == "text" and grain != "raw" else
                dict(dax_sql.table_fact(reader, physical, dax_sql.boolean_dictionary_sql(physical, column)))
                if kind == "boolean" and grain != "raw" else None  # OI-264: a yes/no axis says the cell's own spelling
            )
        empty = [own_types.get(column) != "any" and _all_blank(reader, physical, column, own_types.get(column, "text"))
                 for _t, column, _g in items]
        rows = []
        for _key, found, members in shown:
            labels: list[Any] = []
            if items:
                for index, member in enumerate(members):
                    book = spellings[index]
                    label = book.get(member or "", member) if book is not None else member
                    labels.append(None if empty[index] and label == "" else label)
            rows.append((tuple(labels), {alias: found.get(alias) for alias, _ in values}))
        # A summed decimal column a Table prints shows the places its cells have, as in memory, not the store's four
        meta = dax_sql.column_decimal_meta(
            reader, physical, [name for name in plain_sums if column_types.get(name) == "decimal_number"],
        ) if plain_sums else {}
        for name, found in meta.items():
            places = Decimal(1).scaleb(-(found.raw_scale or 0))
            for _labels, cells in rows:
                if isinstance(cells.get(name), Decimal):
                    try:
                        cells[name] = cells[name].quantize(places)
                    except InvalidOperation:  # OI-763: more than 28 digits; said in words, never an empty table
                        words = f"the column '{name}' holds numbers outside the range a large table can add"
                        return RouteRefusal(f"This table cannot be computed on a large table yet: {words}.", words, CODE_PLAN)
        if stamp() != before:
            return RouteRefusal(BUSY_MESSAGE, "the table changed during the calculation", CODE_BUSY)
    except StoreBusyError:
        return RouteRefusal(BUSY_MESSAGE, "store busy", CODE_BUSY)
    except StoreError as exc:
        if cancel is not None and cancel.is_set():
            return _canceled_refusal()
        return RouteRefusal("The large table could not be read.", str(exc), CODE_PLAN)
    return RowsAnswer(tuple(rows), tuple(grain for _, _, grain in items), head.total if head else len(merged))


_OPERATOR_LABELS = {
    "equals": "is", "not_equals": "is not", "is_any_of": "is any of", "is_none_of": "is none of",
    "relative_date": "relative date", "relative_time": "relative time", "top_n": "Top N", "contains": "contains",
    "does_not_contain": "does not contain", "begins_with": "begins with", "does_not_begin_with": "does not begin with",
    "ends_with": "ends with", "does_not_end_with": "does not end with", "report_month": "month is",
    "greater_than": "is greater than", "greater_than_or_equal": "is greater than or equal to",
    "less_than": "is less than", "less_than_or_equal": "is less than or equal to", "is_blank": "is blank",
    "is_not_blank": "is not blank",
}
_NUMBER_OPERATORS = {
    "equals": "=", "greater_than": ">", "greater_than_or_equal": ">=", "less_than": "<", "less_than_or_equal": "<=",
}
_TOKEN_PREFIX = "__npa_pqv1__:"
_ASCII_UPPER = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
_ASCII_LOWER = str.maketrans(_ASCII_UPPER, _ASCII_UPPER.lower())


def _operator_label(operator: str) -> str:
    return _OPERATOR_LABELS.get(operator, operator.replace("_", " "))


def _filter_refusal(column: str, label: str, sentence: str) -> RouteRefusal:
    return RouteRefusal(
        f"The filter on {column} ({label}) cannot be used on a large table yet: {sentence}.", sentence, CODE_FILTER
    )


def _decode_value(value: Any) -> tuple[str, str]:
    """A filter value as the app stores it: (kind, text). kind is plain, number, blank, other or bad."""
    if not isinstance(value, str):
        return "bad", ""
    if not value.startswith(_TOKEN_PREFIX):
        return "plain", value
    payload = value[len(_TOKEN_PREFIX):]
    if payload in ("null", "empty"):
        return "blank", ""
    try:
        if payload.startswith("text:"):
            encoded = payload[5:]
            text = base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)).decode("utf-8")
            return "plain", text
        if payload.startswith("value:"):
            encoded = payload[6:]
            decoded = json.loads(base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)))
            if isinstance(decoded, list) and len(decoded) in (2, 3) and all(isinstance(p, str) for p in decoded):
                kind = decoded[0]
                if kind == "text":
                    return "plain", decoded[1]
                if kind == "number":
                    return "number", decoded[1]
                return "other", kind
    except (ValueError, UnicodeDecodeError):
        pass
    return "bad", ""


def _filter_number(text: str) -> Decimal:
    """The number a filter value names: thousands commas as a cell has them (number_rule), else what Decimal reads."""
    found = number_rule.number_of(text)
    return found if found is not None else Decimal(text.strip())


def _dax_name(table: str) -> str:
    return "'" + table.replace("'", "''") + "'"


def _dax_column(table: str, column: str) -> str:
    return f"{_dax_name(table)}[{column.replace(']', ']]')}]"


def _dax_text(text: str) -> str:
    return '"' + text.replace('"', '""') + '"'


_WHOLE_TOP = Decimal(2**63)


def _selects_blank_cells(symbol: str, numbers: Sequence[Decimal]) -> bool:
    """True when a blank cell (0 on a large table) passes `cell <symbol> number` for any of the numbers."""
    compare = {"=": lambda a, b: a == b, ">": lambda a, b: a > b, ">=": lambda a, b: a >= b,
               "<": lambda a, b: a < b, "<=": lambda a, b: a <= b}[symbol]
    return any(compare(Decimal(0), number) for number in numbers)


def _clause_predicates(
    table: str, column: str, column_type: str, clause: Mapping[str, Any]
) -> list[str] | RouteRefusal:
    operator = str(clause.get("operator", ""))
    label = _operator_label(operator)
    col = _dax_column(table, column)
    if column_type == "text":
        if operator == "equals":
            kinds_values = [_decode_value(clause.get("value"))]
        elif operator == "is_any_of":
            raw = clause.get("values")
            if not isinstance(raw, list) or not raw:
                return _filter_refusal(column, label, "no value is chosen")
            kinds_values = [_decode_value(item) for item in raw]
        else:
            return _filter_refusal(column, label, "only 'is' and 'is any of' work on a text column")
        texts: list[str] = []
        for kind, text in kinds_values:
            if kind == "blank" or (kind == "plain" and text == ""):
                return _filter_refusal(column, label, "a blank value cannot be chosen")
            if kind != "plain":
                return _filter_refusal(column, label, "a chosen value is not plain text")
            if text not in texts:
                texts.append(text)
        if len(texts) == 1:
            return [f"{col} = {_dax_text(texts[0])}"]
        return [f"{col} IN {{{', '.join(_dax_text(t) for t in texts)}}}"]
    if column_type == "whole_number":
        if operator in _NUMBER_OPERATORS:
            raw_values = [clause.get("value")]
        elif operator == "is_any_of":
            raw_values = clause.get("values") if isinstance(clause.get("values"), list) else []
            if not raw_values:
                return _filter_refusal(column, label, "no value is chosen")
        else:
            return _filter_refusal(column, label, "this kind of filter does not work on a number column")
        numbers: list[Decimal] = []
        for item in raw_values:
            kind, text = _decode_value(item)
            if kind not in ("plain", "number"):
                return _filter_refusal(column, label, "a chosen value is not a number")
            try:
                number = _filter_number(text)
            except Exception:
                return _filter_refusal(column, label, "a chosen value is not a number")
            if not number.is_finite():
                return _filter_refusal(column, label, "a chosen value is not a number")
            numbers.append(number)
        symbol = _NUMBER_OPERATORS.get(operator, "=")
        if _selects_blank_cells(symbol, numbers):
            # The app never selects a blank cell with a number filter; a large table counts a blank cell as 0.
            return _filter_refusal(
                column, label, "it would also select blank cells, which a large table counts as 0"
            )
        # OI-426: a value beyond a whole-number cell, or with more than 18 decimal places, is never written out as a DAX
        # literal (str(int(1e1000000)) ran 29 s, then raised): the row condition compares it by its digits and exponent
        if any(n != 0 and (n.copy_abs() >= _WHOLE_TOP or n.as_tuple().exponent < -18) for n in numbers):
            return _filter_refusal(column, label, "a chosen value is too large or too small for a whole number")
        literals = [format(n, "f") if n != n.to_integral_value() else str(int(n)) for n in numbers]
        return [" || ".join(f"{col} = {text}" for text in literals) if symbol == "=" else f"{col} {symbol} {literals[0]}"]
    return _filter_refusal(column, label, f"a {_plain(column_type)} column cannot be filtered yet")


def _filter_value(value: Any) -> tuple[str, str]:
    """(kind, text) of a saved filter value; kind is plain, number, blank or bad (date and yes/no tokens are plain)."""
    kind, text = _decode_value(value)
    if kind != "other":
        return kind, text
    payload = value[len(_TOKEN_PREFIX) + len("value:"):]
    decoded = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    return "plain", decoded[1]


_CELL_BEYOND = Decimal("1e19")  # the store's decimal is not used for a filter value this large: see _exact_compare
_NUMBER_TEXT = r"^([+-]?)([0-9]*)(?:\.([0-9]*))?(?:[eE]([+-]?[0-9]{1,9}))?$"
_DECIMAL_TOP = "9" * 20 + "." + "9" * 18
_ROW_SYMBOLS = {**_NUMBER_OPERATORS, "not_equals": "<>"}
_ROW_TEXT_OPERATORS = ("contains", "does_not_contain", "begins_with", "does_not_begin_with", "ends_with",
                       "does_not_end_with")


def _exact_compare(cell: str, value: Decimal) -> str:
    """SQL giving -1, 0 or 1 as the number written in `cell` is below, equal to or above `value`, exactly and at any
    size; NULL for a blank cell or text that is no number. Both sides become (sign, power of ten, digits)."""
    sign, digits, exponent = value.as_tuple()
    text = "".join(map(str, digits)).lstrip("0")
    want_sign = 0 if not text else -1 if sign else 1
    want_power, want_digits = len(text) + exponent, text.rstrip("0")
    part = f"regexp_extract(trim({cell}), '{_NUMBER_TEXT}', ['s', 'i', 'f', 'e'])"
    every = f"({part}.i || {part}.f)"
    significant = f"ltrim({every}, '0')"
    power = (f"(length({part}.i) - (length({every}) - length({significant})) "
             f"+ COALESCE(TRY_CAST({part}.e AS BIGINT), 0))")
    mine = f"rtrim({significant}, '0')"
    signum = f"(CASE WHEN {significant} = '' THEN 0 WHEN {part}.s = '-' THEN -1 ELSE 1 END)"
    return (
        f"CASE WHEN {every} IS NULL OR {every} = '' THEN NULL "
        f"WHEN {signum} <> {want_sign} THEN sign({signum} - ({want_sign})) WHEN {want_sign} = 0 THEN 0 "
        f"WHEN {power} <> {want_power} THEN sign({power} - ({want_power})) * {want_sign} "
        f"WHEN {mine} > '{want_digits}' THEN {want_sign} WHEN {mine} < '{want_digits}' THEN -({want_sign}) ELSE 0 END"
    )


def _row_clause(column: str, column_type: str, clause: Mapping[str, Any]) -> str | None:
    """SQL that keeps the rows the in-memory REPORT filter keeps (case-sensitive, but a text "is" / "is any of" folds
    ASCII case, OI-203; a blank cell never matches a number or date comparison), or None when this large table cannot
    say it."""
    operator = str(clause.get("operator", ""))
    cell = f"CAST({pq_plan.quote_identifier(column)} AS VARCHAR)"
    blank = f"({cell} IS NULL OR {cell} = '')"
    if clause.get("spaces"):  # OI-755: a PICK of (Blank); white space as Python's strip() reads it
        blank = f"({cell} IS NULL OR trim({cell}, {pq_plan._text_literal(pq_plan.PY_WHITESPACE)}) = '')"
    if operator in ("is_blank", "is_not_blank"):
        return pq_plan._filter_condition(cell, operator, None)
    number = column_type in ("whole_number", "decimal_number")
    if not (number or column_type in ("date", "text", "boolean")):
        return None
    if number:
        cell = dax_sql.number_cell_sql(cell)  # UX31: a cell with thousands commas is its number
    multi = operator in ("is_any_of", "is_none_of")
    raw = clause.get("values") if multi else [clause.get("value")]
    if not isinstance(raw, list) or not raw:
        return None
    literals: list[str] = []
    blanks: list[str] = []
    values: list[Decimal] = []
    beyond = False  # a value the store's decimal cannot hold: every value of this clause compares by its text
    for item in raw:
        kind, text = _filter_value(item)
        if kind == "bad" or (column_type == "text" and _decode_value(item)[0] in ("number", "other")):
            return None
        if kind == "blank" or (multi and text == ""):
            token = str(item)[len(_TOKEN_PREFIX):] if str(item).startswith(_TOKEN_PREFIX) else ""
            blanks.append(f"{cell} IS NULL" if token == "null" else f"{cell} = ''" if token == "empty" else blank)
            continue
        if number:
            try:
                value = _filter_number(text)
            except Exception:
                return None
            if not value.is_finite():
                return None
            values.append(value)
            literal = pq_plan._decimal_literal(value) if value.copy_abs() < _CELL_BEYOND else None  # abs() overflows at 1e1000000
            beyond = beyond or literal is None
            literal = f"CAST('{literal}' AS DECIMAL(38,18))"
        elif column_type == "date":
            try:
                literal = f"DATE '{date.fromisoformat(text).isoformat()}'"
            except ValueError:
                literal = None
        elif column_type == "boolean" and clause.get("fold"):
            # OI-264: a yes/no PICK is true / false whatever the cell's case or spaces ("TRUE", " true"); a report filter
            # on the same column compares the cell text exactly, as in memory
            literal = {"true": "'TRUE'", "false": "'FALSE'"}.get(text.strip().casefold())
        else:
            fold = column_type == "text" and operator in ("equals", "is_any_of")
            literal = pq_plan._text_literal(text.translate(_ASCII_LOWER) if fold else text)
        if literal is None:
            return None
        literals.append(literal)
    if beyond:
        if multi or operator == "equals":
            parts = blanks + [f"{_exact_compare(cell, v)} = 0" for v in values]
            chosen = f"COALESCE({' OR '.join(parts)}, FALSE)"
            return f"NOT {chosen}" if operator == "is_none_of" else chosen
        if operator == "not_equals" and blanks:
            return f"NOT COALESCE({blanks[0]}, FALSE)"
        symbol = _ROW_SYMBOLS.get(operator)
        if blanks or len(values) != 1 or symbol is None:
            return None
        return f"COALESCE(({_exact_compare(cell, values[0])}) {symbol} 0, FALSE)"
    if number:
        # OI-207: a cell of 1e19 or more (DECIMAL(38,18) ends below 1e20) lies beyond every value a filter can name here,
        # so only its sign matters: it stands as the largest (or smallest) value instead of being dropped as NULL.
        double = f"TRY_CAST(trim({cell}) AS DOUBLE)"
        top = f"CAST('{_DECIMAL_TOP}' AS DECIMAL(38,18))"
        typed = (f"CASE WHEN isfinite({double}) AND abs({double}) >= 1e19 THEN (CASE WHEN {double} > 0 THEN {top} "
                 f"ELSE -{top} END) ELSE TRY_CAST(trim({cell}) AS DECIMAL(38,18)) END")
    elif column_type == "date":
        typed = f"TRY_CAST({cell} AS DATE)"
    elif column_type == "boolean" and clause.get("fold"):
        typed = f"(CASE WHEN {blank} THEN NULL WHEN UPPER(TRIM({cell})) = 'TRUE' THEN 'TRUE' ELSE 'FALSE' END)"
    elif column_type == "text" and operator in ("equals", "is_any_of"):
        typed = f"translate({cell}, '{_ASCII_UPPER}', '{_ASCII_UPPER.lower()}')"
    else:
        typed = cell
    if multi or operator == "equals":
        parts = blanks + ([f"{typed} IN ({', '.join(literals)})"] if literals else [])
        chosen = f"COALESCE({' OR '.join(parts)}, FALSE)"
        if operator != "is_none_of":
            return chosen
        # OI-245: a cell that is no number (or date) is in neither "is any of" nor "is none of", as in memory
        readable = f" AND ({blank} OR {typed} IS NOT NULL)" if number or column_type == "date" else ""
        return f"NOT {chosen}{readable}"
    if operator == "not_equals" and blanks:
        return f"NOT COALESCE({blanks[0]}, FALSE)"
    if blanks or not literals:
        return None
    if operator == "not_equals" and column_type in ("text", "boolean"):
        return f"({typed} IS NULL OR {typed} <> {literals[0]})"
    if column_type in ("text", "boolean"):
        if operator not in _ROW_TEXT_OPERATORS:
            return None
        return f"({cell} IS NOT NULL AND {pq_plan._filter_condition(cell, operator, literals[0])})"
    symbol = _ROW_SYMBOLS.get(operator)
    return None if symbol is None else f"COALESCE({typed} {symbol} {literals[0]}, FALSE)"


class _NumberPredicate(str):
    """UX30: the DAX predicate of a number filter that keeps what it asks, so that `resolve_pending` can write it as a
    row condition when the column needs the number rule."""

    source: tuple[str, str, str, tuple[Mapping[str, Any], ...], str]  # table, column, type, clauses, logic


class _NumberRowCondition(RowCondition):
    """UX30: the same for a number filter that is a row condition already."""

    source: tuple[str, str, str, tuple[Mapping[str, Any], ...], str]


def _row_condition(
    table: str, column: str, column_type: str, clauses: Sequence[Mapping[str, Any]], logic: str
) -> RowCondition | None:
    parts = [_row_clause(column, column_type, clause) for clause in clauses]
    if any(part is None for part in parts):
        return None
    joined = (" OR " if logic == "or" else " AND ").join(f"({part})" for part in parts)
    if column_type not in ("whole_number", "decimal_number"):
        return RowCondition(table, column, joined)
    made = _NumberRowCondition(table, column, joined)
    made.source = (table, column, column_type, tuple(clauses), logic)
    return made


def _number_row_condition(store: Any, physical: str, source: tuple[Any, ...], grain: Any) -> RowCondition | None:
    """UX30: a number filter of a column that needs the number rule, as ONE flat condition: the test of the cell as it
    is written, plus the cells whose number text passes it where the spelling does not, less those the other way round.
    They are found here, once: a lookup inside the condition makes the page's query one level deeper for every filter,
    and DuckDB overflows the stack (OI-755)."""
    table, column, column_type, clauses, logic = source
    base = _row_condition(table, column, column_type, clauses, logic)
    if base is None:
        return None
    sql = base.sql
    if grain.odd is not None:
        name = pq_plan.quote_identifier(column)
        cell = f"CAST({name} AS VARCHAR)"
        cells, texts = (f"unnest(string_split({part}, chr(31)))" for part in grain.odd)

        def passing(rows: str, picked: str) -> set[str]:
            found = dax_sql.table_fact(store, physical, f'SELECT {picked} FROM (SELECT {rows}) AS "__m" WHERE {sql}')
            return {str(value) for (value,) in found}

        written = passing(f"{cells} AS {name}", name)
        numbered = passing(f'{cells} AS "__odd", {texts} AS {name}', '"__odd"')

        def among(chosen: set[str]) -> str:
            literal = pq_plan._text_literal(chr(31).join(sorted(chosen)))
            if len(chosen) > _CELL_FILTER_LITERALS:  # list_contains is rows x cells; a set is looked up by hash (OI-202)
                return f"COALESCE({cell} IN (SELECT unnest(string_split({literal}, chr(31)))), FALSE)"
            return f"COALESCE(list_contains(string_split({literal}, chr(31)), {cell}), FALSE)"

        if numbered - written:
            sql = f"{among(numbered - written)} OR ({base.sql})"
        if written - numbered:
            sql = f"({sql}) AND NOT {among(written - numbered)}"
    return RowCondition(table, column, sql)


def _dax_filter(
    table_name: str, actual: str, column_types: dict[str, str], clauses: Sequence[Mapping[str, Any]], logic: str,
    label: str, kind: str, column: str,
) -> list[str] | RouteRefusal:
    if len(clauses) > 1 and logic != "and":
        return _filter_refusal(column, label, "two conditions joined by OR are not available")
    predicates: list[str] = []
    for clause in clauses:
        built = _clause_predicates(table_name, actual, column_types[actual], clause)
        if isinstance(built, RouteRefusal):
            return built
        predicates.extend(built)
    decision = dax_whitelist.classify_filter_context(
        predicates, home_table=table_name, tables={table_name: column_types}, source_kind=kind,
    )
    if not decision.allowed:
        reason = "; ".join(decision.reasons)
        return RouteRefusal(message_for_reason(f"The filter on {column} ({label})", reason), reason, CODE_WHITELIST)
    return predicates


def route_filter_context(
    project: Mapping[str, Any] | RouteSnapshot,
    filters: Sequence[Mapping[str, Any]],
    *,
    candidates: Mapping[str, Any] | None = None,
) -> tuple[str, ...] | RouteRefusal:
    """The predicate strings `plan_*` takes for the app's slicer, page, visual and report filters, or a refusal.

    Each filter is `{"table_id", "column", "clauses": [{"operator", "value" | "values"}], "logic"}` (the saved
    shape). Allowed: a text column "is" / "is any of"; a whole-number column "is", "is any of" and the four
    comparisons, only when no blank cell would be selected; one or two conditions joined by AND. Everything else
    (is not, is none of, contains, begins/ends with, blank checks, relative date or time, Top N, month, OR,
    decimal, date and yes/no columns, another table) is refused with a sentence that names the field and the
    filter type. Every predicate then passes `classify_filter_context`. `project` may be a `RouteSnapshot`.
    """
    project, candidates = _resolve_inputs(project, candidates)
    if not isinstance(project, Mapping):
        raise TypeError("project must be a mapping")
    shape = store_shape(project, candidates)
    if not shape.ok:
        return RouteRefusal(shape.reason, shape.reason, CODE_SHAPE)
    info = _store_info_by_source(project, candidates)
    model_table = next(t for t in _model(project)["tables"] if isinstance(t, Mapping))
    table_name = str(model_table.get("name", ""))
    own_ids = {str(model_table.get(key)) for key in ("id", "source_id") if model_table.get(key)}
    column_types = {str(c): str(t) for c, t in dict(model_table.get("column_types", {})).items()}
    kind = info[str(model_table.get("source_id") or model_table.get("id") or "")][1]
    out: list[str] = []
    for item in filters:
        column = str(item.get("column", ""))
        if str(item.get("table_id", "")) not in own_ids:
            return _filter_refusal(column, "another table", "it belongs to another table, which large tables cannot combine yet")
        actual = next((c for c in column_types if c.casefold() == column.casefold()), None)
        if actual is None:
            return RouteRefusal(
                f"Column '{column}' was not found in table {table_name}.", f"unknown column '{column}'", CODE_FILTER
            )
        clauses = item.get("clauses")
        if not isinstance(clauses, list) or not clauses or not all(isinstance(c, Mapping) for c in clauses):
            return _filter_refusal(column, "filter", "the filter has no condition")
        logic = str(item.get("logic", "and"))
        label = (" or " if logic == "or" else " and ").join(_operator_label(str(c.get("operator", ""))) for c in clauses)
        built = _dax_filter(table_name, actual, column_types, clauses, logic, label, kind, column)
        if isinstance(built, RouteRefusal):
            # UX11.5: a filter only chooses rows, before any measure runs: what DAX cannot say is a row condition
            row = _row_condition(table_name, actual, column_types[actual], clauses, logic)
            if row is None:
                return built
            out.append(row)
            continue
        if column_types[actual] == "whole_number":  # one predicate for each clause
            for index, clause in enumerate(clauses):
                built[index] = _NumberPredicate(built[index])
                built[index].source = (table_name, actual, "whole_number", (clause,), "and")
        out.extend(built)
    return tuple(out)


class TopNPending(str):
    """OI-266: a Top N filter not ranked yet. It stands in a filter context (as text, so keys compare and hash) until the
    route entry point that has the store's reader turns it into a RowCondition, on the store worker."""

    column: str
    order_column: str
    bottom: bool
    count: int
    base: tuple[str, ...]
    counted: bool

    def __new__(cls, column: str, order_column: str, bottom: bool, count: int, base: tuple[str, ...],
                counted: bool = False) -> "TopNPending":
        by = f"count of {order_column!r}" if counted else repr(order_column)  # the text is the cache key
        made = super().__new__(cls, f"top n pending: {column!r} by {by} bottom={bottom} count={count} after {base!r}")
        made.column, made.order_column, made.bottom, made.count, made.base = column, order_column, bottom, count, base
        made.counted = counted
        return made

    def __getnewargs__(self) -> tuple[Any, ...]:
        return (self.column, self.order_column, self.bottom, self.count, self.base, self.counted)


class CellFilterPending(str):
    """OI-202: a date/time or time filter not compiled yet. Like `TopNPending` it stands in a filter context and the store
    worker turns it into a RowCondition. `signature` names everything `keep` depends on (it is the text and cache key)."""

    column: str
    keep: Any
    signature: str

    def __new__(cls, column: str, keep: Any, signature: str) -> "CellFilterPending":
        made = super().__new__(cls, f"cell filter pending: {column!r} {signature}")
        made.column, made.keep, made.signature = column, keep, signature
        return made

    def __getnewargs__(self) -> tuple[Any, ...]:
        return (self.column, self.keep, self.signature)


def route_top_n_check(
    project: Mapping[str, Any] | RouteSnapshot, column: str, order_column: str, *, candidates: Mapping[str, Any] | None = None,
    counted: bool = False,
) -> RouteRefusal | None:
    """OI-266: what can be said about a Top N filter without reading the table (it ranks later, on the store worker):
    both columns exist and the ranking column is a number column. None when nothing is wrong."""
    project, candidates = _resolve_inputs(project, candidates)
    model_table = next(t for t in _model(project)["tables"] if isinstance(t, Mapping))
    types = {str(c): str(t) for c, t in dict(model_table.get("column_types", {})).items()}
    for name in (column, order_column):
        if name not in types:
            return RouteRefusal(
                f"Column '{name}' was not found in table {model_table.get('name', '')}.", f"unknown column '{name}'", CODE_FILTER)
    if not counted and types[order_column] not in ("whole_number", "decimal_number"):
        return _filter_refusal(column, "Top N", f"{order_column} is not a number column, so it cannot be added up to rank")
    return None


_TOP_N_CACHE: dict[tuple[Any, ...], RowCondition] = {}
_TOP_N_CACHE_SIZE = 16
_TOP_N_LOCK = threading.Lock()


def resolve_pending(
    project: Mapping[str, Any], filter_context: tuple[str, ...], *, project_store: Any, reader: Any = None,
    cancel: threading.Event | None = None, deadline: float | None = None, candidates: Mapping[str, Any] | None = None,
    budget_s: float = DEFAULT_BUDGET_S,
) -> tuple[str, ...] | RouteRefusal:
    """The filter context with each `TopNPending` ranked and each `CellFilterPending` compiled (a RowCondition). The
    answer is kept until the store, the table's version or the filter changes, so a page does the work once."""
    numbers = (_NumberPredicate, _NumberRowCondition)
    if not any(isinstance(item, (TopNPending, CellFilterPending, *numbers)) for item in filter_context):
        return filter_context
    model_table = next(t for t in _model(project)["tables"] if isinstance(t, Mapping))
    physical = _store_info_by_source(project, candidates)[
        str(model_table.get("source_id") or model_table.get("id") or "")][0]
    out: list[str] = []
    for item in filter_context:
        if isinstance(item, numbers):
            _table, column = item.source[:2]
            try:
                with project_store.read_lease() if reader is None else contextlib.nullcontext(reader) as leased:
                    grain = dax_sql.number_grain(leased, physical, column)
                    row = None if grain is None else _number_row_condition(leased, physical, item.source, grain)
            except StoreBusyError:
                return RouteRefusal(BUSY_MESSAGE, "store busy", CODE_BUSY)
            except StoreError as exc:
                return RouteRefusal("The large table is closed.", str(exc), CODE_CLOSED)
            except ValueError as exc:
                return RouteRefusal(str(exc), "too many odd number cells", CODE_TOO_MANY)
            out.append(item if row is None else row)
            continue
        if not isinstance(item, (TopNPending, CellFilterPending)):
            out.append(item)
            continue
        try:
            opened = project_store.store.open_id  # OI-266: a copy of the project has the same names and versions
            if reader is not None:
                stamp = (reader.table_version(physical), bool(getattr(reader, "writing", lambda _p: False)(physical)))
            else:
                with project_store.read_lease() as leased:
                    stamp = (leased.table_version(physical), bool(getattr(leased, "writing", lambda _p: False)(physical)))
        except StoreBusyError:
            return RouteRefusal(BUSY_MESSAGE, "store busy", CODE_BUSY)
        except StoreError as exc:
            return RouteRefusal("The large table is closed.", str(exc), CODE_CLOSED)
        key = (opened, physical, stamp, str(item))
        with _TOP_N_LOCK:
            hit = _TOP_N_CACHE.get(key)
        if hit is None:
            if isinstance(item, CellFilterPending):
                try:
                    ranked = route_cell_filter(
                        project, item.column, item.keep, project_store=project_store, candidates=candidates,
                        reader=reader)
                except Exception as exc:  # nothing from the large-table path may escape into a refresh
                    return RouteRefusal(f"The filters could not be read ({type(exc).__name__}).", str(exc), CODE_PLAN)
            else:
                ranked = route_top_n(
                    project, item.column, item.order_column, item.bottom, item.count, project_store=project_store,
                    filter_context=item.base, candidates=candidates, reader=reader, cancel=cancel, deadline=deadline,
                    counted=item.counted, budget_s=budget_s,  # OI-547: the ranking has the time its caller has, not the 0.5 s default
                )
            if isinstance(ranked, RouteRefusal):
                return ranked
            if not stamp[1]:  # a table that is being written is not kept
                with _TOP_N_LOCK:
                    while len(_TOP_N_CACHE) >= _TOP_N_CACHE_SIZE:
                        _TOP_N_CACHE.pop(next(iter(_TOP_N_CACHE)))
                    _TOP_N_CACHE[key] = ranked
            hit = ranked
        out.append(hit)
    return tuple(out)


def _with_column_type(project: Mapping[str, Any], column: str, column_type: str) -> dict[str, Any]:
    """A copy of the project in which one column of the model table has another type (for one grouped query)."""
    copy = dict(project)
    model = dict(copy["model"])
    tables = [dict(t) if isinstance(t, Mapping) else t for t in model["tables"]]
    first = next(t for t in tables if isinstance(t, dict))
    first["column_types"] = {**dict(first.get("column_types", {})), column: column_type}
    model["tables"] = tables
    copy["model"] = model
    return copy


_STRIPPED = "".join(f"\\x{{{code:x}}}" for code in range(0x3001) if chr(code).isspace())  # what str.strip() removes


def _top_n_cut(
    reader: Any, physical: str, column: str, order_type: str, bottom: bool, count: int
) -> Callable[[Any, Any], Any] | None:
    """OI-266: the change of the ranking query that lets the store drop groups that cannot be in the Top N.

    The store does not rank: it keeps every group at least as good as the N-th best (ties included), and Python ranks
    those as before. None (every group is read) unless the sums are exact (a whole or a decimal number) and each cell is
    its own label: no outer white space. Blank and "Unknown" cells share one label, so they are always kept and do not
    set the cut. OI-547: a decimal sum too long for the 28-digit rule is always kept too, so it is refused as before.
    """
    if order_type not in ("whole_number", "decimal_number") or count < 1:
        return None
    cell = f"CAST({pq_plan.quote_identifier(column)} AS VARCHAR)"
    spaced = dax_sql.table_fact(
        reader, physical,
        f"SELECT 1 FROM {pq_plan.quote_identifier(physical)} "
        f"WHERE regexp_matches({cell}, '^[{_STRIPPED}]|[{_STRIPPED}]$') LIMIT 1")
    if spaced:
        return None

    def shape(plan: Any, _reader: Any) -> Any:
        if not isinstance(plan, dax_sql.GroupByPlan):
            return plan
        if plan.kind == "whole_sum":
            names, huge = "k, x", "FALSE"
        elif plan.kind == "decimal_sum" and plan.raw_scale < 28:  # (key, sum, count, sum of sizes)
            names, huge = "k, x, n, a", f"COALESCE(a >= CAST('1{'0' * (28 - plan.raw_scale)}' AS DOUBLE), FALSE)"
        else:
            return plan
        return dataclasses.replace(plan, sql=(
            f"WITH q AS (SELECT {names}, row_number() OVER () AS o FROM ({plan.sql}) AS s({names})), "
            "r AS (SELECT *, COALESCE(json_extract_string(k, '$.c0'), '') IN ('', 'Unknown') AS blank, "
            f"{huge} AS huge FROM q), "
            f"cut AS (SELECT x FROM r WHERE NOT blank AND NOT huge AND x IS NOT NULL ORDER BY x {'ASC' if bottom else 'DESC'} "
            f"LIMIT 1 OFFSET {int(count) - 1}) "
            f"SELECT {names} FROM r WHERE blank OR huge OR (x IS NOT NULL AND (NOT EXISTS (SELECT 1 FROM cut) "
            f"OR x {'<=' if bottom else '>='} (SELECT x FROM cut))) ORDER BY o"
        ))

    return shape


def route_top_n(
    project: Mapping[str, Any] | RouteSnapshot, column: str, order_column: str, bottom: bool, count: int, *,
    project_store: Any, filter_context: tuple[str, ...] = (), candidates: Mapping[str, Any] | None = None,
    reader: Any = None, cancel: threading.Event | None = None, deadline: float | None = None,
    budget_s: float = DEFAULT_BUDGET_S, counted: bool = False,
) -> RowCondition | RouteRefusal:
    """OI-202: a Top N filter as a row condition. The store adds up `order_column` for each cell of `column` (after the
    other filters); the labels are then merged and ranked as the in-memory filter does (blank cells are "Unknown",
    outer spaces do not count, a label with no number is not ranked, ties go by name)."""
    project, candidates = _resolve_inputs(project, candidates)
    model_table = next(t for t in _model(project)["tables"] if isinstance(t, Mapping))
    table = str(model_table.get("name", ""))
    types = dict(model_table.get("column_types", {}))
    if str(types.get(column)) in ("datetime", "time"):
        # OI-262: the planner cannot group by these types; their stored cells are text, ranked as the cell texts
        project = _with_column_type(project, column, "text")
    try:
        with project_store.read_lease() if reader is None else contextlib.nullcontext(reader) as leased:
            physical = _store_info_by_source(project, candidates)[
                str(model_table.get("source_id") or model_table.get("id") or "")][0]
            cut = None if counted else _top_n_cut(leased, physical, column, str(types.get(order_column)), bottom, count)
    except (StoreBusyError, StoreError):
        cut = None  # route_rows meets the same fault and says it
    answer = route_rows(
        project, ((table, column, "raw"),), (("total", f"{'COUNTA' if counted else 'SUM'}({_dax_column(table, order_column)})"),),
        project_store=project_store, filter_context=filter_context, candidates=candidates, limit=sys.maxsize,
        reader=reader, cancel=cancel, deadline=deadline, shape_plan=cut, budget_s=budget_s,
        nonblank=("total",) if counted else (),  # a cell of spaces is not counted, as on the chart
    )
    if isinstance(answer, RouteRefusal):
        return answer
    totals: dict[str, Decimal] = {}
    spellings: dict[str, list[str]] = {}
    for labels, cells in answer.rows:
        raw = "" if labels[0] is None else str(labels[0])
        label = raw.strip() or "Unknown"
        spellings.setdefault(label, []).append(raw)
        if cells["total"] is not None:
            totals[label] = totals.get(label, Decimal(0)) + Decimal(str(cells["total"]))
    ranked = sorted(totals, key=lambda name: (totals[name] if bottom else -totals[name], name.casefold(), name))
    literals = [pq_plan._text_literal(raw) for name in ranked[:count] for raw in spellings[name]]
    if any(literal is None for literal in literals):
        return _filter_refusal(column, "Top N", "one of its values cannot be named")
    stored = pq_plan.quote_identifier(column)
    if str(types.get(column)) in ("whole_number", "decimal_number"):
        # UX30: the groups above are numbers (number_rule), so a row is matched by its number's text, not its spelling
        try:
            with project_store.read_lease() if reader is None else contextlib.nullcontext(reader) as leased:
                grain = dax_sql.number_grain(leased, physical, column)
        except (StoreBusyError, StoreError):
            return RouteRefusal(BUSY_MESSAGE, "store busy", CODE_BUSY)
        except ValueError as exc:
            return RouteRefusal(str(exc), "too many odd number cells", CODE_TOO_MANY)
        if isinstance(grain, dax_sql.NumberGrain):
            stored = dax_sql._number_text_sql(stored, grain.odd)
    cell = f"COALESCE(CAST({stored} AS VARCHAR), '')"
    return RowCondition(table, column, f"{cell} IN ({', '.join(literals)})" if literals else "FALSE")


_CELL_FILTER_LITERALS = 1_000  # more cells than this are sent as one text (OI-202)
_CELL_SEPARATOR = "\x1f"


def route_column_cells(
    project: Mapping[str, Any] | RouteSnapshot, column: str, *, project_store: Any,
    candidates: Mapping[str, Any] | None = None, reader: Any = None,
) -> list[str] | RouteRefusal:
    """Each different cell of one column once, as text (a blank cell is the empty text)."""
    project, candidates = _resolve_inputs(project, candidates)
    model_table = next(t for t in _model(project)["tables"] if isinstance(t, Mapping))
    physical = _store_info_by_source(project, candidates)[
        str(model_table.get("source_id") or model_table.get("id") or "")][0]
    cell = f"COALESCE(CAST({pq_plan.quote_identifier(column)} AS VARCHAR), '')"
    sql = f"SELECT DISTINCT {cell} FROM {pq_plan.quote_identifier(physical)}"
    try:
        if reader is not None:
            found = dax_sql.table_fact(reader, physical, sql)
        else:
            with project_store.read_lease() as leased:
                found = dax_sql.table_fact(leased, physical, sql)
    except StoreBusyError:
        return RouteRefusal(BUSY_MESSAGE, "store busy", CODE_BUSY)
    except StoreError as exc:
        return RouteRefusal("The large table could not be read.", str(exc), CODE_PLAN)
    return [str(text) for (text,) in found]


def route_cell_filter(
    project: Mapping[str, Any] | RouteSnapshot, column: str, keep: Any, *, project_store: Any,
    candidates: Mapping[str, Any] | None = None, reader: Any = None,
) -> RowCondition | RouteRefusal:
    """OI-202: a filter on a date/time or time column as a row condition: `keep` (the in-memory rule) is asked once for
    each different cell of the column, and the shorter of the kept and the dropped cells is named."""
    project, candidates = _resolve_inputs(project, candidates)
    model_table = next(t for t in _model(project)["tables"] if isinstance(t, Mapping))
    physical = _store_info_by_source(project, candidates)[
        str(model_table.get("source_id") or model_table.get("id") or "")][0]
    found = route_column_cells(
        project, column, project_store=project_store, candidates=candidates, reader=reader)
    if isinstance(found, RouteRefusal):
        return found
    cell = f"COALESCE(CAST({pq_plan.quote_identifier(column)} AS VARCHAR), '')"
    kept: list[str] = []
    dropped: list[str] = []
    for text in found:
        (kept if keep(text) else dropped).append(text)
    negate = len(dropped) < len(kept)
    named = dropped if negate else kept
    if not named:
        sql = "TRUE" if negate else "FALSE"
    else:
        word = "NOT IN" if negate else "IN"
        if len(named) > _CELL_FILTER_LITERALS:
            # OI-202: no list of 100,000 literals: the cells are ONE text, split by the store when it runs the query
            joined = pq_plan._text_literal(_CELL_SEPARATOR.join(named))
            if joined is None or any(_CELL_SEPARATOR in text for text in named):
                return _filter_refusal(column, "filter", "one of its values cannot be named")
            sql = f"{cell} {word} (SELECT unnest(string_split({joined}, chr({ord(_CELL_SEPARATOR)}))))"
        else:
            literals = [pq_plan._text_literal(text) for text in named]
            if any(literal is None for literal in literals):
                return _filter_refusal(column, "filter", "one of its values cannot be named")
            sql = f"{cell} {word} ({', '.join(literals)})"
    return RowCondition(str(model_table.get("name", "")), column, sql)


def route_distinct_values(
    project: Mapping[str, Any] | RouteSnapshot,
    table: str,
    column: str,
    *,
    project_store: Any,
    search: str = "",
    limit: int = DISTINCT_LIMIT,
    filter_context: tuple[str, ...] = (),
    budget_s: float = DEFAULT_BUDGET_S,
    deadline: float | None = None,
    candidates: Mapping[str, Any] | None = None,
    reader: Any = None,
    cancel: threading.Event | None = None,
) -> list[str] | RouteRefusal:
    """The different values of a text, date or yes/no column, each once with its first spelling, in first-seen order.

    This is the group list of `COUNTROWS(table)` grouped by the column, so the text fold, the blank key (the empty
    text, listed where it first appears) and the date text are exactly those of a visual axis, and a filter
    context keeps only the values that still have rows. `search` is matched in Python (case-insensitive, part of the
    text); it never reaches the SQL. More than `limit` matching values is refused.
    `reader` and `cancel` are those of `route_measure`; `project` may be a `RouteSnapshot`.
    """
    project, candidates = _resolve_inputs(project, candidates)
    if not isinstance(search, str) or not isinstance(table, str) or not isinstance(column, str):
        raise TypeError("table, column and search must be text")
    model_table = next(t for t in _model(project)["tables"] if isinstance(t, Mapping))
    column_types = {str(c).casefold(): str(t) for c, t in dict(model_table.get("column_types", {})).items()}
    column_type = column_types.get(column.casefold(), "text")
    own_type = column_type
    if column_type in ("datetime", "time"):  # OI-320: as route_top_n (OI-262), the stored cells are text and are listed as such
        project, column_type = _with_column_type(project, column, "text"), "text"
        limit = sys.maxsize  # a time column easily has more values than the list shows; the caller sorts and cuts, as memory does
    elif column_type == "any":  # OI-421: an untyped column without one value is listed as text (empty text), as in memory
        try:
            with project_store.read_lease() if reader is None else contextlib.nullcontext(reader) as leased:
                physical = _store_info_by_source(project, candidates)[
                    str(model_table.get("source_id") or model_table.get("id") or "")][0]
                if _all_blank(leased, physical, column, "any"):
                    project, column_type = _with_column_type(project, column, "text"), "text"
        except (StoreBusyError, StoreError):
            return RouteRefusal(BUSY_MESSAGE, "store busy", CODE_BUSY)
    if column_type in ("whole_number", "decimal_number"):  # UX12.4: the values of a number column, as their cells spell them
        answer = route_rows(
            project, ((table, column, "raw"),), (("rows", f"COUNTROWS({_dax_name(table)})"),), project_store=project_store,
            filter_context=filter_context, budget_s=budget_s, deadline=deadline, candidates=candidates, limit=MAX_GROUPS,
            reader=reader, cancel=cancel,
        )
        if isinstance(answer, RouteRefusal):
            return answer
        found = [("" if labels[0] is None else str(labels[0]), cells) for labels, cells in answer.rows]
    else:
        answer = route_grouped(
            project, f"COUNTROWS({_dax_name(table)})", (table, column), project_store=project_store,
            filter_context=filter_context, budget_s=budget_s, deadline=deadline, candidates=candidates, max_groups=None,
            reader=reader, cancel=cancel,
        )
        found = None if isinstance(answer, RouteRefusal) else answer.rows
    if isinstance(answer, RouteRefusal):
        if answer.message == GROUP_TYPE_MESSAGE:
            return RouteRefusal(
                "Large tables can only list the values of text, date or yes/no columns for now.", answer.reason, CODE_PLAN
            )
        return answer
    labels = [label_for_key(key, column_type) for key, _ in found]
    if column_type == "boolean":  # OI-264: the cell's own spelling (true, TRUE), as in memory
        try:
            with project_store.read_lease() as leased:
                physical = _store_info_by_source(project, candidates)[
                    str(model_table.get("source_id") or model_table.get("id") or "")][0]
                book = dict(dax_sql.table_fact(leased, physical, dax_sql.boolean_dictionary_sql(physical, column)))
        except (StoreBusyError, StoreError):
            book = {}
        labels = [book.get(key, label) for (key, _), label in zip(found, labels)]
    if "" in labels and own_type not in ("text", "any"):
        try:
            with project_store.read_lease() as leased:
                physical = _store_info_by_source(project, candidates)[
                    str(model_table.get("source_id") or model_table.get("id") or "")][0]
                if _all_blank(leased, physical, column, own_type):
                    labels = [None if label == "" else label for label in labels]
        except (StoreBusyError, StoreError):
            return RouteRefusal(BUSY_MESSAGE, "store busy", CODE_BUSY)
    needle = search.strip().casefold()
    if needle:
        labels = [label for label in labels if needle in str(label or "").casefold()]
    if len(labels) > limit:
        return RouteRefusal(
            f"{column} has more than {limit:,} different values; choose a column with fewer values.",
            f"{len(labels)} values", CODE_TOO_MANY,
        )
    return labels


def _casefold_sql(value: str, characters: set[str]) -> str:
    """OI-360: SQL that gives Python's `str.casefold()` of `value`, whose non-ASCII characters are `characters`.

    DuckDB `lower()` differs from casefold (the sharp s, the final sigma, ligatures), so every letter is mapped
    one by one as Python maps it; byte order of the result is then Python's order.
    """
    single = {c: c.casefold() for c in sorted(characters | set("ABCDEFGHIJKLMNOPQRSTUVWXYZ")) if c.casefold() != c}
    one = {c: f for c, f in single.items() if len(f) == 1}
    sql = f"translate({value}, {_sql_text(''.join(one))}, {_sql_text(''.join(one.values()))})"
    for letter, folded in single.items():
        if len(folded) > 1:
            sql = f"replace({sql}, {_sql_text(letter)}, {_sql_text(folded)})"
    return sql


def _sql_text(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def route_first_values(
    project: Mapping[str, Any] | RouteSnapshot, table: str, column: str, *, project_store: Any, needle: str, cap: int,
    blank_label: str, budget_s: float = GUI_LIST_BUDGET_S, candidates: Mapping[str, Any] | None = None,
) -> list[str] | RouteRefusal | None:
    """OI-360: of a column with more than `DISTINCT_LIMIT` values, the first `cap` (those whose casefolded label holds
    `needle`) in the order of the Page filters pane: the groups and spellings of `route_distinct_values`, sorted and cut
    in SQL. None when the column has no more values than that (read the usual way) or is not a CSV store column.
    A blank value is sorted as `blank_label` and returned as the empty text.
    """
    project, candidates = _resolve_inputs(project, candidates)
    model_table = next(t for t in _model(project)["tables"] if isinstance(t, Mapping))
    column_types = {str(c).casefold(): str(t) for c, t in dict(model_table.get("column_types", {})).items()}
    column_type = column_types.get(column.casefold(), "text")
    if not store_shape(project, candidates).ok:
        return None
    cell = dax_sql.quote_identifier(column)
    order = dax_sql.STORE_ORDER_COLUMN
    try:
        physical, kind = _store_info_by_source(project, candidates)[
            str(model_table.get("source_id") or model_table.get("id") or "")]
        if kind != "csv" or column_type == "boolean":  # a yes/no column has three values at most
            return None
        source = dax_sql.quote_identifier(physical)
        if column_type in ("whole_number", "decimal_number"):  # a number column lists its cells as they are spelled
            key = group = f"COALESCE({cell}, '')"
        elif column_type == "date":
            group = f"TRY_CAST(NULLIF({cell}, '') AS DATE)"
            key = f"COALESCE(strftime({group}, '%Y-%m-%d'), '')"
        else:  # text, and date/time or time cells, which are stored and listed as text
            key, group = f"COALESCE({dax_sql.first_spelling_expr_sql(cell, order)}, '')", dax_sql.fold_sql(cell)
        with project_store.read_lease() as leased:
            budget = _Budget(leased.interrupt, budget_s)
            budget.start()
            try:
                kinds = leased.execute(f"SELECT typeof({cell}) FROM {source} LIMIT 1")
                if kinds and kinds[0][0] != "VARCHAR":
                    return None
                values = f"WITH v AS (SELECT {key} AS k FROM {source} GROUP BY {group}) "
                size, found = leased.execute(  # a reader runs single SELECTs only, so the grouping is read twice
                    values + "SELECT count(*), flatten(list(regexp_extract_all(k, '[^\\x00-\\x7F]'))) FROM v")[0]
                if size <= DISTINCT_LIMIT:
                    return None
                folded = _casefold_sql("shown", set(found or ()))
                rows = leased.execute(
                    values + f", l AS (SELECT k, CASE WHEN k = '' THEN {_sql_text(blank_label)} ELSE k END AS shown "
                    f"FROM v), f AS (SELECT k, shown, {folded} AS folded FROM l) "
                    f"SELECT k FROM f WHERE contains(folded, ?) ORDER BY folded, shown LIMIT {int(cap)}", [needle])
            finally:
                budget.cancel()
    except (StoreBusyError, StoreError):
        return RouteRefusal(BUSY_MESSAGE, "store busy", CODE_BUSY)
    except Exception:  # out of time (interrupted) or a read that SQL cannot do
        logger.debug("The first values of a column could not be read", exc_info=True)
        return RouteRefusal(
            f"{column} has too many different values to list in time; choose a column with fewer values.",
            "list budget", CODE_TOO_MANY)
    return [str(row[0]) for row in rows]


def refresh_deadline(seconds: float = DEFAULT_REFRESH_BUDGET_S) -> float:
    """The shared absolute deadline (time.monotonic) of one card refresh, or of the visuals of one page (2 s)."""
    return time.monotonic() + seconds


def _referenced_measure_names(node: Any, found: set[str]) -> None:
    if isinstance(node, tuple):
        if len(node) == 3 and node[0] == "reference" and node[1] == "":
            found.add(str(node[2]).casefold())
        for part in node:
            _referenced_measure_names(part, found)
    elif isinstance(node, (list, frozenset)):
        for part in node:
            _referenced_measure_names(part, found)


def measures_depending_on(measures: Mapping[str, str], names: set[str]) -> list[str]:
    """Names of the measures that use any of `names` (directly or through other measures), by their text.

    A measure whose text cannot be parsed is left out (the save path reports that error itself).
    """
    wanted = {n.casefold() for n in names}
    uses: dict[str, set[str]] = {}
    for name, expression in measures.items():
        found: set[str] = set()
        try:
            _referenced_measure_names(parse_expression(expression), found)
        except MeasureError:
            continue
        uses[name] = found
    out: list[str] = []
    changed = True
    while changed:
        changed = False
        for name, found in uses.items():
            if name not in out and name.casefold() not in wanted and found & wanted:
                out.append(name)
                wanted.add(name.casefold())
                changed = True
    return out


def _timeout(name: str, budget_s: float) -> RouteRefusal:
    return RouteRefusal(
        f"{name} took longer than {budget_s:g} seconds on this large table and was stopped.",
        f"interrupted after {budget_s:g} s",
        CODE_TIMEOUT,
    )
