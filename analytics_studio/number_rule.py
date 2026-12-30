"""UX30: THE NUMBER RULE. In a visual, slicer, filter list, pick, group or distinct count a cell of a whole or decimal
number column is its NUMBER, never its spelling, on a small and on a large table alike. Nothing else may group, label,
compare or pick a number."""
from __future__ import annotations

import re
from decimal import Context, Decimal
from typing import Any, Iterable

from .power_query_values import cell_to_text
from .transformations import _new_step_text

# digits (with thousands commas or not), one point, an exponent; "(3)", "5%" and "abc" are no number
_NUMBER_TEXT = re.compile(r"[+-]?(?:(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?\Z")
_EXACT = Context(prec=1000)
_MAX_EXPONENT = 400  # beyond the double range: left as its own text


def number_of(cell: Any) -> Decimal | None:
    """The number of a cell, or None when it is none."""
    if isinstance(cell, str):
        text = cell.strip()
        if not _NUMBER_TEXT.match(text):
            return None
        number = Decimal(text.replace(",", ""))
    elif isinstance(cell, Decimal):
        number = cell
    elif isinstance(cell, (int, float)) and not isinstance(cell, bool):
        number = Decimal(repr(cell))
    else:
        return None
    if not number.is_finite() or (number and abs(number.adjusted()) > _MAX_EXPONENT):
        return None
    return number


def number_text(number: Decimal) -> str:
    """The one text of a number: "0" for every zero (saved answer d0095); up to 15 significant digits the text a Change
    Type step writes (1000, 2.5, 1E-07, 1E+30); more digits, its own digits without closing zeros."""
    if not number:
        return "0"
    exact = number.normalize(_EXACT)
    if len(exact.as_tuple().digits) <= 15:
        return _new_step_text(exact)
    return format(exact, "f")


def needs_rule(cells: Iterable[Any]) -> bool:
    """Whether a number column (the WHOLE column) holds one number written in two ways, exponent text, a thousands
    comma, a space outside ASCII at an end or a zero with a minus. Only then are its items labelled with the text of their number."""
    written: dict[Decimal, str] = {}
    seen: set[str] = set()
    for cell in cells:
        if type(cell) is str:
            if cell in seen:
                continue
            seen.add(cell)
            text = cell
        else:
            text = cell_to_text(cell)
        number = number_of(cell)
        if number is None:
            continue
        if "e" in text or "E" in text or "," in text or (not number and text.lstrip().startswith("-")) \
                or (not text.isascii() and text != text.strip()):
            return True
        if written.setdefault(number, text) != text:
            return True
    return False


class _ShownDecimal(Decimal):
    """A Decimal cell of a column that needs the rule: still a Decimal, written as `number_text` writes its number."""

    def __str__(self) -> str:
        return number_text(Decimal(self))


def labelled_rows(rows: list[dict[str, Any]], columns: Iterable[str]) -> list[dict[str, Any]]:
    """The rows with every number cell of `columns` written as the text of its number: a text cell stays text, a
    number cell stays a number. Cells that are no number are kept."""
    out = [dict(row) for row in rows]
    for column in columns:
        texts: dict[str, str] = {}
        for row in out:
            cell = row.get(column)
            if type(cell) is str:
                text = texts.get(cell)
                if text is None:
                    number = number_of(cell)
                    text = texts[cell] = cell if number is None else number_text(number)
                row[column] = text
            else:
                number = number_of(cell)
                if number is not None and not isinstance(cell, int):
                    row[column] = _ShownDecimal(number_text(number))
    return out


def same_number(first: Any, second: Any) -> bool:
    """Whether two cells or labels are one item of a number column: the same text, or the same number."""
    if first == second:
        return True
    number = number_of(first)
    return number is not None and number == number_of(second)
