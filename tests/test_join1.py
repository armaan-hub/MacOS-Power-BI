"""JOIN1: Table.Join, Table.NestedJoin and Table.ExpandTableColumn against Power BI's saved answers.

Replays tests/pq_join_answers.json (481 rows; the 25 unrepresentable probes are not in the file). A row must equal the
saved Power BI answer, except the explicit engine gaps below: a join over an unbuffered Table.Sort result, a non-Dynamic
join algorithm, key equality comparers, and Table.FromColumns over a computed list. A gap must say so. Rows in
PENDING_PASS2 are known mismatches for the Table.Sort order work (xfail strict, so they flip when fixed).
"""

import dataclasses
import itertools
import random
import re

import pytest

from analytics_studio.m_engine import evaluate_to_text
from analytics_studio.m_engine import join_order as J
from analytics_studio.m_engine import values as V
import json
import os

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
with open(os.path.join(_ROOT, "tests", "pq_join_answers.json"), encoding="utf-8") as fh:
    ROWS = json.load(fh)

GAP_MARKERS = ("is not supported by this engine yet", "sorted without Table.Buffer")
PENDING_PASS2 = set()  # JOIN1 pass 2 done: Table.Sort ties above 16 rows follow the introsort
_ALGORITHM_GAP = re.compile(r"JoinAlgorithm\.(SortMerge|LeftHash|RightHash|LeftIndex|RightIndex)")


def _gap_eligible(row: dict) -> bool:
    """Rows whose Power BI answer the engine may refuse as a gap: sort-before-join inputs, non-Dynamic algorithms,
    key equality comparers, and Table.FromColumns (its computed-list column types are not measured)."""
    m = row["m"]
    return ("Table.Sort" in m or "sort" in row["id"] or bool(_ALGORITHM_GAP.search(m))
            or "{Comparer." in m or "Comparer.Ordinal" in m or "Comparer.OrdinalIgnoreCase" in m
            or "Table.FromColumns" in m)


def _params():
    for row in ROWS:
        marks = []
        if row["id"] in PENDING_PASS2:
            marks.append(pytest.mark.xfail(strict=True, reason="JOIN1 pass 2: Table.Sort introsort order"))
        yield pytest.param(row, id=row["id"], marks=marks)


@pytest.mark.parametrize("row", list(_params()))
def test_power_bi_answer(row):
    got = evaluate_to_text(row["m"])
    if got == row["answer"]:
        return
    if _gap_eligible(row) and any(marker in got for marker in GAP_MARKERS):
        return
    assert got == row["answer"]


# ---- typed unit tests against the measured model -------------------------------------------------------

_KIND_NAMES = ["Inner", "LeftOuter", "RightOuter", "FullOuter", "LeftAnti", "RightAnti"]


def _table_text(columns, rows):
    cells = ", ".join("{" + ", ".join(_cell(v) for v in row) + "}" for row in rows)
    cols = ", ".join(f"{name} = {typ}" for name, typ in columns)
    return f"#table(type table [{cols}], {{{cells}}})"


def _cell(v):
    if v is None:
        return "null"
    if isinstance(v, str):
        return '"' + v + '"'
    return repr(v)


def _text_cell(v):
    return "null" if v is None else f'text:"{v}"'


def _expected_rows_text(left_keys, right_keys, kind):
    """The ToRows text of the join the model gives: Power BI order, one row per model pair."""
    rows = []
    for i, j in J.join_pairs(left_keys, right_keys, kind):
        lrow = [_text_cell(left_keys[i - 1]), f"number:{i}"] if i is not None else ["null", "null"]
        rrow = [_text_cell(right_keys[j - 1]), _text_cell(f"R{j}")] if j is not None else ["null", "null"]
        rows.append("list:[" + ",".join(lrow + rrow) + "]")
    return "V:list:[" + ",".join(rows) + "]"


@pytest.mark.parametrize("kind", _KIND_NAMES)
@pytest.mark.parametrize("keys", [
    (["a", "b", "c", "d"], ["c", "e", "a", "z", "b"]),  # unique keys on both sides
    (["a", "a", "b", "c", "a"], ["a", "b", "b", "z"]),  # duplicate keys on both sides
    ([None, "a", None, "b"], [None, "b", "q", None]),  # null keys match null
    ([], ["x", "y"]),  # empty left
    (["x", "y"], []),  # empty right
    ([], []),  # both empty
])
def test_engine_join_rows_match_model(kind, keys):
    left_keys, right_keys = keys
    left = _table_text([("k", "text"), ("id", "Int64.Type")], [(k, i + 1) for i, k in enumerate(left_keys)])
    right = _table_text([("k2", "text"), ("b", "text")], [(k, f"R{j + 1}") for j, k in enumerate(right_keys)])
    text = evaluate_to_text(
        f"Table.ToRows(Table.Join({left}, {{\"k\"}}, {right}, {{\"k2\"}}, JoinKind.{kind}))")
    assert text == _expected_rows_text(left_keys, right_keys, kind)


def test_nan_key_never_matches():
    pairs = J.join_pairs([("nan", "L", 0), "a", ("nan", "L", 2)], ["a", ("nan", "R", 0)], "Inner")
    assert pairs == [(2, 1)]
    assert J.join_pairs([("nan", "L", 0)], [("nan", "R", 0)], "FullOuter") == [(None, 1), (1, None)]


def test_model_order_is_lockstep_then_major_rest():
    # left longer: prefix is min+1 rows of each table, then the rest of the left table in table order
    pairs = J.join_pairs(["a", "b", "c", "d"], ["c", "a"], "LeftOuter")
    assert pairs == [(1, 2), (3, 1), (2, None), (4, None)]


def test_nested_left_outer_keeps_left_order_without_expand():
    rows = J.nested_rows(["a", "b", "c"], ["c", "a", "a"], "LeftOuter")
    assert rows == [(1, [2, 3]), (2, []), (3, [1])]


def test_sorted_input_join_is_physical():
    # Table.Sort feeding Table.Join: the sort is physical (model: sort both sides, then the plain join)
    text = evaluate_to_text(
        "Table.ToRows(Table.Join(Table.Sort(#table(type table [k = text, id = Int64.Type], {{\"b\", 1}, {\"a\", 2}}), "
        "{\"k\"}), \"k\", #table(type table [k2 = text, b = text], {{\"a\", \"R\"}}), \"k2\"))")
    assert text == 'V:list:[list:[text:"a",number:2,text:"a",text:"R"]]'


def test_buffer_removes_the_sort_tag_for_joins():
    text = evaluate_to_text(
        "Table.ToRows(Table.Join(Table.Buffer(Table.Sort(#table(type table [k = text, id = Int64.Type], "
        "{{\"b\", 1}, {\"a\", 2}}), {\"k\"})), \"k\", #table(type table [k2 = text, b = text], {{\"a\", \"R\"}}), \"k2\"))")
    assert text == 'V:list:[list:[text:"a",number:2,text:"a",text:"R"]]'


def test_comparer_list_is_explicit_gap_and_bare_function_is_type_error():
    gap = evaluate_to_text(
        "Table.ToRows(Table.Join(#table(type table [k = text], {{\"a\"}}), \"k\", #table(type table [k2 = text], "
        "{{\"a\"}}), \"k2\", JoinKind.Inner, JoinAlgorithm.Dynamic, {Comparer.Ordinal}))")
    assert "not supported by this engine yet" in gap
    bad = evaluate_to_text(
        "Table.ToRows(Table.Join(#table(type table [k = text], {{\"a\"}}), \"k\", #table(type table [k2 = text], "
        "{{\"a\"}}), \"k2\", JoinKind.Inner, JoinAlgorithm.Dynamic, Comparer.OrdinalIgnoreCase))")
    assert "We cannot convert a value of type Function to type List." in bad
