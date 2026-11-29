"""Tests of the date facts of analytics_studio/store/pq_facts.py (slice E2a-2, part S5a).

The facts are read from a hand-built store table with the real DuckDB queries and compared with what the engine's own
date reader (``_parse_row_date_or_datetime`` and ``_to_comparable_datetime``) says about each cell.
"""

from __future__ import annotations

import threading
from typing import Any

import pytest

from analytics_studio import transformations
from analytics_studio.file_import import ImportCancelledError
from analytics_studio.store import DuckStore, pq_facts
from analytics_studio.store.pq_facts import DateFacts, date_facts_query


def make_store(tmp_path, cells: list[Any], table: str = "t"):
    tmp_path.mkdir(parents=True, exist_ok=True)
    store = DuckStore(str(tmp_path / "s.db"))
    store.create_table(table, [("id", "text"), ("v", "text")])
    if cells:
        store.append_rows(table, [[f"r{i}", c] for i, c in enumerate(cells)])
    return store


def read(store: DuckStore, table: str = "t", column: str = "v", run_cap: int = pq_facts.DATE_RUN_CAP, **kw: Any) -> DateFacts:
    query = date_facts_query(table, column)
    return query.read(
        store.execute(query.counts_sql), lambda: store.execute(f"{query.odd_sql} LIMIT {run_cap + 1}"),
        run_cap=run_cap, **kw,
    )


def engine_class(cell: str) -> str:
    parsed = transformations._parse_row_date_or_datetime(cell)
    if parsed is None:
        return "ignored"
    return "aware" if transformations._to_comparable_datetime(parsed).tzinfo is not None else "naive"


def test_the_safe_pattern_is_the_tightened_one_of_the_plan():
    assert pq_facts.SAFE_DATE_PATTERN == (
        r"^[ ]*(000[1-9]|00[1-9][0-9]|0[1-9][0-9]{2}|[1-9][0-9]{3})-[0-9]{2}-[0-9]{2}"
        r"([ T]([01][0-9]|2[0-3]):[0-9]{2}(:[0-9]{2}(\.([0-9]{3}|[0-9]{6}))?)?)?[ ]*$"
    )


def test_counts_separate_empty_safe_calendar_failures_and_unusual_cells(tmp_path):
    cells = [
        None, "", "2026-01-05", " 2026-01-05 10:00:00.123 ", "2026-02-30", "2026-01-05 23:59:60", "0000-01-01",
        "2026-01-05T24:00:00", "20260105", "abc", "2026-01-06T00:00:00Z", "   ",
    ]
    store = make_store(tmp_path, cells)
    query = date_facts_query("t", "v")
    assert store.execute(query.counts_sql) == [(10, 4, 2)]  # non-empty, safe form, safe_ok (a cell of spaces is non-empty)
    facts = read(store)
    assert (facts.table, facts.column) == ("t", "v")
    assert facts.safe_ok == 2
    # unusual non-empty cells: "0000-01-01" (year 0), hour 24, compact, word, aware, spaces
    assert (facts.odd_naive, facts.odd_aware, facts.odd_ignored, facts.capped) == (2, 1, 3, False)
    assert facts.non_empty == 10


@pytest.mark.parametrize("cell", [
    "2026-01-05", "2026-01-05 10:00", "2026-01-05T10:00", "2026-01-05 10:00:00", "2026-01-05T10:00:00.123",
    "2026-01-05 10:00:00.123456", "  2026-01-05  ", "0001-01-01", "9999-12-31 23:59:59.999999", "2024-02-29",
    "0004-02-29", "2026-01-05 00:00",
])
def test_safe_cells_are_safe_ok_and_naive_for_the_engine(tmp_path, cell):
    facts = read(make_store(tmp_path, [cell]))
    assert (facts.safe_ok, facts.odd_naive, facts.odd_aware) == (1, 0, 0)
    assert engine_class(cell) == "naive"


@pytest.mark.parametrize("cell", [
    "2026-02-30", "2026-02-29", "1900-02-29", "2026-13-01", "2026-00-10", "2026-04-31", "2026-01-05 23:59:60",
    "2026-01-05 10:60", "2026-01-05 10:00:60", "2026-06-31 10:00:00.123",
])
def test_impossible_calendar_dates_in_the_safe_form_are_dropped_like_the_engine_drops_them(tmp_path, cell):
    facts = read(make_store(tmp_path, [cell]))
    assert (facts.safe_ok, facts.odd_naive, facts.odd_aware, facts.odd_ignored) == (0, 0, 0, 0)
    assert engine_class(cell) == "ignored"


@pytest.mark.parametrize("cell", ["0000-01-01", "0000-12-31 10:00", "0000-02-29"])
def test_year_zero_is_not_safe_and_not_a_date_for_the_engine(tmp_path, cell):
    facts = read(make_store(tmp_path, [cell]))
    assert (facts.safe_ok, facts.odd_naive, facts.odd_aware, facts.odd_ignored) == (0, 0, 0, 1)
    assert engine_class(cell) == "ignored"


@pytest.mark.parametrize("cell", [
    "2026-01-05T24:00:00", "2026-01-05 24:00", "2026-12-31 24:00:00", "20260105", "2026-W01-1", "2026-01-05T10",
    "2026-01-05Z", "2026-01-06+04:00", "2026-01-05t10:00", "2026-01-05\n", "\n2026-01-05", "2026-01-05\t",
    " 2026-01-05 ", "2026-01-05 10:00:00.1", "2026-01-05 10:00:00.12", "2026-01-05 10:00:00.1234",
    "2026-01-05 10:00:00.1234567",
])
def test_unusual_forms_the_engine_reads_as_naive_are_counted_as_odd_naive(tmp_path, cell):
    if engine_class(cell) != "naive":
        pytest.skip("this Python does not read that form")
    facts = read(make_store(tmp_path, [cell]))
    assert (facts.safe_ok, facts.odd_naive, facts.odd_aware) == (0, 1, 0)


@pytest.mark.parametrize("cell", [
    "2026-01-05T10:00:00Z", "2026-01-05 10:00:00+04:00", "2026-01-05T00:00:00-05:00", "2026-01-05 10:00Z",
    "  2026-01-05T10:00:00Z ", "0001-01-01T00:00:00+23:59", "2026-01-05T10:00:00.5Z",
])
def test_cells_with_a_time_zone_are_odd_aware(tmp_path, cell):
    assert engine_class(cell) == "aware"
    facts = read(make_store(tmp_path, [cell]))
    assert (facts.safe_ok, facts.odd_naive, facts.odd_aware) == (0, 0, 1)


def test_a_date_with_only_z_or_an_offset_is_naive_for_the_engine_and_so_for_the_facts(tmp_path):
    cells = ["2026-01-05Z", "2026-01-06+04:00"]
    assert [engine_class(c) for c in cells] == ["naive", "naive"]
    facts = read(make_store(tmp_path, cells))
    assert (facts.odd_naive, facts.odd_aware) == (2, 0)


@pytest.mark.parametrize("cell", ["abc", "2026", "12345678x", "05/01/2026", "2026-1-5", "x 2026-01-05", "5", "٢٠٢٦-٠١-٠٥"])
def test_text_that_is_no_date_is_ignored_and_never_an_error(tmp_path, cell):
    facts = read(make_store(tmp_path, [cell]))
    assert (facts.safe_ok, facts.odd_naive, facts.odd_aware, facts.odd_ignored) == (0, 0, 0, 1)


def test_the_facts_agree_with_the_engine_over_a_corpus_of_forms(tmp_path):
    corpus = [
        f"{date}{sep}{h:02d}:{m:02d}{tail}"
        for date in ("2026-01-05", "0001-01-01", "9999-12-31")
        for sep in (" ", "T", "t", "_")
        for h in (0, 9, 23, 24)
        for m in (0, 59, 60)
        for tail in ("", ":00", ":60", ":59.1", ":59.123", ":59.123456", ":59.1234567", "Z", "+04:00")
    ]
    store = make_store(tmp_path, corpus)
    facts = read(store, run_cap=10_000)
    want = {"naive": 0, "aware": 0, "ignored": 0, "safe": 0}
    for cell in corpus:
        kind = engine_class(cell)
        in_safe_form = (
            cell[10] in " T" and "Z" not in cell and "+" not in cell and int(cell[11:13]) <= 23
            and len(cell.split(".", 1)[1] if "." in cell else "") in (0, 3, 6)
        )
        if in_safe_form:  # written in the safe form: a real moment is safe_ok, an impossible one (":60") is dropped
            want["safe"] += kind == "naive"
        else:
            want[kind] += 1
    assert facts.safe_ok == want["safe"]
    assert facts.odd_naive == want["naive"]
    assert facts.odd_aware == want["aware"]
    assert facts.odd_ignored == want["ignored"]
    assert facts.capped is False


def test_an_empty_table_and_a_table_of_empty_cells_give_zero_facts(tmp_path):
    for cells in ([], [None, "", None, ""]):
        facts = read(make_store(tmp_path / str(len(cells)), cells))
        assert (facts.safe_ok, facts.odd_naive, facts.odd_aware, facts.capped, facts.non_empty) == (0, 0, 0, False, 0)


def test_the_odd_cells_are_not_read_when_there_are_none():
    query = date_facts_query("t", "v")

    def boom() -> Any:
        raise AssertionError("the odd cells were read although every non-empty cell is safe")

    facts = query.read([(2, 2, 2)], boom)
    assert facts.safe_ok == 2 and facts.odd_naive == 0


def test_a_calendar_failure_alone_does_not_start_the_odd_scan():
    query = date_facts_query("t", "v")

    def boom() -> Any:
        raise AssertionError("scan started")

    # three non-empty cells, all in the safe form, one with an impossible date: nothing is "odd"
    assert query.read([(3, 3, 2)], boom).safe_ok == 2


def test_each_distinct_cell_is_parsed_once(monkeypatch):
    calls: list[str] = []
    real = transformations._parse_row_date_or_datetime

    def counting(value):
        calls.append(value)
        return real(value)

    monkeypatch.setattr(transformations, "_parse_row_date_or_datetime", counting)
    rows = [("20260105" if i % 2 else "abc",) for i in range(1000)]
    facts = date_facts_query("t", "v").read([(1000, 0, 0)], lambda: iter(rows))
    assert sorted(set(calls)) == ["20260105", "abc"] and len(calls) == 2
    # the counts are counts of DISTINCT cells: a cell that comes again is not counted again
    assert (facts.odd_naive, facts.odd_ignored) == (1, 1)


def test_the_counts_row_must_have_three_numbers():
    query = date_facts_query("t", "v")
    for bad in ([], [(1, 1)], [(1, 1, 1), (1, 1, 1)]):
        with pytest.raises(ValueError):
            query.read(bad, lambda: iter([]))


FOUR_DISTINCT = ["20260101", "20260102", "20260103", "20260104"]


def test_the_reader_stops_at_the_cap_and_says_so(tmp_path):
    store = make_store(tmp_path, FOUR_DISTINCT)
    assert read(store, run_cap=3).capped is True
    exact = read(store, run_cap=4)
    assert exact.capped is False and exact.odd_naive == 4
    for cap in (0, 1, 2):
        assert read(store, run_cap=cap).capped is True


def test_the_cap_counts_distinct_unusual_cells_not_cells(tmp_path):
    # 60 unusual cells but only 4 distinct ones: a cap of 4 is not reached, whatever the order of the rows
    store = make_store(tmp_path, FOUR_DISTINCT * 15)
    facts = read(store, run_cap=4)
    assert facts.capped is False and facts.odd_naive == 4
    assert read(store, run_cap=3).capped is True
    # the reader counts distinct cells too when a feed repeats them (it does not trust the query)
    query = date_facts_query("t", "v")
    feed = [(c,) for c in FOUR_DISTINCT * 15]
    again = query.read([(60, 0, 0)], lambda: iter(feed), run_cap=4)
    assert again.capped is False and again.odd_naive == 4


def test_the_odd_query_returns_each_distinct_unusual_cell_once(tmp_path):
    store = make_store(tmp_path, ["-"] * 50 + ["2026-01-05"] * 5 + ["N/A"] * 7 + [""] * 3 + ["20260105"] * 4)
    query = date_facts_query("t", "v")
    assert sorted(store.execute(query.odd_sql)) == [("-",), ("20260105",), ("N/A",)]
    facts = read(store, run_cap=3)
    assert (facts.capped, facts.odd_ignored, facts.odd_naive, facts.safe_ok) == (False, 2, 1, 5)


def test_110000_placeholders_beside_110000_safe_dates_are_not_capped(tmp_path):
    cells = ["-", "2026-01-05"] * 110_000
    store = make_store(tmp_path, cells)
    facts = read(store)
    assert facts.capped is False and (facts.safe_ok, facts.odd_ignored, facts.odd_naive, facts.odd_aware) == (110_000, 1, 0, 0)
    assert len(store.execute(date_facts_query("t", "v").odd_sql)) == 1


def test_the_odd_query_keeps_cells_that_differ_only_in_case_apart_under_any_collation(tmp_path):
    store = make_store(tmp_path, ["2026-01-05T10:00:00Z", "2026-01-05T10:00:00z", "2026-01-05t10:00", "2026-01-05T10:00"])
    query = date_facts_query("t", "v")
    store._conn.execute("SET default_collation='nocase'")
    try:  # the fourth cell is safe: three unusual cells, two of them differing only in case
        assert len(store.execute(query.odd_sql)) == 3
    finally:
        store._conn.execute("SET default_collation=''")


def test_the_capped_counts_are_lower_bounds_and_the_scan_stops_at_cap_plus_one():
    seen: list[int] = []

    def rows():
        for i in range(10_000):
            seen.append(i)
            yield (f"x{i}",)

    facts = date_facts_query("t", "v").read([(10_000, 0, 0)], rows, run_cap=5)
    assert facts.capped is True and facts.odd_ignored == 5
    assert len(seen) == 6  # the sixth cell was fetched, found over the cap, and the scan stopped


def test_the_real_cap_is_one_million_distinct_cells_and_is_used_by_default(tmp_path):
    assert pq_facts.DATE_RUN_CAP == 1_000_000
    store = make_store(tmp_path, ["20260105", "20260106", "20260107", "20260108", "20260109"])
    query = date_facts_query("t", "v")
    facts = query.read(store.execute(query.counts_sql), lambda: store.execute(query.odd_sql))
    assert facts.capped is False and facts.odd_naive == 5


def test_a_set_cancel_flag_stops_the_loop_with_the_import_cancel_exception(tmp_path):
    store = make_store(tmp_path, ["20260105"] * 50)
    flag = threading.Event()
    flag.set()
    with pytest.raises(ImportCancelledError):
        read(store, cancel=flag)


def test_a_cancel_callable_is_accepted_and_stops_the_loop_part_way():
    consumed: list[int] = []

    def rows():
        for i in range(1000):
            consumed.append(i)
            yield (f"2026-W01-{i}",)

    def cancel() -> bool:
        return len(consumed) >= 10

    with pytest.raises(ImportCancelledError):
        date_facts_query("t", "v").read([(1000, 0, 0)], rows, cancel=cancel)
    assert 10 <= len(consumed) <= 11


def test_a_flag_that_is_not_set_changes_nothing(tmp_path):
    store = make_store(tmp_path, ["20260105", "2026-01-05", "abc"])
    assert read(store, cancel=threading.Event()) == read(store)
    assert read(store, cancel=lambda: False) == read(store)


def test_the_odd_generator_is_closed_when_the_scan_stops():
    closed: list[bool] = []

    def rows():
        try:
            for i in range(100):
                yield (f"x{i}",)
        finally:
            closed.append(True)

    date_facts_query("t", "v").read([(100, 0, 0)], rows, run_cap=2)
    assert closed == [True]


def test_the_facts_name_the_table_and_the_column(tmp_path):
    store = make_store(tmp_path, ["2026-01-05"], table="other table")
    facts = read(store, table="other table", column="v")
    assert (facts.table, facts.column) == ("other table", "v")


def test_the_odd_query_lists_the_unusual_cells_one_value_per_row_and_no_row_position(tmp_path):
    store = make_store(tmp_path, ["2026-01-05", "zz", "", "20260105", None, "2026-01-06", "zz"])
    query = date_facts_query("t", "v")
    assert sorted(store.execute(query.odd_sql)) == [("20260105",), ("zz",)]
    assert "__rn" not in query.odd_sql


def test_a_cell_with_a_final_newline_is_not_safe_although_python_dollar_would_accept_it(tmp_path):
    store = make_store(tmp_path, ["2026-01-05\n"])
    query = date_facts_query("t", "v")
    assert store.execute(query.counts_sql) == [(1, 0, 0)]
    assert store.execute(query.odd_sql) == [("2026-01-05\n",)]
    assert read(store).odd_naive == 1


def test_a_cell_with_a_tab_or_an_nbsp_around_it_is_not_safe(tmp_path):
    store = make_store(tmp_path, ["\t2026-01-05", "2026-01-05 ", "2026-01-05\t10:00"])
    query = date_facts_query("t", "v")
    assert store.execute(query.counts_sql)[0][1:] == (0, 0)


def test_the_safe_test_counts_cells_with_plain_spaces_around_them(tmp_path):
    store = make_store(tmp_path, ["   2026-01-05   ", " 2026-01-05 10:00 "])
    assert read(store).safe_ok == 2


def test_a_cancel_flag_that_is_already_set_raises_even_when_there_are_no_unusual_cells():
    query = date_facts_query("t", "v")
    flag = threading.Event()
    flag.set()

    def boom() -> Any:
        raise AssertionError("the odd cells were read")

    with pytest.raises(ImportCancelledError):
        query.read([(2, 2, 2)], boom, cancel=flag)
    with pytest.raises(ImportCancelledError):
        query.read([(0, 0, 0)], boom, cancel=lambda: True)


def test_the_cancel_check_comes_before_the_counts_are_used():
    query = date_facts_query("t", "v")
    flag = threading.Event()
    flag.set()
    with pytest.raises(ImportCancelledError):
        query.read([], lambda: iter(()), cancel=flag)  # bad counts: the cancel answer still wins


@pytest.mark.parametrize("bad", [True, False, 1, 0, "stop", object()])
def test_a_cancel_that_is_a_plain_value_raises_a_clear_type_error(bad):
    query = date_facts_query("t", "v")
    with pytest.raises(TypeError, match="cancel must be a callable"):
        query.read([(1, 1, 1)], lambda: iter(()), cancel=bad)


def test_a_row_of_the_odd_query_must_hold_exactly_one_cell():
    query = date_facts_query("t", "v")
    with pytest.raises(ValueError, match="exactly one cell value"):
        query.read([(1, 0, 0)], lambda: iter([(1, "20260105")]))
