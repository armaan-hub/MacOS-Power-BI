"""UX26.B3 OI-656: work a step repeats for every cell. The cells and refusals stay as they were (plain Python)."""
from datetime import date, datetime, time, timedelta
from decimal import Decimal

import pytest

from analytics_studio import transformations as tr
from analytics_studio.file_import import ImportCandidate

N = 2000


def _rows():
    out = []
    for i in range(N):
        out.append({
            "t": None if i % 100 == 1 else f" G{i % 12}-n{i % 12} ",
            "n": None if i % 100 == 2 else i % 997,
            "d": None if i % 100 == 3 else Decimal(f"{i % 101}.{i % 89:02d}"),
            "dt": None if i % 100 == 4 else date(2025, 1, 1 + i % 28),
        })
    return out


def _candidate(rows):
    return ImportCandidate(kind="csv", headers=["t", "n", "d", "dt"], rows=rows, options={}, notices=[], source_id="s")


def test_plain_date_and_decimal_cells_are_checked_without_a_call_per_cell(monkeypatch):
    seen = []
    real = tr.is_supported_cell_value
    monkeypatch.setattr(tr, "is_supported_cell_value", lambda value: seen.append(value) or real(value))
    tr._check_candidate_limits(["t", "n", "d", "dt"], _rows())
    assert len(seen) == 0


@pytest.mark.parametrize("bad", [
    Decimal("NaN"), Decimal("Infinity"), Decimal("-Infinity"), float("nan"), float("inf"), object(), {1: 2}, b"x",
])
def test_an_unsupported_cell_is_still_refused_in_the_same_words(bad):
    rows = _rows()
    rows[1500]["d"] = bad
    with pytest.raises(tr.TransformationError, match="row 1501 contains an unsupported cell value"):
        tr._check_candidate_limits(["t", "n", "d", "dt"], rows)


@pytest.mark.parametrize("good", [
    1.5, Decimal("-0"), True, datetime(2025, 1, 1, 2, 3), time(1, 2), timedelta(days=1), "",
])
def test_a_supported_cell_is_accepted(good):
    rows = _rows()
    rows[7]["d"] = good
    tr._check_candidate_limits(["t", "n", "d", "dt"], rows)


def test_a_value_that_already_has_the_type_is_not_converted_again(monkeypatch):
    seen = []
    real = tr._convert_value
    monkeypatch.setattr(tr, "_convert_value", lambda *a, **kwargs: seen.append(a[0]) or real(*a, **kwargs))
    rows = _rows()
    tr._convert_column(rows, "n", "whole_number")
    tr._convert_column(rows, "dt", "date")
    assert [v for v in seen if v is not None] == []
    assert [(r["n"], r["dt"]) for r in rows] == [(r["n"], r["dt"]) for r in _rows()]
    assert all(type(r["n"]) in (int, type(None)) and type(r["dt"]) in (date, type(None)) for r in rows)


def test_whole_numbers_outside_int64_and_other_kinds_convert_as_before():
    rows = [{"n": 2 ** 63}, {"n": -(2 ** 63)}, {"n": 2 ** 63 - 1}, {"n": True}, {"n": datetime(2025, 3, 4, 5)}]
    tr._convert_column(rows, "n", "whole_number")
    assert tr.is_cell_error(rows[0]["n"])
    assert [rows[1]["n"], rows[2]["n"]] == [-(2 ** 63), 2 ** 63 - 1]
    assert tr.is_cell_error(rows[3]["n"])  # "TRUE" is no number
    day = [{"dt": datetime(2025, 3, 4, 5)}]
    tr._convert_column(day, "dt", "date")
    assert type(day[0]["dt"]) is date and day[0]["dt"] == date(2025, 3, 4)


@pytest.mark.parametrize("step,expected", [
    ({"op": "trim_text", "column": "t"},
     lambda rows: [{**r, "t": None if r["t"] is None else r["t"].strip()} for r in rows]),
    ({"op": "sort_rows", "column": "n", "direction": "asc"},
     lambda rows: sorted(rows, key=lambda r: (r["n"] is not None, r["n"] or 0))),
    ({"op": "remove_duplicates", "columns": ["t"]},
     lambda rows: list({r["t"]: r for r in reversed(rows)}.values())[::-1]),
])
def test_cells_of_a_step_are_plain_python_cells(step, expected):
    result = tr.apply_transformations(
        _candidate(_rows()), [step],
        initial_types={"t": "text", "n": "whole_number", "d": "decimal_number", "dt": "date"})
    want = expected(_rows())
    if step["op"] == "remove_duplicates":
        firsts = {}
        for row in _rows():
            firsts.setdefault(row["t"], row)
        want = list(firsts.values())
    assert [dict(r) for r in result.rows] == want
