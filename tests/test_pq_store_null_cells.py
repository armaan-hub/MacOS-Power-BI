"""Slice F2-2: the store's null cells follow the engine's rule (plan 13.8, the closed list).

For each planned type a one-column store table holds the null, blank and whitespace texts (the Power BI null answers of
tests/pq_convert_answers.json, read at test time, plus the measured spellings listed here) and ordinary safe cells. The
store plan runs in DuckDB, and each output cell is compared with the engine's one-call answer twice: under cell_to_text
(the text) and by null-ness (a real SQL NULL must come back as None, never as the empty string).
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest

from analytics_studio import transformations
from analytics_studio.file_import import ImportCandidate
from analytics_studio.power_query_values import PowerQueryCellError, cell_to_text
from analytics_studio.store import DuckStore, pq_facts, pq_plan
from analytics_studio.transformations import apply_transformations

BATTERY = Path(__file__).with_name("pq_convert_answers.json")
TYPES = ("date", "datetime", "whole_number", "decimal_number", "boolean")
NUMBER_TYPES = ("whole_number", "decimal_number")

# Null for all five types (plan 13.8): the empty text, text of only U+0020 spaces, and null in any letter case with
# U+0020 spaces around it.
NULL_FOR_ALL = ["", " ", "   ", "null", "NULL", " Null ", "nUlL", "  NULL  ", " null"]
# Null for whole and decimal numbers only: text made only of the measured whitespace set (U+0009-000D, U+0085, U+00A0,
# U+1680, U+2000-200A, U+2028, U+2029, U+202F, U+205F, U+3000).
NULL_FOR_NUMBERS = ["\t", "\xa0", "\n", "　", " ", " ", "\x85", " ", "\t \xa0　", "\x0b\x0c\r"]
# Error cells the store writes exactly: ASCII text that is not null (the engine's error text is plain).
ERROR_PLAIN = ["nulI", "nil", "None", "nan", "#N/A", "n/a", "-", "(null)"]
# Error cells the store must refuse by name (the error text cannot be written exactly): padding that is not U+0020,
# and characters that are not whitespace for Power BI (U+001C-001F, U+180E, U+200B-200D, U+2060, U+00AD, U+FEFF).
ERROR_NOT_PLAIN = [
    "\tnull", "null\t", "\xa0null", "null\xa0", "null\n", "\u001c", "\u001f", "᠎", "​", "‍", "⁠",
    "­", "﻿",
]
SAFE = {
    "date": "2026-01-05",
    "datetime": "2026-01-05 10:00:30",
    "whole_number": "5",
    "decimal_number": "-3.14",
    "boolean": "true",
}


def _battery_null_texts(target: str) -> list[str]:
    """The texts the saved Power BI answers give null for this target (read at test time)."""
    rows = json.loads(BATTERY.read_text(encoding="utf-8"))
    return sorted({row["text"] for row in rows if row["target"] == target and row["power_bi"] == "null"})


def _store(tmp_path, cells: list[Any]) -> DuckStore:
    tmp_path.mkdir(parents=True, exist_ok=True)
    store = DuckStore(str(tmp_path / "s.db"))
    store.create_table("t", [("id", "text"), ("v", "text")])
    if cells:
        store.append_rows("t", [[f"r{i}", c] for i, c in enumerate(cells)])
    return store


def _convert(store: DuckStore, target: str) -> Any:
    """The store's convert of column v to ``target``: the cells (None for a SQL NULL) or the PlanRefusal."""
    step = {"op": "convert_type", "column": "v", "type": target}
    needs = pq_plan.plan_step("t", ["id", "v"], copy.deepcopy(step))
    assert isinstance(needs, pq_plan.PlanNeedsFacts)
    query = pq_facts.convert_facts_query("t", "v", target)
    facts = query.read(
        store.execute(query.counts_sql),
        lambda: store.execute(f"{query.odd_sql} LIMIT {pq_facts.CONVERT_RUN_CAP + 1}"),
    )
    res = pq_plan.plan_step("t", ["id", "v"], copy.deepcopy(step), facts=facts)
    if isinstance(res, pq_plan.PlanRefusal):
        return res
    store.create_table_as_select("o", res.select_sql, expected_headers=res.out_headers)
    cells = [row[0] for row in store.execute('SELECT "v" FROM "o" ORDER BY "__rn"')]
    store.drop_table("o")
    return cells


def _engine(cells: list[Any], target: str) -> list[Any]:
    """The engine's one call on the same cells: its converted values (None for a null cell and for an error cell,
    plan 13.11: the store writes NULL for both). A None input cell is given to the engine as the empty text, as the
    other convert tests do."""
    rows = [{"id": f"r{i}", "v": "" if c is None else c} for i, c in enumerate(cells)]
    step = {"op": "convert_type", "column": "v", "type": target}
    result = apply_transformations(ImportCandidate("csv", ["id", "v"], rows, {}, []), [step])
    return [None if isinstance(row["v"], PowerQueryCellError) else row["v"] for row in result.rows]


def _engine_is_error(cell: str, target: str) -> bool:
    rows = [{"id": "r0", "v": cell}]
    step = {"op": "convert_type", "column": "v", "type": target}
    result = apply_transformations(ImportCandidate("csv", ["id", "v"], rows, {}, []), [step])
    return isinstance(result.rows[0]["v"], PowerQueryCellError)


def _assert_same_as_engine(store_cells: list[Any], engine_cells: list[Any]) -> None:
    assert [cell_to_text(c) for c in store_cells] == [cell_to_text(c) for c in engine_cells]
    # None versus '': a null cell must be a real NULL in the store as well as in the engine.
    assert [c is None for c in store_cells] == [c is None for c in engine_cells]


def test_the_battery_has_null_answers_for_each_planned_type():
    for target in TYPES:
        assert _battery_null_texts(target), target
    assert "" in _battery_null_texts("whole_number") and "null" in _battery_null_texts("date")


@pytest.mark.parametrize("target", TYPES)
def test_null_cells_are_real_sql_nulls_and_match_the_engine(tmp_path, target):
    null_texts = sorted(
        set(_battery_null_texts(target)) | set(NULL_FOR_ALL)
        | (set(NULL_FOR_NUMBERS) if target in NUMBER_TYPES else set())
    )
    cells = null_texts + [SAFE[target], None]
    store = _store(tmp_path, cells)
    out = _convert(store, target)
    assert not isinstance(out, pq_plan.PlanRefusal), out
    assert out[:-2] == [None] * len(null_texts)  # every null text is a real NULL, not ''
    assert out[-2] is not None and out[-1] is None
    _assert_same_as_engine(out, _engine(cells, target))


@pytest.mark.parametrize("target", TYPES)
def test_error_cells_of_the_null_look_alikes_match_the_engine_text(tmp_path, target):
    cells = list(ERROR_PLAIN) + [SAFE[target]]
    store = _store(tmp_path, cells)
    out = _convert(store, target)
    assert not isinstance(out, pq_plan.PlanRefusal), out
    _assert_same_as_engine(out, _engine(cells, target))
    assert all(c is None for c in out[:-1])  # the engine's error cells are real NULLs in the store


@pytest.mark.parametrize("target", TYPES)
def test_error_cells_the_store_cannot_write_exactly_are_null(tmp_path, target):
    cells = list(ERROR_NOT_PLAIN) + [SAFE[target]]
    store = _store(tmp_path, cells)
    out = _convert(store, target)
    assert not isinstance(out, pq_plan.PlanRefusal), out
    _assert_same_as_engine(out, _engine(cells, target))
    assert all(c is None for c in out[:-1])


@pytest.mark.parametrize("target", [t for t in TYPES if t not in NUMBER_TYPES])
def test_whitespace_only_text_is_an_error_cell_that_is_null_for_boolean_date_and_datetime(tmp_path, target):
    # The measured whitespace set is null only for whole and decimal numbers. For the other three the engine gives an
    # error cell, and this text (not plain ASCII) is refused by name by the store.
    assert all(_engine_is_error(c, target) for c in NULL_FOR_NUMBERS)
    store = _store(tmp_path, ["　", SAFE[target]])
    out = _convert(store, target)
    assert not isinstance(out, pq_plan.PlanRefusal), out
    assert out[0] is None and out[1] is not None


@pytest.mark.parametrize("target", TYPES)
def test_the_null_sql_agrees_with_the_engine_on_every_listed_text(tmp_path, target):
    texts = _battery_null_texts(target) + NULL_FOR_ALL + NULL_FOR_NUMBERS + ERROR_PLAIN + ERROR_NOT_PLAIN
    store = _store(tmp_path, [])
    sql = f"SELECT {pq_plan.convert_null_sql(target, 'c')} FROM (SELECT ? AS c)"
    for text in texts:
        sql_says = store.execute(sql, [text])[0][0]
        assert bool(sql_says) is transformations._convert_null_cell(text, target), (target, repr(text))


def test_the_whitespace_class_matches_the_engine_on_every_bmp_character(tmp_path):
    # Every character of the basic multilingual plane as one cell (surrogates cannot be stored and NUL is not stored
    # by DuckDB). The SQL null test of each number type must equal the engine's rule for each character.
    chars = [chr(code) for code in range(1, 0x10000) if not 0xD800 <= code <= 0xDFFF]
    store = _store(tmp_path, chars)
    for target in NUMBER_TYPES:
        sql = f'SELECT {pq_plan.convert_null_sql(target, chr(34) + "v" + chr(34))} FROM "t" ORDER BY "__rn"'
        flags = [bool(row[0]) for row in store.execute(sql)]
        expected = [transformations._convert_null_cell(c, target) for c in chars]
        assert flags == expected, target


@pytest.mark.parametrize("target", TYPES)
def test_facts_count_null_cells_as_empty_and_odd_sql_skips_them(tmp_path, target):
    null_cells = list(NULL_FOR_ALL) + (list(NULL_FOR_NUMBERS) if target in NUMBER_TYPES else [])
    cells = null_cells + [None] + list(ERROR_PLAIN) + [SAFE[target]] * 2
    store = _store(tmp_path, cells)
    query = pq_facts.convert_facts_query("t", "v", target)
    non_empty, empty, safe_ok, already_error = store.execute(query.counts_sql)[0]
    assert empty == len(null_cells) + 1
    assert non_empty == len(ERROR_PLAIN) + 2
    assert safe_ok == 2
    assert already_error == 0
    odd = {row[0] for row in store.execute(query.odd_sql)}
    assert odd == set(ERROR_PLAIN)


@pytest.mark.parametrize("target", TYPES)
def test_plan_and_facts_share_one_null_sql(target):
    null_sql = pq_plan.convert_null_sql(target, '"v"')
    query = pq_facts.convert_facts_query("t", "v", target)
    assert null_sql in query.counts_sql and null_sql in query.odd_sql
    facts = pq_facts.ConvertFacts("t", "v", target, 2, 1, 1, 0, 0, 1, 0, False)
    res = pq_plan.plan_step("t", ["id", "v"], {"op": "convert_type", "column": "v", "type": target}, facts=facts)
    assert f'CASE WHEN "v" IS NULL OR {null_sql} THEN NULL' in res.select_sql
