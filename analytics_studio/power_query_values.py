"""Cell values shared by the bounded Power Query import and transform pipeline."""

from __future__ import annotations

import string
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Any


MAX_SOURCE_LINEAGE_ROWS = 128
# OI-051: the NaN cell of Square Root on a negative number (measured). One object, so two equal results compare equal.
NAN_CELL = Decimal("NaN")
# UX18.2 OI-333: the Infinity cells the Scientific commands give (measured, tests/pq_math1_answers.json). One object each.
INF_CELL = Decimal("Infinity")
NEG_INF_CELL = Decimal("-Infinity")
NONFINITE_CELLS = (NAN_CELL, INF_CELL, NEG_INF_CELL)


def is_nonfinite_cell(value: Any) -> bool:
    return value is NAN_CELL or value is INF_CELL or value is NEG_INF_CELL


@dataclass(frozen=True)
class PowerQueryCellError:
    """A cell-level M error, including the step-input row that produced it."""

    reason: str
    message: str
    value: Any = None
    target_type: str | None = None
    culture: str | None = None
    row: int | None = None
    source_rows: tuple[tuple[str, int], ...] = ()
    source_rows_truncated: bool = False

    def __str__(self) -> str:
        return f"Error: {self.message}"


def is_cell_error(value: Any) -> bool:
    return isinstance(value, PowerQueryCellError)


# UX6.3: nested cells of a JSON / XML source (Power Query: Record, List, Table; from docs, not measured). The three kinds
# are subclasses of the plain Python containers so a cell stays readable by plain code; the class says which M kind it is.
MAX_NESTED_DEPTH = 64


class NestedRecord(dict):
    """An M Record cell: field name -> scalar or nested value."""


class NestedList(list):
    """An M List cell: scalars or nested values."""


class NestedTable(list):
    """An M Table cell: a list of NestedRecord rows."""


NESTED_LABELS = {NestedRecord: "Record", NestedList: "List", NestedTable: "Table"}


def is_nested_cell(value: Any) -> bool:
    return isinstance(value, (NestedRecord, NestedList, NestedTable))


def nested_kind(value: Any) -> str | None:
    """"Record", "List" or "Table" for a nested cell, else None."""
    if isinstance(value, NestedRecord):
        return "Record"
    if isinstance(value, NestedTable):
        return "Table"
    if isinstance(value, NestedList):
        return "List"
    return None


def nested_cell_text(value: Any) -> str:
    """The text of a nested cell in the editor grid: the kind word (Power Query shows Record / List / Table)."""
    return nested_kind(value) or ""


def nested_model_text(value: Any) -> str:
    """The text a nested cell takes when the table is loaded into the model: [Record] / [List] / [Table]."""
    return f"[{nested_kind(value)}]"


def to_nested(value: Any, depth: int = 0) -> Any:
    """Convert a decoded JSON value: dict -> NestedRecord, list -> NestedList, scalars unchanged."""
    if depth > MAX_NESTED_DEPTH:
        raise ValueError("The nested values go deeper than the supported depth.")
    if isinstance(value, dict) and not isinstance(value, NestedRecord):
        return NestedRecord((key, to_nested(item, depth + 1)) for key, item in value.items())
    if isinstance(value, list) and not isinstance(value, (NestedList, NestedTable)):
        return NestedList(to_nested(item, depth + 1) for item in value)
    return value


def _is_scalar_cell_value(value: Any) -> bool:
    if value is None or isinstance(value, (str, bool, int, date, datetime, time, timedelta)):
        return True
    if isinstance(value, Decimal):
        return value.is_finite()
    if isinstance(value, float):
        return value == value and value not in {float("inf"), float("-inf")}
    return False


def _is_supported_nested(value: Any, depth: int = 0) -> bool:
    if depth > MAX_NESTED_DEPTH:
        return False
    if isinstance(value, NestedRecord):
        return all(isinstance(key, str) and _is_supported_nested(item, depth + 1) for key, item in value.items())
    if isinstance(value, NestedTable):
        return all(isinstance(row, NestedRecord) and _is_supported_nested(row, depth + 1) for row in value)
    if isinstance(value, NestedList):
        return all(_is_supported_nested(item, depth + 1) for item in value)
    return _is_scalar_cell_value(value)


def duration_cell_text(value: timedelta) -> str:
    """UX8.3 B: a duration cell as M writes it, ``[-][d.]hh:mm:ss[.fffffff]`` (the engine's own text: m_engine/canonical.py duration_text)."""
    from analytics_studio.m_engine.canonical import duration_text

    return duration_text(((value.days * 86400 + value.seconds) * 1_000_000 + value.microseconds) * 10)


def cell_to_text(value: Any, *, null_text: str = "") -> str:
    """Render a supported scalar at a text boundary without erasing its source value."""
    if value is None:
        return null_text
    if isinstance(value, PowerQueryCellError):
        return str(value)
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, (date, datetime, time)):
        return value.isoformat()
    if isinstance(value, timedelta):  # UX8.3 B: a duration cell, in the M text form (Text.From(#duration(...)))
        return duration_cell_text(value)
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (str, int, float)):
        return str(value)
    if is_nested_cell(value):
        return nested_model_text(value)
    raise TypeError(f"Unsupported table cell value: {type(value).__name__}.")


def is_supported_cell_value(value: Any) -> bool:
    """Return whether a cell uses the JSON-like scalar, temporal, or error contract."""
    if is_nested_cell(value):
        return _is_supported_nested(value)
    if value is None or isinstance(value, (str, bool, int, date, datetime, time, timedelta)):
        return True
    if isinstance(value, Decimal):
        return value.is_finite() or is_nonfinite_cell(value)
    if isinstance(value, float):
        return value == value and value not in {float("inf"), float("-inf")}
    if isinstance(value, PowerQueryCellError):
        return (
            isinstance(value.reason, str)
            and bool(value.reason)
            and isinstance(value.message, str)
            and bool(value.message)
            and (value.row is None or isinstance(value.row, int) and value.row >= 1)
            and (value.culture is None or isinstance(value.culture, str))
            and (value.target_type is None or isinstance(value.target_type, str))
            and isinstance(value.source_rows, tuple)
            and len(value.source_rows) <= MAX_SOURCE_LINEAGE_ROWS
            and all(
                isinstance(origin, tuple)
                and len(origin) == 2
                and isinstance(origin[0], str)
                and bool(origin[0])
                and isinstance(origin[1], int)
                and not isinstance(origin[1], bool)
                and origin[1] >= 1
                for origin in value.source_rows
            )
            and isinstance(value.source_rows_truncated, bool)
            and (
                value.value is None
                or isinstance(value.value, (str, bool, int, float, Decimal, date, datetime, time, timedelta))
            )
        )
    return False


def cell_key(value: Any) -> tuple[Any, ...]:
    """Build a hashable key that keeps M scalar type, Null, empty text, and errors distinct."""
    if isinstance(value, PowerQueryCellError):
        return (
            "error", value.reason, value.message, cell_to_text(value.value),
            value.target_type, value.culture, value.row,
            value.source_rows, value.source_rows_truncated,
        )
    if is_nested_cell(value):
        return ("nested", nested_kind(value), repr(value))
    if isinstance(value, bool):
        return ("boolean", value)
    if value is NAN_CELL:
        return ("nan",)
    if isinstance(value, (int, float, Decimal)):
        return ("number", Decimal(str(value)))
    if value is None:
        return ("null",)
    if isinstance(value, datetime):
        return ("datetime", value.isoformat())
    if isinstance(value, date):
        return ("date", value.isoformat())
    if isinstance(value, time):
        return ("time", value.isoformat())
    if isinstance(value, timedelta):
        return ("duration", value)
    return ("text", value)


# Power BI's VertiPaq store (verified on 2.157.879.0) drops trailing characters U+0000-U+0020 from
# text it loads, compares and groups text case-insensitively for ASCII letters only, and keeps the
# first-seen spelling of every group. Calculated tables keep trailing spaces; Power Query keeps all of it.
_MODEL_TEXT_TRAILING = "".join(chr(code) for code in range(0x21))
_ASCII_FOLD = str.maketrans(string.ascii_uppercase, string.ascii_lowercase)


def ascii_fold(text: str) -> str:
    """The key under which the model treats two text values as the same value."""
    return text.translate(_ASCII_FOLD)


def model_text_normalizer() -> Any:
    """Return a per-column function mapping loaded text to its model spelling.

    Each call to the returned function trims trailing control characters and spaces and then
    returns the first spelling seen for that ASCII-case-insensitive value, so call it in row order.
    """
    spellings: dict[str, str] = {}

    def normalize(value: Any) -> Any:
        if not isinstance(value, str):
            return value
        trimmed = value.rstrip(_MODEL_TEXT_TRAILING)
        return spellings.setdefault(ascii_fold(trimmed), trimmed)

    return normalize


def value_in_words(value: Any) -> str:
    """A cell value as an error message writes it: words, never a Python repr such as ``Decimal('NaN')``."""
    if isinstance(value, Decimal):
        return "NaN (not a number)" if value.is_nan() else str(value)
    if isinstance(value, (date, time)):
        return value.isoformat()
    return repr(value)
