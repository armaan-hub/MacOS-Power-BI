"""The proof tool's generator pools hold the cells of fix pass 1, and the sweep fails on each wrong plan they catch.

The wrong plans are put in place through monkeypatch inside the test; no source is edited.
"""

from __future__ import annotations

import re

import pytest

from analytics_studio import transformations
from analytics_studio.store import pq_plan
from tools.pq_plan_diff import CONV_POOLS, run_sweeps


def sweep(**kwargs) -> int:
    return run_sweeps([30], {30: [1]}, iters=40, ops=["convert_type"], **kwargs)


def engine_ok(cell: str, typ: str) -> bool:
    try:
        transformations._convert_value(cell, typ, 1, "v")
    except transformations.TransformationError:
        return False
    return True


NEW_SAFE = {
    "date": ["2026-01-05", " 2026-01-05 "],
    "datetime": ["2026-01-05 10:00:30", "2026-01-05T23:59:59", "0009-06-01T23:59:30", "2026-01-05 10:00:30.000"],
    "decimal_number": [" -3.14", "  -0.5 ", " +2 ", " -94"],
}
HOUR_24 = ["2026-01-05T24:00", "2026-01-05 24:00", "2026-01-05T24:00:00", "2026-01-05 24:00:00"]
# F2-3: the date time-part cells are error cells now (in NEW_FAIL below)
NEW_ODD = {
    "date": ["20260105", "\n2026-01-05"],
    "datetime": HOUR_24 + ["1969-06-30T24:00", "2026-01-05 10:00:30.5"],
    "decimal_number": ["\t-7"],
}
NEW_FAIL = {"date": ["2026-01-05 23:59:60", "2026-01-05T23:59:60"] + HOUR_24 + ["2026-01-05 10:00:30.5",
            "2026-01-05 10:00:30", "2026-01-05T23:59:59", "2026-01-05 10:00:30.500"],
            "datetime": ["2026-01-05 23:59:60", "2026-01-05T23:59:60"]}


@pytest.mark.parametrize("typ", list(NEW_SAFE))
def test_the_pools_hold_the_new_safe_cells_and_the_engine_converts_each(typ):
    for cell in NEW_SAFE[typ]:
        assert cell in CONV_POOLS[typ]["safe"] and engine_ok(cell, typ)


@pytest.mark.parametrize("typ", list(NEW_ODD))
def test_the_pools_hold_the_new_unusual_cells_and_the_engine_converts_each(typ):
    for cell in NEW_ODD[typ]:
        assert cell in CONV_POOLS[typ]["odd"] and engine_ok(cell, typ)


@pytest.mark.parametrize("typ", list(NEW_FAIL))
def test_the_pools_hold_the_new_failing_cells_and_the_engine_fails_on_each(typ):
    for cell in NEW_FAIL[typ]:
        assert cell in CONV_POOLS[typ]["fail"] and not engine_ok(cell, typ)


# F2-3: for a date the hour-24 text is an error cell (the fail pool); for a datetime it is an odd cell
def test_the_hour_24_cells_have_both_separators_in_both_date_types():
    for typ in ("date", "datetime"):
        cells = CONV_POOLS[typ]["fail"] if typ == "date" else CONV_POOLS[typ]["odd"]
        assert any("T24:" in c for c in cells) and any(" 24:" in c for c in cells)


def caught(capsys) -> None:
    code = sweep(min_floor=0)
    out = capsys.readouterr().out
    assert code != 0, "the tool exited 0 although the plan is wrong"
    assert re.search(r"^FAILED convert_type", out, re.M), out[-700:]


def test_the_sweep_fails_when_a_whole_second_writes_a_zero_fraction(monkeypatch, capsys):
    real = pq_plan._convert_value_sql

    def mutant(target, column_q):
        text = real(target, column_q)
        return text.replace("% 1000000 = 0", "= 0") if target == "datetime" else text

    assert mutant("datetime", '"v"') != real("datetime", '"v"')
    monkeypatch.setattr(pq_plan, "_convert_value_sql", mutant)
    caught(capsys)


def _sql_literal(text: str) -> str:
    return "'" + text.replace("'", "''") + "'"


def test_the_sweep_fails_when_the_datetime_hour_guard_lets_hour_24_in(monkeypatch, capsys):
    # DATETIME only (the date convert uses the date-only form). Loosening the hour guard alone changes no store answer:
    # the calendar test (TRY_CAST) rejects every other hour-24 cell, and the ones it accepts are "24:00" cells that the
    # engine also reads as the next day's midnight (see test_loosening_the_datetime_hour_guard_alone_changes_nothing).
    # So the mutant also drops the calendar test; the sweep then fails by a cast error on the hour-24 cells.
    assert "2[0-3]" in pq_plan.SAFE_DATE_PATTERN
    loose = pq_plan.SAFE_DATE_PATTERN.replace("2[0-3]", "2[0-4]")
    monkeypatch.setattr(pq_plan, "SAFE_DATE_PATTERN", loose)
    monkeypatch.setattr(
        pq_plan, "date_cell_ok_sql",
        lambda column_q: f"regexp_full_match({column_q}, {_sql_literal(loose)})",
    )
    caught(capsys)


def test_loosening_the_datetime_hour_guard_alone_changes_nothing(monkeypatch):
    # The reason the test above drops the calendar test as well: with the calendar test in place the loosened guard
    # gives the same store answer as the engine on every odd cell of the pool.
    assert "2[0-3]" in pq_plan.SAFE_DATE_PATTERN
    monkeypatch.setattr(pq_plan, "SAFE_DATE_PATTERN", pq_plan.SAFE_DATE_PATTERN.replace("2[0-3]", "2[0-4]"))
    assert sweep(min_floor=0) == 0


def test_the_sweep_fails_when_the_decimal_sign_test_runs_on_the_untrimmed_cell(monkeypatch, capsys):
    real = pq_plan._convert_value_sql

    def mutant(target, column_q):
        text = real(target, column_q)
        return text.replace(f"CASE WHEN replace(trim({column_q}), ',', '') LIKE '-%'", f"CASE WHEN replace({column_q}, ',', '') LIKE '-%'") \
            if target == "decimal_number" else text

    assert mutant("decimal_number", '"v"') != real("decimal_number", '"v"')
    monkeypatch.setattr(pq_plan, "_convert_value_sql", mutant)
    caught(capsys)


def test_the_real_plan_passes_the_same_sweep(capsys):
    assert sweep() == 0, capsys.readouterr().out[-1500:]
