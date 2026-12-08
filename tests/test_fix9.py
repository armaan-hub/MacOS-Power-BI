"""FIX9: three silent-wrong-value fixes, each backed by saved Power BI answers (corpus5).

Item 1 (c5_134): Table.TransformColumnNames with two names that become the same: the earlier column gets name1 and
the later keeps name, as Power BI does. Three or more colliding names refuse.
Item 2 (c5_362, c5_413): Comparer.OrdinalIgnoreCase with a titlecase letter refuses (Power BI differs, not measured).
Item 3 (c5_291, c5_292, c5_302, c5_337-339, c5_341, c5_342): an error cell that holds an engine refusal is re-raised
by ReplaceErrorValues, RemoveRowsWithErrors and SelectRowsWithErrors; real M error cells keep their behaviour.
"""
import json
import os

from analytics_studio.m_engine.evaluator import evaluate_to_text

CASES = json.load(open(os.path.join(os.path.dirname(__file__), "pq_fix9_answers.json"), encoding="utf-8"))
GAP = "is not supported by this engine yet"


def test_c5_134_shape_equals_power_bi():
    for case in CASES:
        assert evaluate_to_text(case["expression"]) == case["power_bi_answer"], case["id"]


def test_dup_names_constant_generator_first_keeps_name():  # batch 27 (task 221), measured
    assert evaluate_to_text('Table.ColumnNames(Table.TransformColumnNames(#table({"A","B"},{{1,2}}), each "x"))') \
        == 'V:list:[text:"x",text:"x1"]'


def test_generated_form_keeps_name_whichever_position():  # c5_134 x, X (earlier unchanged) and Name, name (later)
    assert evaluate_to_text('Table.ColumnNames(Table.TransformColumnNames(#table({"x","X"},{{1,2}}), Text.Lower))') \
        == 'V:list:[text:"x",text:"x1"]'
    assert evaluate_to_text('Table.ColumnNames(Table.TransformColumnNames(#table({"name","Name"},{{1,2}}), Text.Lower))') \
        == 'V:list:[text:"name",text:"name1"]'


def test_three_colliding_names_refuse():
    got = evaluate_to_text('Table.ColumnNames(Table.TransformColumnNames(#table({"A","a","AA"},{{1,2,3}}), each "x"))')
    assert GAP in got, got


def test_suffix_that_is_a_generated_name_refuses():
    got = evaluate_to_text('Table.ColumnNames(Table.TransformColumnNames(#table({"name","Name","name1"},{{1,2,3}}), Text.Lower))')
    assert GAP in got, got


def test_unique_names_unchanged():
    assert evaluate_to_text('Table.ColumnNames(Table.TransformColumnNames(#table({"A","B"},{{1,2}}), Text.Lower))') \
        == 'V:list:[text:"a",text:"b"]'


# Item 2: titlecase letters under Comparer.OrdinalIgnoreCase refuse -----------------------------------------------

def test_ordinal_ignore_case_titlecase_refuses():
    for expr in ('Comparer.OrdinalIgnoreCase("ǅ", "ǆ")',
                 'Text.Contains("ǅ", "ǆ", Comparer.OrdinalIgnoreCase)',
                 'Text.StartsWith("ǅx", "ǆ", Comparer.OrdinalIgnoreCase)',
                 'Comparer.Equals(Comparer.OrdinalIgnoreCase, "ǅ", "ǆ")'):
        assert GAP in evaluate_to_text(expr), expr


def test_ordinal_ignore_case_ordinary_letters_unchanged():
    assert evaluate_to_text('Comparer.OrdinalIgnoreCase("abc", "ABC")') == "V:number:0"
    assert evaluate_to_text('Text.Contains("abc", "B", Comparer.OrdinalIgnoreCase)') == "V:true"


def test_ordinal_titlecase_without_comparer_unchanged():
    assert evaluate_to_text('Text.Contains("ǅ", "ǆ")') == "V:false"


# Item 3: an engine refusal inside an error cell is not an error to replace, remove or select ----------------------

def test_refusal_cell_is_not_replaced():
    got = evaluate_to_text('Table.ReplaceErrorValues(Table.TransformColumnTypes(#table({"FR"},{{"1234,5"}}), '
                           '{{"FR", type number}}, "fr-FR"), {{"FR", null}})')
    assert GAP in got, got


def test_refusal_cell_is_not_removed_or_selected():
    base = 'Table.TransformColumnTypes(#table({"FR"},{{"1234,5"}}), {{"FR", type number}}, "fr-FR")'
    assert GAP in evaluate_to_text(f"Table.RemoveRowsWithErrors({base})")
    assert GAP in evaluate_to_text(f"Table.SelectRowsWithErrors({base})")


def test_real_error_cell_still_replaced():
    assert evaluate_to_text('Table.ReplaceErrorValues(Table.AddColumn(#table({"a"},{{1},{2}}),"b",'
                            'each if [a]=1 then error "x" else 5),{{"b",0}})') \
        == 'V:table:cols=["a":"any","b":"any"];rows=[list:[number:1,number:0],list:[number:2,number:5]]'


def test_real_error_row_still_removed():
    got = evaluate_to_text('Table.RemoveRowsWithErrors(Table.AddColumn(#table({"a"},{{1},{2}}),"b",'
                           'each if [a]=1 then error "x" else 5))')
    assert got == 'V:table:cols=["a":"any","b":"any"];rows=[list:[number:2,number:5]]', got


def test_real_data_error_still_replaced():
    assert evaluate_to_text('Table.ReplaceErrorValues(Table.TransformColumnTypes(#table({"FR"},{{"x"}}), '
                            '{{"FR", type number}}),{{"FR", -1}})') \
        == 'V:table:cols=["FR":"number"];rows=[list:[number:-1]]'
