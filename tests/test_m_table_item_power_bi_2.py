"""Table item access by record, against Power BI's saved answers, second set (MF1 brief, Part B).

The rows come from tests/pq_table_item_answers_2.json: the failing expressions of the m_t97x batches (c0..c9: 294
expressions; seed 97031 batches) that the engine did not match before the MF1 fix, a seeded sample of 120 passing rows,
and the 12 k rows (short-circuit measurements, k_out.json). Skipped (not in the file): the 3 refusals of
Table.TransformColumnTypes with `type any` and `type nullable number` (t15, t16, t17), and the rows whose saved answer is
UNREPRESENTABLE (r035, r048, r077, r108, r144, n05).

KNOWN_DIFFERENT lists r037 (lazy error in SelectRows): Power BI's answer is not recorded (UNREPRESENTABLE), so it is not
compared; the engine answer must be an ERR. It must stay small (more than six entries is a stop).

The own tests below (not Power BI answers) cover the short-circuit and index-order rules; each is marked "own test".
"""
import json
import os

import pytest

from analytics_studio.m_engine.evaluator import evaluate_to_text

ANSWERS = os.path.join(os.path.dirname(__file__), "pq_table_item_answers_2.json")

KNOWN_DIFFERENT: dict = {
    "r037": "eager-error: Power BI's answer is UNREPRESENTABLE (a lazy error in SelectRows); the engine must give an ERR",
}

with open(ANSWERS, encoding="utf-8") as handle:
    ROWS = json.load(handle)


def test_no_known_difference_beyond_the_list() -> None:
    assert len(KNOWN_DIFFERENT) <= 6
    ids = {row["id"] for row in ROWS}
    assert set(KNOWN_DIFFERENT) <= ids
    assert len({(row["id"], row["batch"]) for row in ROWS}) == len(ROWS)


@pytest.mark.parametrize("row", ROWS, ids=[row["batch"] + "/" + row["id"] for row in ROWS])
def test_matches_power_bi_saved_answer(row) -> None:
    got = evaluate_to_text(row["expr"])
    if row["id"] in KNOWN_DIFFERENT:
        assert got.startswith("ERR:"), (row["id"], got)
        return
    assert got == row["answer"], f"{row['id']}: Power BI {row['answer'][:200]} / ours {got[:200]}"


# ---- own tests (not Power BI answers): short-circuit and the scan stop (rule E) -----------------------------------

def test_own_test_error_in_non_matching_row_is_not_evaluated() -> None:
    # own test: row 1 has b raising "boom"; a=2 differs in row 1 first, so b is not evaluated there
    source = ('let T=Table.AddColumn(#table({"a"},{{1},{2}}),"b", each if [a]=1 then error "boom" else "ok") '
              'in T{[a=2,b="ok"]}')
    assert evaluate_to_text(source) == 'V:record:["a"=number:2,"b"=text:"ok"]'
    assert evaluate_to_text(source + "?") == 'V:record:["a"=number:2,"b"=text:"ok"]'


def test_own_test_field_order_decides_which_cell_is_evaluated() -> None:
    # own test: with b first, row 1 evaluates b and raises "boom"
    source = ('let T=Table.AddColumn(#table({"a"},{{1},{2}}),"b", each if [a]=1 then error "boom" else "ok") '
              'in T{[b="ok",a=2]}')
    assert evaluate_to_text(source) == "ERR:Expression.Error: boom"


def test_own_test_scan_stops_at_second_match() -> None:
    # own test: rows 1 and 2 match a=1; the error in row 3 is never reached, so the several-matches error is given
    source = ('let T=Table.AddColumn(#table({"a"},{{1},{1},{3}}),"b", each if [a]=3 then error "late" else "ok") '
              'in T{[a=1,b="ok"]}')
    assert evaluate_to_text(source) == "ERR:Expression.Error: The key matched more than one row in the table."


def test_own_test_no_match_with_optional_when_error_row_is_never_compared() -> None:
    # own test: a=9 differs in every row first, so the error in row 3 (b) is never evaluated; null with ?
    source = ('let T=Table.AddColumn(#table({"a"},{{1},{1},{3}}),"b", each if [a]=3 then error "late" else "ok") '
              'in T{[a=9,b="ok"]}?')
    assert evaluate_to_text(source) == "V:null"


# ---- own tests: index type before the receiver conversion (rule F) -----------------------------------------------

@pytest.mark.parametrize("expr, expected", [
    ("null{true}", "ERR:Expression.Error: We cannot apply an index of type Logical."),
    ('""{"1"}', "ERR:Expression.Error: We cannot apply an index of type Text."),
    ('"abc"{null}', "ERR:Expression.Error: We cannot apply an index of type Null."),
    ("#binary({1,2,3}){{1}}", "ERR:Expression.Error: We cannot apply an index of type List."),
    ('[a=1,b=2]{"1"}', "ERR:Expression.Error: We cannot apply an index of type Text."),
    ("[a=1,b=2]{true}", "ERR:Expression.Error: We cannot apply an index of type Logical."),
    ("[a=1,b=2]{{1}}?", "ERR:Expression.Error: We cannot apply an index of type List."),
    ('""{null}?', "ERR:Expression.Error: We cannot apply an index of type Null."),
    ('"abc"{true}?', "ERR:Expression.Error: We cannot apply an index of type Logical."),
    ("[a=1]{[a=1]}", "ERR:Expression.Error: We cannot convert a value of type Record to type List."),
])
def test_own_test_index_type_is_checked_before_receiver(expr: str, expected: str) -> None:
    # own test (rule F): a record index and a number index keep the receiver conversion error
    assert evaluate_to_text(expr) == expected


# ---- three-field keys with several error cells (MF2 brief, Team-Thinker TASK 98): the error of a different field ----
# The rows come from tests/pq_table_item_answers_3.json (kind "three-field-error-order"). Power BI raises the error of
# another field (eb0 / eb1) than the engine (ec0): both are errors, and they differ. Checked: both start with ERR.

ANSWERS_3 = os.path.join(os.path.dirname(__file__), "pq_table_item_answers_3.json")

with open(ANSWERS_3, encoding="utf-8") as handle:
    THREE_FIELD_ROWS = json.load(handle)


@pytest.mark.parametrize("row", THREE_FIELD_ROWS, ids=[row["id"] for row in THREE_FIELD_ROWS])
def test_three_field_error_order_is_listed_as_different(row) -> None:
    assert row["kind"] == "three-field-error-order"
    got = evaluate_to_text(row["expr"])
    assert row["answer"].startswith("ERR:Expression.Error:"), row["answer"]
    assert got.startswith("ERR:Expression.Error:"), got
    assert got != row["answer"], f"{row['id']} now equals Power BI: remove the three-field-error-order entry"
