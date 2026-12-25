"""Tests for sort_rows in analytics_studio/store/pq_plan.py (slice E2a-2, part S3).

Every test compares the engine (apply_transformations, the reference) with the table the store really builds
(plan_step without facts, the facts queries on the stored table, plan_step with the facts, create_table_as_select,
the stored table read back) and with a hand-written expected order (row ids). A failing rule shows up as an
AssertionError that names what differs.
"""

from __future__ import annotations

import copy
from typing import Any

import pytest

from analytics_studio.file_import import ImportCandidate
from analytics_studio.store import DuckStore, pq_facts, pq_plan
from analytics_studio.store.base import StoreError
from analytics_studio.store.pq_facts import NumericFacts, numeric_facts_query
from analytics_studio.store.pq_plan import PlanNeedsFacts, PlanRefusal, PlanSql, plan_step
from analytics_studio.transformations import apply_transformations

HEADERS = ["id", "v"]
ENGINE_DIRECTION_TEXT = "Transformation step 1 direction must be 'asc' or 'desc'."


def sort(direction: str = "asc", column: str = "v") -> dict[str, Any]:
    return {"op": "sort_rows", "column": column, "direction": direction}


def make_store(tmp_path, cells: list[Any], name: str = "t"):
    """A store with table ``name`` holding the id column and the column "v" (one cell per row; None is NULL)."""
    store = DuckStore(str(tmp_path / f"s{len(list(tmp_path.glob('s*.db')))}.db"))
    store.create_table(name, [(h, "text") for h in HEADERS])
    if cells:
        store.append_rows(name, [[f"r{i}", c] for i, c in enumerate(cells)])
    rows = [{"id": f"r{i}", "v": c} for i, c in enumerate(cells)]
    return store, list(HEADERS), rows


def read_facts(store: DuckStore, table: str = "t", column: str = "v", run_cap: int = pq_facts.RUN_CAP) -> NumericFacts:
    query = numeric_facts_query(table, column)
    return query.read(store.execute(query.counts_sql), lambda: store.execute(query.odd_sql), run_cap=run_cap)


def run_flow(store, headers, rows, step, *, table="t", target="out", run_cap=pq_facts.RUN_CAP,
             column_type=None) -> dict[str, Any]:
    """The engine and the plan as the controller runs it: pre-check, facts, plan again, build the table."""
    out: dict[str, Any] = {}
    cand = ImportCandidate("csv", list(headers), [dict(r) for r in rows], {}, [])
    try:
        types = None if column_type is None else {"id": "text", "v": column_type}
        res = apply_transformations(cand, [copy.deepcopy(step)], initial_types=types)
        out["engine"] = ("ok", [r["id"] for r in res.rows], [[("" if r.get(h) is None else str(r.get(h))) for h in res.headers] for r in res.rows])
    except Exception as exc:
        out["engine"] = ("err", str(exc))
    if column_type == "text":  # what the controller passes for a Text column
        plan = plan_step(table, headers, copy.deepcopy(step), text_sort=True)
    else:
        plan = plan_step(table, headers, copy.deepcopy(step))
    out["pre"] = plan
    if isinstance(plan, PlanNeedsFacts):
        plan = plan_step(table, headers, copy.deepcopy(step), facts=read_facts(store, plan.table, plan.column, run_cap))
    out["plan"] = plan
    if isinstance(plan, PlanSql):
        store.create_table_as_select(target, plan.select_sql, expected_headers=plan.out_headers)
        raw = store.execute(f'SELECT "id", "v", "__rn" FROM "{target}" ORDER BY "__rn"')
        out["ids"] = [r[0] for r in raw]
        out["stored"] = [[("" if v is None else str(v)) for v in r[:-1]] for r in raw]
        out["rn"] = [r[-1] for r in raw]
        store.drop_table(target)
    return out


def assert_order(tmp_path, cells, step, want_ids: list[int], name: str = "t",
                 column_type=None) -> dict[str, Any]:
    """The engine, the store and the hand-checked order (row numbers) all agree; ``__rn`` is dense from 0."""
    store, headers, rows = make_store(tmp_path, cells, name)
    r = run_flow(store, headers, rows, step, table=name, column_type=column_type)
    want = [f"r{i}" for i in want_ids]
    assert r["engine"][0] == "ok" and r["engine"][1] == want, f"engine order {r['engine'][1:2]} != hand-checked {want} for {step!r}"
    assert isinstance(r["plan"], PlanSql), f"plan did not produce SQL for {step!r}: {r['plan']}"
    assert r["ids"] == want, f"stored order {r['ids']} != hand-checked {want} for {step!r}"
    assert r["stored"] == r["engine"][2], "stored cells differ from the engine's cells"
    assert r["rn"] == list(range(len(want))), f"__rn is not dense from 0: {r['rn'][:10]}"
    return r


def assert_named_refusal(tmp_path, cells, step, text: str) -> None:
    store, headers, rows = make_store(tmp_path, cells)
    r = run_flow(store, headers, rows, step)
    assert r["engine"][0] == "ok", f"engine answered {r['engine']}: the refusal is for a case the engine can do"
    assert isinstance(r["plan"], PlanRefusal) and not isinstance(r["plan"], PlanNeedsFacts), f"{r['plan']!r}"
    assert r["plan"].expected_error is None, f"a named refusal must not claim an engine text: {r['plan']!r}"
    assert r["plan"].reason == text, f"refusal text {r['plan'].reason!r} != {text!r}"


# ---------------------------------------------------------------------------------------------
# the facts-pending result and its pre-checks
# ---------------------------------------------------------------------------------------------

def test_a_sort_without_facts_asks_for_the_facts_of_its_column():
    for direction in ("asc", "desc"):
        res = plan_step("t", HEADERS, sort(direction))
        assert isinstance(res, PlanNeedsFacts), f"{direction}: {res!r}"
        assert (res.table, res.column, res.kind) == ("t", "v", "numeric_column")
        assert res.expected_error is None
        assert isinstance(res, PlanRefusal)  # a caller that does not know facts keeps refusing the step


def test_the_pre_check_gives_the_normal_answers_before_it_asks_for_facts():
    # a missing column: the engine's text
    res = plan_step("t", HEADERS, sort("asc", "zz"))
    assert not isinstance(res, PlanNeedsFacts) and res.expected_error == "Column 'zz' does not exist."
    # a wrong direction: the engine's text, and it comes before the missing column
    for direction in ["ASC", "ascending", "", " asc", "up", None, 5, True]:
        for column in ("v", "zz"):
            res = plan_step("t", HEADERS, {"op": "sort_rows", "column": column, "direction": direction})
            assert not isinstance(res, PlanNeedsFacts), f"{direction!r}/{column!r}: {res!r}"
            assert res.expected_error is not None, f"{direction!r}/{column!r}: {res!r}"
            assert res.expected_error == _engine_error({"op": "sort_rows", "column": column, "direction": direction})
    assert plan_step("t", HEADERS, sort("up", "zz")).expected_error == ENGINE_DIRECTION_TEXT
    # missing or extra fields
    for step in ({"op": "sort_rows", "column": "v"}, {**sort(), "extra": 1}, {"op": "sort_rows", "direction": "asc"}):
        res = plan_step("t", HEADERS, step)
        assert not isinstance(res, PlanNeedsFacts) and res.expected_error == _engine_error(step), f"{step!r}: {res!r}"
    # a store-only header refusal (no engine text) comes before the facts too
    res = plan_step("t", ["id", "__v"], sort("asc", "__v"))
    assert type(res) is PlanRefusal and res.expected_error is None and "starts with '__'" in res.reason
    res = plan_step("t", ["id", "v", "V"], sort())
    assert type(res) is PlanRefusal and res.expected_error is None and "duplicate column names" in res.reason
    # too many columns: the engine's text
    wide = [f"c{i}" for i in range(513)]
    res = plan_step("t", wide, sort("asc", "c0"))
    assert res.expected_error == "The table exceeds the 512-column import limit."


def _engine_error(step: dict[str, Any]) -> str:
    cand = ImportCandidate("csv", list(HEADERS), [{"id": "r0", "v": "1"}], {}, [])
    try:
        apply_transformations(cand, [copy.deepcopy(step)])
    except Exception as exc:
        return str(exc)
    raise AssertionError(f"the engine accepted {step!r}")


def test_other_sort_steps_stay_refused_by_name_and_a_date_filter_without_facts_needs_them():
    res = plan_step("t", HEADERS, {"op": "sort_rows_by_columns", "sorts": [{"column": "v", "direction": "asc"}]})
    assert type(res) is PlanRefusal and "unsupported operation" in res.reason
    res = plan_step("t", HEADERS, {"op": "filter_rows", "column": "v", "operator": "date_before", "value": "2026-01-01"})
    assert type(res) is PlanNeedsFacts and res.kind == "date_column"
    assert res.reason == "Filter operator 'date_before' needs a typed column; coming later"


def test_plan_step_is_pure_and_does_not_change_the_step_or_the_headers():
    step, headers = sort("desc"), list(HEADERS)
    before = (copy.deepcopy(step), list(headers))
    first = plan_step("t", headers, step)
    second = plan_step("t", headers, step)
    assert first == second and (step, headers) == before
    facts = NumericFacts("t", "v", 2, 2, None, None, 0, False)  # no store exists: the plan is still computed
    one = plan_step("t", headers, step, facts=facts)
    two = plan_step("t", headers, step, facts=facts)
    assert isinstance(one, PlanSql) and one == two and (step, headers) == before and one.facts is facts


# ---------------------------------------------------------------------------------------------
# the numeric path
# ---------------------------------------------------------------------------------------------

def test_numbers_sort_by_value_not_by_text_in_both_directions(tmp_path):
    cells = ["10", "9", "100", "2", "-3", "1.5", "0", "-10"]
    assert_order(tmp_path / "a", cells, sort("asc"), [7, 4, 6, 5, 3, 1, 0, 2])
    assert_order(tmp_path / "d", cells, sort("desc"), [2, 0, 1, 3, 5, 6, 4, 7])


def text_order(cells, direction):
    """Row numbers in plain text order; equal texts keep their original order."""
    return sorted(range(len(cells)), key=lambda i: cells[i], reverse=direction == "desc")


def test_equal_numbers_in_different_forms_keep_their_original_order_in_both_directions(tmp_path):
    cells = ["5", "5.0", "05", "+5", "-0", "0", "0.0", ".5", "5."]
    # value 0: r4 r5 r6; value .5: r7; value 5: r0 r1 r2 r3 r8
    number = "decimal_number"  # untyped, "05" makes the guessed type text
    assert_order(tmp_path / "a", cells, sort("asc"), [4, 5, 6, 7, 0, 1, 2, 3, 8], column_type=number)
    assert_order(tmp_path / "d", cells, sort("desc"), [0, 1, 2, 3, 8, 7, 4, 5, 6], column_type=number)
    for direction in ("asc", "desc"):
        assert_order(tmp_path / f"t{direction}", cells, sort(direction), text_order(cells, direction),
                     column_type="text")


def test_many_equal_numbers_keep_their_original_order_in_both_directions(tmp_path):
    cells = [("5", "5.0", "05", "6", "4.0")[i % 5] for i in range(6000)]
    ids = list(range(6000))
    fours = [i for i in ids if i % 5 == 4]
    fives = [i for i in ids if i % 5 in (0, 1, 2)]
    sixes = [i for i in ids if i % 5 == 3]
    number = "decimal_number"
    assert_order(tmp_path / "a", cells, sort("asc"), fours + fives + sixes, column_type=number)
    assert_order(tmp_path / "d", cells, sort("desc"), sixes + fives + fours, column_type=number)
    for direction in ("asc", "desc"):
        assert_order(tmp_path / f"t{direction}", cells, sort(direction), text_order(cells, direction),
                     column_type="text")


def test_empty_cells_go_first_ascending_and_last_descending_in_their_original_order(tmp_path):
    # Power BI's Sort Rows step (TASK 80): empties first when ascending, last when descending
    cells = ["3", "", None, "1", "", "2", None]
    assert_order(tmp_path / "a", cells, sort("asc"), [1, 2, 4, 6, 3, 5, 0])
    assert_order(tmp_path / "d", cells, sort("desc"), [0, 5, 3, 1, 2, 4, 6])
    text = ["b", "", None, "a", None, "", "c"]
    assert_order(tmp_path / "ta", text, sort("asc"), [1, 2, 4, 5, 3, 0, 6])
    assert_order(tmp_path / "td", text, sort("desc"), [6, 0, 3, 1, 2, 4, 5])


def test_a_column_of_only_empty_cells_is_sorted_vacuously_and_keeps_its_order(tmp_path):
    cells = ["", None, "", None]
    for direction in ("asc", "desc"):
        r = assert_order(tmp_path / direction, cells, sort(direction), [0, 1, 2, 3])
        assert r["plan"].facts.first_bad_cell is None and r["plan"].facts.non_empty == 0


def test_an_empty_table_and_a_one_row_table_sort(tmp_path):
    assert_order(tmp_path / "e", [], sort("asc"), [])
    assert_order(tmp_path / "o", ["x"], sort("desc"), [0])


def test_numbers_that_differ_only_after_the_tenth_fraction_digit_are_ordered_exactly(tmp_path):
    cells = [
        "0.000000000000000002", "0.000000000000000001", "0.000000000100000002", "0.0000000001",
        "123456789012345678", "123456789012345677", "-0.000000000000000001", "0",
    ]
    # by value: -1e-18 < 0 < 1e-18 < 2e-18 < 1e-10 < 1.00000002e-10 < 123456789012345677 < 123456789012345678
    assert_order(tmp_path / "a", cells[:2] + cells[3:4], sort("asc"), [1, 0, 2])
    r = assert_order(tmp_path / "b", cells, sort("asc"), [6, 7, 1, 0, 3, 2, 5, 4])
    assert r["ids"][0] == "r6"
    assert_order(tmp_path / "c", cells, sort("desc"), [4, 5, 2, 3, 0, 1, 7, 6])


def test_a_cell_of_spaces_is_not_empty_it_makes_the_column_text(tmp_path):
    # text order: "  " < "10" < "2" < "9"; if a cell of spaces were empty it would go last, if the column were numeric
    # the engine's error-free result would be 2, 9, 10
    cells = ["10", "9", "  ", "2"]
    assert_order(tmp_path / "a", cells, sort("asc"), [2, 0, 3, 1])
    assert_order(tmp_path / "d", cells, sort("desc"), [1, 3, 0, 2])
    r = run_flow(*make_store(tmp_path / "f", cells), sort("asc"))
    assert r["plan"].facts.first_bad_cell == "  "


def test_plain_spaces_around_a_number_are_part_of_a_numeric_column(tmp_path):
    cells = ["  10", "9  ", " 2 ", "+3", "-1"]
    assert_order(tmp_path / "a", cells, sort("asc"), [4, 2, 3, 1, 0])
    assert_order(tmp_path / "d", cells, sort("desc"), [0, 1, 3, 2, 4])


# ---------------------------------------------------------------------------------------------
# the text path
# ---------------------------------------------------------------------------------------------

def test_text_sorts_by_code_point_not_by_case_or_accent(tmp_path):
    cells = ["b", "B", "a", "A", "é", "e", "Z", "z", "É", "E"]
    # code points: A(65) B(66) E(69) Z(90) a(97) b(98) e(101) z(122) É(201) é(233)
    assert_order(tmp_path / "a", cells, sort("asc"), [3, 1, 9, 6, 2, 0, 5, 7, 8, 4])
    assert_order(tmp_path / "d", cells, sort("desc"), [4, 8, 7, 5, 0, 2, 6, 9, 1, 3])


def test_text_order_is_plain_code_point_order_beyond_the_basic_plane(tmp_path):
    # U+D7FF < U+E000 < U+FF21 < U+10000 < U+1F600 (UTF-16 order would put the last two before U+E000)
    cells = ["\U0001f600", "", "\U00010000", "Ａ", "퟿", "z", "　a"]
    assert_order(tmp_path / "a", cells, sort("asc"), [5, 6, 4, 1, 3, 2, 0])
    assert_order(tmp_path / "d", cells, sort("desc"), [0, 2, 3, 1, 4, 6, 5])


def test_text_ties_keep_their_original_order_in_both_directions(tmp_path):
    cells = ["x", "y", "x", "y", "x", "z", "y"]
    assert_order(tmp_path / "a", cells, sort("asc"), [0, 2, 4, 1, 3, 6, 5])
    assert_order(tmp_path / "d", cells, sort("desc"), [5, 1, 3, 6, 0, 2, 4])


def test_a_prefix_sorts_before_the_longer_text_and_long_texts_are_compared_to_the_end(tmp_path):
    long_a, long_b = "x" * 5000 + "a", "x" * 5000 + "b"
    cells = [long_b, "x", long_a, "x" * 5000, ""]
    assert_order(tmp_path / "a", cells, sort("asc"), [4, 1, 3, 2, 0])
    assert_order(tmp_path / "d", cells, sort("desc"), [0, 2, 3, 1, 4])


def test_digits_first_and_punctuation_follow_code_points(tmp_path):
    cells = ["1a", "~", "a1", "!", "10x", "2x", "_", "{", " a", "-"]
    # code points of the first character: " "(32) "!"(33) "-"(45) "1"(49) "2"(50) "_"(95) "a"(97) "{"(123) "~"(126)
    assert_order(tmp_path / "a", cells, sort("asc"), [8, 3, 9, 4, 0, 5, 6, 2, 7, 1])


def test_one_word_among_numbers_makes_the_whole_column_text(tmp_path):
    cells = ["10", "9", "100", "2", "abc", "1.5"]
    # as text: "1.5" < "10" < "100" < "2" < "9" < "abc"
    assert_order(tmp_path / "a", cells, sort("asc"), [5, 0, 2, 3, 1, 4])
    assert_order(tmp_path / "d", cells, sort("desc"), [4, 1, 3, 2, 0, 5])


def test_a_majority_of_numbers_does_not_make_the_column_numeric(tmp_path):
    cells = ["3", "20", "100", "7", "500", "word"]
    r = assert_order(tmp_path / "a", cells, sort("asc"), [2, 1, 0, 4, 3, 5])
    assert r["plan"].facts.first_bad_cell == "word"


def test_the_cells_in_an_unusual_number_form_do_not_stop_a_later_word_from_making_the_column_text(tmp_path):
    cells = ["1e5", "10", "1_000", "9", "abc"]
    assert_order(tmp_path / "a", cells, sort("asc"), [1, 2, 0, 3, 4])  # "10" < "1_000" < "1e5" < "9" < "abc"
    assert_order(tmp_path / "d", cells, sort("desc"), [4, 3, 0, 2, 1])


def test_words_that_python_cannot_read_as_numbers_make_a_text_column(tmp_path):
    for word in ["NaN", "Infinity", "-Infinity", "nan", "0x10", "1,5", "5%", "1e", "--5", "٣x"]:
        cells = ["10", word, "9"]
        r = run_flow(*make_store(tmp_path / f"w{abs(hash(word))}", cells), sort("asc"))
        assert r["engine"][0] == "ok" and isinstance(r["plan"], PlanSql), f"{word!r}: {r['plan']!r}"
        assert r["ids"] == r["engine"][1], f"{word!r}: stored {r['ids']} engine {r['engine'][1]}"
        assert r["plan"].facts.first_bad_cell == word


# ---------------------------------------------------------------------------------------------
# named refusals
# ---------------------------------------------------------------------------------------------

@pytest.mark.parametrize("cells", [
    ["1", "1e5", "3"], ["1", "1_000", "3"], ["1", "\t5", "3"], ["1", "5\n", "3"], ["12345678901234567890", "1"],
    ["0.1234567890123456789", "1"], ["١٢٣", "1"], ["５", "1"], [" 5\t", "1"],
])
@pytest.mark.parametrize("direction", ["asc", "desc"])
def test_a_column_of_numbers_in_an_unusual_form_without_a_word_is_refused_by_name(tmp_path, cells, direction):
    assert_named_refusal(tmp_path, cells, sort(direction), pq_plan.SORT_EXOTIC_NUMBER_TEXT)


def test_the_refusal_text_is_exact_and_names_ordering():
    assert pq_plan.SORT_EXOTIC_NUMBER_TEXT == "The column holds numbers in a form the store cannot order exactly yet."
    assert pq_plan.SORT_EXOTIC_NUMBER_TEXT != pq_plan.EXOTIC_NUMBER_TEXT
    assert pq_plan.RUN_CAP_TEXT == "The column holds too many numbers in unusual forms for the store to check yet."


def test_a_run_of_unusual_forms_over_the_cap_with_no_word_before_it_is_refused_by_name(tmp_path):
    store, headers, rows = make_store(tmp_path, ["1e5", "1e6", "1e7", "5"])
    r = run_flow(store, headers, rows, sort("asc"), run_cap=2)
    assert r["engine"][0] == "ok"
    assert isinstance(r["plan"], PlanRefusal) and r["plan"].expected_error is None
    assert r["plan"].reason == pq_plan.RUN_CAP_TEXT
    # within the cap the same column is the exotic refusal
    r = run_flow(store, headers, rows, sort("asc"), run_cap=3, target="out2")
    assert r["plan"].reason == pq_plan.SORT_EXOTIC_NUMBER_TEXT


def test_a_word_met_before_the_cap_makes_the_column_text_even_with_unusual_forms_before_it(tmp_path):
    store, headers, rows = make_store(tmp_path, ["1e5", "1e6", "abc", "1e7"])
    r = run_flow(store, headers, rows, sort("desc"), run_cap=2)
    assert isinstance(r["plan"], PlanSql)
    assert r["ids"] == r["engine"][1]


def test_the_cap_with_a_word_only_after_the_cap_is_refused_by_name_never_guessed(tmp_path):
    store, headers, rows = make_store(tmp_path, ["1e5", "1e6", "1e7", "abc"])
    r = run_flow(store, headers, rows, sort("asc"), run_cap=2)
    assert isinstance(r["plan"], PlanRefusal) and r["plan"].reason == pq_plan.RUN_CAP_TEXT


# ---------------------------------------------------------------------------------------------
# the facts the plan is given
# ---------------------------------------------------------------------------------------------

def test_the_plan_carries_the_facts_it_used(tmp_path):
    store, headers, rows = make_store(tmp_path, ["3", "1", "2"])
    facts = read_facts(store)
    res = plan_step("t", headers, sort(), facts=facts)
    assert isinstance(res, PlanSql) and res.facts is facts and res.out_headers == headers


def test_facts_for_another_table_or_column_are_refused(tmp_path):
    store, headers, rows = make_store(tmp_path, ["3", "1", "2"])
    facts = read_facts(store)
    for other in (
        NumericFacts("u", "v", 3, 3, None, None, 0, False),
        NumericFacts("t", "id", 3, 3, None, None, 0, False),
    ):
        res = plan_step("t", headers, sort(), facts=other)
        assert isinstance(res, PlanRefusal) and res.reason == pq_plan.FACTS_MISMATCH_TEXT, f"{other!r}: {res!r}"
    assert isinstance(plan_step("t", headers, sort(), facts=facts), PlanSql)


@pytest.mark.parametrize("facts", [
    NumericFacts("t", "v", 3, 2, None, "x", 0, False),  # a bad cell without its row
    NumericFacts("t", "v", 3, 2, 1, "5", 0, False),     # the cell the facts call bad is a number
    NumericFacts("t", "v", 3, 2, 1, "", 0, False),      # an empty cell is never a bad cell
    NumericFacts("t", "v", 3, 2, None, None, 0, False),  # one cell is neither safe nor counted as unusual
    NumericFacts("t", "v", 3, 3, None, None, 1, False),  # more unusual cells than there are non-safe cells
])
def test_facts_that_do_not_fit_are_refused_and_never_give_a_plan(facts):
    res = plan_step("t", HEADERS, sort(), facts=facts)
    assert isinstance(res, PlanRefusal) and not isinstance(res, PlanSql), f"{facts!r}: {res!r}"
    assert res.reason == pq_plan.FACTS_MISMATCH_TEXT and res.expected_error is None


def test_stale_facts_make_the_build_fail_loudly_and_never_sort_a_word_as_a_number(tmp_path):
    store, headers, rows = make_store(tmp_path, ["3", "1", "2"])
    facts = read_facts(store)  # all numbers: the numeric path
    store.append_rows("t", [["r3", "word"]])
    res = plan_step("t", headers, sort(), facts=facts)
    assert isinstance(res, PlanSql)
    with pytest.raises(StoreError):
        store.create_table_as_select("o", res.select_sql, expected_headers=res.out_headers)


def test_stale_facts_for_a_text_column_keep_ordering_by_the_text(tmp_path):
    store, headers, rows = make_store(tmp_path, ["10", "9", "abc"])
    facts = read_facts(store)  # a word: the text path
    res = plan_step("t", headers, sort(), facts=facts)
    store.create_table_as_select("o", res.select_sql, expected_headers=res.out_headers)
    assert [r[0] for r in store.execute('SELECT "id" FROM "o" ORDER BY "__rn"')] == ["r0", "r1", "r2"]


# ---------------------------------------------------------------------------------------------
# the table that comes out
# ---------------------------------------------------------------------------------------------

def test_headers_and_the_other_columns_are_unchanged_and_rn_is_dense(tmp_path):
    store = DuckStore(str(tmp_path / "w.db"))
    headers = ["a", "b", "c d", 'q"q']
    store.create_table("t", [(h, "text") for h in headers])
    data = [["x1", "3", "p", "u"], ["x2", "1", "q", "v"], ["x3", "2", "r", "w"], ["x4", "1", "s", "z"]]
    store.append_rows("t", data)
    step = {"op": "sort_rows", "column": "b", "direction": "asc"}
    res = plan_step("t", headers, step)
    facts_query = numeric_facts_query("t", "b")
    facts = facts_query.read(store.execute(facts_query.counts_sql), lambda: store.execute(facts_query.odd_sql))
    res = plan_step("t", headers, step, facts=facts)
    store.create_table_as_select("o", res.select_sql, expected_headers=res.out_headers)
    assert [c for c, _ in store.columns("o")] == headers
    rows = store.execute('SELECT "a", "b", "c d", "q""q", "__rn" FROM "o" ORDER BY "__rn"')
    assert [list(r[:-1]) for r in rows] == [data[1], data[3], data[2], data[0]]
    assert [r[-1] for r in rows] == [0, 1, 2, 3]


def test_the_result_order_is_the_order_the_table_is_read_in_without_any_order_by(tmp_path):
    cells = [str((i * 7919) % 5003) for i in range(5003)]
    store, headers, rows = make_store(tmp_path, cells)
    res = plan_step("t", headers, sort("desc"), facts=read_facts(store))
    store.create_table_as_select("o", res.select_sql, expected_headers=res.out_headers)
    physical = [int(r[0][1:]) for r in store.execute('SELECT "id" FROM "o"')]
    want = sorted(range(5003), key=lambda i: (-int(cells[i]), i))
    assert physical == want


def test_a_sort_after_row_dropping_steps_orders_by_the_new_positions(tmp_path):
    """The source ``__rn`` is the tie break: after rows were dropped it is the position in the derived table."""
    store, headers, rows = make_store(tmp_path, ["5", "7", "5.0", "7", "5", "3", "7.0"])
    keep = {"op": "remove_top_rows", "count": 2}
    res = plan_step("t", headers, keep)
    store.create_table_as_select("d1", res.select_sql, expected_headers=res.out_headers)
    cand = ImportCandidate("csv", list(headers), [dict(r) for r in rows], {}, [])
    d1_rows = apply_transformations(cand, [keep]).rows
    assert [r["id"] for r in d1_rows] == ["r2", "r3", "r4", "r5", "r6"]
    for direction, want in (("asc", ["r5", "r2", "r4", "r3", "r6"]), ("desc", ["r3", "r6", "r2", "r4", "r5"])):
        r = run_flow(store, headers, d1_rows, sort(direction), table="d1", target=f"o{direction}")
        assert r["engine"][1] == want and r["ids"] == want
        assert r["rn"] == [0, 1, 2, 3, 4]


def test_a_second_sort_is_stable_on_the_order_the_first_one_made(tmp_path):
    store = DuckStore(str(tmp_path / "ss.db"))
    store.create_table("t", [("id", "text"), ("v", "text"), ("w", "text")])
    data = [["r0", "b", "1"], ["r1", "a", "2"], ["r2", "b", "1.0"], ["r3", "a", "1"], ["r4", "b", "2"], ["r5", "a", "1"]]
    store.append_rows("t", data)
    headers = ["id", "v", "w"]
    rows = [dict(zip(headers, r)) for r in data]
    cand = ImportCandidate("csv", list(headers), [dict(r) for r in rows], {}, [])
    steps = [sort("asc", "v"), sort("desc", "w")]
    expected = apply_transformations(cand, [copy.deepcopy(s) for s in steps]).rows
    table = "t"
    for i, step in enumerate(steps):
        query = numeric_facts_query(table, step["column"])
        facts = query.read(store.execute(query.counts_sql), lambda: store.execute(query.odd_sql))
        res = plan_step(table, headers, step, facts=facts)
        assert isinstance(res, PlanSql)
        store.create_table_as_select(f"s{i}", res.select_sql, expected_headers=res.out_headers)
        table = f"s{i}"
    got = [r[0] for r in store.execute('SELECT "id" FROM "s1" ORDER BY "__rn"')]
    assert got == [r["id"] for r in expected]


def test_the_sort_sql_is_its_own_template_and_does_not_renumber_by_the_source_order(tmp_path):
    store, headers, rows = make_store(tmp_path, ["2", "1"])
    res = plan_step("t", headers, sort("asc"), facts=read_facts(store))
    store.create_table_as_select("o", res.select_sql, expected_headers=res.out_headers)
    assert store.execute('SELECT "id", "__rn" FROM "o" ORDER BY "__rn"') == [("r1", 0), ("r0", 1)]


def test_the_select_ends_with_the_order_by_of_the_new_position_like_every_other_plan(tmp_path):
    """Structural (the behaviour is not observable: the window already hands the rows over in sorted order, and with
    DuckDB's insertion order setting off no query order survives a CREATE TABLE AS SELECT). Every plan of this module
    ends with ORDER BY "__rn" on the NEW position, and the sort must too."""
    store, headers, rows = make_store(tmp_path, ["2", "1"])
    for direction in ("asc", "desc"):
        res = plan_step("t", headers, sort(direction), facts=read_facts(store))
        assert res.select_sql.rstrip().endswith('ORDER BY "__rn" ASC'), res.select_sql
        assert res.select_sql.count('AS "__rn"') == 1  # the position is the alias the last clause orders by
