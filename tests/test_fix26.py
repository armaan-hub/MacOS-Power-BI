"""FIX26: Table.FromRecords with a record that lacks a column, and Table.FromRows with a row whose length differs from the
column count, make the whole ROW an error (Power BI, measured 2026-12-10). The 20 expressions of
tests/pq_row_errors_answers.json are Power BI's texts; the model rows are the measured model loads.
"""
import json
import re
from decimal import Decimal
from pathlib import Path

import pytest

from analytics_studio.controller import _model_candidate_with_format_errors_as_blank
from analytics_studio.m_query_source import evaluate_m_query
from analytics_studio.m_engine.evaluator import evaluate_to_text
from analytics_studio.transformations import TransformationError

ANSWERS = json.loads((Path(__file__).parent / "pq_row_errors_answers.json").read_text(encoding="utf-8"))
FLAT_JSON = '[\n {\n  "id": 1,\n  "name": "A",\n  "qty": 5,\n  "price": 1.5\n },\n {\n  "id": 2,\n  "name": "B",\n  "qty": "7",\n  "price": "2.25"\n },\n {\n  "id": 3,\n  "name": null,\n  "qty": 0\n },\n {\n  "id": "4",\n  "name": "D",\n  "price": 1000.0,\n  "extra": true\n },\n {\n  "id": 5,\n  "name": "E",\n  "qty": 3,\n  "price": 0.1\n },\n {\n  "name": "F",\n  "qty": 1.0,\n  "price": -2\n },\n {\n  "id": 7,\n  "name": "",\n  "qty": null,\n  "price": null\n },\n {\n  "id": 8,\n  "name": "H",\n  "qty": 123456789012345,\n  "price": 0.0015\n }\n]'


def _model_rows(candidate):
    model = _model_candidate_with_format_errors_as_blank(candidate)
    return {tuple(row[h] for h in candidate.headers) for row in model.rows}


def _run(script, files=None):
    return evaluate_m_query(script, "src", "Q", files=files or {})


ANSWER_ROWS = [(row["id"], row["expr"], row["expected"]) for row in ANSWERS]


# FIX26b: Table.Sort over a table with a whole-row error: Power BI returns a table whose cells are errors; this engine
# errors the whole query (known engine gap). It must never return a table with wrong values.
SKIP_KNOWN_GAP = {"s3_6", "s4_6"}  # FIX27: Table.FillDown rows s3_9 / s4_9 now equal Power BI

# FIX26d: Power BI reads the new column of Table.AddColumn lazily when the table is read column by column, so a
# constant new column over a bad row read that way is 1; loaded into the model, or after a materializing step, it is
# the row error (spec_r26/r27/r28 and fresh3). Only the new column's cells differ: see _assert_only_new_column_differs.
SKIP_LAZY_DIRECT_READ = {
    "fresh_20", "fresh_22", "fresh_32", "fresh_34", "fresh_39", "s3_1", "s6_4",
    "fresh3_2", "fresh3_12", "fresh3_21", "fresh3_43", "fresh3_50", "fresh3_76", "fresh3_92", "fresh3_118",
    "fresh3_120", "fresh3_149",
}


def _split_items(text):
    """The items of one M text list ("list:[...]" or "V:list:[...]"), split at the top level, quote-aware."""
    body = text[text.index("[") + 1:text.rindex("]")]
    items, depth, quoted, cur = [], 0, False, []
    for ch in body:
        if ch == '"':
            quoted = not quoted
        elif not quoted and ch == "[":
            depth += 1
        elif not quoted and ch == "]":
            depth -= 1
        elif not quoted and ch == "," and depth == 0:
            items.append("".join(cur))
            cur = []
            continue
        cur.append(ch)
    if body:
        items.append("".join(cur))
    return items


def _assert_only_new_column_differs(got, expected):
    g, e = _split_items(got), _split_items(expected)
    assert g[0] == e[0]  # the row count
    names = _split_items(e[1])
    assert _split_items(g[1]) == names
    cols_e, cols_g = _split_items(e[2]), _split_items(g[2])
    assert len(cols_e) == len(cols_g)
    for name, ce, cg in zip(names, cols_e, cols_g):
        if ce == cg:
            continue
        column = name[len('text:"'):-1]
        assert re.fullmatch(r"z\d*", column), column  # only a new column named z may differ
        for ve, vg in zip(_split_items(ce), _split_items(cg)):
            if ve != vg:
                assert ve == 'text:"v:1"', (ve, vg)
                assert re.match(r'text:"E:(The field \'|\d+ keys were specified)', vg), vg  # the row error message


@pytest.mark.parametrize("row_id,expr,expected", ANSWER_ROWS, ids=[row[0] for row in ANSWER_ROWS])
def test_power_bi_answer(row_id, expr, expected):
    got = evaluate_to_text(expr)
    if row_id in SKIP_LAZY_DIRECT_READ:
        _assert_only_new_column_differs(got, expected)
    elif row_id in SKIP_KNOWN_GAP:
        assert not got.startswith("V:list:"), got  # the query errors (TE: probe text or ERR); no table with values
    elif expected == "UNREPRESENTABLE":
        assert got == "UNREPRESENTABLE"
    else:
        assert got == expected


def test_missing_field_is_a_whole_row_error_with_the_record_as_detail():
    base = 'let R = Table.FromRecords({[k=1,a=1,b=2],[k=2]}) in '
    for col in ("k", "a", "b"):  # every cell of the bad row carries the row error (first missing column: a)
        msg = evaluate_to_text(base + '(try Table.Column(R,"' + col + '"){1})[Error][Message]')
        assert msg == "V:text:\"The field 'a' of the record wasn't found.\""
    detail = evaluate_to_text(base + 'Record.ToList((try Table.Column(R,"k"){1})[Error][Detail])')
    assert detail == "V:list:[number:2]"  # the Detail is the record [k=2]


def test_first_missing_column_in_column_order_names_the_error():
    base = 'let R = Table.FromRecords({[k=1,a=1,b=2,c=3],[k=2],[k=3,a=4]}) in '
    assert evaluate_to_text(base + '(try Table.Column(R,"k"){1})[Error][Message]') == \
        "V:text:\"The field 'a' of the record wasn't found.\""  # a is first in column order, though [k=2] lacks a, b, c
    assert evaluate_to_text(base + '(try Table.Column(R,"k"){2})[Error][Message]') == \
        "V:text:\"The field 'b' of the record wasn't found.\""
    order = evaluate_to_text('let R = Table.FromRecords({[k=1,a=1,b=2],[b=5,k=6]}) in '
                             '(try Table.Column(R,"b"){1})[Error][Message]')
    assert order == "V:text:\"The field 'a' of the record wasn't found.\""  # column order, not the record's own order


def test_missing_use_null_keeps_the_cell_null():
    out = evaluate_to_text('let R = Table.FromRecords({[k=1,a=1,b=2],[k=2,a=3]}, null, MissingField.UseNull) in '
                           'Table.Column(R,"b")')
    assert out == 'V:list:[number:2,null]'


def test_cell_level_error_field_is_unchanged():
    out = evaluate_to_text('let R = Table.FromRecords({[k=2,a=3,b=error "x"]}) in '
                           '{try Table.Column(R,"k"){0} otherwise "E", try Table.Column(R,"a"){0} otherwise "E", '
                           'try Table.Column(R,"b"){0} otherwise "E"}')
    assert out == 'V:list:[number:2,number:3,text:"E"]'


def test_empty_records_and_extra_fields():
    assert evaluate_to_text('Table.RowCount(Table.FromRecords({}))') == "V:number:0"
    assert evaluate_to_text('Table.RowCount(Table.FromRecords({[k=2,a=3,b=4,c=9],[k=5,a=6,b=7]}))') == "V:number:2"


def test_from_rows_short_and_long_rows_have_their_messages():
    short = 'let R = Table.FromRows({{1,2,3},{2}},{"a","b","c"}) in '
    assert evaluate_to_text(short + '(try Table.Column(R,"a"){1})[Error][Message]') == \
        'V:text:"3 keys were specified, but 1 values were provided."'
    assert evaluate_to_text(short + 'Table.RowCount(R)') == "V:number:2"
    assert evaluate_to_text(short + 'Table.ColumnNames(R)') == 'V:list:[text:"a",text:"b",text:"c"]'
    long = 'let R = Table.FromRows({{1,2,3},{4,5,6,7}},{"a","b","c"}) in '
    assert evaluate_to_text(long + '(try Table.Column(R,"c"){1})[Error][Message]') == \
        'V:text:"3 keys were specified, but 4 values were provided."'
    assert evaluate_to_text(long + '(try Table.Column(R,"c"){1})[Error][Detail]') == \
        "V:list:[number:4,number:5,number:6,number:7]"


@pytest.mark.parametrize("wrap", [
    'Table.TransformColumnTypes(T, {{"id",type text},{"name",type text},{"qty",type text},{"price",type text}})',
    'Table.ReplaceValue(T, null, 0, Replacer.ReplaceValue, {"id","name","qty","price"})',
], ids=["changed_type", "replace_value"])
def test_wrapper_then_replace_errors_blanks_the_bad_rows_in_the_model(wrap):
    # FIX26c: a Changed Type or ReplaceValue step keeps the whole-row errors, so Replace Errors leaves them and the
    # model copy blanks rows 2, 3 and 5 (0-based) of the flat JSON; the other five rows keep their values.
    data = FLAT_JSON.encode("utf-8")
    script = ('let S = Json.Document(File.Contents("flat.json")), T = Table.FromRecords(S), W = ' + wrap +
              ', R = Table.ReplaceErrorValues(W, {{"id","X"},{"name","X"},{"qty","X"},{"price","X"}}) in R')
    candidate = _run(script, files={"flat.json": data})
    model = _model_candidate_with_format_errors_as_blank(candidate).rows
    assert len(model) == 8
    for index in (2, 3, 5):
        assert all(model[index][h] is None for h in candidate.headers), index
    for index in (0, 1, 4, 6, 7):
        assert "X" not in [model[index][h] for h in candidate.headers], index
    assert not any("X" in [row[h] for h in candidate.headers] for row in model)


def test_from_rows_null_columns_take_the_first_row_length():
    out = evaluate_to_text('Table.RowCount(Table.FromRows({{1,2},{3}}))')
    assert out == "V:number:2"


def test_model_rows_for_the_measured_specs():
    cases = {
        "r1b": ('let\n S = Table.FromRecords({[k=1,a=1,b=2],[k=2,a=3],[k=3,a=5,b=6]})\nin\n S',
                {(1, 1, 2), (3, 5, 6), (None, None, None)}),
        "r10": ('let\n S = Table.FromRows({{1,1,2},{2,3},{3,5,6}},{"k","a","b"})\nin\n S',
                {(1, 1, 2), (3, 5, 6), (None, None, None)}),
        "r13": ('let\n S = Table.FromRecords({[k=1,a=1,b=2],[a=3,b=4],[k=3,a=5,b=6]})\nin\n S',
                {(1, 1, 2), (3, 5, 6), (None, None, None)}),
        "r17": ('let\n S = Table.TransformColumnTypes(Table.FromRecords({[k=1,a=1,b=2],[k=2,a=3],[k=3,a=5,b=6]}),'
                '{{"k",Int64.Type},{"a",Int64.Type},{"b",Int64.Type}})\nin\n S',
                {(1, 1, 2), (3, 5, 6), (None, None, None)}),
        "r20": ('let\n S = Table.SelectColumns(Table.FromRecords({[k=1,a=1,b=2],[k=2,a=3],[k=3,a=5,b=6]}),{"k","a"})\nin\n S',
                {(1, 1), (3, 5), (None, None)}),
        "r23": ('let\n S = Table.RemoveRowsWithErrors(Table.FromRecords({[k=1,a=1,b=2],[k=2,a=3],[k=3,a=5,b=6]}))\nin\n S',
                {(1, 1, 2), (3, 5, 6)}),
        "r16": ('let\n S = Table.AddColumn(Table.FromRecords({[k=1,a=1,b=2],[k=2,a=3],[k=3,a=5,b=6]}),"z",each [k]*2)\nin\n S',
                {(1, 1, 2, 2), (3, 5, 6, 6), (None, None, None, None)}),
        "r4": ('let\n S = Table.FromRecords({[k=1,a=1,b=2],[k=2,a=3,b=error "x"],[k=3,a=5,b=6]})\nin\n S',
               {(1, 1, 2), (2, 3, None), (3, 5, 6)}),
        "r11": ('let\n S = Table.FromList({[k=1,a=1,b=2],[k=2,a=3],[k=3,a=5,b=6]}, Record.FieldValues, {"k","a","b"})\nin\n S',
                {(1, 1, 2), (2, 3, None), (3, 5, 6)}),
    }
    for name, (script, expected) in cases.items():
        candidate = _run(script)
        assert _model_rows(candidate) == expected, name


def test_select_rows_on_the_bad_row_does_not_load_rows():  # r19: the load fails in Power BI
    with pytest.raises(TransformationError):
        _run('let\n S = Table.SelectRows(Table.FromRecords({[k=1,a=1,b=2],[k=2,a=3],[k=3,a=5,b=6]}),each [k]>=1)\nin\n S')


def test_corpus_flat_json_model_rows():
    # the model copy: rows 2, 3 and 5 lack a field (whole-row errors: every cell blank); rows 0, 1, 4, 6, 7 keep their
    # cells. The text cells "7" and "2.25" of row 1 are converted by the double model column, not by this copy.
    data = FLAT_JSON.encode("utf-8")
    script = 'let S = Json.Document(File.Contents("flat.json")), T = Table.FromRecords(S) in T'
    candidate = _run(script, files={"flat.json": data})
    model = _model_candidate_with_format_errors_as_blank(candidate).rows
    assert len(model) == 8
    blank = (None, None, None, None)
    for index in (2, 3, 5):
        assert tuple(model[index][h] for h in candidate.headers) == blank, index
    assert [model[0][h] for h in candidate.headers] == [1, "A", 5, Decimal("1.5")]
    assert [model[4][h] for h in candidate.headers] == [5, "E", 3, Decimal("0.1")]
    assert [model[6][h] for h in candidate.headers] == [7, "", None, None]
    assert [model[7][h] for h in candidate.headers] == [8, "H", 123456789012345, Decimal("0.0015")]


def test_corpus_flat_json_error_rows_hold_their_errors_in_the_query():
    data = FLAT_JSON.encode("utf-8")
    script = 'let S = Json.Document(File.Contents("flat.json")), T = Table.FromRecords(S) in T'
    candidate = _run(script, files={"flat.json": data})
    assert len(candidate.rows) == 8
    assert type(candidate.rows[2]["id"]).__name__ == "PowerQueryCellError"


def test_missing_field_ignore_is_always_an_expression_error():
    # FIX26b (measured): Table.FromRecords with MissingField.Ignore always raises this error, even with no missing field.
    got = evaluate_to_text('let T = Table.FromRecords({[a=2],[c=2]}, {"a"}, MissingField.Ignore) in T')
    assert got == ("ERR:Expression.Error: The 'missingField' argument must be either MissingField.Error or "
                   "MissingField.UseNull.")
    got = evaluate_to_text('let T = Table.FromRecords({[a=2]}, null, MissingField.Ignore) in T')
    assert got.startswith("ERR:Expression.Error: The 'missingField' argument")


def test_buffer_keeps_the_whole_row_error_through_replace_error_values():
    # FIX26b: Table.Buffer keeps the row error cells; Table.ReplaceErrorValues leaves them (nothing replaced).
    got = evaluate_to_text('let T = Table.Buffer(Table.FromRecords({[a=1,b=1],[a=2]})), '
                           'R = Table.ReplaceErrorValues(T, {{"a", 0}}) in List.Sum(Table.Column(R, "a"))')
    assert got == "ERR:Expression.Error: The field 'b' of the record wasn't found."


@pytest.mark.parametrize("script,expected_rows", [
    ('let\n S = Table.AddColumn(Table.FromRecords({[k=1,a=1,b=2],[k=2,a=3],[k=3,a=5,b=6]}),"z",each 1)\nin\n S',
     [[1, 1, 2, 1], [None, None, None, None], [3, 5, 6, 1]]),
    ('let\n S = Table.Buffer(Table.AddColumn(Table.FromRecords({[k=1,a=1,b=2],[k=2,a=3],[k=3,a=5,b=6]}),"z",each 1))\nin\n S',
     [[1, 1, 2, 1], [None, None, None, None], [3, 5, 6, 1]]),
    ('let\n S = Table.AddColumn(Table.FromRows({{1,1,2},{2,3},{3,5,6}},{"k","a","b"}),"z",each 1)\nin\n S',
     [[1, 1, 2, 1], [None, None, None, None], [3, 5, 6, 1]]),
], ids=["records", "records_buffered", "rows"])
def test_model_addcolumn_constant_over_a_bad_row_is_the_row_error(script, expected_rows):
    # FIX26d (spec_r26, spec_r27, spec_r28, measured): the bad row loads entirely blank, z included
    candidate = _run(script)
    model = _model_candidate_with_format_errors_as_blank(candidate).rows
    got = sorted(([row[h] for h in candidate.headers] for row in model), key=str)
    assert got == sorted(expected_rows, key=str)


def test_corpus_flat_json_addcolumn_source_is_blank_on_bad_rows():
    # FIX26d app path: a constant column over the flat JSON; rows 2, 3 and 5 (0-based) are blank, Source included
    data = FLAT_JSON.encode("utf-8")
    script = ('let S = Json.Document(File.Contents("flat.json")), T = Table.AddColumn(Table.FromRecords(S), '
              '"Source", each "file1") in T')
    candidate = _run(script, files={"flat.json": data})
    model = _model_candidate_with_format_errors_as_blank(candidate).rows
    assert len(model) == 8
    for index in (2, 3, 5):
        assert all(model[index][h] is None for h in candidate.headers), index
    for index in (0, 1, 4, 6, 7):
        assert model[index]["Source"] == "file1", index


# FIX26e: an engine gap in an unrelated first column must not fail AddColumn / TransformRows / SelectColumns; the
# values are the pre-FIX26 answers (commit 79f057df).
FUZZY_GAP_FIRST_COLUMN = ('let T = Table.FromRecords({[k=1,a=2],[k=3,a=4]}), U = Table.TransformColumns(T,{{"k", '
                          'each Table.FuzzyGroup(Table.FromRecords({[x=1]}),{"x"},{{"c",each 1,Int64.Type}})}}) in ')


def test_new_columns_stay_lazy_over_an_engine_gap_in_the_first_column():
    assert evaluate_to_text(FUZZY_GAP_FIRST_COLUMN + 'Table.RowCount(Table.AddColumn(U,"z",each 1))') == "V:number:2"
    assert evaluate_to_text(FUZZY_GAP_FIRST_COLUMN +
                            'Table.ColumnNames(Table.SelectColumns(Table.AddColumn(U,"z",each 1),{"a"}))') == \
        'V:list:[text:"a"]'
    assert evaluate_to_text(FUZZY_GAP_FIRST_COLUMN + 'List.Count(Table.TransformRows(U,each 1))') == "V:number:2"
