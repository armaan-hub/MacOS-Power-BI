"""UX27.B3 OI-688: a custom column gives the M engine only the columns its formula reads."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

import pytest

from analytics_studio import m_custom_column, transformations
from analytics_studio.file_import import parse_file
from analytics_studio.power_query_values import PowerQueryCellError

ROWS = 2000
TYPES = {"t": "text", "n": "whole_number", "d": "decimal_number", "dt": "date"}


def _cells(i):
    cells = [f" G{i % 12} ", str(i % 7), f"{i % 11}.{i % 89:02d}",
             (dt.date(2025, 1, 1) + dt.timedelta(days=i % 800)).isoformat()]
    if i % 100 < 4:
        cells[i % 100] = ""
    if i % 251 == 7:
        cells[2] = "abc"  # mixed text in a decimal column the formulas do not read
    return cells


def _candidate(tmp_path):
    path = tmp_path / "rows.csv"
    path.write_text("t,n,d,dt\n" + "".join(",".join(_cells(i)) + "\n" for i in range(ROWS)))
    return parse_file(path, {"power_bi_cells": True, "power_bi_dates": True, "power_bi_typed": True})


ERROR = PowerQueryCellError(reason="Expression.Error", message="boom")


def _add(candidate, expression, output_type="text"):
    step = {"op": "add_custom_column", "name": "C", "expression": expression, "output_type": output_type}
    return transformations.apply_transformations(candidate, [step], initial_types=dict(TYPES))


def _count(monkeypatch, module, name):
    calls = []
    real = getattr(module, name)
    monkeypatch.setattr(module, name, lambda *a, **k: (calls.append(1), real(*a, **k))[1])
    return calls


@pytest.mark.parametrize("expression", ["Date.Year([dt])", "[n] * 2"])
def test_only_the_read_column_reaches_the_engine(tmp_path, monkeypatch, expression):
    candidate = _candidate(tmp_path)
    calls = _count(monkeypatch, m_custom_column, "cell_to_m")
    _add(candidate, expression, "whole_number")
    assert len(calls) == ROWS


@pytest.mark.parametrize("expression,column,expected", [
    ("Date.Year([dt])", 3, lambda text: int(text[:4])), ("[n] * 2", 1, lambda text: 2 * int(text))])
def test_cells_blanks_and_error_cells(tmp_path, expression, column, expected):
    candidate = _candidate(tmp_path)
    name = ("t", "n", "d", "dt")[column]
    candidate.rows[5][name] = ERROR
    for i, row in enumerate(_add(candidate, expression, "whole_number").rows):
        text = _cells(i)[column]
        if i == 5:
            assert isinstance(row["C"], PowerQueryCellError) and row["C"].message == "boom"
        else:
            assert row["C"] == (None if text == "" else expected(text)), i


@pytest.mark.parametrize("expression", ["Record.FieldCount(_)", "_[n] * 0 + List.Count(Record.FieldNames(_))",
                                        "[n] * 0 + Record.FieldCount(_)"])
def test_the_whole_record_keeps_every_column(tmp_path, expression):
    candidate = _candidate(tmp_path)
    candidate.rows[:] = [r for i, r in enumerate(candidate.rows) if _cells(i)[1] and _cells(i)[2] != "abc"]
    assert m_custom_column.compile_m_formula(expression).row_fields is None
    assert {row["C"] for row in _add(candidate, expression, "whole_number").rows} == {4}


@pytest.mark.parametrize("column,value,kind", [("d", "2025-01-01T10:00:00+04:00", "datetime"),
                                              ("t", Decimal("NaN"), "text")])
def test_an_unread_cell_the_engine_could_refuse_stays_in_the_row(tmp_path, column, value, kind):
    candidate = _candidate(tmp_path)
    candidate.rows[0][column] = value
    formula = m_custom_column.compile_m_formula("Date.Year([dt])")
    needed = transformations._columns_for_formula(formula, candidate, {**TYPES, column: kind})
    assert column in needed and "dt" in needed and "n" not in needed
