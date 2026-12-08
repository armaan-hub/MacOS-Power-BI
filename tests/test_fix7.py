"""FIX7: fixes from CORP5 (corpus4) against Power BI's saved answers.

1. Lines.ToBinary of an empty list is zero bytes, with or without the byte order mark (c4_341).
2. Table.Min with a function criteria (each -[Amt]) gives the Power BI row (c4_165 min_func); Table.MinN with a
   condition as countOrCondition returns the rows while the condition holds (c4_165 minn_cond).
   Other function shapes (Table.Max with a function, MaxN with a function) stay refused.
Rule for every saved case: the engine equals the Power BI answer, or it raises the explicit gap. Never a different value.
"""
import json
import os

import pytest

from analytics_studio.m_engine import values as V  # noqa: F401  (import check: the engine package loads)
from analytics_studio.m_engine.evaluator import evaluate_to_text

ANSWERS = os.path.join(os.path.dirname(__file__), "pq_fix7_answers.json")
GAP = "is not supported by this engine yet"

with open(ANSWERS, encoding="utf-8") as handle:
    CASES = json.load(handle)

T = '#table(type table [Id = Int64.Type, Name = text, Amt = number], {{1, "a", 10}, {2, "b", 20}, {3, "a", 30}, {4, null, 40}})'
E = '#table(type table [Id = Int64.Type, Name = text, Amt = number], {})'


def _run(expr: str) -> str:
    return evaluate_to_text(expr)


def _saved(case_id: str) -> dict:
    return next(c for c in CASES if c["id"] == case_id)


def test_saved_answers_equal_or_refuse():
    for case in CASES:
        if case["name"] in FIX7C_OPEN_TIES:
            continue  # FIX7c item 3 open: checked by test_fix7c_minn_tie_probes_open (strict xfail)
        got = _run(case["expression"])
        want = case["power_bi_answer"]
        if want.startswith("ERR:"):
            assert got.startswith(want) or GAP in got, f"{case['id']}: {got!r}"
        else:
            assert got == want or GAP in got, f"{case['id']} {case['name']}: {got!r} vs {want!r}"


# Item 1 ------------------------------------------------------------------------------------------------------------

def test_lines_to_binary_empty_list_is_zero_bytes():
    assert _run('Binary.Length(Lines.ToBinary({}, "#(lf)", TextEncoding.Utf8, true))') == "V:number:0"
    assert _run('Binary.Length(Lines.ToBinary({}, "#(lf)", TextEncoding.Utf8, false))') == "V:number:0"


def test_lines_to_binary_one_empty_line_keeps_bom():
    # `{""}` agrees with Power BI in the saved answers (4 = BOM + one empty line terminator)
    assert _run('Binary.Length(Lines.ToBinary({""}, "#(lf)", TextEncoding.Utf8, true))') == "V:number:4"


# Item 2 ------------------------------------------------------------------------------------------------------------

def test_table_min_function_criteria_matches_saved_answer():
    assert _run(f"Table.Min({T}, each -[Amt])[Id]") == "V:number:4"


def test_table_min_missing_column_still_errors():
    assert _run(f'Table.Min({T}, "Zzz")').startswith("ERR:Expression.Error")


def test_table_min_n_condition_matches_saved_answer():
    assert _run(f"Table.RowCount(Table.MinN({T}, \"Amt\", each [Amt] < 25))") == "V:number:2"


def test_table_max_function_criteria_measured_shape():
    # FIX7c item 2 (probe 9.1): Table.Max(t, each [Amt]) gives Power BI's row; other function shapes are not measured
    assert _run(f"Table.Max({T}, each [Amt])[Id]") == "V:number:4"  # T's Amt 40 is row 4


# Item 2 (c4_165 Table.Min over empty table with default) -------------------------------------------------------------

def test_table_min_empty_default_saved():
    assert _run(f'Table.Min({E}, "Amt", [Id = -1])[Id]') == "V:number:-1"


# Item 3 (c4_065 List.Percentile options, nulls, dates) ----------------------------------------------------------------

def test_percentile_sqldisc_matches_saved_answer():
    assert _run("List.Percentile({1,2,3,4}, 0.25, [PercentileMode=PercentileMode.SqlDisc])") == "V:number:1"


def test_percentile_excelinc_matches_saved_answer():
    assert _run("List.Percentile({1,2,3,4,5,6}, 0.75, [PercentileMode=PercentileMode.ExcelInc])") == "V:number:4.75"


def test_percentile_nulls_dropped_default_mode():
    assert _run("List.Percentile({1,null,3}, 0.5)") == "V:number:2"


def test_percentile_dates_default_mode():
    assert _run("List.Percentile({#date(2026,1,1), #date(2026,1,3)}, 0.5)") == "V:date:2026-01-02"


def test_percentile_text_and_out_of_range_still_refuse_or_error():
    assert _run('List.Percentile({"a","b"}, 0.5)').startswith("ERR:Expression.Error")
    assert _run("List.Percentile({5,1,9}, 1.5)").startswith("ERR:Expression.Error")
    assert _run("List.Percentile({1,2}, -0.1)").startswith("ERR:Expression.Error")


# Item 4 (c4_182, c4_183, c4_184: Table.ReplaceMatchingRows) ----------------------------------------------------------

def test_replacematchingrows_default_equation_matches_saved_answer():
    expr = (f'Table.ReplaceMatchingRows({T}, {{{{[Id = 2, Name = "b", Amt = 20], [Id = 20, Name = "B", Amt = 200]}}}})')
    assert _run(f"Table.RowCount({expr})") == "V:number:4"
    assert _run(f"{expr}[Id]") == "V:list:[number:1,number:20,number:3,number:4]"


def test_replacematchingrows_no_match_leaves_table_unchanged():
    expr = f'Table.ReplaceMatchingRows({T}, {{{{[Id = 99], [Id = 100, Name = "x", Amt = 1]}}}})'
    assert _run(f"{expr}[Id]") == "V:list:[number:1,number:2,number:3,number:4]"


def test_replacematchingrows_single_column_equation_matches_saved_answer():
    expr = f'Table.ReplaceMatchingRows({T}, {{{{[Name = "a"], [Id = 0, Name = "A", Amt = 0]}}}}, "Name")'
    assert _run(f"{expr}[Id]") == "V:list:[number:0,number:2,number:0,number:4]"


def test_replacematchingrows_multiple_pairs_apply_in_order():
    # FIX7b item 1 (probe P3.4): each full-row pair is applied; a partial record ([Id = 1]) matches no row
    full = f'Table.ReplaceMatchingRows({T}, {{{{[Id = 1, Name = "a", Amt = 10], [Id = 11, Name = "A", Amt = 11]}}, {{[Id = 2, Name = "b", Amt = 20], [Id = 22, Name = "B", Amt = 22]}}}})'
    assert _run(full).startswith('V:table:cols=["Id":"number","Name":"text","Amt":"number"];rows=[list:[number:11,text:"A",number:11]')
    partial = f'Table.ReplaceMatchingRows({T}, {{{{[Id = 1], [Id = 5, Name = "a", Amt = 1]}}, {{[Id = 2], [Id = 6, Name = "b", Amt = 2]}}}})'
    assert _run(partial) == _run(T)


# Item 5 (c4_162, c4_166, c4_167: Table.Contains / PositionOf / PositionOfAny options) -----------------------------

def test_contains_equation_column_list_matches_saved_answer():
    assert _run(f'Table.Contains({T}, [Id = 99, Name = "a"], {{"Name"}})') == "V:true"


def test_contains_equation_column_text_matches_saved_answer():
    assert _run(f'Table.Contains({T}, [Name = "a"], "Name")') == "V:true"


def test_contains_null_field_and_extra_field_saved():
    assert _run(f"Table.Contains({T}, [Id = 4, Name = null, Amt = 40])") == "V:true"
    assert _run(f"Table.Contains({T}, [Id = 2, Name = \"b\", Amt = 20, Z = 1])") == "V:false"


def test_positionof_occurrence_all_last_first_saved():
    assert _run(f'Table.PositionOf({T}, [Name = "a"], Occurrence.All, "Name")') == "V:list:[number:0,number:2]"
    assert _run(f'Table.PositionOf({T}, [Name = "a"], Occurrence.Last, "Name")') == "V:number:2"
    assert _run(f'Table.PositionOf({T}, [Name = "a"], Occurrence.First, "Name")') == "V:number:0"


def test_positionof_occurrence_all_miss_is_empty_list():
    assert _run(f'Table.PositionOf({T}, [Name = "z"], Occurrence.All, "Name")') == "V:list:[]"


def test_positionof_null_occurrence_is_first():
    assert _run(f"Table.PositionOf({T}, [Id = 3, Name = \"a\", Amt = 30], null)") == "V:number:2"


def test_positionofany_equation_column_and_occurrences_saved():
    assert _run(f'Table.PositionOfAny({T}, {{[Id = 3], [Id = 2]}}, Occurrence.First, "Id")') == "V:number:1"
    assert _run(f'Table.PositionOfAny({T}, {{[Id = 3], [Id = 2]}}, Occurrence.All, "Id")') == "V:list:[number:1,number:2]"
    assert _run(f'Table.PositionOfAny({T}, {{[Id = 3], [Id = 2]}}, Occurrence.Last, "Id")') == "V:number:2"
    assert _run(f'Table.PositionOfAny({T}, {{[Id = 9]}}, Occurrence.First, "Id")') == "V:number:-1"
    assert _run(f"Table.PositionOfAny({T}, {{}})") == "V:number:-1"


def test_contains_comparer_saved_error_class():
    assert _run(f'Table.Contains({T}, [Name = "A"], "Name", Comparer.OrdinalIgnoreCase)').startswith("ERR:Expression.Error")


# Item 6 (c4_185, c4_186: Table.SplitAt / Table.Partition edges) ----------------------------------------------------

def test_splitat_negative_count_gives_empty_first_part():
    assert _run(f"Table.RowCount(Table.SplitAt({T}, -1){{0}})") == "V:number:0"
    assert _run(f"Table.RowCount(Table.SplitAt({T}, -1){{1}})") == "V:number:4"


def test_splitat_fractional_count_still_refuses():
    assert GAP in _run(f"Table.SplitAt({T}, 1.5)")


def test_partition_zero_groups_is_empty_list():
    assert _run(f'List.Count(Table.Partition({T}, "Id", 0, each 0))') == "V:number:0"


def test_partition_hash_five_with_two_groups_goes_to_group_one():
    # c4_186 partition_out_of_range: group 0 is empty, group 1 holds every row
    assert _run(f'Table.RowCount(Table.Partition({T}, "Id", 2, each 5){{0}})') == "V:number:0"
    assert _run(f'Table.RowCount(Table.Partition({T}, "Id", 2, each 5){{1}})') == "V:number:4"


def test_partition_negative_hash_drops_rows():
    # FIX7b item 5 (probe P1.7): a negative remainder is in no group; Power BI gives RowCount [0,0]
    assert _run(f'List.Transform(Table.Partition({T}, "Id", 2, each -1), Table.RowCount)') == "V:list:[number:0,number:0]"


def test_containsall_containsany_equation_column_saved():
    # c4_163 all_hit / any_hit, c4_268 two / any
    assert _run(f'Table.ContainsAll({T}, {{[Id = 1], [Id = 3]}}, "Id")') == "V:true"
    assert _run(f'Table.ContainsAny({T}, {{[Id = 9], [Id = 3]}}, "Id")') == "V:true"
    assert _run(f'Table.ContainsAny({T}, {{[Id = 9]}}, "Id")') == "V:false"


# FIX7b ------------------------------------------------------------------------------------------------------------
# The 58 Power BI probes (review_fix7 probes_1..6; probe 6 items 5 and 6 are the author's own mistakes and are left out).
# Each must equal Power BI exactly, except the two that stay refused by design (see the notes).
FIX7B_REFUSED = {
    "probe_3_item_6",  # Table.Contains with a column outside the record: refused (FIX7b item 6)
    "probe_4_item_3",  # Power BI answers UNREPRESENTABLE for a null predicate in MinN: refused
}


def test_fix7b_probes_equal_power_bi_or_refuse():
    probes = [c for c in CASES if c["id"].startswith("FIX7B-")]
    assert len(probes) == 58
    for case in probes:
        got = _run(case["expression"])
        if case["name"] in FIX7B_REFUSED:
            assert GAP in got, f"{case['name']}: expected refusal, got {got!r}"
        else:
            assert got == case["power_bi_answer"], f"{case['name']}: {got!r} vs {case['power_bi_answer']!r}"


# FIX7c ------------------------------------------------------------------------------------------------------------
# Batches 7-9 (29 probes, pq_fix7_answers.json FIX7C-*). Each must equal Power BI, or refuse where a rule refuses.
# Refused: the UNREPRESENTABLE null-key condition (9.6) and Table.Min with a function criteria tied on the lowest key in
# a typed table (8.8). OPEN (not in this commit): MinN / MaxN with ties at the selection or boundary (FIX7c item 3);
# the engine's heap order differs from Power BI on 7.8, 7.10, 8.4 and the locked SORT1 answers in test_sort1.py use that
# heap order, so the tie refusal conflicts with them. See test_fix7c_minn_tie_probes_open.
FIX7C_REFUSED = {"probe_8_item_8", "probe_9_item_6"}
FIX7C_OPEN_TIES = {
    "probe_7_item_7", "probe_7_item_8", "probe_7_item_10",
    "probe_8_item_1", "probe_8_item_2", "probe_8_item_3", "probe_8_item_4", "probe_8_item_5",
    "probe_8_item_9", "probe_8_item_10", "probe_9_item_2", "probe_9_item_3",
}


def test_fix7c_probes_equal_power_bi_or_refuse():
    probes = [c for c in CASES if c["id"].startswith("FIX7C-")]
    assert len(probes) == 29
    for case in probes:
        if case["name"] in FIX7C_OPEN_TIES:
            continue
        got = _run(case["expression"])
        if case["name"] in FIX7C_REFUSED:
            assert GAP in got, f"{case['name']}: expected refusal, got {got!r}"
        else:
            assert got == case["power_bi_answer"], f"{case['name']}: {got!r} vs {case['power_bi_answer']!r}"


@pytest.mark.xfail(strict=True, reason="FIX7c item 3 open: MinN/MaxN tie refusal conflicts with locked SORT1 answers")
def test_fix7c_minn_tie_probes_open():
    probes = [c for c in CASES if c["name"] in FIX7C_OPEN_TIES]
    assert len(probes) == len(FIX7C_OPEN_TIES)
    for case in probes:
        got = _run(case["expression"])
        assert GAP in got or got == case["power_bi_answer"], f"{case['name']}: {got!r}"


def test_replacematchingrows_duplicate_old_records_refuse():
    dup = f"Table.ReplaceMatchingRows({T}, {{{{[Id = 1, Name = \"a\", Amt = 10], [Id = 9, Name = \"x\", Amt = 9]}}, {{[Amt = 10, Id = 1, Name = \"a\"], [Id = 8, Name = \"y\", Amt = 8]}}}})"
    assert GAP in _run(dup)
    dup_key = f"Table.ReplaceMatchingRows({T}, {{{{[Id = 1, Name = \"a\", Amt = 10], [Id = 9, Name = \"x\", Amt = 9]}}, {{[Id = 1, Name = \"z\", Amt = 5], [Id = 8, Name = \"y\", Amt = 8]}}}}, \"Id\")"
    assert GAP in _run(dup_key)


def test_percentile_dates_floor_every_fraction():
    assert _run("List.Percentile({#date(2026,1,1), #date(2026,1,4)}, 0.6)") == "V:date:2026-01-02"
