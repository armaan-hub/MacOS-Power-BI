"""SORT1: Power BI's tie order for Table.Sort and the steps that follow it.

Power BI sorts with the .NET introsort (ties above 16 rows are not stable). Table.FirstN(Table.Sort(...), n),
Table.Range(sorted, 0, n) and Table.MaxN / MinN are one fused top-N: a binary heap whose root is the worst kept row
(join_order.top_n). Table.AddRankColumn returns the rows in the full Table.Sort order. Table.Max / Table.Min return the
last tied row in table order. A pending sort followed by a step whose tie order is not measured raises the engine's
explicit gap when keys tie (never another order).

Saved Power BI answers: tests/pq_sort1_answers.json (copied from the sort corpus measured 2026-12-07; the workbook
paths were replaced by <WORKBOOK>). Rows that read the corpus workbook through Excel.Workbook are SKIPPED: that workbook
is not in the repository. Expected orders in the unit tests below were computed with the measured model of the corpus
(model.py: sort_order = R1, top_n = R2, rank = R3) and agree with the saved answers.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from analytics_studio.m_engine.evaluator import evaluate_to_text

ANSWERS = json.loads(Path(__file__).with_name("pq_sort1_answers.json").read_text(encoding="utf-8"))
WORKBOOK_REASON = ("reads the corpus workbook corp_sales.xlsx through Excel.Workbook; that workbook is not in the "
                   "repository (the same probes are replayed against the sort corpus engine)")
SKIPPED = {row["id"]: WORKBOOK_REASON for row in ANSWERS if "<WORKBOOK>" in row["m"]}
GAP_TEXT = "not supported by this engine yet"

# 20 rows, ids 0..19, keys with many ties (the Power BI answers of the corpus families are built the same way)
K = [3, 1, 2, 3, 2, 1, 3, 2, 1, 3, 2, 1, 3, 2, 1, 3, 2, 1, 3, 2]
T = ["b", "a", "c", "a", "b", "c", "a", "b", "c", "a", "b", "c", "a", "b", "c", "a", "b", "c", "a", "b"]
R1_DESC = [0, 15, 12, 18, 6, 9, 3, 4, 7, 10, 2, 13, 16, 19, 8, 11, 14, 1, 17, 5]  # Power BI Table.Sort order
FUSED_DESC = {1: [18], 2: [15, 18], 3: [3, 18, 15], 5: [6, 0, 3, 18, 9], 7: [3, 0, 15, 6, 18, 12, 9],
              20: [18, 12, 3, 9, 0, 6, 15, 13, 2, 19, 10, 7, 4, 16, 14, 11, 5, 17, 8, 1]}


def _int_table(keys: list) -> str:
    rows = ",".join("{%d,%d}" % (i, k) for i, k in enumerate(keys))
    return f'#table(type table [id=Int64.Type, k=Int64.Type], {{{rows}}})'


def _text_table(keys: list) -> str:
    rows = ",".join('{%d,"%s"}' % (i, k) for i, k in enumerate(keys))
    return f'#table(type table [id=Int64.Type, t=text], {{{rows}}})'


def _ids(ids: list) -> str:
    return 'V:table:cols=["id":"number"];rows=[' + ",".join(f"list:[number:{i}]" for i in ids) + "]"


def _ranked(pairs: list) -> str:
    rows = ",".join(f"list:[number:{i},number:{r}]" for i, r in pairs)
    return f'V:table:cols=["id":"number","Rank":"number"];rows=[{rows}]'


def _desc_sort(src: str = "Src") -> str:
    return f'Table.Sort({src}, {{{{"k", Order.Descending}}}})'


def _run(table: str, expr: str) -> str:
    return evaluate_to_text(f"let Src = {table}, R = {expr} in R")


def _ids_of(table: str, expr: str) -> str:
    return _run(table, f'Table.SelectColumns({expr}, {{"id"}})')


# ---- saved Power BI answers -------------------------------------------------------------------------------------

@pytest.mark.parametrize("row", ANSWERS, ids=lambda r: r["id"])
def test_saved_power_bi_answer_equal(row):
    if row["id"] in SKIPPED:
        pytest.skip(SKIPPED[row["id"]])
    assert evaluate_to_text(row["m"]) == row["answer"]


# ---- R1: plain Table.Sort ----------------------------------------------------------------------------------------

def test_plain_sort_is_introsort_order_with_ties():
    assert _ids_of(_int_table(K), _desc_sort()) == _ids(R1_DESC)


# ---- R2: fused top-N -------------------------------------------------------------------------------------------

@pytest.mark.parametrize("n", sorted(FUSED_DESC))
def test_first_n_after_sort_is_fused_heap_order(n):
    expr = f"Table.FirstN({_desc_sort()}, {n})"
    assert _ids_of(_int_table(K), expr) == _ids(FUSED_DESC[n])


def test_fused_first_n_is_not_the_first_rows_of_the_sort():
    assert FUSED_DESC[3] != R1_DESC[:3]


def test_range_from_zero_is_fused():
    assert _ids_of(_int_table(K), f"Table.Range({_desc_sort()}, 0, 3)") == _ids(FUSED_DESC[3])


def test_range_with_offset_is_plain_slice():
    assert _ids_of(_int_table(K), f"Table.Range({_desc_sort()}, 2, 3)") == _ids(R1_DESC[2:5])


def test_buffer_between_sort_and_first_n_is_plain_prefix():
    expr = f"Table.FirstN(Table.Buffer({_desc_sort()}), 3)"
    assert _ids_of(_int_table(K), expr) == _ids(R1_DESC[:3])


def test_buffer_before_sort_keeps_the_fused_order():
    expr = 'Table.FirstN(Table.Sort(Table.Buffer(Src), {{"k", Order.Descending}}), 3)'
    assert _ids_of(_int_table(K), expr) == _ids(FUSED_DESC[3])


def test_select_rows_between_sees_only_kept_rows_in_table_order():
    expr = f'Table.FirstN(Table.SelectRows({_desc_sort()}, each [id] <> 3), 3)'
    assert _ids_of(_int_table(K), expr) == _ids([6, 18, 15])


def test_add_column_between_keeps_the_fused_order():
    expr = f'Table.FirstN(Table.AddColumn({_desc_sort()}, "x", each [k] * 2), 3)'
    assert _ids_of(_int_table(K), expr) == _ids(FUSED_DESC[3])


def test_select_columns_between_keeps_the_fused_order():
    expr = f'Table.FirstN(Table.SelectColumns({_desc_sort()}, {{"id", "k"}}), 3)'
    assert _ids_of(_int_table(K), expr) == _ids(FUSED_DESC[3])


def test_sort_of_sort_fuses_the_outer_sort_over_the_inner_order():
    expr = f'Table.FirstN({_desc_sort(_desc_sort())}, 3)'
    assert _ids_of(_int_table(K), expr) == _ids([12, 3, 9])


def test_skip_then_first_n_is_plain_slice():
    expr = f"Table.FirstN(Table.Skip({_desc_sort()}, 2), 3)"
    assert _ids_of(_int_table(K), expr) == _ids(R1_DESC[2:5])


def test_first_n_with_condition_is_plain_prefix():
    expr = f"Table.FirstN({_desc_sort()}, each [k] >= 2)"
    assert _ids_of(_int_table(K), expr) == _ids(R1_DESC[:14])


def test_max_n_and_min_n_on_a_plain_table_use_the_heap():
    assert _ids_of(_int_table(K), 'Table.MaxN(Src, "k", 2)') == _ids([15, 18])
    assert _ids_of(_int_table(K), 'Table.MinN(Src, "k", 3)') == _ids([5, 17, 14])


# ---- safety rule: a tie after a step whose order is not measured is an explicit gap ------------------------------

def test_rename_between_sort_and_first_n_with_ties_is_gap():
    expr = (f'Table.FirstN(Table.RenameColumns({_desc_sort()}, {{{{"k", "kk"}}}}), 3)')
    assert GAP_TEXT in _run(_int_table(K), expr)


def test_distinct_between_sort_and_first_n_with_ties_is_gap():
    expr = f'Table.FirstN(Table.Distinct({_desc_sort()}, {{"k"}}), 3)'
    assert GAP_TEXT in _run(_int_table(K), expr)


def test_rename_between_without_ties_computes_the_first_rows():
    keys = [(i * 7) % 20 for i in range(len(K))]
    expr = f'Table.FirstN(Table.RenameColumns({_desc_sort()}, {{{{"k", "kk"}}}}), 3)'
    assert _ids_of(_int_table(keys), expr) == _ids([17, 14, 11])


# ---- R3: Table.AddRankColumn -------------------------------------------------------------------------------------

_RANK_COMP = [(0, 1), (15, 1), (12, 1), (18, 1), (6, 1), (9, 1), (3, 1), (4, 8), (7, 8), (10, 8), (2, 8), (13, 8),
              (16, 8), (19, 8), (8, 15), (11, 15), (14, 15), (1, 15), (17, 15), (5, 15)]
_RANK_DENSE = [(0, 1), (15, 1), (12, 1), (18, 1), (6, 1), (9, 1), (3, 1), (4, 2), (7, 2), (10, 2), (2, 2), (13, 2),
               (16, 2), (19, 2), (8, 3), (11, 3), (14, 3), (1, 3), (17, 3), (5, 3)]
_RANK_ORD = [(0, 1), (15, 2), (12, 3), (18, 4), (6, 5), (9, 6), (3, 7), (4, 8), (7, 9), (10, 10), (2, 11), (13, 12),
             (16, 13), (19, 14), (8, 15), (11, 16), (14, 17), (1, 18), (17, 19), (5, 20)]


@pytest.mark.parametrize("kind, expected", [("Competition", _RANK_COMP), ("Dense", _RANK_DENSE),
                                            ("Ordinal", _RANK_ORD)])
def test_add_rank_column_rows_in_sort_order_with_rank_kind(kind, expected):
    expr = (f'Table.AddRankColumn(Src, "Rank", {{{{"k", Order.Descending}}}}, '
            f'[RankKind=RankKind.{kind}])')
    assert _run(_int_table(K), f'Table.SelectColumns({expr}, {{"id", "Rank"}})') == _ranked(expected)


def test_add_rank_column_default_is_competition_and_text_key_ascending():
    expected_ids = [9, 1, 3, 15, 6, 12, 18, 16, 13, 10, 0, 7, 4, 19, 11, 5, 14, 2, 17, 8]
    # ranks: "a" rows (7) rank 1, "b" rows (7) rank 8, "c" rows (6) rank 15, in the Power BI order above
    ranks = {9: 1, 1: 1, 3: 1, 15: 1, 6: 1, 12: 1, 18: 1, 16: 8, 13: 8, 10: 8, 0: 8, 7: 8, 4: 8, 19: 8,
             11: 15, 5: 15, 14: 15, 2: 15, 17: 15, 8: 15}
    expr = 'Table.AddRankColumn(Src, "Rank", "t")'
    got = _run(_text_table(T), f'Table.SelectColumns({expr}, {{"id", "Rank"}})')
    assert got == _ranked([(i, ranks[i]) for i in expected_ids])


# ---- R4: Table.Max / Table.Min and MaxN / MinN -------------------------------------------------------------------

def test_max_returns_last_tied_row_in_table_order():
    assert _run(_int_table(K), 'Record.Field(Table.Max(Src, "k"), "id")') == "V:number:18"


def test_min_returns_last_tied_row_in_table_order():
    assert _run(_int_table(K), 'Record.Field(Table.Min(Src, "k"), "id")') == "V:number:17"


@pytest.mark.parametrize("n", [1, 2, 3])
def test_max_n_small_follows_the_heap(n):
    assert _ids_of(_int_table(K), f'Table.MaxN(Src, "k", {n})') == _ids(FUSED_DESC[n])


def test_min_n_small_follows_the_heap():
    assert _ids_of(_int_table(K), 'Table.MinN(Src, "k", 3)') == _ids([5, 17, 14])


# ---- MaxN / MinN after a sort: the pending top-N is used only for the sort's own key and direction ---------------

_T2 = ('#table(type table [id=Int64.Type, a=Int64.Type, b=Int64.Type], '
       '{{0,1,9},{1,2,8},{2,3,7},{3,4,6}})')
_T_TIES = ('#table(type table [id=Int64.Type, a=Int64.Type, c=Int64.Type], '
           '{{0,1,5},{1,2,5},{2,3,3},{3,4,3}})')


def test_max_n_after_ascending_sort_of_the_same_key_is_plain_max():
    assert _run(_T2, 'Table.SelectColumns(Table.MaxN(Table.Sort(Src, {{"a", Order.Ascending}}), "a", 2), {"id"})') \
        == _ids([3, 2])


def test_min_n_after_descending_sort_of_the_same_key_is_plain_min():
    expr = 'Table.SelectColumns(Table.MinN(Table.Sort(Src, {{"a", Order.Descending}}), "a", 2), {"id"})'
    assert _run(_T2, expr) == _ids([0, 1])


def test_max_n_on_another_column_than_the_sort_key_is_plain():
    expr = 'Table.SelectColumns(Table.MaxN(Table.Sort(Src, {{"a", Order.Ascending}}), "b", 2), {"id"})'
    assert _run(_T2, expr) == _ids([0, 1])


def test_min_n_on_another_column_than_the_sort_key_is_plain():
    expr = 'Table.SelectColumns(Table.MinN(Table.Sort(Src, {{"a", Order.Descending}}), "b", 2), {"id"})'
    assert _run(_T2, expr) == _ids([3, 2])


def test_max_n_on_another_column_with_ties_equals_the_plain_table():
    # Buffer after the sort drops the pending sort: the plain MaxN over the same rows is the expected answer
    sorted_expr = 'Table.Sort(Src, {{"a", Order.Ascending}})'
    plain = _run(_T_TIES, f'Table.SelectColumns(Table.MaxN(Table.Buffer({sorted_expr}), "c", 2), {{"id"}})')
    with_pending = _run(_T_TIES, f'Table.SelectColumns(Table.MaxN({sorted_expr}, "c", 2), {{"id"}})')
    assert with_pending == plain


def test_max_n_after_two_key_sort_is_plain():
    expr = 'Table.SelectColumns(Table.MaxN(Table.Sort(Src, {{"a", Order.Ascending}, {"b", Order.Descending}}), "a", 2), {"id"})'
    assert _run(_T2, expr) == _ids([3, 2])


# ---- a fused top-N result is unmeasured: a second top-N on tied keys is the explicit gap -------------------------

def test_first_n_of_first_n_with_ties_is_gap():
    expr = f"Table.FirstN(Table.FirstN({_desc_sort()}, 10), 3)"
    assert GAP_TEXT in _run(_int_table(K), expr)


def test_first_n_of_first_n_without_ties_computes():
    keys = [(i * 7) % 20 for i in range(len(K))]
    expr = f"Table.FirstN(Table.FirstN({_desc_sort()}, 10), 3)"
    assert _ids_of(_int_table(keys), expr) == _ids([17, 14, 11])


def test_skip_after_fused_first_n_with_ties_is_gap():
    expr = f"Table.Skip(Table.FirstN({_desc_sort()}, 10), 1)"
    assert GAP_TEXT in _run(_int_table(K), expr)
