"""UX25.A1 OI-608: on a typed column the Remove Duplicates key is the VALUE, not the cell text.

The expected rows are plain Python on the synthetic cells: Decimal / int / str.lower / datetime.fromisoformat."""
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

import pytest

from test_ux25_a1_typed_cells import run, table


def python_value(kind, cell):
    """The value of a cell of ``kind``; a cell the type cannot read is its own text."""
    if cell is None or cell.strip() in ("", "null"):
        return None
    try:
        if kind == "boolean":
            return {"true": True, "false": False}[cell.strip().lower()]
        if kind == "whole_number":
            return int(cell.strip().replace(",", ""))
        if kind == "decimal_number":
            return Decimal(cell.strip().replace(",", ""))
        if kind == "date":
            return date.fromisoformat(cell.strip())
        if kind == "datetime":
            return datetime.fromisoformat(cell.strip())
    except (ValueError, KeyError, ArithmeticError):
        pass
    return ("text", cell)


CASES = [
    ("decimal_number", ["1.50", "1.5", "+1.500", " 1.5 ", "-0.0", "0", "1,000.0", "1000", "-1.5", "abc", "abc", "ABC",
                        "", None, "null", "9007199254740993.0", "9007199254740992"]),
    ("whole_number", ["9007199254740993", "9007199254740992", "007", "7", "+7", "1,000", "1000", "-0", "0", "1.0", "1",
                      "", "  "]),
    ("boolean", ["true", "TRUE", " True ", "false", "False", "yes", "Yes", "", None]),
    ("date", ["2024-01-05", " 2024-01-05 ", "2024-01-06", "soon", "Soon", "", None]),
    ("datetime", ["2024-01-05 13:45:30", "2024-01-05T13:45:30", "2024-01-05 13:45:30.000", "2024-01-05 13:45",
                  "2024-01-05 13:45:00", "2024-01-05", "2024-01-05 00:00:00", "2024-01-05 13:45:30.000001", "later", ""]),
    ("text", ["1.50", "1.5", "true", "TRUE", "", None]),
]


@pytest.mark.parametrize("kind,cells", CASES, ids=[kind for kind, _ in CASES])
def test_the_duplicate_key_is_the_value_and_the_kept_row_keeps_its_text(kind, cells):
    db = table(["id", "v"], [[str(n), c] for n, c in enumerate(cells)])
    seen, want = [], []
    for n, cell in enumerate(cells):
        value = cell if kind == "text" else python_value(kind, cell)
        if value not in seen:
            seen.append(value)
            want.append([str(n), None if kind != "text" and value is None else cell])
    step = {"op": "remove_duplicates", "columns": ["v"]}
    got = run(db, ["id", "v"], step, {"v": kind})
    # "id" is text, so it names the row that was kept
    assert got == want
