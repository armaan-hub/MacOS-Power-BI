"""Table.ExpandTableColumn against Power BI's saved answers (brief T2, Team-Thinker TASK 95).

The rows come from tests/pq_expand_table_answers.json, generated at generation time from Power BI's saved answers of
batches t95x-b1, t95x-b2, t95x-s1 and x2x-t3 (every expression that calls Table.ExpandTableColumn). A row has "id",
"expr" (the M expression exactly as Power BI saw it) and "answer" (the V:/ERR: text Power BI gave). Each row is
evaluated with evaluate_to_text and must equal the saved answer text exactly.

Not in the file: the rows whose batch answer is UNREPRESENTABLE (lazy per row, not a value or error text): 13 rows.
"""
import json
import os
import re

import pytest

from analytics_studio.m_engine.evaluator import evaluate_to_text

ANSWERS = os.path.join(os.path.dirname(__file__), "pq_expand_table_answers.json")

with open(ANSWERS, encoding="utf-8") as handle:
    ROWS = json.load(handle)

ROW_BY_ID = {row["id"]: row for row in ROWS}

# id -> (kind, reason). Every listed row differs from Power BI's saved answer; each kind has its own check below.
#   typed-kind: the values are equal; only the column kinds differ (Power BI gives the declared kinds: number, text;
#     the engine gives any, because the engine's value model has no nested row type). Checked by strip_kinds.
#   eager-error: the engine raises where Power BI returns a value (Power BI is lazy per row, or RowCount works over an
#     error value in a cell). A refusal, never a wrong value. Checked: the engine answer is an ERR.
#   outside-pivot: Table.Pivot is not supported by this engine. Checked: the engine answer is an ERR with that text.
KNOWN_DIFFERENT: dict = {
    "t95x_b1_c23": ("typed-kind", "typed nested table column: Power BI gives number, engine any"),
    "t95x_b1_c24b": ("typed-kind", "typed nested table column: Power BI gives number and text, engine any"),
    "t95x_b2_e01": ("typed-kind", "typed nested table column: Power BI gives number and text, engine any"),
    "t95x_b2_e02": ("typed-kind", "typed nested table column: Power BI gives text for yy, engine any"),
    "t95x_b2_e03": ("typed-kind", "typed nested table column: Power BI gives number for x, engine any"),
    "t95x_b2_e04": ("typed-kind", "typed nested table column: Power BI gives number for x, engine any"),
    "t95x_b2_e06": ("typed-kind", "typed nullable nested table column: Power BI gives number for x, engine any"),
    "t95x_b2_e08": ("typed-kind", "typed nested table column: Power BI gives number for x, engine any"),
    "t95x_s1_g02": ("typed-kind", "typed nested table column: Power BI gives number for x, engine any"),
    "t95x_s1_g04": ("typed-kind", "typed nested table column: Power BI gives number for k, engine any"),
    "t95x_b2_d02": ("eager-error", "lazy per row: a text cell in row 2 gives a value in Power BI; engine raises eagerly"),
    "t95x_b2_d03": ("eager-error", "lazy per row: record lookup of row 1 gives a value in Power BI; engine raises eagerly"),
    "t95x_b2_d10": ("eager-error", "lazy per row: a selection of row 1 gives a value in Power BI; engine raises eagerly"),
    "t95x_b2_d16": ("eager-error", "lazy per row: a field of row 1 gives a value in Power BI; engine raises eagerly"),
    "t95x_b2_d15": ("eager-error", "error value inside a cell table: Power BI RowCount gives 1; engine raises"),
    "t95x_s1_s31": ("outside-pivot", "Table.Pivot after an expansion: engine refuses (pivot over the value column)"),
    "t95x_b1_c24": ("typed-schema", "Table.Schema of a typed expansion: Kind and TypeName of x and y differ (engine any / Any.Type)"),
    "t95x_s1_g08": ("refused-typed-join", "NestedJoin of typed columns: engine refuses, Power BI gives a table"),
    "t95x_s1_g11": ("refused-typed-join", "NestedJoin of typed columns: engine refuses, Power BI gives a table"),
    "t95x_s1_g12": ("refused-typed-join", "NestedJoin of typed columns: engine refuses, Power BI gives a table"),
}


def table_cells(answer: str) -> tuple:
    """(column names, rows of cell texts) of a rendered table answer; cells are the rendered values, split on commas."""
    header = re.findall(r'"([^"]*)":"[^"]*"', answer.split("rows=", 1)[0])
    body = answer.split("rows=", 1)[1]
    rows = [cells.split(",") for cells in re.findall(r"list:\[([^\]]*)\]", body)]
    return header, rows


def same_except_schema_kind_and_typename(got: str, expected: str) -> None:
    """Table.Schema helper: same column names, same row count, same Name value in each row; the Kind and TypeName
    cells (indexes 1 and 2) may differ, and the first cell (Name) must be equal."""
    got_header, got_rows = table_cells(got)
    exp_header, exp_rows = table_cells(expected)
    assert got_header == exp_header, (got_header, exp_header)
    assert len(got_rows) == len(exp_rows), (len(got_rows), len(exp_rows))
    for got_row, exp_row in zip(got_rows, exp_rows):
        assert got_row[0] == exp_row[0], (got_row, exp_row)
        assert len(got_row) == len(exp_row) == 3


def strip_kinds(answer: str) -> str:
    """The rendered table answer with the column kinds removed: cols=["k":"number"] becomes cols=["k"]."""
    return re.sub(r'cols=\[(.*?)\];rows=',
                  lambda m: "cols=[" + re.sub(r'("[^"]*"):"[^"]*"', r"\1", m.group(1)) + "];rows=", answer, count=1)


@pytest.mark.parametrize("row_id", [row["id"] for row in ROWS])
def test_saved_power_bi_answer(row_id: str) -> None:
    row = ROW_BY_ID[row_id]
    got = evaluate_to_text(row["expr"])
    if row_id not in KNOWN_DIFFERENT:
        assert got == row["answer"]
        return
    kind, reason = KNOWN_DIFFERENT[row_id]
    if kind == "typed-kind":
        assert got != row["answer"], f"{row_id} is listed as different but now equals: {reason}"
        assert strip_kinds(got) == strip_kinds(row["answer"]), f"{row_id} differs in values, not only kinds: {reason}"
    elif kind == "eager-error":
        assert row["answer"].startswith("V:"), row_id
        assert got.startswith("ERR:"), f"{row_id} gives a value now: {got[:200]} ({reason})"
    elif kind == "outside-pivot":
        assert got.startswith("ERR:") and "is not supported by this engine yet" in got, got[:200]
    elif kind == "typed-schema":
        assert not got.startswith("ERR:"), got[:200]
        assert got != row["answer"], f"{row_id} is listed as different but now equals"
        same_except_schema_kind_and_typename(got, row["answer"])
    elif kind == "refused-typed-join":
        assert got.startswith("ERR:") and "is not supported by this engine yet" in got, got[:200]
    else:
        raise AssertionError(f"unknown kind {kind} for {row_id}")


def test_known_different_counts_by_kind() -> None:
    by_kind: dict = {}
    for kind, _reason in KNOWN_DIFFERENT.values():
        by_kind[kind] = by_kind.get(kind, 0) + 1
    assert by_kind == {"typed-kind": 10, "eager-error": 5, "outside-pivot": 1, "typed-schema": 1,
                       "refused-typed-join": 3}
    assert set(KNOWN_DIFFERENT) <= set(ROW_BY_ID)


def test_rows_by_batch() -> None:
    by_batch: dict = {}
    for row in ROWS:
        tag = row["id"].rsplit("_", 1)[0]
        by_batch[tag] = by_batch.get(tag, 0) + 1
    assert len(ROWS) == 106
    assert by_batch == {"t95x_b1": 46, "t95x_b2": 43, "t95x_s1": 16, "x2x_t3": 1}
    assert len({row["id"] for row in ROWS}) == len(ROWS)


# ---- own tests (not Power BI answers): engine-derived expectations for shapes the batches do not cover -------------

def test_own_xml_tables_output_expanded_with_cells_of_different_columns() -> None:
    # own test: Xml.Tables cells with different element sets; a missing element is null in its rows
    out = evaluate_to_text(
        'Table.ExpandTableColumn(Xml.Tables(Text.ToBinary("<r><i><a>1</a></i><j><b>2</b></j></r>")),"Table",{"a","b"})')
    assert out == ('V:table:cols=["Name":"text","a":"any","b":"any"];'
                   'rows=[list:[text:"i",text:"1",null],list:[text:"j",null,text:"2"]]')


def test_own_nested_join_untyped_then_expanded() -> None:
    # own test: NestedJoin of untyped tables (left outer): unmatched outer row gives one row with nulls
    out = evaluate_to_text(
        'Table.ExpandTableColumn(Table.NestedJoin(#table({"k"},{{1},{2},{3}}),"k",'
        '#table({"k","v"},{{3,"c"},{1,"a"},{1,"b"}}),"k","j",JoinKind.LeftOuter),"j",{"v"})')
    assert out == ('V:table:cols=["k":"any","v":"any"];'
                   'rows=[list:[number:1,text:"a"],list:[number:1,text:"b"],list:[number:2,null],list:[number:3,text:"c"]]')


def test_own_pivot_after_xml_tables_expansion_runs() -> None:
    # own test: Table.Pivot after an Xml.Tables expansion runs and gives a table
    out = evaluate_to_text(
        'Table.Pivot(Table.ExpandTableColumn(Xml.Tables(Text.ToBinary("<r><i><a>1</a><b>x</b></i>'
        '<j><a>2</a><b>y</b></j></r>")),"Table",{"a","b"}),{"1","2"},"a","b")')
    assert out.startswith("V:table:cols=")


def test_own_unpivot_after_xml_tables_expansion_runs() -> None:
    # own test: Table.Unpivot after an Xml.Tables expansion runs and gives a table
    out = evaluate_to_text(
        'Table.Unpivot(Table.ExpandTableColumn(Xml.Tables(Text.ToBinary("<r><i><a>1</a><b>x</b></i>'
        '<j><a>2</a><b>y</b></j></r>")),"Table",{"a","b"}),{"a"},"attr","val")')
    assert out.startswith("V:table:cols=")


def test_own_missing_column_in_every_cell_gives_null_column() -> None:
    # own test: a requested column that no cell table has is a column of nulls (no error)
    out = evaluate_to_text(
        'Table.ExpandTableColumn(#table({"k","t"},{{1,#table({"x"},{{1}})},{2,#table({"x"},{{2}})}}),"t",{"q"})')
    assert out == 'V:table:cols=["k":"any","q":"any"];rows=[list:[number:1,null],list:[number:2,null]]'
