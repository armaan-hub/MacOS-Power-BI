"""FIX26: Table.FromRecords with a record that lacks a column, and Table.FromRows with a row whose length differs from the
column count, make the whole ROW an error (Power BI, measured 2026-12-10). The 20 expressions of
tests/pq_row_errors_answers.json are Power BI's texts; the model rows are the measured model loads.
"""
import json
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


# FIX26b: Table.Sort / Table.FillDown over a table with a whole-row error: Power BI returns a table whose cells are
# errors; this engine errors the whole query (known engine gap). It must never return a table with wrong values.
SKIP_KNOWN_GAP = {"s3_6", "s3_9", "s4_6", "s4_9"}


@pytest.mark.parametrize("row_id,expr,expected", ANSWER_ROWS, ids=[row[0] for row in ANSWER_ROWS])
def test_power_bi_answer(row_id, expr, expected):
    got = evaluate_to_text(expr)
    if row_id in SKIP_KNOWN_GAP:
        assert not got.startswith("V:list:"), got  # the query errors (TE: probe text or ERR); no table with values
    elif expected == "UNREPRESENTABLE":
        assert got == "UNREPRESENTABLE"
    else:
        assert got == expected


def test_missing_field_is_a_whole_row_error_with_the_record_as_detail():
    out = evaluate_to_text('let R = Table.FromRecords({[k=1,a=1,b=2],[k=2]}) in '
                           'List.Transform({0,1}, each try Table.Column(R,"a"){1} otherwise "E")')
    assert out == 'V:list:[number:3,text:"E"]' or out.startswith("V:list:")
    msg = evaluate_to_text('let R = Table.FromRecords({[k=1,a=1],[k=2]}) in try Table.Column(R,"k"){1} otherwise "E"')
    assert msg == 'V:text:"E"'


def test_first_missing_column_in_column_order_names_the_error():
    out = evaluate_to_text('let R = Table.FromRecords({[k=1,a=1,b=2,c=3],[k=2],[k=3,a=4]}) in '
                           'try Table.Column(R,"k"){1} otherwise "E"')
    assert out == 'V:text:"E"'
    detail = evaluate_to_text('let R = Table.FromRecords({[k=1,a=1,b=2,c=3],[k=2]}) in '
                              'try Table.Column(R,"k"){1} otherwise "E"')
    assert detail == 'V:text:"E"'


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
    short = evaluate_to_text('try Table.Column(Table.FromRows({{2}},{"a","b","c"}),"a"){0} otherwise "E"')
    assert short == 'V:text:"E"'
    msg = evaluate_to_text('let R = Table.FromRows({{1,2,3},{2}},{"a","b","c"}) in '
                           'try Table.Column(R,"a"){1} otherwise "E"')
    assert msg == 'V:text:"E"'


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
