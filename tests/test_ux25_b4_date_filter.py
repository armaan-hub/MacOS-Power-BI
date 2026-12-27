"""UX25.B4 OI-641: Greater than / Less than on a date, date/time or time column of a new import. Expected rows are plain
Python on the rows below; a blank is not greater or less than anything."""
from __future__ import annotations

import operator
from datetime import date, datetime, time

import pytest

from analytics_studio.file_import import parse_file
from analytics_studio.transformations import apply_transformations

FILE = ("k,d,at,t\n1,2026-01-03,2026-01-03 08:00:00,08:00:00\n2,,,\n3,2026-01-05,2026-01-05 00:00:00,08:30:00\n"
        "4,2026-01-08,2026-01-08 09:00:00,09:00:00\n")
NEW = {"power_bi_cells": True, "power_bi_dates": True, "power_bi_typed": True}
TYPES = {"k": "whole_number", "d": "date", "at": "datetime", "t": "time"}
CELLS = {"d": [date(2026, 1, 3), None, date(2026, 1, 5), date(2026, 1, 8)],
         "at": [datetime(2026, 1, 3, 8), None, datetime(2026, 1, 5), datetime(2026, 1, 8, 9)],
         "t": [time(8), None, time(8, 30), time(9)]}
BOUNDS = {"d": ("2026-01-05", date(2026, 1, 5)), "at": ("2026-01-05 00:00:00", datetime(2026, 1, 5)),
          "t": ("08:30:00", time(8, 30))}
OPERATORS = {"greater_than": operator.gt, "greater_than_or_equal": operator.ge, "less_than": operator.lt,
             "less_than_or_equal": operator.le}


def keys(tmp_path, step):
    path = tmp_path / "t.csv"
    path.write_text(FILE)
    result = apply_transformations(parse_file(path, dict(NEW)), [step], initial_types=TYPES)
    return [int(row["k"]) for row in result.rows]


@pytest.mark.parametrize("name", list(OPERATORS))
@pytest.mark.parametrize("column", list(CELLS))
def test_an_ordered_filter_compares_dates_and_times(tmp_path, column, name):
    text, bound = BOUNDS[column]
    want = [k for k, cell in enumerate(CELLS[column], 1) if cell is not None and OPERATORS[name](cell, bound)]
    assert keys(tmp_path, {"op": "filter_rows", "column": column, "operator": name, "value": text}) == want
    clause = {"column": column, "operator": name, "value": text, "join": "and"}
    other = {"column": "k", "operator": "greater_than", "value": "0", "join": "and"}
    assert keys(tmp_path, {"op": "filter_rows_advanced", "clauses": [clause, other]}) == want
