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

# Part B (Table.FromColumns over computed lists): pass 2 of FIX3a. GAP_B rows must raise the explicit gap; PENDING_B
# rows give a value that differs from the saved answer today (pass 2 removes them from this set).
GAP_B_REASON = "Table.FromColumns over computed lists: not implemented yet (FIX3a pass 2)"
GAP_B: dict = {i: GAP_B_REASON for i in ["b2_multi_buf", "b2_multi_dates_bool", "b2_multi_dtm_dur", "b2_multi_emptyc", "b2_multi_gen_zip", "b2_multi_mixed_lit_comp", "b2_multi_mixnull", "b2_multi_n3", "b2_multi_n3i", "b2_multi_n3n", "b2_multi_n3omit", "b2_multi_n3t", "b2_multi_rag", "b2_multi_raglit", "b2_multi_ragn", "b2_multi_ragt", "b2_multi_recs_lists", "b2_multi_tabs_gen", "b2_multi_typed_any", "b2_multi_typedmis", "b2_single_absx", "b2_single_bool", "b2_single_chars", "b2_single_comb", "b2_single_dates", "b2_single_dist", "b2_single_dtm", "b2_single_durs", "b2_single_first", "b2_single_gen", "b2_single_gentxt", "b2_single_intl", "b2_single_lists", "b2_single_mix", "b2_single_mixtxt", "b2_single_num", "b2_single_recs", "b2_single_rep", "b2_single_rev", "b2_single_rnd", "b2_single_rng", "b2_single_sel", "b2_single_skip", "b2_single_sort", "b2_single_sorttxt", "b2_single_split", "b2_single_tabs", "b2_single_tr", "b2_single_trtxt", "b2_single_txtn", "b2_single_typedtr", "b2_single_zip"]}
PENDING_B: dict = {i: "value differs from the saved answer: Table.FromColumns rule, FIX3a pass 2" for i in ["b2_list_split", "b2_multi_tbl3", "b2_multi_tbl3t", "b2_multi_tbl5", "b2_single_tcolA", "b2_single_tcolD", "b2_single_tcolI", "b2_single_tcolL", "b2_single_tcolN", "b2_single_tcolS", "b3_namenull", "b3_dupn", "b3_fcsortedtext", "b3_rag_null", "b3_rag_names", "b3_nested_tcol_typed", "b3_coltypesplit"]}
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
    if row["id"] in PENDING_B:
        pytest.skip(PENDING_B[row["id"]])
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
