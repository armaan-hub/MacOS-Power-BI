"""FIX3a: Table.Pivot aggregations over typed columns (Part C) and Table.FromColumns over computed lists (Part B) against
Power BI's saved answers (tests/pq_fix3_answers.json, measured 2026-12-08). Every row must equal its saved answer, or be
listed in GAP_B with a reason (the engine must raise its explicit gap, never a different value)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from analytics_studio.m_engine.evaluator import evaluate_to_text

DATA = Path(__file__).with_name("pq_fix3_answers.json")
GAP_MARK = "not supported by this engine yet"
ROWS = json.loads(DATA.read_text(encoding="utf-8"))
ROW_IDS = [row["id"] for row in ROWS]

# Part B (Table.FromColumns and Table.FromList over computed lists): every row equals its saved answer (FIX3a pass 2)
GAP_B: dict = {}
GAP_C: dict = {}


def test_answer_file_is_complete_and_has_no_user_paths():
    assert len(ROWS) == 242
    assert len(set(ROW_IDS)) == len(ROW_IDS)
    assert all("/" + "Users" not in row["m"] and "/" + "Users" not in row["answer"] for row in ROWS)
    assert sum(i.startswith("c") for i in ROW_IDS) == 147
    assert sum(i.startswith("b") for i in ROW_IDS) == 95


@pytest.mark.parametrize("row", ROWS, ids=ROW_IDS)
def test_probe_matches_power_bi(row):
    text = evaluate_to_text(row["m"])
    gap = GAP_C.get(row["id"]) or GAP_B.get(row["id"])
    if gap is not None:
        assert text.startswith("ERR:") and GAP_MARK in text, text[:200]
        return
    assert text == row["answer"]


def _pivot(values: str, agg: str) -> str:
    return ('let T = #table(type table [K=text, A=text, V=' + values + '],{{"x","a",10},{"x","a",20},{"x","b",30},'
            '{"x","c",null},{"y","a",50},{"y","b",null},{"y","b",60},{"z","c",70}}) in '
            'Table.Pivot(T, {"a","b","c"}, "A", "V", ' + agg + ')')


def test_sum_over_text_is_an_explicit_gap_not_a_value():
    text = evaluate_to_text(_pivot("text", "List.Sum"))
    assert text.startswith("ERR:") and GAP_MARK in text


def test_count_of_absent_cell_is_zero():
    text = evaluate_to_text(_pivot("Int64.Type", "List.Count"))
    assert text.startswith("V:table:cols=[\"K\":\"text\",\"a\":\"number\",\"b\":\"number\",\"c\":\"number\"]")
    assert "number:0" in text


def test_standard_deviation_of_one_value_is_zero():
    text = evaluate_to_text(_pivot("Int64.Type", "List.StandardDeviation"))
    assert "number:0" in text


def test_median_of_text_is_the_lower_middle_value():
    m = ('let T = #table(type table [K=text, A=text, V=text],{{"x","a","p"},{"x","a","q"}}) in '
         'Table.Pivot(T, {"a"}, "A", "V", List.Median)')
    assert evaluate_to_text(m) == 'V:table:cols=["K":"text","a":"text"];rows=[list:[text:"x",text:"p"]]'


def test_mode_tie_returns_the_last_value():
    m = ('let T = #table(type table [K=text, A=text, V=Int64.Type],{{"x","a",1},{"x","a",2}}) in '
         'Table.Pivot(T, {"a"}, "A", "V", List.Mode)')
    assert 'number:2' in evaluate_to_text(m)


def test_average_of_dates_truncates_to_a_day():
    m = ('let T = #table(type table [K=text, A=text, V=date],{{"x","a",#date(2026,1,1)},{"x","a",#date(2026,1,4)}}) in '
         'Table.Pivot(T, {"a"}, "A", "V", List.Average)')
    assert 'date:2026-01-02' in evaluate_to_text(m)


def test_list_provenance_rules():
    # a computed list built from a typed Table.Column keeps the explicit gap (saved answers in test_m_engine_eval)
    m = ('Table.Schema(Table.FromColumns({List.Transform(Table.Column(#table(type table [a=number],{{1}}),"a"), each _)},'
         ' {"a"}))')
    assert evaluate_to_text(m).startswith("ERR:") and GAP_MARK in evaluate_to_text(m)
    assert 'TypeName":"text",' not in evaluate_to_text('Table.Schema(Table.FromColumns({Record.FieldNames([a=1])}, {"x"}))')
    # a bare typed column inherits its type
    assert 'number' in evaluate_to_text('Table.Schema(Table.FromColumns({Table.Column(#table(type table [a=number],{{1}}),"a")}, {"a"}))')


def test_ragged_lists_are_padded_with_null():
    text = evaluate_to_text("Table.FromColumns({{1,2,3},{\"x\"}}, {\"p\",\"q\"})")
    assert text.startswith("V:table") and text.count("null") >= 2


def test_null_name_and_duplicate_name_errors():
    assert "The columns parameter must be null" in evaluate_to_text('Table.FromColumns({{1}}, {null, "a"})')
    assert "The field 'a' already exists in the record." in evaluate_to_text('Table.FromColumns({{1},{2}}, {"a","a"})')


def test_from_list_text_splitter_is_nullable_text():
    text = evaluate_to_text('let T = Table.FromList({"a,b"}, Splitter.SplitTextByDelimiter(","), {"x","y"}) '
                            'in Table.ToRows(Table.SelectColumns(Table.Schema(T),{"Name","TypeName","Kind","IsNullable"}))')
    assert 'list:[text:"x",text:"Text.Type",text:"text",true]' in text


# ---- review round 2 (FIX3a): a dropped sort key stays dropped through every later table step ----------------------
PIVOT_AGG = 'each Text.Combine(List.Transform(_, Text.From), ",")'
SORTED_DROP = ('let T = #table(type table [Id=Int64.Type, Region=text, Amount=number], {{1,"S",50},{2,"N",30},'
               '{3,"S",10},{4,"E",70},{5,"N",90},{6,"E",20},{7,"S",80},{8,"N",60},{9,"E",40},{10,"S",5}}), '
               'S = Table.Sort(T, {{"Amount", Order.Descending}}), ')


@pytest.mark.parametrize("step", [
    'Table.SelectRows({0}, each true)',
    'Table.RemoveColumns({0}, {{}})',
    'Table.SelectColumns({0}, {{"Id", "Region"}})',
    'Table.Distinct({0})',
    'Table.RenameColumns({0}, {{"Region", "R"}})',
    'Table.ReorderColumns({0}, {{"Region", "Id"}})',
    'Table.TransformColumns({0}, {{"Id", each _}})',
    'Table.TransformColumnTypes({0}, {{{{"Id", Int64.Type}}}})',
    'Table.Combine({{{0}}})',
])
def test_a_dropped_sort_key_stays_an_explicit_gap_through_later_steps(step: str) -> None:
    projected = "Table.RemoveColumns(S, {\"Amount\"})"
    m = (SORTED_DROP + "R = Table.Pivot(" + step.format(projected) + ', {"S","N","E"}, "Region", "Id", '
         + PIVOT_AGG + ") in R")
    text = evaluate_to_text(m)
    assert text.startswith("ERR:") and GAP_MARK in text, text[:200]


def test_the_reviewer_select_rows_chain_is_a_gap():
    m = (SORTED_DROP + 'R = Table.Pivot(Table.SelectRows(Table.RemoveColumns(S, {"Amount", "Id"}), each true), '
         '{"S","N","E"}, "Region", "Region", ' + PIVOT_AGG + ") in R")
    assert GAP_MARK in evaluate_to_text(m)


def test_buffer_applies_the_sort_so_the_pivot_shows_the_sorted_order():
    m = (SORTED_DROP + 'R = Table.Pivot(Table.Buffer(Table.RemoveColumns(S, {"Amount"})), {"S","N","E"}, "Region", '
         '"Id", ' + PIVOT_AGG + ") in R")
    text = evaluate_to_text(m)
    assert text == 'V:table:cols=["S":"any","N":"any","E":"any"];rows=[list:[text:"7,1,3,10",text:"5,8,2",text:"4,9,6"]]'


def test_accumulate_over_a_typed_column_is_a_gap():
    m = ('let T = #table(type table [A=text, V=Int64.Type],{{"a",1}}) in Table.FromColumns({List.Accumulate({1}, {}, '
         '(s,c)=>List.Sort(Table.Column(T,"V")))},{"x"})')
    text = evaluate_to_text(m)
    assert text.startswith("ERR:") and GAP_MARK in text, text[:200]


def test_standard_deviation_of_one_temporal_value_is_a_gap():
    for value in ("#date(2026,1,1)", "#duration(1,0,0,0)", "#datetime(2026,1,1,0,0,0)"):
        text = evaluate_to_text("List.StandardDeviation({" + value + "})")
        assert text.startswith("ERR:") and GAP_MARK in text, text[:200]
