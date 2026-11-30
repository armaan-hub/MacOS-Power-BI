from __future__ import annotations

from datetime import date, datetime, time
from decimal import Decimal

from analytics_studio.power_query_values import cell_to_text
from tools.pq_plan_diff import _rows_text


def test_a_boolean_is_written_as_the_engine_writes_it_not_as_str_does():
    # str(True) is "True"; the engine's text boundary writes "TRUE" (and "FALSE").
    assert _rows_text(["a"], [{"a": True}, {"a": False}]) == [["TRUE"], ["FALSE"]]
    assert str(True) != "TRUE"


def test_a_datetime_is_written_with_the_t_of_isoformat_not_the_space_of_str():
    value = datetime(2026, 1, 5, 10, 20, 30)
    assert str(value) == "2026-01-05 10:20:30"
    assert _rows_text(["a"], [{"a": value}]) == [["2026-01-05T10:20:30"]]


def test_the_reference_rule_is_the_engines_cell_to_text_for_every_cell_kind():
    cells = [None, "", " x ", "007", 5, 2.5, Decimal("1.50"), True, date(2026, 1, 5),
             datetime(2026, 1, 5, 1, 2, 3, 4), time(1, 2, 3)]
    rows = [{"a": cell} for cell in cells]
    assert _rows_text(["a"], rows) == [[cell_to_text(cell)] for cell in cells]


def test_text_numbers_and_dates_agree_with_the_old_rule():
    # The change must not move the cases the earlier sweeps proved.
    cells = ["abc", " 1 ", "", 42, date(2026, 1, 5)]
    assert _rows_text(["a"], [{"a": c} for c in cells]) == [
        ["" if c is None else str(c)] for c in cells
    ]
