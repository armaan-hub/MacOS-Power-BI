"""Table.ExpandTableColumn against Power BI's saved answers, second set (MF2 brief, Team-Thinker TASK 98).

The rows come from tests/pq_expand_table_answers_2.json, generated at generation time from Power BI's saved answers of
the fresh batches x0..x5 and y (every expression that calls Table.ExpandTableColumn; 14 non-expansion rows and 5
UNREPRESENTABLE rows are not in the file). A row has "id", "expr" and "answer" (Power BI's V:/ERR: text).

Every row must equal its saved answer, except the rows in KNOWN_DIFFERENT (each kind has its own check below).
A list or other non-table cell: Power BI is lazy per row (some accesses give values) and expands a list like a table;
the engine raises the same conversion error as before, and counts it as an engine gap (so try ... otherwise, a script
step and a custom column refuse instead of storing a fallback). Own tests (not Power BI answers) are marked "own test".
"""
import json
import os
import re

import pytest

from analytics_studio.m_custom_column import MFormulaRefused, compile_m_formula, evaluate_m_formula
from analytics_studio.m_engine import values as V
from analytics_studio.m_engine.evaluator import evaluate_to_text
from analytics_studio.m_script_step import _run
from analytics_studio.transformations import TransformationError

ANSWERS = os.path.join(os.path.dirname(__file__), "pq_expand_table_answers_2.json")

with open(ANSWERS, encoding="utf-8") as handle:
    ROWS = json.load(handle)

ROW_BY_ID = {row["id"]: row for row in ROWS}

REFUSAL = "is not supported by this engine yet"

# id -> (kind, reason). Every listed row differs from Power BI's saved answer.
#   outside-refusal: NestedJoin with a join kind other than LeftOuter, or Table.Pivot: the engine refuses. Checked: ERR
#     with the engine-gap text.
#   nestedjoin-null-kind: the requested column that no table cell has comes from Table.NestedJoin: Power BI's kind is
#     "null", the engine's is "any"; the values are equal. Checked: strip_kinds (header rows) or the Kind cell text.
#   sort-tie-after-expand: Table.Sort over an expanded table with descending key ties: the same rows in another order.
#     Checked: the same header and the same multiset of rows.
#   lazy-or-list-cell: a cell of the expanded column that is not a table and not null (list, record, text, number,
#     logical, date, binary). Power BI gives a value for some accesses; the engine raises the conversion error and
#     counts an engine gap. Checked: ERR, and the engine-gap counter moved.
KNOWN_DIFFERENT: dict = {
    "j00": ("outside-refusal", "NestedJoin of kind LeftAnti: engine refuses (only LeftOuter is measured)"),
    "j01": ("outside-refusal", "NestedJoin of kind RightOuter: engine refuses"),
    "j02": ("outside-refusal", "NestedJoin of kind LeftAnti: engine refuses"),
    "j03": ("outside-refusal", "NestedJoin of kind FullOuter: engine refuses"),
    "p00": ("outside-refusal", "Table.Pivot after an expansion with key ordering: engine refuses"),
    "j05": ("nestedjoin-null-kind", "requested column zz of a NestedJoin with no matching row: Power BI kind null"),
    "j06": ("nestedjoin-null-kind", "requested column zz of a NestedJoin (Inner): Power BI kind null"),
    "j07": ("nestedjoin-null-kind", "requested column zz of a NestedJoin (LeftOuter): Power BI kind null"),
    "n0": ("nestedjoin-null-kind", "requested column zz of a NestedJoin, Table.Schema kind: Power BI null"),
    "n2": ("nestedjoin-null-kind", "Table.Schema of a NestedJoin expansion: Power BI kind null for zz"),
    "p03": ("sort-tie-after-expand", "Table.Sort descending over expanded rows with key ties: same rows, other order"),
    "c00": ("lazy-or-list-cell", "list cell in RowCount: Power BI counts the list as a table (2 rows)"),
    "c04": ("lazy-or-list-cell", "date cell in ColumnNames: Power BI gives the column names (lazy)"),
    "c05": ("lazy-or-list-cell", "logical cell in ColumnNames: Power BI gives the column names (lazy)"),
    "y0a": ("lazy-or-list-cell", "list cell in RowCount: Power BI gives 3"),
    "y0b": ("lazy-or-list-cell", "list cell in ColumnNames: Power BI gives the names (lazy)"),
    "y0e": ("lazy-or-list-cell", "list cell, selected row: Power BI gives the row (lazy)"),
    "y1a": ("lazy-or-list-cell", "empty list cell in RowCount: Power BI gives 2"),
    "y1b": ("lazy-or-list-cell", "empty list cell in ColumnNames: Power BI gives the names (lazy)"),
    "y1c": ("lazy-or-list-cell", "empty list cell, field of row 1: Power BI gives a value (lazy)"),
    "y1d": ("lazy-or-list-cell", "empty list cell, record of row 2: Power BI gives a value (lazy)"),
    "y1e": ("lazy-or-list-cell", "empty list cell, selected row: Power BI gives the row (lazy)"),
    "y2a": ("lazy-or-list-cell", "list cell in RowCount: Power BI gives 3"),
    "y2b": ("lazy-or-list-cell", "list cell in ColumnNames: Power BI gives the names (lazy)"),
    "y2c": ("lazy-or-list-cell", "list cell, field of row 1: Power BI gives a value (lazy)"),
    "y2d": ("lazy-or-list-cell", "list cell, record of row 2: Power BI gives a value (lazy)"),
    "y2e": ("lazy-or-list-cell", "list cell, selected row: Power BI gives the row (lazy)"),
    "y3b": ("lazy-or-list-cell", "record cell in ColumnNames: Power BI gives the names (lazy)"),
    "y3e": ("lazy-or-list-cell", "record cell, selected row: Power BI gives the row (lazy)"),
    "y4b": ("lazy-or-list-cell", "text cell in ColumnNames: Power BI gives the names (lazy)"),
    "y4e": ("lazy-or-list-cell", "text cell, selected row: Power BI gives the row (lazy)"),
    "y5b": ("lazy-or-list-cell", "number cell in ColumnNames: Power BI gives the names (lazy)"),
    "y5e": ("lazy-or-list-cell", "number cell, selected row: Power BI gives the row (lazy)"),
    "y6b": ("lazy-or-list-cell", "logical cell in ColumnNames: Power BI gives the names (lazy)"),
    "y6e": ("lazy-or-list-cell", "logical cell, selected row: Power BI gives the row (lazy)"),
    "y7b": ("lazy-or-list-cell", "date cell in ColumnNames: Power BI gives the names (lazy)"),
    "y7e": ("lazy-or-list-cell", "date cell, selected row: Power BI gives the row (lazy)"),
    "y8b": ("lazy-or-list-cell", "binary cell in ColumnNames: Power BI gives the names (lazy)"),
    "y8e": ("lazy-or-list-cell", "binary cell, selected row: Power BI gives the row (lazy)"),
    "y9a": ("lazy-or-list-cell", "nested list cell in RowCount: Power BI gives 2"),
    "y9b": ("lazy-or-list-cell", "nested list cell in ColumnNames: Power BI gives the names (lazy)"),
    "y9d": ("lazy-or-list-cell", "nested list cell, record of row 2: Power BI gives a value (lazy)"),
    "y9e": ("lazy-or-list-cell", "nested list cell, selected row: Power BI gives the row (lazy)"),
}


def strip_kinds(answer: str) -> str:
    """The rendered table answer with the column kinds removed: cols=["k":"number"] becomes cols=["k"]."""
    return re.sub(r'cols=\[(.*?)\];rows=',
                  lambda m: "cols=[" + re.sub(r'("[^"]*"):"[^"]*"', r"\1", m.group(1)) + "];rows=", answer, count=1)


def table_rows(answer: str) -> list:
    """The row texts of a rendered table answer (each list:[...] item)."""
    body = answer.split("rows=", 1)[1]
    return re.findall(r"list:\[[^\]]*\]", body)


def evaluate_counting_gaps(source: str) -> tuple:
    """(answer text, number of engine gaps counted while evaluating it)."""
    before = V.engine_gap_count()
    answer = evaluate_to_text(source)
    return answer, V.engine_gap_count() - before


@pytest.mark.parametrize("row_id", [row["id"] for row in ROWS])
def test_saved_power_bi_answer(row_id: str) -> None:
    row = ROW_BY_ID[row_id]
    if row_id not in KNOWN_DIFFERENT:
        assert evaluate_to_text(row["expr"]) == row["answer"], row_id
        return
    kind, reason = KNOWN_DIFFERENT[row_id]
    got, gaps = evaluate_counting_gaps(row["expr"])
    assert got != row["answer"], f"{row_id} is listed as different but now equals: {reason}"
    if kind == "outside-refusal":
        assert got.startswith("ERR:") and REFUSAL in got, got[:200]
    elif kind == "nestedjoin-null-kind":
        if row_id == "n2":
            assert got == row["answer"].replace('text:"null"', 'text:"any"'), got[:300]
        else:
            assert strip_kinds(got) == strip_kinds(row["answer"]), f"{row_id} differs in values: {reason}"
    elif kind == "sort-tie-after-expand":
        assert got.split("rows=", 1)[0] == row["answer"].split("rows=", 1)[0], row_id
        assert sorted(table_rows(got)) == sorted(table_rows(row["answer"])), f"{row_id}: rows differ, not only order"
    elif kind == "lazy-or-list-cell":
        assert row["answer"].startswith("V:"), row_id
        assert got.startswith("ERR:"), f"{row_id} gives a value now: {got[:200]} ({reason})"
        assert gaps > 0, f"{row_id}: the refused cell is not counted as an engine gap"
    else:
        raise AssertionError(f"unknown kind {kind} for {row_id}")


def test_row_and_kind_counts() -> None:
    by_kind: dict = {}
    for kind, _reason in KNOWN_DIFFERENT.values():
        by_kind[kind] = by_kind.get(kind, 0) + 1
    assert by_kind == {"outside-refusal": 5, "nestedjoin-null-kind": 5, "sort-tie-after-expand": 1,
                       "lazy-or-list-cell": 32}
    assert len(ROWS) == 218
    assert len({row["id"] for row in ROWS}) == len(ROWS)
    assert set(KNOWN_DIFFERENT) <= set(ROW_BY_ID)


# ---- own tests (not Power BI answers): the engine-gap refusal for non-table cells ----------------------------------

@pytest.mark.parametrize("source", [
    'let T=#table({"k","t"},{{1,"txt"}}) in Table.RowCount(Table.ExpandTableColumn(T,"t",{"x"}))',
    'let T=#table({"k","t"},{{1,{1,2}}}) in Table.RowCount(Table.ExpandTableColumn(T,"t",{"x"}))',
    'let T=#table({"k","t"},{{1,[x=1]}}) in Table.RowCount(Table.ExpandTableColumn(T,"t",{"x"}))',
])
def test_own_non_table_cell_refuses_with_the_conversion_text_and_counts_a_gap(source: str) -> None:
    # own test: text, list and record cells each give the conversion error and count an engine gap
    got, gaps = evaluate_counting_gaps(source)
    assert got.startswith("ERR:Expression.Error: We cannot convert"), got
    assert gaps >= 1


def test_own_try_otherwise_does_not_hide_the_gap_in_a_script_step() -> None:
    # own test: the script step refuses (TransformationError) instead of storing 0
    script = ('let Src = Src, R = try Table.RowCount(Table.ExpandTableColumn(#table({"k","t"},{{1,"txt"}}),'
              '"t",{"x"})) otherwise 0 in #table({"n"},{{R}})')
    with pytest.raises(TransformationError) as info:
        _run(script, "Src", ["a"], ["number"], [(V.Number(1.0),)])
    assert REFUSAL in str(info.value)


def test_own_try_otherwise_does_not_hide_the_gap_in_a_custom_column() -> None:
    # own test: a custom column with try ... otherwise over a text cell is refused, not stored as 0
    compiled = compile_m_formula('try Table.RowCount(Table.ExpandTableColumn(#table({"k","t"},{{1,"txt"}}),'
                                 '"t",{"x"})) otherwise 0')
    with pytest.raises(MFormulaRefused):
        evaluate_m_formula(compiled, {"a": 1})


def test_own_table_only_column_still_works_without_a_gap() -> None:
    # own test: a column of table cells expands as before and counts no gap
    got, gaps = evaluate_counting_gaps(
        'let T=#table({"k","t"},{{1,#table({"x"},{{9}})},{2,#table({"x"},{{8},{7}})}}) '
        'in Table.ExpandTableColumn(T,"t",{"x"})')
    assert got == 'V:table:cols=["k":"any","x":"any"];rows=[list:[number:1,number:9],list:[number:2,number:8],list:[number:2,number:7]]'
    assert gaps == 0


def test_own_null_cell_gives_one_row_of_nulls_without_a_gap() -> None:
    # own test: a null cell is one row of nulls, not an engine gap
    got, gaps = evaluate_counting_gaps('let T=#table({"k","t"},{{1,null}}) in Table.ExpandTableColumn(T,"t",{"x"})')
    assert got == 'V:table:cols=["k":"any","x":"any"];rows=[list:[number:1,null]]'
    assert gaps == 0
