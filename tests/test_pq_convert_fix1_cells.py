"""Cells that pin three rules of the convert plan (fix pass 1 of slice E2b-2a).

Each expected text is asserted against the engine's own conversion (``_convert_value`` and ``cell_to_text``), not only
against a typed text. The cells are the ones no earlier test held: a time with non-zero seconds and no fraction, the
hour 24, and a space before the minus sign of a decimal.
"""

from __future__ import annotations

import copy
from typing import Any

import pytest

from analytics_studio import transformations
from analytics_studio.power_query_values import cell_to_text
from analytics_studio.store import DuckStore, pq_plan
from tools.pq_plan_diff import read_convert_facts


def convert(type_name: str, column: str = "v") -> dict[str, Any]:
    return {"op": "convert_type", "column": column, "type": type_name}


def make_store(tmp_path, cells: list[str]):
    tmp_path.mkdir(parents=True, exist_ok=True)
    store = DuckStore(str(tmp_path / "s.db"))
    store.create_table("t", [("id", "text"), ("v", "text")])
    store.append_rows("t", [[f"r{i}", c] for i, c in enumerate(cells)])
    return store


def run(store: DuckStore, type_name: str):
    """The converted cells (text), or the refusal."""
    step = convert(type_name)
    first = pq_plan.plan_step("t", ["id", "v"], copy.deepcopy(step))
    assert isinstance(first, pq_plan.PlanNeedsFacts)
    facts = read_convert_facts(store, first, None)
    res = pq_plan.plan_step("t", ["id", "v"], copy.deepcopy(step), facts=facts)
    if isinstance(res, pq_plan.PlanRefusal):
        return res
    store.create_table_as_select("o", res.select_sql, expected_headers=res.out_headers)
    rows = store.execute('SELECT "v" FROM "o" ORDER BY "__rn"')
    store.drop_table("o")
    return [r[0] for r in rows]


def engine_text(cell: str, type_name: str, row: int = 1) -> str | None:
    """The engine's own text for one cell, or None when the engine fails it (plan 13.11: the store writes NULL)."""
    try:
        return cell_to_text(transformations._convert_value(cell, type_name, row, "v"))
    except transformations.TransformationError:
        return None


def engine_converts(cell: str, type_name: str) -> bool:
    try:
        transformations._convert_value(cell, type_name, 1, "v")
    except transformations.TransformationError:
        return False
    return True


# --- safe cells with non-zero seconds, with the hour guard and with a space before a minus sign ----------------------

SAFE = {
    "datetime": [
        ("2026-01-05 10:00:30", "2026-01-05T10:00:30"), ("2026-01-05T23:59:59", "2026-01-05T23:59:59"),
        ("2026-01-05 10:00:30.500", "2026-01-05T10:00:30.500000"), ("2026-01-05T10:00:30.000", "2026-01-05T10:00:30"),
        ("2026-01-05 10:00:30.000000", "2026-01-05T10:00:30"), ("0009-06-01T23:59:30", "0009-06-01T23:59:30"),
        ("2026-01-05T23:59:59.999999", "2026-01-05T23:59:59.999999"),
        ("2026-01-05 00:00:01", "2026-01-05T00:00:01"), ("2026-01-05T23:00:00", "2026-01-05T23:00:00"),
    ],
    "decimal_number": [
        (" -3.14", "-3.14"), ("  -0.5 ", "-0.5"), (" +2 ", "2"), (" -94", "-94"), ("   -007.50", "-7.50"),
        (" -0", "-0"), (" -0.00 ", "-0"),
    ],
}


@pytest.mark.parametrize("type_name", list(SAFE))
def test_safe_cells_convert_to_the_engines_exact_text(tmp_path, type_name):
    pairs = SAFE[type_name]
    cells = [c for c, _ in pairs]
    store = make_store(tmp_path, cells)
    got = run(store, type_name)
    assert got == [engine_text(c, type_name) for c in cells]
    assert got == [expected for _, expected in pairs]


@pytest.mark.parametrize("type_name,cell", [(t, c) for t, pairs in SAFE.items() for c, _ in pairs])
def test_each_safe_cell_alone_gives_the_engines_text(tmp_path, type_name, cell):
    store = make_store(tmp_path, [cell])
    assert run(store, type_name) == [engine_text(cell, type_name)]


def test_a_datetime_with_seconds_and_no_fraction_gets_no_fraction_text(tmp_path):
    # the microsecond test must see only the fraction, not the seconds
    store = make_store(tmp_path, ["0009-06-01T23:59:30", "2026-01-05 10:00:30"])
    assert run(store, "datetime") == ["0009-06-01T23:59:30", "2026-01-05T10:00:30"]


def test_a_decimal_minus_sign_after_spaces_is_kept_and_a_plus_sign_is_dropped(tmp_path):
    store = make_store(tmp_path, [" -94", "  -3.14", " +94"])
    assert run(store, "decimal_number") == ["-94", "-3.14", "94"]


# --- hour 24, a seconds field of 60 and a fraction the store does not copy: unusual forms or engine errors -------------

HOUR_24 = [
    "2026-01-05T24:00", "2026-01-05 24:00", "2026-01-05T24:00:00", "2026-01-05 24:00:00", "1969-06-30T24:00",
    "2026-01-05 24:00:00.000", "2026-12-31T24:00",
]
SECOND_60 = ["2026-01-05T23:59:60", "2026-01-05 23:59:60", "2026-01-05T10:00:60", "2026-01-05 23:59:60.500"]
ONE_DIGIT_FRACTION = ["2026-01-05 10:00:30.5", "2026-01-05T10:00:30.5"]


@pytest.mark.parametrize("cell", HOUR_24)
def test_an_hour_of_24_is_an_unusual_form_for_datetime_and_an_error_cell_for_date(tmp_path, cell):
    # Slice F2-2: the engine fails a DATE convert of any text with a time part, so for DATE the cell is an error cell.
    assert engine_converts(cell, "datetime") and not engine_converts(cell, "date")
    res = run(make_store(tmp_path / "dt", ["2026-01-05", cell]), "datetime")
    assert type(res) is pq_plan.PlanRefusal and res.expected_error is None
    assert res.reason == pq_plan.CONVERT_UNUSUAL_TEXT
    assert run(make_store(tmp_path / "d", ["2026-01-05", cell]), "date") == ["2026-01-05", engine_text(cell, "date", 2)]


def test_the_engine_moves_a_24_hour_cell_to_the_next_day_for_datetime_and_fails_it_for_date():
    assert engine_text("1969-06-30T24:00", "date") is None  # the engine's error cell, NULL in the store
    assert engine_text("2026-12-31T24:00", "datetime") == "2027-01-01T00:00:00"


@pytest.mark.parametrize("type_name", ["date", "datetime"])
@pytest.mark.parametrize("cell", SECOND_60)
def test_a_seconds_field_of_60_is_an_error_cell_in_the_engines_text_or_an_unusual_form(tmp_path, type_name, cell):
    store = make_store(tmp_path, ["2026-01-05", cell, ""])
    res = run(store, type_name)
    if engine_converts(cell, type_name):
        assert type(res) is pq_plan.PlanRefusal and res.reason == pq_plan.CONVERT_UNUSUAL_TEXT
    else:
        # Slice F2-2: a blank cell is a real NULL (None), not an error cell.
        expected = [engine_text(c, type_name, i + 1) for i, c in enumerate(["2026-01-05", cell, ""])]
        assert res == expected[:2] + [None]


@pytest.mark.parametrize("cell", ONE_DIGIT_FRACTION)
def test_a_fraction_of_one_digit_converts_for_datetime_and_is_an_error_cell_for_date(tmp_path, cell):
    # UX29.B3 OI-764: the store takes the engine's answer for a fraction date/time.
    assert engine_converts(cell, "datetime") and not engine_converts(cell, "date")
    res = run(make_store(tmp_path / "dt", [cell]), "datetime")
    assert res == ["2026-01-05T10:00:30.500000"] == [engine_text(cell, "datetime")]
    assert run(make_store(tmp_path / "d", [cell]), "date") == [engine_text(cell, "date")]


def test_a_tab_before_a_decimal_minus_sign_is_an_unusual_form_the_engine_converts(tmp_path):
    assert engine_text("\t-7", "decimal_number") == "-7"
    store = make_store(tmp_path, ["1", "\t-7"])
    assert run(store, "decimal_number") == ["1", "-7"]  # UX29.B1 OI-714: the small table's own text


def test_a_hour_of_23_beside_a_hour_of_24_still_converts_only_when_no_24_is_present(tmp_path):
    cells = ["2026-01-05T23:59:59", "2026-01-05 23:00:00", "2026-01-05T22:30"]
    store = make_store(tmp_path, cells)
    assert run(store, "datetime") == [engine_text(c, "datetime") for c in cells]
    store2 = make_store(tmp_path / "b", cells + ["2026-01-05T24:00"])
    res = run(store2, "datetime")
    assert type(res) is pq_plan.PlanRefusal and res.reason == pq_plan.CONVERT_UNUSUAL_TEXT
