"""FIX6: silent wrong values found by CORP5 (Power BI vs engine), fixed against Power BI's saved answers.

1. Date/DateTime/Time/Duration/DateTimeZone.ToRecord(null) raise Expression.Error (c4_128, c4_130, c4_132, c4_134, c4_143).
2. Number.RandomBetween with a null bound or low > high raises Expression.Error (c4_156).
3. Number.From of a text of spaces only is null (c4_160 from_text_space). Number.From of a DateTimeZone is refused:
   the saved value depends on the Power BI machine's time zone, which the engine does not measure.
4. Table.CombineColumnsToRecord puts the new column where the combined columns were (c4_188). Only adjacent columns in
   table order are measured; other shapes are refused.
5. Table.Repeat(T, 0) returns no columns and no rows (c4_177).
6. Table.ReplaceRows keeps the original column types (c4_179, c4_180, c4_181).
7. List.Count of an empty nested table is 1 (c4_197). Other aggregators on an empty nested table are refused.
8. Record.FromList({"1"}, type [n = number])[n] is the text "1" (c4_099). Other record-typed shapes are refused.

Rule for every saved case: the engine equals the Power BI answer, or it raises the explicit gap. Never a different value.
"""
import json
import os

from analytics_studio.m_engine.evaluator import evaluate_to_text

ANSWERS = os.path.join(os.path.dirname(__file__), "pq_fix6_answers.json")
GAP = "is not supported by this engine yet"

with open(ANSWERS, encoding="utf-8") as handle:
    CASES = json.load(handle)

T3 = '#table(type table [Id = Int64.Type, Name = text, Amt = number], {{1, "a", 10}, {2, "b", 20}, {3, "a", 30}, {4, null, 40}})'


def _run(expr: str) -> str:
    return evaluate_to_text(expr)


def test_saved_answers_equal_or_refuse():
    for case in CASES:
        got = _run(case["expression"])
        want = case["power_bi_answer"]
        if case.get("engine_refuses"):
            assert GAP in got, f"{case['id']} {case['name']}/{case['case']}: expected a refusal, got {got!r}"
            continue
        # an ERR answer is compared by its class prefix: the engine's message text is not part of the saved answer
        ok = got.startswith(want) if want.startswith("ERR:") else got == want
        assert ok or GAP in got, f"{case['id']} {case['name']}/{case['case']}: {got!r} vs {want!r}"


def test_saved_answers_fixed_cases_equal():
    # the cases this fix changes must equal Power BI exactly (not just refuse)
    for case in CASES:
        if not case.get("engine_refuses") and not case["power_bi_answer"].startswith("ERR:"):
            assert _run(case["expression"]) == case["power_bi_answer"], case["id"]


# Item 1 ------------------------------------------------------------------------------------------------------------

def test_torecord_of_null_errors():
    for fn in ("Date", "DateTime", "Time", "Duration", "DateTimeZone"):
        assert _run(f"{fn}.ToRecord(null)").startswith("ERR:Expression.Error"), fn


# Item 2 ------------------------------------------------------------------------------------------------------------

def test_randombetween_swapped_and_null_error():
    assert _run("Number.RandomBetween(10, 5)").startswith("ERR:Expression.Error")
    assert _run("Number.RandomBetween(null, 5)").startswith("ERR:Expression.Error")
    assert _run("Number.RandomBetween(5, null)").startswith("ERR:Expression.Error")


def test_randombetween_valid_bounds_unchanged():
    assert _run("Number.RandomBetween(7, 7)") == "V:number:7"
    assert _run("let r = Number.RandomBetween(-5, -1) in r >= -5 and r <= -1") == "V:true"


# Item 3 ------------------------------------------------------------------------------------------------------------

def test_number_from_spaces_only_is_null_other_text_unchanged():
    assert _run('Number.From("  ")') == "V:null"
    assert _run('Number.From("")') == "V:null"
    assert _run('Number.From("12")') == "V:number:12"


def test_number_from_datetimezone_refuses():
    assert GAP in _run("Number.From(#datetimezone(2026,1,1,12,0,0,0,0))")


# Item 4 ------------------------------------------------------------------------------------------------------------

def test_combinecolumns_takes_position_of_combined_columns():
    assert _run(f'Table.ColumnNames(Table.CombineColumnsToRecord({T3}, "Rec", {{"Name", "Amt"}}))') == \
        'V:list:[text:"Id",text:"Rec"]'


def test_combinecolumns_non_adjacent_or_empty_refuses():
    assert GAP in _run(f'Table.CombineColumnsToRecord({T3}, "Rec", {{"Id", "Amt"}})')
    assert GAP in _run(f'Table.CombineColumnsToRecord({T3}, "Rec", {{"Amt", "Name"}})')
    assert GAP in _run(f'Table.CombineColumnsToRecord({T3}, "Rec", {{}})')


# Item 5 ------------------------------------------------------------------------------------------------------------

def test_repeat_zero_has_no_columns():
    assert _run(f"Table.Repeat({T3}, 0)") == "V:table:cols=[];rows=[]"
    assert _run(f"Table.ColumnNames(Table.Repeat({T3}, 1))") == 'V:list:[text:"Id",text:"Name",text:"Amt"]'


# Item 6 ------------------------------------------------------------------------------------------------------------

def test_replacerows_keeps_column_types():
    got = _run(f'Table.Schema(Table.ReplaceRows({T3}, 1, 2, {{[Id = 90, Name = "x", Amt = 900]}}))[[Name],[TypeName]]')
    assert 'list:[text:"Id",text:"Int64.Type"]' in got
    assert 'list:[text:"Name",text:"Text.Type"]' in got
    assert 'list:[text:"Amt",text:"Number.Type"]' in got


# Item 7 ------------------------------------------------------------------------------------------------------------

NESTED = '#table({"G", "Nested"}, {{"x", #table({"v"}, {{1}, {2}})}, {"y", #table({"v"}, {})}})'


def test_aggregate_list_count_of_empty_nested_is_one():
    assert _run(f'Table.ToRecords(Table.AggregateTableColumn({NESTED}, "Nested", {{{{"v", List.Count, "N"}}}})){{1}}[N]') \
        == "V:number:1"
    assert _run(f'Table.ToRecords(Table.AggregateTableColumn({NESTED}, "Nested", {{{{"v", List.Count, "N"}}}})){{0}}[N]') \
        == "V:number:2"


def test_aggregate_other_aggregators_on_empty_nested_refuse():
    assert GAP in _run(f'Table.AggregateTableColumn({NESTED}, "Nested", {{{{"v", List.Sum, "S"}}}})')
    assert GAP in _run(f'Table.AggregateTableColumn({NESTED}, "Nested", {{{{"v", each List.Average(_), "Avg"}}}})')


# Item 8 ------------------------------------------------------------------------------------------------------------

def test_fromlist_record_type_one_text_field_unchanged():
    assert _run('Record.FromList({"1"}, type [n = number])[n]') == 'V:text:"1"'


def test_fromlist_other_record_types_refuse():
    assert GAP in _run("Record.FromList({1}, type [n = number, s = text])")
    assert GAP in _run("Record.FromList({1, 2}, type [n = number])")
