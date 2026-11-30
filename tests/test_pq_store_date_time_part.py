"""Slice F1: a convert to DATE of text that holds a time of day is refused by name.

Power BI reports an error when text with a time part is converted to DATE. The engine (and so the store, before F1)
converted it to the date. The safe form of a DATE convert is now the date-only form, so a time-part cell is an unusual
form; the facts count it and the plan refuses by the time-of-day sentence. DATETIME is unchanged.
"""

from __future__ import annotations

import copy
from typing import Any

import pytest

from analytics_studio.file_import import ImportCandidate
from analytics_studio.power_query_values import cell_to_text
from analytics_studio.store import DuckStore, pq_facts, pq_plan
from analytics_studio.transformations import apply_transformations
from tools.pq_plan_diff import read_convert_facts

SENTENCE = "Converting text that holds a time of day to a date is not available for store tables yet; Power BI reports an error for it."
UNUSUAL = "The column holds values in a form the store cannot convert exactly yet."

# The eight time-part forms of the F1 measurement (one space or an uppercase T, HH:MM, optional seconds, optional
# fraction of 3 or 6 digits), and the control that is refused by the generic sentence (a one-digit month).
TIME_PART_CELLS = [
    "2026-01-05 10:00",
    "2026-01-05 10:00:00",
    "2026-01-05T10:00:00",
    "2026-01-05 10:00:00.123",
    "2026-01-05T10:00:00.123",
    "2026-01-05 10:00:00.123456",
    "2026-01-05T10:00:00.123456",
    "2026-01-05 10:00:00.000",
]
CONTROL_CELL = "2026-1-5 10:00"

# Date-only cells: still converted to the date, with the engine's exact text.
DATE_ONLY_CELLS = [
    "2026-01-05", " 2026-01-05 ", "0001-01-01", "9999-12-31", "2024-02-29", "0099-12-31",
]

# Power BI's own answers, copied as data from the measurement table (ALL_ROWS.tsv, the t64x review folder). Each row is a
# date target whose text carries a time of day and whose class is "WRONG-B engine value, Power BI error": Power BI gives
# an error (DataFormat.Error, "couldn't parse the input provided as a Date value") and the engine gives a date. Excluded
# from the copy: "2026-W02-1" (a week date) and "2026-01-05Z" (a zone and no time of day). The test reads nothing at
# run time. 39 rows.
POWER_BI_DATE_TIME_PART_ROWS = [
    ('2026-01-05 10:00', "ERR:DataFormat.Error: We couldn't parse the input provided as a Date value."),
    ('2026-01-05 10:00:00', "ERR:DataFormat.Error: We couldn't parse the input provided as a Date value."),
    ('2026-01-05T10:00', "ERR:DataFormat.Error: We couldn't parse the input provided as a Date value."),
    ('2026-01-05T10:00:00', "ERR:DataFormat.Error: We couldn't parse the input provided as a Date value."),
    ('2026-01-05t10:00', "ERR:DataFormat.Error: We couldn't parse the input provided as a Date value."),
    ('2026-01-05t10:00:00', "ERR:DataFormat.Error: We couldn't parse the input provided as a Date value."),
    ('2026-01-05 10:00:00.1', "ERR:DataFormat.Error: We couldn't parse the input provided as a Date value."),
    ('2026-01-05 10:00:00.12', "ERR:DataFormat.Error: We couldn't parse the input provided as a Date value."),
    ('2026-01-05 10:00:00.123', "ERR:DataFormat.Error: We couldn't parse the input provided as a Date value."),
    ('2026-01-05 10:00:00.1234', "ERR:DataFormat.Error: We couldn't parse the input provided as a Date value."),
    ('2026-01-05 10:00:00.12345', "ERR:DataFormat.Error: We couldn't parse the input provided as a Date value."),
    ('2026-01-05 10:00:00.123456', "ERR:DataFormat.Error: We couldn't parse the input provided as a Date value."),
    ('2026-01-05 10:00:00.1234567', "ERR:DataFormat.Error: We couldn't parse the input provided as a Date value."),
    ('2026-01-05 10:00:00.12345678', "ERR:DataFormat.Error: We couldn't parse the input provided as a Date value."),
    ('2026-01-05 10:00:00.123456789', "ERR:DataFormat.Error: We couldn't parse the input provided as a Date value."),
    ('2026-01-05 10:00:00.000', "ERR:DataFormat.Error: We couldn't parse the input provided as a Date value."),
    ('2026-01-05 10:00:00.000000', "ERR:DataFormat.Error: We couldn't parse the input provided as a Date value."),
    ('2026-01-05T10:00:00.5', "ERR:DataFormat.Error: We couldn't parse the input provided as a Date value."),
    ('2026-01-05 10:00:00,5', "ERR:DataFormat.Error: We couldn't parse the input provided as a Date value."),
    ('2026-01-05 10:00:00Z', "ERR:DataFormat.Error: We couldn't parse the input provided as a Date value."),
    ('2026-01-05T10:00:00Z', "ERR:DataFormat.Error: We couldn't parse the input provided as a Date value."),
    ('2026-01-05 10:00:00 Z', "ERR:DataFormat.Error: We couldn't parse the input provided as a Date value."),
    ('2026-01-05T10:00:00+02:00', "ERR:DataFormat.Error: We couldn't parse the input provided as a Date value."),
    ('2026-01-05T10:00:00+0200', "ERR:DataFormat.Error: We couldn't parse the input provided as a Date value."),
    ('2026-01-05T10:00:00+02', "ERR:DataFormat.Error: We couldn't parse the input provided as a Date value."),
    ('2026-01-05T10:00:00-05:30', "ERR:DataFormat.Error: We couldn't parse the input provided as a Date value."),
    ('2026-01-05T23:00:00-05:00', "ERR:DataFormat.Error: We couldn't parse the input provided as a Date value."),
    ('2026-01-05T10:00:00.123+02:00', "ERR:DataFormat.Error: We couldn't parse the input provided as a Date value."),
    ('2026-01-05+02:00', "ERR:DataFormat.Error: We couldn't parse the input provided as a Date value."),
    ('2026-01-05 24:00', "ERR:DataFormat.Error: We couldn't parse the input provided as a Date value."),
    ('2026-01-05T24:00:00', "ERR:DataFormat.Error: We couldn't parse the input provided as a Date value."),
    ('2026-01-05 24:00:00.000', "ERR:DataFormat.Error: We couldn't parse the input provided as a Date value."),
    ('2026-01-05 10', "ERR:DataFormat.Error: We couldn't parse the input provided as a Date value."),
    ('2026-01-05 10:00:00\xa0', "ERR:DataFormat.Error: We couldn't parse the input provided as a Date value."),
    ('\xa02026-01-05 10:00:00', "ERR:DataFormat.Error: We couldn't parse the input provided as a Date value."),
    ('\t2026-01-05 10:00:00', "ERR:DataFormat.Error: We couldn't parse the input provided as a Date value."),
    ('2026-01-05 10:00:00\t', "ERR:DataFormat.Error: We couldn't parse the input provided as a Date value."),
    ('2026-01-05\xa010:00:00', "ERR:DataFormat.Error: We couldn't parse the input provided as a Date value."),
    ('2026-01-05\t10:00:00', "ERR:DataFormat.Error: We couldn't parse the input provided as a Date value."),
]

# The rows of the table that the new sentence covers: the measured naive grammar (one space or an uppercase T, HH:MM,
# optional :SS, optional fraction of 3 or 6 digits). Every other row gets the generic unusual-form sentence.
SENTENCE_COVERED_IN_TABLE = [
    "2026-01-05 10:00", "2026-01-05 10:00:00", "2026-01-05T10:00", "2026-01-05T10:00:00",
    "2026-01-05 10:00:00.123", "2026-01-05 10:00:00.123456", "2026-01-05 10:00:00.000", "2026-01-05 10:00:00.000000",
]


def convert(type_name: str) -> dict[str, Any]:
    return {"op": "convert_type", "column": "v", "type": type_name}


def make_store(tmp_path, cells: list[Any]) -> tuple[DuckStore, list[str]]:
    tmp_path.mkdir(parents=True, exist_ok=True)
    store = DuckStore(str(tmp_path / "s.db"))
    store.create_table("t", [("id", "text"), ("v", "text")])
    if cells:
        store.append_rows("t", [[f"r{i}", c] for i, c in enumerate(cells)])
    return store, ["id", "v"]


def run(store: DuckStore, headers: list[str], step: dict[str, Any]) -> Any:
    """The cells of the converted column after the plan (a list of text), or the PlanRefusal."""
    first = pq_plan.plan_step("t", headers, copy.deepcopy(step))
    if isinstance(first, pq_plan.PlanNeedsFacts):
        facts = read_convert_facts(store, first, None)
        res = pq_plan.plan_step("t", headers, copy.deepcopy(step), facts=facts)
    else:
        res = first
    if isinstance(res, pq_plan.PlanRefusal):
        return res
    store.create_table_as_select("o", res.select_sql, expected_headers=res.out_headers)
    rows = store.execute('SELECT "v" FROM "o" ORDER BY "__rn"')
    store.drop_table("o")
    return [r[0] for r in rows]


def engine_cells(headers: list[str], cells: list[Any], step: dict[str, Any]) -> list[str]:
    rows = [{"id": f"r{i}", "v": c} for i, c in enumerate(cells)]
    res = apply_transformations(ImportCandidate("csv", list(headers), rows, {}, []), [copy.deepcopy(step)])
    return [cell_to_text(r["v"]) for r in res.rows]


def test_the_sentence_is_the_exact_f1_text_and_the_generic_sentence_is_unchanged():
    assert pq_plan.CONVERT_DATE_TIME_PART_TEXT == SENTENCE
    assert pq_plan.CONVERT_UNUSUAL_TEXT == UNUSUAL


@pytest.mark.parametrize("cell", TIME_PART_CELLS)
def test_a_date_convert_of_a_time_part_cell_is_refused_by_the_sentence(tmp_path, cell):
    store, headers = make_store(tmp_path, [cell])
    res = run(store, headers, convert("date"))
    assert type(res) is pq_plan.PlanRefusal
    assert res.reason == SENTENCE
    assert res.expected_error is None


@pytest.mark.parametrize("cell", TIME_PART_CELLS)
def test_a_time_part_cell_is_not_a_safe_date_cell_in_the_plan_sql(tmp_path, cell):
    store, _ = make_store(tmp_path, [])
    sql = f"SELECT {pq_plan.convert_safe_sql('date', 'c')} FROM (SELECT ? AS c)"
    assert store.execute(sql, [cell])[0][0] is False


def test_the_control_cell_with_a_one_digit_month_is_not_a_time_of_day_refusal(tmp_path):
    # The engine fails on it (an error cell, not an unusual form), so the plan does not refuse it by the sentence; the
    # controller's clean-only gate refuses it (see test_controller_store_convert_date_time_part.py).
    store, headers = make_store(tmp_path, [CONTROL_CELL])
    res = run(store, headers, convert("date"))
    assert res == engine_cells(headers, [CONTROL_CELL], convert("date"))
    assert res[0].startswith("Error: Cannot convert value")


def test_a_date_convert_of_date_only_cells_equals_the_engine(tmp_path):
    store, headers = make_store(tmp_path, DATE_ONLY_CELLS)
    got = run(store, headers, convert("date"))
    assert got == engine_cells(headers, DATE_ONLY_CELLS, convert("date"))


@pytest.mark.parametrize("cell", TIME_PART_CELLS)
def test_a_datetime_convert_of_a_time_part_cell_still_plans_and_equals_the_engine(tmp_path, cell):
    store, headers = make_store(tmp_path, [cell])
    got = run(store, headers, convert("datetime"))
    assert not isinstance(got, pq_plan.PlanRefusal), got
    assert got == engine_cells(headers, [cell], convert("datetime"))


@pytest.mark.parametrize("cell", TIME_PART_CELLS)
def test_a_mixed_column_with_one_time_part_cell_is_refused_by_the_sentence(tmp_path, cell):
    store, headers = make_store(tmp_path, ["2026-01-05", cell, "2026-01-07"])
    res = run(store, headers, convert("date"))
    assert type(res) is pq_plan.PlanRefusal and res.reason == SENTENCE


@pytest.mark.parametrize("sample", TIME_PART_CELLS)
def test_the_datetime_route_never_uses_the_time_of_day_sentence_even_for_a_time_part_sample(sample):
    # A time-part cell is safe for DATETIME, so the store never sees one as unusual there; this checks the routing with
    # facts handed to the plan directly (the sentence is for DATE only).
    facts = pq_facts.ConvertFacts(
        table="t", column="v", target="datetime", non_empty=1, empty=0, safe_ok=0, already_error=0, unusual=1,
        fails=0, inexact=0, capped=False, unusual_samples=(sample,),
    )
    res = pq_plan.plan_step("t", ["id", "v"], convert("datetime"), facts=facts)
    assert type(res) is pq_plan.PlanRefusal and res.reason == UNUSUAL


def _refusal_of(root, index: int, cell: str) -> Any:
    """The plan's answer for a date convert of one cell, in its own store (the answer is a PlanRefusal or the cells)."""
    store, headers = make_store(root / str(index), [cell])
    return run(store, headers, convert("date"))


def test_the_power_bi_table_holds_39_error_rows_for_date_text_with_a_time_of_day():
    """Power BI errors for every row: converting this text to Date is a DataFormat.Error in the measurement."""
    assert len(POWER_BI_DATE_TIME_PART_ROWS) == 39
    assert len({text for text, _ in POWER_BI_DATE_TIME_PART_ROWS}) == 39
    for _, answer in POWER_BI_DATE_TIME_PART_ROWS:
        assert answer.startswith("ERR:DataFormat.Error")
        assert "Date value" in answer


@pytest.mark.parametrize("text", [text for text, _ in POWER_BI_DATE_TIME_PART_ROWS])
def test_each_power_bi_error_row_is_refused_by_the_store(tmp_path, text):
    # Power BI errors on these texts, so the store must refuse the convert. Covered rows get the time-of-day sentence;
    # the others get the generic unusual-form sentence (the code gives it, so only the refusal is asserted here).
    res = _refusal_of(tmp_path, 0, text)
    assert type(res) is pq_plan.PlanRefusal
    if text in SENTENCE_COVERED_IN_TABLE:
        assert res.reason == SENTENCE


def test_the_sentence_covers_exactly_the_eight_measured_naive_rows(tmp_path):
    covered = [
        text for index, (text, _) in enumerate(POWER_BI_DATE_TIME_PART_ROWS)
        if getattr(_refusal_of(tmp_path, index, text), "reason", None) == SENTENCE
    ]
    assert sorted(covered) == sorted(SENTENCE_COVERED_IN_TABLE)
    assert len(covered) == 8


def test_every_cell_the_plan_refuses_by_the_sentence_is_a_power_bi_error_row(tmp_path):
    table_texts = {text for text, _ in POWER_BI_DATE_TIME_PART_ROWS}
    candidates = sorted(table_texts) + DATE_ONLY_CELLS + [CONTROL_CELL]
    for index, cell in enumerate(candidates):
        res = _refusal_of(tmp_path, index, cell)
        if type(res) is pq_plan.PlanRefusal and res.reason == SENTENCE:
            assert cell in table_texts, cell
