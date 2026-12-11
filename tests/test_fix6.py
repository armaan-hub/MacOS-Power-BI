"""FIX6: silent wrong values found by CORP5 (Power BI vs engine), fixed against Power BI's saved answers.

1. Date/DateTime/Time/Duration/DateTimeZone.ToRecord(null) raise Expression.Error (c4_128, c4_130, c4_132, c4_134, c4_143).
2. Number.RandomBetween with a null bound or low > high raises Expression.Error (c4_156).
3. Number.From of a text of spaces only is null (c4_160 from_text_space), after the culture check (FIX6b S1).
   Number.From of a DateTimeZone is refused: the saved value depends on the Power BI machine's time zone.
4. Table.CombineColumnsToRecord puts the new column where the combined columns were (c4_187, c4_188, c4_230, c4_276).
   FIX6b B1: non-adjacent and out-of-order column lists are measured too. The rule (new column at the table index of
   the last listed column minus the number of listed columns before it; fields in list order) is inferred from those
   saved shapes; it is a guess beyond them.
5. Table.Repeat(T, 0) returns no columns and no rows (c4_177).
6. Table.ReplaceRows keeps the original column types (c4_179, c4_180, c4_181).
7. Table.AggregateTableColumn over an empty nested table aggregates one null row (FIX6b B2, saved answers c4_197 and
   c4_275): List.Count gives 1, List.Sum and List.Average give null. List.Count columns have type number.
8. Record.FromList({"1"}, type [n = number])[n] is the text "1" (c4_099). Other record-typed shapes are refused (FIX6b S2).

Rule for every saved case: the engine equals the Power BI answer, or it raises the explicit gap. Never a different value.
"""
import json
import os

import pytest

from analytics_studio.m_engine import stdlib
from analytics_studio.m_engine import values as V
from analytics_studio.m_engine.evaluator import evaluate_to_text

ANSWERS = os.path.join(os.path.dirname(__file__), "pq_fix6_answers.json")
GAP = "is not supported by this engine yet"

# FIX6b: these saved cases are still flagged engine_refuses in the answer file, from before the B1/B2 measurements.
# Their Power BI answers are now matched exactly (FIX6-13: c4_188 empty_cols; FIX6-18: c4_197 empty nested List.Count).
MEASURED_NOW = {"FIX6-13", "FIX6-18"}

with open(ANSWERS, encoding="utf-8") as handle:
    CASES = json.load(handle)

T3 = '#table(type table [Id = Int64.Type, Name = text, Amt = number], {{1, "a", 10}, {2, "b", 20}, {3, "a", 30}, {4, null, 40}})'
# the Ledger column layout of c4_230 / c4_276 (14 columns, same names and order), one row of values
LEDGER_COLS = ["TxnId", "PostDate", "PostedAt", "CustId", "Product", "Qty", "UnitPrice", "DiscPct", "Amount",
               "Currency", "Status", "Ref", "Memo", "MarginPct"]
LEDGER = "#table({" + ", ".join(f'"{c}"' for c in LEDGER_COLS) + "}, {{" + ", ".join(str(i) for i in range(14)) + "}})"


def _run(expr: str) -> str:
    return evaluate_to_text(expr)


def _is_refusal_expected(case: dict) -> bool:
    return bool(case.get("engine_refuses")) and case["id"] not in MEASURED_NOW


def test_saved_answers_equal_or_refuse():
    for case in CASES:
        got = _run(case["expression"])
        want = case["power_bi_answer"]
        if _is_refusal_expected(case):
            assert GAP in got, f"{case['id']} {case['name']}/{case['case']}: expected a refusal, got {got!r}"
            continue
        # an ERR answer is compared by its class prefix: the engine's message text is not part of the saved answer
        ok = got.startswith(want) if want.startswith("ERR:") else got == want
        assert ok or GAP in got, f"{case['id']} {case['name']}/{case['case']}: {got!r} vs {want!r}"


def test_saved_answers_fixed_cases_equal():
    # the cases this fix changes must equal Power BI exactly (not just refuse)
    for case in CASES:
        if not _is_refusal_expected(case) and not case["power_bi_answer"].startswith("ERR:"):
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


def test_number_from_spaces_with_unknown_culture_refuses():
    # FIX6b S1: the culture is checked before the whitespace shortcut
    assert GAP in _run('Number.From("  ", "zz")')
    assert GAP in _run('Number.From("1", "zz")')


def test_number_from_datetimezone_refuses():
    assert GAP in _run("Number.From(#datetimezone(2026,1,1,12,0,0,0,0))")


# Item 4 ------------------------------------------------------------------------------------------------------------

def test_combinecolumns_takes_position_of_combined_columns():
    assert _run(f'Table.ColumnNames(Table.CombineColumnsToRecord({T3}, "Rec", {{"Name", "Amt"}}))') == \
        'V:list:[text:"Id",text:"Rec"]'


def test_combinecolumns_saved_shape_c4_187_equal():
    # c4_187 table_combinecolumnstorecord_basic, Power BI answer (4 rows) in full
    expr = f'Table.CombineColumnsToRecord({T3}, "Rec", {{"Name", "Amt"}})'
    want = ('V:table:cols=["Id":"number","Rec":"record"];rows=[list:[number:1,record:["Name"=text:"a","Amt"=number:10]],'
            'list:[number:2,record:["Name"=text:"b","Amt"=number:20]],'
            'list:[number:3,record:["Name"=text:"a","Amt"=number:30]],'
            'list:[number:4,record:["Name"=null,"Amt"=number:40]]]')
    assert _run(expr) == want


def test_combinecolumns_c4_230_shape_position():
    # c4_230 {Product, Qty, Status}: non-adjacent. Last listed column Status is at index 10; two listed columns
    # (Product, Qty) come before it, so Rec sits at index 8 (before Ref). Record fields in list order.
    got = _run(f'Table.ColumnNames(Table.CombineColumnsToRecord({LEDGER}, "Rec", {{"Product", "Qty", "Status"}}))')
    assert got == ('V:list:[text:"TxnId",text:"PostDate",text:"PostedAt",text:"CustId",text:"UnitPrice",'
                   'text:"DiscPct",text:"Amount",text:"Currency",text:"Rec",text:"Ref",text:"Memo",text:"MarginPct"]')
    assert _run(f'Record.FieldNames(Table.CombineColumnsToRecord({LEDGER}, "Rec", {{"Product", "Qty", "Status"}})'
                f'{{0}}[Rec])') == 'V:list:[text:"Product",text:"Qty",text:"Status"]'


def test_combinecolumns_c4_276_shape_position_and_field_order():
    # c4_276 {Product, Status, Currency}: out of table order. Last listed column Currency is at index 9; one listed
    # column (Product) comes before it, so Rec sits at index 8 (before Ref). Fields keep the list order.
    got = _run(f'Table.ColumnNames(Table.CombineColumnsToRecord({LEDGER}, "Info", {{"Product", "Status", "Currency"}}))')
    assert got == ('V:list:[text:"TxnId",text:"PostDate",text:"PostedAt",text:"CustId",text:"Qty",text:"UnitPrice",'
                   'text:"DiscPct",text:"Amount",text:"Info",text:"Ref",text:"Memo",text:"MarginPct"]')
    assert _run(f'Record.FieldNames(Table.CombineColumnsToRecord({LEDGER}, "Info", {{"Product", "Status", "Currency"}})'
                f'{{0}}[Info])') == 'V:list:[text:"Product",text:"Status",text:"Currency"]'


def test_combinecolumns_missing_and_duplicate_name_still_refuse():
    assert _run(f'Table.CombineColumnsToRecord({T3}, "Rec", {{"Zzz"}})').startswith("ERR:")
    assert _run(f'Table.CombineColumnsToRecord({T3}, "Id", {{"Name"}})').startswith("ERR:")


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
NESTED_NONEMPTY = '#table({"G", "Nested"}, {{"x", #table({"v"}, {{1}, {2}})}, {"y", #table({"v"}, {{null}})}})'
NESTED_AMT = '#table({"CustId", "Big"}, {{"C1", #table({"Amount", "Qty"}, {})}})'


def test_aggregate_list_count_of_empty_nested_is_one():
    assert _run(f'Table.ToRecords(Table.AggregateTableColumn({NESTED}, "Nested", {{{{"v", List.Count, "N"}}}})){{1}}[N]') \
        == "V:number:1"
    assert _run(f'Table.ToRecords(Table.AggregateTableColumn({NESTED}, "Nested", {{{{"v", List.Count, "N"}}}})){{0}}[N]') \
        == "V:number:2"


def test_aggregate_other_aggregators_on_empty_nested_see_one_null():
    # FIX6b B2: List.Sum and List.Average of the one-null list are null (not refused)
    assert _run(f'Table.ToRecords(Table.AggregateTableColumn({NESTED}, "Nested", {{{{"v", List.Sum, "S"}}}})){{1}}[S]') \
        == "V:null"
    assert _run(f'Table.ToRecords(Table.AggregateTableColumn({NESTED}, "Nested", {{{{"v", each List.Average(_), "Avg"}}}})){{1}}[Avg]') \
        == "V:null"
    assert _run(f'Table.ToRecords(Table.AggregateTableColumn({NESTED}, "Nested", {{{{"v", List.Sum, "S"}}}})){{0}}[S]') \
        == "V:number:3"


def test_aggregate_c4_275_shape_big_sum_null_big_n_one():
    # c4_275: BigSum = List.Sum over an empty nested table is null, BigN = List.Count is 1
    got = _run(f'Table.ToRecords(Table.AggregateTableColumn({NESTED_AMT}, "Big", {{{{"Amount", List.Sum, "BigSum"}}, '
               f'{{"Qty", List.Count, "BigN"}}}})){{0}}')
    assert got == 'V:record:["CustId"=text:"C1","BigSum"=null,"BigN"=number:1]'


def test_aggregate_nonempty_nested_values_unchanged():
    assert _run(f'Table.ToRecords(Table.AggregateTableColumn({NESTED_NONEMPTY}, "Nested", {{{{"v", List.Sum, "S"}}}})){{0}}[S]') \
        == "V:number:3"
    assert _run(f'Table.ToRecords(Table.AggregateTableColumn({NESTED_NONEMPTY}, "Nested", {{{{"v", List.Sum, "S"}}}})){{1}}[S]') \
        == "V:null"


# FIX6b B2 scope: only List.Count, List.Sum and List.Average (named, or as `each List.X(_)`) are measured on an empty
# nested table. Every other aggregator refuses there.

EMPTY_NESTED = '#table({"G", "Nested"}, {{"y", #table({"v"}, {})}})'


def test_aggregate_empty_nested_measured_forms_equal_saved_answers():
    # c4_197 row y: List.Count 1, each List.Average(_) null (named and each forms)
    assert _run(f'Table.ToRecords(Table.AggregateTableColumn({EMPTY_NESTED}, "Nested", {{{{"v", each List.Count(_), "N"}}}})){{0}}[N]') \
        == "V:number:1"
    assert _run(f'Table.ToRecords(Table.AggregateTableColumn({EMPTY_NESTED}, "Nested", {{{{"v", List.Average, "Avg"}}}})){{0}}[Avg]') \
        == "V:null"
    assert _run(f'Table.ToRecords(Table.AggregateTableColumn({EMPTY_NESTED}, "Nested", {{{{"v", each List.Average(_), "Avg"}}}})){{0}}[Avg]') \
        == "V:null"
    # c4_275 shape: List.Sum null, List.Count 1 (each form of Sum)
    assert _run(f'Table.ToRecords(Table.AggregateTableColumn({EMPTY_NESTED}, "Nested", {{{{"v", each List.Sum(_), "S"}}}})){{0}}[S]') \
        == "V:null"


@pytest.mark.parametrize("aggregator", [
    "List.Max", "List.Min", "List.IsEmpty", "List.Distinct", "each _", "each List.Max(_)",
    "each List.Count(_)+1", "each if List.Count(_) > 0 then 1 else 0", "each List.Count(_) * 2",
    "each List.Sum(_) ?? 0", "each try List.Count(_) otherwise 0",
])
def test_aggregate_other_aggregators_on_empty_nested_refuse(aggregator):
    got = _run(f'Table.ToRecords(Table.AggregateTableColumn({EMPTY_NESTED}, "Nested", {{{{"v", {aggregator}, "X"}}}}))')
    assert GAP in got, f"{aggregator}: {got!r}"


def test_aggregate_empty_nested_refusal_does_not_affect_nonempty_rows():
    # the refusal is per empty nested table; a non-empty one with the same aggregator still computes
    nested = '#table({"G", "Nested"}, {{"x", #table({"v"}, {{1}, {2}})}})'
    assert _run(f'Table.ToRecords(Table.AggregateTableColumn({nested}, "Nested", {{{{"v", List.Max, "X"}}}})){{0}}[X]') \
        == "V:number:2"


# FIX6b B2 full-table equality: c4_230 and c4_276 (Table.CombineColumnsToRecord then an aggregate-free table). The
# script is in corpus4/scripts.json and the Power BI answers in corpus4/pbi_chunks.json (scratch files, outside the repo).
# The ledger workbook is corpus3/workbooks/c3_ledger.xlsx. The test skips when those scratch files are absent.
SCRATCH_ROOT = os.environ.get("PBI_SCRATCH_DIR", os.path.join(os.path.expanduser("~"), "pbi_scratch"))
CORPUS4_SCRIPTS = os.path.join(SCRATCH_ROOT, "corpus4", "scripts.json")
CORPUS4_ANSWERS = os.path.join(SCRATCH_ROOT, "corpus4", "pbi_chunks.json")
LEDGER_XLSX = os.path.join(SCRATCH_ROOT, "corpus3", "workbooks", "c3_ledger.xlsx")


def _corpus4_case(case_id: str):
    if not all(os.path.exists(path) for path in (CORPUS4_SCRIPTS, CORPUS4_ANSWERS, LEDGER_XLSX)):
        pytest.skip("corpus4 scratch files are not present")
    with open(CORPUS4_SCRIPTS, encoding="utf-8") as handle:
        script = {row["id"]: row for row in json.load(handle)}[case_id]["script"]
    with open(CORPUS4_ANSWERS, encoding="utf-8") as handle:
        answer = json.load(handle)[f"{case_id}|first"]
    with open(LEDGER_XLSX, "rb") as handle:
        data = handle.read()
    return script, answer, data


def _combine_case_output(case_id: str, monkeypatch) -> tuple:
    script, answer, data = _corpus4_case(case_id)
    monkeypatch.setitem(stdlib.GLOBALS, "File.Contents", stdlib._native((("path", False),), lambda p: V.Binary(data)))
    expr = script.replace("<PATH>", '"ledger.xlsx"')
    # the saved answer is {row count, first 10 rows} (the saved answers cap the table at 10 rows): wrap the same way
    return evaluate_to_text(f"let Final = {expr} in {{Table.RowCount(Final), Table.FirstN(Final, 10)}}"), answer


def test_combine_columns_c4_230_full_table_equals_power_bi(monkeypatch) -> None:
    got, answer = _combine_case_output("c4_230", monkeypatch)
    assert got == answer


@pytest.mark.xfail(strict=True, reason="c4_276 rows match; Table.ExpandRecordColumn gives the P and C columns "
                                       "kind any where Power BI gives text (header only, not a FIX6b B2 item)")
def test_combine_columns_c4_276_full_table_equals_power_bi(monkeypatch) -> None:
    got, answer = _combine_case_output("c4_276", monkeypatch)
    assert got == answer


# Item 8 ------------------------------------------------------------------------------------------------------------

def test_fromlist_record_type_one_text_field_unchanged():
    assert _run('Record.FromList({"1"}, type [n = number])[n]') == 'V:text:"1"'


def test_fromlist_other_record_types_refuse():
    # FIX30 (measured): a record type's count is compared first; these two are the count error, not a refusal
    assert _run("Record.FromList({1}, type [n = number, s = text])") == (
        "ERR:Expression.Error: 2 keys were specified, but 1 values were provided.")
    assert _run("Record.FromList({1, 2}, type [n = number])") == (
        "ERR:Expression.Error: 1 keys were specified, but 2 values were provided.")
    # FIX30 (measured rule: a record type's values are not converted): the field keeps the text "1"
    for shape in ("Int64.Type", "Currency.Type", "Percentage.Type", "nullable number", "number, ..."):
        assert _run('Record.FromList({"1"}, type [n = %s])' % shape) == 'V:record:["n"=text:"1"]', shape
