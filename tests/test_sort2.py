"""SORT2: Table.Sort (lazy sort), Table.Pivot, Table.Group and Table.Distinct against Power BI's saved answers.

tests/pq_sort2_answers.json holds the Group, Distinct and Pivot probes of the SORT2 corpus (Power BI answers, 2026-12-07)
and the chain probes that have a Table.Sort in them. Every row must equal Power BI's answer, or be listed in one of the
GAP sets (the engine must raise its explicit gap, never a different value), or be listed in SKIP_WORKBOOK (it reads a
workbook file that is not in the repository). The unit tests check each step with ties: a PASS step sees the base rows
(the pending sort is ignored), a BLOCK step applies the sort; the answers are compared with the engine's own
Table.Buffer(Table.Sort(...)) form, which applies the sort.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from analytics_studio.m_engine.evaluator import evaluate_to_text

DATA = Path(__file__).with_name("pq_sort2_answers.json")
GAP_MARK = "not supported by this engine yet"
PENDING_REASON = ("a pending Table.Sort followed by a step whose effect on the sort is not measured (AddColumn, "
                  "DuplicateColumn, a column rename or reorder, a projection that changes the order): the engine "
                  "decides by comparing the sorted view with the base rows, and they differ here")
TYPED_REASON = "pivot aggregation over a typed column: the engine refuses it (unchanged)"
CRITERIA_REASON = "sort criteria with a comparer: the engine refuses it (unchanged)"
EMPTY_KEY_REASON = "grouping without key columns: the engine refuses it (unchanged)"
SKIP_REASON = "reads a workbook through File.Contents (corp_sales / corp_monthly, not in the repository)"

GAP_PENDING: frozenset[str] = frozenset({
    "a3_dupcol",
    "a3_reorder",
    "a5_addcol_after_sel",
    "a5_selcols_perm",
    "a6_addcol_addcol",
    "a6_addcol_distinct",
    "a6_addcol_dup",
    "a6_addcol_reorder",
    "a6_addcol_sel_real",
    "a6_addcol_sort",
    "a6_rename_sel",
    "a6_sel_addcol",
    "a6_sel_addcol_real",
    "a6_sel_reorder",
    "a6_sort_addcol",
    "addcol_all",
    "addcol_all_sel",
    "addcol_ids",
    "addcol_ids_noletS",
    "addcol_typed_ids",
    "ch_addcol_after_sel",
    "ch_selcols_perm",
    "d_addcol_addcol",
    "d_addcol_distinct",
    "d_addcol_dup",
    "d_addcol_reorder",
    "d_addcol_sel_real",
    "d_addcol_sort",
    "d_rename_sel",
    "d_sel_addcol",
    "d_sel_addcol_real",
    "d_sel_reorder",
    "d_sort_addcol",
    "dupcol",
    "group_after_addcol",
    "group_after_rename",
    "p_sel_amt_reg",
    "p_sel_reg_amt_key",
    "rename_ids",
    "rename_sel_ids",
    "reorder",
})

GAP_TYPED: frozenset[str] = frozenset({
    "pivot_ord",
    "pivot_ord_id",
    "pivot_ord_idbuf",
    "pv_2key_n100",
    "pv_2key_n40",
    "pv_avg",
    "pv_n100_k8",
    "pv_n10_k3",
    "pv_n16_k4",
    "pv_n17_k4",
    "pv_n20_k3",
    "pv_n40_k5",
    "pv_sum_each",
})

GAP_CRITERIA: frozenset[str] = frozenset({
    "so_sort_comparer",
})

GAP_EMPTY_KEY: frozenset[str] = frozenset({
    "group_empty_key",
})

SKIP_WORKBOOK: frozenset[str] = frozenset({
    "c149_all_ids",
    "c149_buf",
    "c149_idx",
    "c149_local",
    "c149_nosort",
    "c149_orig",
    "c149_sel_cols",
    "c149_sortasc",
    "c149_sum",
    "c149_sum_nosort",
    "c154_group",
    "c154_pivot",
    "c154_table",
    "grp_p5",
    "pv_order",
    "pv_sum_p5",
    "pv_sum_p5_buf",
    "pv_sum_p5_each",
    "r_addcol",
    "r_combine",
    "r_distinct",
    "r_dupcol",
    "r_filldown",
    "r_firstn",
    "r_range",
    "r_rename",
    "r_reorder",
    "r_replval",
    "r_reverse",
    "r_rmcols",
    "r_rmerr",
    "r_sel",
    "r_selcols",
    "r_skip1",
    "r_sortagain",
    "r_transcols",
    "r_transtype",
})

GAP_REASONS = {
    **{i: PENDING_REASON for i in GAP_PENDING},
    **{i: TYPED_REASON for i in GAP_TYPED},
    **{i: CRITERIA_REASON for i in GAP_CRITERIA},
    **{i: EMPTY_KEY_REASON for i in GAP_EMPTY_KEY},
}
ROWS = json.loads(DATA.read_text(encoding="utf-8"))
ROW_IDS = [row["id"] for row in ROWS]


def test_answer_file_is_complete_and_has_no_user_paths():
    assert len(ROWS) == 246
    assert len(set(ROW_IDS)) == len(ROW_IDS)
    assert all("/" + "Users" not in row["m"] and "/" + "Users" not in row["answer"] for row in ROWS)
    assert SKIP_WORKBOOK <= set(ROW_IDS)
    assert set(GAP_REASONS) <= set(ROW_IDS)


def test_gap_and_skip_counts():
    assert len(GAP_PENDING) == 41
    assert len(GAP_TYPED) == 13
    assert len(SKIP_WORKBOOK) == 37


@pytest.mark.parametrize("row", ROWS, ids=ROW_IDS)
def test_probe_matches_power_bi(row):
    if row["id"] in SKIP_WORKBOOK:
        pytest.skip(SKIP_REASON)
    text = evaluate_to_text(row["m"])
    if row["id"] in GAP_REASONS:
        assert text.startswith("ERR:") and GAP_MARK in text, text[:200]
        return
    assert text == row["answer"]


# ---- the c149 shape on a #table literal: Table.Sort descending, then Group by Region with FirstN(_, 1) -------------
TABLE = ('T = #table(type table [Id=Int64.Type, Region=text, Amount=number], {{1,"S",50},{2,"N",30},{3,"S",10},'
         '{4,"E",70},{5,"N",90},{6,"E",20},{7,"S",80},{8,"N",60},{9,"E",40},{10,"S",5}})')
SORT_DESC = 'Table.Sort(T, {{"Amount", Order.Descending}})'


def test_c149_group_ignores_the_sort():
    m = ("let " + TABLE + ", S = " + SORT_DESC + ', R = Table.Group(S, {"Region"}, {{"Top", each Table.FirstN(_, 1), '
         "type table}}) in R")
    text = evaluate_to_text(m)
    assert 'list:[number:1,text:"S",number:50]' in text  # the first South row in base order, not the largest (Id 7)


# ---- differential unit tests with ties: 5 rows, Amount 7 twice (Ids 3 and 4) -----------------------------------------
TIES = '#table({"Id","Region","Amount"}, {{1,"S",5},{2,"N",9},{3,"S",7},{4,"N",7},{5,"E",1}})'
SORTED = 'Table.Sort(T, {{"Amount", Order.Descending}})'
BUFFERED = "Table.Buffer(" + SORTED + ")"


def _group(source: str, step: str = "{t}") -> str:
    body = step.replace("{t}", "S")
    return ("let T = " + TIES + ", S = " + source + ", X = " + body + ', R = Table.Group(X, {"Region"}, '
            '{{"Ids", each [Id]}}) in R')


# PASS steps (measured): group order and the rows inside a group are the base order, as if the sort were ignored
PASS_STEPS = [
    "{t}",
    "Table.Skip({t}, 0)",
    "Table.RemoveFirstN({t}, 0)",
    "Table.SelectRows({t}, each true)",
    'Table.SelectColumns({t}, {"Id", "Region", "Amount"})',
    "Table.RenameColumns({t}, {})",
    "Table.TransformColumns({t}, {})",
    "Table.Combine({{t}})",
    'Table.Sort({t}, {{"Id", Order.Ascending}})',
]
# BLOCK steps (measured): the sorted rows are observed, so the group sees the sorted rows
BLOCK_STEPS = [
    "Table.Skip({t}, 1)",
    "Table.FirstN({t}, 4)",
    "Table.ReverseRows({t})",
    'Table.TransformColumns({t}, {{"Amount", each _}})',
    "Table.Combine({{{t}, {t}}})",
    "Table.Buffer({t})",
]


@pytest.mark.parametrize("step", PASS_STEPS)
def test_pass_step_ignores_the_pending_sort(step):
    assert evaluate_to_text(_group(SORTED, step)) == evaluate_to_text(_group("T", step))


@pytest.mark.parametrize("step", BLOCK_STEPS)
def test_block_step_applies_the_sort(step):
    assert evaluate_to_text(_group(SORTED, step)) == evaluate_to_text(_group(BUFFERED, step))


def test_table_buffer_applies_the_sort_before_group():
    assert evaluate_to_text(_group(BUFFERED)) != evaluate_to_text(_group("T"))


def test_distinct_on_columns_is_sort_of_distinct():
    with_sort = evaluate_to_text("let T = " + TIES + ", S = " + SORTED + ', R = Table.Distinct(S, {"Region"}) in R')
    sort_of_distinct = evaluate_to_text(
        "let T = " + TIES + ', R = Table.Sort(Table.Distinct(T, {"Region"}), {{"Amount", Order.Descending}}) in R')
    assert with_sort == sort_of_distinct


def test_pivot_ignores_the_pending_sort_for_its_base_rows():
    # the pivot sorts its own rows by the key columns; the pending sort itself is ignored
    agg = 'each Text.Combine(List.Transform(_, Text.From), "|")'
    with_sort = evaluate_to_text("let T = " + TIES + ", S = " + SORTED + ', R = Table.Pivot(S, {"N", "S"}, '
                                 '"Region", "Amount", ' + agg + ') in R')
    base = evaluate_to_text("let T = " + TIES + ', S = T, R = Table.Pivot(S, {"N", "S"}, "Region", "Amount", '
                            + agg + ") in R")
    assert with_sort == base


def test_unmeasured_step_is_an_explicit_gap_when_the_order_differs():
    m = _group(SORTED, 'Table.AddColumn({t}, "Z", each 1)')
    text = evaluate_to_text(m)
    assert text.startswith("ERR:") and GAP_MARK in text
