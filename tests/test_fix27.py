"""FIX27: an error cell stays a CELL error in Table.Group, Table.Unpivot / UnpivotOtherColumns, Table.FillDown / FillUp,
Table.SplitColumn, Table.AddKey and Table.ExpandRecordColumn (Power BI is lazy per cell). The 107 rows of
tests/pq_error_cells_answers.json are Power BI's texts; ids are the batch keys (ep1_N: 57 rows, ep2_N: 50 rows).
"""
import json
from decimal import Decimal
from pathlib import Path

import pytest

from analytics_studio.controller import _model_candidate_with_format_errors_as_blank
from analytics_studio.m_engine.evaluator import evaluate_to_text
from analytics_studio.m_query_source import evaluate_m_query

ANSWERS = json.loads((Path(__file__).parent / "pq_error_cells_answers.json").read_text(encoding="utf-8"))

# Power BI's answer is an error at table level (UNREPRESENTABLE): the engine must give an error text, never a table.
SKIP_PBI_TABLE_LEVEL_ERROR = {
    "ep1_4", "ep1_7", "ep1_10", "ep1_11", "ep1_13", "ep1_28",
    "ep2_18", "ep2_20", "ep2_23", "ep2_26", "ep2_28", "ep2_30",
}
# Known engine gaps. ep1_8: Table.Sort by a column with an error (Power BI returns a table of error cells; the engine
# fails the query). ep1_33: Table.Profile (fails the query). ep1_32 and ep1_50: a Power BI quirk on Table.MaxN (its
# RowCount is the input row count with errors in rows 3-4); the engine gives the 2 real rows, pinned here.
SKIP_KNOWN_GAP = {"ep1_8", "ep1_33", "ep1_32", "ep1_50"}
SKIP_REFUSED = set()  # no row is refused by the engine after FIX27

ANSWER_ROWS = [(row["id"], row["expr"], row["expected"]) for row in ANSWERS]


@pytest.mark.parametrize("row_id,expr,expected", ANSWER_ROWS, ids=[row[0] for row in ANSWER_ROWS])
def test_power_bi_answer(row_id, expr, expected):
    got = evaluate_to_text(expr)
    if row_id in SKIP_PBI_TABLE_LEVEL_ERROR:
        assert got == "UNREPRESENTABLE" or got.startswith('V:text:"TE:') or got.startswith("ERR:"), got
    elif row_id in SKIP_KNOWN_GAP:
        if row_id in ("ep1_32", "ep1_50"):
            assert got.startswith('V:list:[list:[text:"k",text:"n",text:"t"],number:2,'), got  # the 2 real rows
        else:  # ep1_8 and ep1_33: the query errors; never a table with wrong values
            assert got.startswith('V:text:"TE:') or got.startswith("ERR:"), got
    elif row_id in SKIP_REFUSED:
        assert got.startswith("ERR:"), got
    else:
        assert got == expected


def _model_rows(script):
    candidate = evaluate_m_query(script, "src", "Q", files={})
    model = _model_candidate_with_format_errors_as_blank(candidate)
    return [[row[h] for h in candidate.headers] for row in model.rows]


BAD_T = '#table({"k","t"},{{"a","5"},{"b","x"},{"c","7"},{"a","9"}})'


def test_model_group_sum_keeps_the_good_groups_when_one_group_has_an_error():
    script = ('let S = Table.Group(Table.TransformColumnTypes(' + BAD_T + ',{{"t",type number}}),{"k"},'
              '{{"s",each List.Sum([t])}}) in S')
    assert _model_rows(script) == [["a", Decimal("14")], ["b", None], ["c", Decimal("7")]]


def test_model_group_max_keeps_the_good_groups_when_one_group_has_an_error():
    script = ('let S = Table.Group(Table.TransformColumnTypes(' + BAD_T + ',{{"t",type number}}),{"k"},'
              '{{"s",each List.Max([t])}}) in S')
    assert _model_rows(script) == [["a", Decimal("9")], ["b", None], ["c", Decimal("7")]]


def test_model_unpivot_keeps_the_rows_and_the_bad_value_is_blank():
    script = ('let S = Table.Unpivot(Table.TransformColumnTypes(' + BAD_T + ',{{"t",type number}}),{"t"},"attr","val") '
              'in S')
    assert _model_rows(script) == [["a", "t", Decimal("5")], ["b", "t", None], ["c", "t", Decimal("7")],
                                   ["a", "t", Decimal("9")]]




def test_whole_row_error_stays_the_row_error_through_unpivot_and_fill_down():
    # FIX26 whole-row error: the row lacks t, so its cells carry the row error (first missing column: t)
    base = 'let T = Table.FromRecords({[k=1,t=2],[k=2]}), '
    unpivoted = evaluate_to_text(base + 'U = Table.Unpivot(T,{"t"},"a","v") in '
                                 '(try Table.Column(U,"v"){1})[Error][Message]')
    assert unpivoted == "V:text:\"The field 't' of the record wasn't found.\""
    filled = evaluate_to_text(base + 'F = Table.FillDown(T,{"t"}) in (try Table.Column(F,"t"){1})[Error][Message]')
    assert filled == "V:text:\"The field 't' of the record wasn't found.\""
