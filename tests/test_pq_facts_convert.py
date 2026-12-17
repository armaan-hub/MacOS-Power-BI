"""Tests of the convert facts of analytics_studio/store/pq_facts.py (slice E2b-2a).

The facts are read from a hand-built store table with the real DuckDB queries and compared with what the engine's own
conversion (``_convert_value``) says about each cell.
"""

from __future__ import annotations

import threading
from typing import Any

import pytest

from analytics_studio import transformations
from analytics_studio.file_import import ImportCancelledError
from analytics_studio.store import DuckStore, pq_facts, pq_plan
from analytics_studio.store.pq_facts import ConvertFacts, convert_facts_query

TYPES = list(pq_plan.CONVERT_PLANNED_TYPES)


def make_store(tmp_path, cells: list[Any], table: str = "t"):
    tmp_path.mkdir(parents=True, exist_ok=True)
    store = DuckStore(str(tmp_path / "s.db"))
    store.create_table(table, [("id", "text"), ("v", "text")])
    if cells:
        store.append_rows(table, [[f"r{i}", c] for i, c in enumerate(cells)])
    return store


def read(store: DuckStore, target: str, table: str = "t", column: str = "v",
         run_cap: int = pq_facts.CONVERT_RUN_CAP, **kw: Any) -> ConvertFacts:
    query = convert_facts_query(table, column, target)
    return query.read(
        store.execute(query.counts_sql), lambda: store.execute(f"{query.odd_sql} LIMIT {run_cap + 1}"),
        run_cap=run_cap, **kw,
    )


def engine_converts(cell: str, target: str) -> bool:
    try:
        transformations._convert_value(cell, target, 1, "v")
    except transformations.TransformationError:
        return False
    return True


def test_the_cap_is_one_million_distinct_odd_cells_and_is_the_default():
    import inspect

    assert pq_facts.CONVERT_RUN_CAP == 1_000_000
    assert inspect.signature(pq_facts.ConvertFactsQuery.read).parameters["run_cap"].default == 1_000_000


def test_only_the_five_rewriting_types_have_facts():
    for target in ("text", "time", "any", "number", "Date", ""):
        with pytest.raises(ValueError):
            convert_facts_query("t", "v", target)


def test_counts_for_a_date_column_separate_empty_safe_error_and_odd_cells(tmp_path):
    cells = ["2026-01-05", " 2026-01-05 ", "", "", "x", "2026-02-30", "20260105",
             "Error: Cannot convert value 'x' in row 3 of column 'v' to date."]
    store = make_store(tmp_path, cells)
    query = convert_facts_query("t", "v", "date")
    assert store.execute(query.counts_sql) == [(6, 2, 2, 1)]  # non-empty, empty, safe_ok, already an error cell
    facts = read(store, "date")
    assert (facts.table, facts.column, facts.target) == ("t", "v", "date")
    assert (facts.non_empty, facts.empty, facts.safe_ok, facts.already_error) == (6, 2, 2, 1)
    # distinct odd cells: "x", "2026-02-30" and the error text fail (3); "20260105" converts on this Python or not
    assert facts.unusual + facts.fails == 4
    assert facts.fails >= 3 and facts.unusual == (1 if engine_converts("20260105", "date") else 0)
    assert facts.capped is False


@pytest.mark.parametrize("target,cell", [
    ("datetime", "2026-01-05T10:00:00+04:00"),
    ("datetime", "2026-01-05 10:00:00.5"), ("datetime", "2026-01-05 10:00:00.1234567"), ("whole_number", "5.0"),
    ("whole_number", "1e3"), ("whole_number", "1_000"), ("whole_number", "9223372036854775807"),
    ("whole_number", "\t5"), ("decimal_number", ".5"), ("decimal_number", "5."), ("decimal_number", "1e3"),
    ("decimal_number", "0.0000001"), ("decimal_number", "1234567890123456789012345678901"),
    ("boolean", "\ttrue"), ("boolean", "true "),
])
def test_a_cell_the_engine_converts_outside_the_safe_form_is_an_unusual_form(tmp_path, target, cell):
    assert engine_converts(cell, target)
    store = make_store(tmp_path, [cell, "x"])
    facts = read(store, target)
    assert facts.unusual == 1 and facts.fails == 1 and facts.inexact == 0 and facts.safe_ok == 0
    assert facts.unusual_samples == (cell,)


@pytest.mark.parametrize("target,cell", [
    ("date", "x"), ("date", "2026-02-30"), ("date", "0000-01-01"), ("date", "2026-01-05T23:00:00-05:00"),
    ("date", "2026-01-05T10:00:00Z"), ("datetime", "2026-01-05 25:00"),
    ("whole_number", "9223372036854775808"), ("whole_number", "-9223372036854775809"), ("whole_number", "1 2"),
    ("whole_number", "NaN"), ("decimal_number", "1.000,50"), ("decimal_number", "Infinity"), ("decimal_number", "1e"),
    ("boolean", "yes"), ("boolean", "1"), ("boolean", "tru"),
])
def test_a_cell_the_engine_cannot_convert_is_a_failing_cell_and_not_unusual(tmp_path, target, cell):
    assert not engine_converts(cell, target)
    store = make_store(tmp_path, [cell, "zz"])
    facts = read(store, target)
    assert facts.unusual == 0 and facts.fails == 2 and facts.inexact == 0
    assert facts.unusual_samples == ()


@pytest.mark.parametrize("cell", ["naïve", "it's", "a\\b", "x" * 121, "日本", "tab\there", "line\nbreak", "é"])
def test_a_failing_cell_is_a_fail_and_not_inexact_whatever_its_text(tmp_path, cell):
    # Option B (plan 13.11): the reader no longer asks whether the error text is writable; `inexact` stays 0.
    assert not engine_converts(cell, "boolean")
    store = make_store(tmp_path, [cell, "true"])
    facts = read(store, "boolean")
    assert (facts.fails, facts.inexact, facts.unusual, facts.safe_ok) == (1, 0, 0, 1)


def test_two_failing_cells_of_120_and_121_characters_are_two_fails_with_no_inexact_count(tmp_path):
    store = make_store(tmp_path, ["x" * 120, "x" * 121])
    facts = read(store, "boolean")
    assert (facts.fails, facts.inexact) == (2, 0)


@pytest.mark.parametrize("target,cell", [
    ("date", "2026-01-05"), ("date", " 2026-01-05 "),
    ("datetime", "2026-01-05 10:00:00.000"), ("datetime", "0001-01-01"), ("whole_number", "+5"),
    ("whole_number", "-0"), ("whole_number", "000000000000000007"), ("whole_number", " 12 "),
    ("decimal_number", "007"), ("decimal_number", "-0.00"), ("decimal_number", "0.000001"),
    ("decimal_number", "123456789012345678901234567890.123456789012345678901234567890"), ("boolean", "TRUE"),
    ("boolean", " fAlSe "),
])
def test_safe_cells_are_counted_as_safe_ok_and_never_read_as_odd(tmp_path, target, cell):
    assert engine_converts(cell, target)
    store = make_store(tmp_path, [cell])
    query = convert_facts_query("t", "v", target)
    assert store.execute(query.counts_sql) == [(1, 0, 1, 0)]
    facts = read(store, target)
    assert (facts.safe_ok, facts.unusual, facts.fails) == (1, 0, 0)


def test_the_odd_scan_is_not_started_when_every_non_empty_cell_is_safe():
    query = convert_facts_query("t", "v", "boolean")

    def odd_rows():
        raise AssertionError("the odd cells must not be read")

    facts = query.read([(3, 1, 3, 0)], odd_rows)
    assert (facts.non_empty, facts.empty, facts.safe_ok, facts.unusual, facts.fails) == (3, 1, 3, 0, 0)


def test_every_classification_agrees_with_the_engine_over_a_corpus(tmp_path):
    corpus = {
        "date": ["2026-01-05", "20260105", "2026-W01-1", "2026-01-05T10:00:00+04:00", "x", "2026-02-30", "", "é"],
        "datetime": ["2026-01-05 10:00", "2026-01-05T10:00:00Z", "2026-01-05 10:00:00.5", "x", "2026-01-05 25:00"],
        "whole_number": ["5", "5.0", "1e3", "x", "9223372036854775808", " 7 ", "٣", "1_000", "0x10"],
        "decimal_number": ["5", ".5", "5.", "1e3", "x", "0.0000001", "1,5", "NaN", " 7 ", "٣"],
        "boolean": ["true", "False", "yes", " TRUE ", "\ttrue", "falſe", "1", "t"],
    }
    for target, cells in corpus.items():
        store = make_store(tmp_path / target, cells)
        facts = read(store, target)
        for_odd = [c for c in cells if c != "" and pq_plan_safe(store, target, c) is False]
        parses = {c for c in for_odd if engine_converts(c, target)}
        fails = {c for c in for_odd if not engine_converts(c, target)}
        assert (facts.unusual, facts.fails) == (len(parses), len(fails)), target
        assert facts.empty == cells.count("")


def pq_plan_safe(store: DuckStore, target: str, cell: str) -> bool:
    """The store's own safe test for one cell (the SQL of the plan)."""
    sql = f"SELECT {pq_plan.convert_safe_sql(target, 'c')} FROM (SELECT ? AS c)"
    return bool(store.execute(sql, [cell])[0][0])


def test_each_distinct_cell_is_classified_once(monkeypatch):
    calls: list[str] = []
    real = transformations._convert_value

    def counting(value, *args):
        calls.append(value)
        return real(value, *args)

    monkeypatch.setattr(transformations, "_convert_value", counting)
    query = convert_facts_query("t", "v", "boolean")
    facts = query.read([(5, 0, 0, 0)], lambda: [("x",), ("y",), ("x",), ("x",), ("y",)])
    assert sorted(calls) == ["x", "y"]
    assert facts.fails == 2


def test_the_counts_row_must_have_four_numbers():
    query = convert_facts_query("t", "v", "date")
    for rows in ([], [(1, 2, 3)], [(1, 2, 3, 4, 5)], [(1, 2, 3, 4), (1, 2, 3, 4)]):
        with pytest.raises(ValueError):
            query.read(rows, lambda: [])


def test_a_row_of_the_odd_query_must_hold_exactly_one_cell():
    query = convert_facts_query("t", "v", "date")
    with pytest.raises(ValueError):
        query.read([(1, 0, 0, 0)], lambda: [("x", "y")])


def test_the_reader_stops_at_the_cap_and_says_so(tmp_path):
    store = make_store(tmp_path, [f"j{i}" for i in range(20)])
    facts = read(store, "date", run_cap=5)
    assert facts.capped is True
    assert facts.fails == 5  # the cells before the cap, a lower bound


def test_the_cap_counts_distinct_cells_not_cells(tmp_path):
    store = make_store(tmp_path, ["N/A"] * 50 + ["-"] * 50 + ["x"] * 50)
    facts = read(store, "date", run_cap=3)
    assert facts.capped is False and facts.fails == 3
    store2 = make_store(tmp_path / "b", ["N/A", "-", "x", "y"])
    assert read(store2, "date", run_cap=3).capped is True


def test_a_cap_of_zero_caps_at_the_first_odd_cell(tmp_path):
    store = make_store(tmp_path, ["x"])
    assert read(store, "date", run_cap=0).capped is True
    assert read(make_store(tmp_path / "b", ["2026-01-05"]), "date", run_cap=0).capped is False


def test_the_scan_stops_at_cap_plus_one_rows():
    query = convert_facts_query("t", "v", "date")
    seen: list[int] = []

    def odd_rows():
        for i in range(10):
            seen.append(i)
            yield (f"j{i}",)

    facts = query.read([(10, 0, 0, 0)], odd_rows, run_cap=4)
    assert facts.capped and len(seen) == 5


def test_the_odd_query_returns_each_distinct_odd_cell_once_and_keeps_case_apart(tmp_path):
    store = make_store(tmp_path, ["x", "x", "X", "x", "", "2026-01-05"])
    query = convert_facts_query("t", "v", "date")
    assert sorted(r[0] for r in store.execute(query.odd_sql)) == ["X", "x"]


def test_a_set_cancel_flag_stops_the_loop_with_the_import_cancel_exception(tmp_path):
    store = make_store(tmp_path, ["x", "y"])
    flag = threading.Event()
    flag.set()
    with pytest.raises(ImportCancelledError):
        read(store, "date", cancel=flag)


def test_a_cancel_callable_is_accepted_and_stops_the_loop_part_way():
    query = convert_facts_query("t", "v", "date")
    seen: list[str] = []
    state = {"n": 0}

    def cancel() -> bool:
        state["n"] += 1
        return state["n"] > 3

    def odd_rows():
        for i in range(10):
            seen.append(f"j{i}")
            yield (f"j{i}",)

    with pytest.raises(ImportCancelledError):
        query.read([(10, 0, 0, 0)], odd_rows, cancel=cancel)
    assert 0 < len(seen) < 10


def test_a_cancel_that_is_set_raises_before_the_counts_are_used():
    query = convert_facts_query("t", "v", "date")
    with pytest.raises(ImportCancelledError):
        query.read([], lambda: [], cancel=lambda: True)  # bad counts would raise ValueError if looked at first


@pytest.mark.parametrize("bad", [True, 1, "yes", object()])
def test_a_cancel_that_is_a_plain_value_raises_a_clear_type_error(bad):
    query = convert_facts_query("t", "v", "date")
    with pytest.raises(TypeError):
        query.read([(0, 0, 0, 0)], lambda: [], cancel=bad)


def test_a_flag_that_is_not_set_changes_nothing(tmp_path):
    store = make_store(tmp_path, ["x", "2026-01-05"])
    assert read(store, "date", cancel=threading.Event()) == read(store, "date")


def test_the_odd_generator_is_closed_when_the_scan_stops():
    query = convert_facts_query("t", "v", "date")
    closed: list[bool] = []

    def odd_rows():
        try:
            for i in range(100):
                yield (f"j{i}",)
        finally:
            closed.append(True)

    query.read([(100, 0, 0, 0)], odd_rows, run_cap=2)
    assert closed == [True]


def test_an_empty_table_and_a_table_of_empty_cells_give_zero_odd_facts(tmp_path):
    for target in TYPES:
        facts = read(make_store(tmp_path / target, []), target)
        assert (facts.non_empty, facts.empty, facts.safe_ok, facts.unusual, facts.fails) == (0, 0, 0, 0, 0)
        facts = read(make_store(tmp_path / (target + "e"), ["", "", ""]), target)
        assert (facts.non_empty, facts.empty, facts.unusual, facts.fails) == (0, 3, 0, 0)


def test_a_null_cell_is_empty_and_is_not_an_odd_cell(tmp_path):
    store = make_store(tmp_path, [None, "", "x"])
    facts = read(store, "date")
    assert (facts.non_empty, facts.empty, facts.fails) == (1, 2, 1)


def test_a_cell_with_a_final_newline_is_not_safe_although_python_dollar_would_accept_it(tmp_path):
    store = make_store(tmp_path, ["true\n", "5\n", "2026-01-05\n"])
    for target, cell in (("boolean", "true\n"), ("whole_number", "5\n"), ("date", "2026-01-05\n")):
        facts = read(make_store(tmp_path / target, [cell]), target)
        assert facts.safe_ok == 0, target
        assert facts.unusual == 1  # the engine strips the newline and converts it
    assert store is not None


def test_cells_that_start_with_the_engines_error_text_are_counted_even_when_they_are_odd(tmp_path):
    text = "Error: Cannot convert value 'x' in row 1 of column 'v' to whole_number."
    store = make_store(tmp_path, [text, "5", "Error: Cannot convert value"])
    facts = read(store, "whole_number")
    assert facts.already_error == 2


def test_the_facts_name_the_table_the_column_and_the_target(tmp_path):
    tmp_path.mkdir(parents=True, exist_ok=True)
    store = DuckStore(str(tmp_path / "s.db"))
    store.create_table("other", [("id", "text"), ("w w", "text")])
    store.append_rows("other", [["r0", "5"]])
    facts = read(store, "whole_number", table="other", column="w w")
    assert (facts.table, facts.column, facts.target, facts.safe_ok) == ("other", "w w", "whole_number", 1)
