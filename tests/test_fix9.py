"""FIX9 and FIX9b: silent-wrong-value fixes, each backed by saved or measured Power BI answers.

Item 1 (FIX9b model, 40 probes in pq_fix9_answers.json plus c5_134): Table.TransformColumnNames de-duplication in two
phases: unchanged names are reserved first, then the others take their new name or the first free name+k.
Item 2 (c5_362, c5_413, c5_354): Comparer.OrdinalIgnoreCase over a titlecase letter refuses.
Item 3 (c5_291, c5_292, c5_302, c5_337-339, c5_341, c5_342): an engine refusal in an error cell is re-raised by
ReplaceErrorValues, RemoveRowsWithErrors and SelectRowsWithErrors; real M error cells keep their behaviour.
"""
import json
import os

from analytics_studio.m_engine.evaluator import evaluate_to_text

CASES = json.load(open(os.path.join(os.path.dirname(__file__), "pq_fix9_answers.json"), encoding="utf-8"))
GAP = "is not supported by this engine yet"


def test_all_probes_equal_power_bi():
    assert len(CASES) == 45
    for case in CASES:
        assert evaluate_to_text(case["expression"]) == case["power_bi_answer"], case["id"]


def test_constant_generator_first_keeps_name():  # batch 27 (task 221), measured
    assert evaluate_to_text('Table.ColumnNames(Table.TransformColumnNames(#table({"A","B"},{{1,2}}), each "x"))') \
        == 'V:list:[text:"x",text:"x1"]'


def test_reviewer_list_error_example_is_never_null():
    # Power BI gives [a] here (1 and 2). The eager list literal still raises the item's error ("x"), which is an
    # error, not a stored null; the refusal text is not used because it changes the script and custom-column wording.
    got = evaluate_to_text('Table.ReplaceErrorValues(Table.AddColumn(#table({"a"},{{1},{2}}),"c",'
                           'each {[a], error "x"}{0}),{{"c",null}})')
    assert got.startswith("ERR:") and "null" not in got, got


# Item 2: titlecase letters under Comparer.OrdinalIgnoreCase refuse -----------------------------------------------

def test_ordinal_ignore_case_titlecase_measured():  # FIX22: Power BI answers, no refusal any more
    assert evaluate_to_text('Comparer.OrdinalIgnoreCase("ǅ", "ǆ")') == "V:number:1"
    assert evaluate_to_text('Text.Contains("ǅ", "ǆ", Comparer.OrdinalIgnoreCase)') == "V:false"
    assert evaluate_to_text('Text.StartsWith("ǅx", "ǆ", Comparer.OrdinalIgnoreCase)') == "V:false"
    assert evaluate_to_text('Comparer.Equals(Comparer.OrdinalIgnoreCase, "ǅ", "ǆ")') == "V:false"


def test_ordinal_ignore_case_ordinary_letters_unchanged():
    assert evaluate_to_text('Comparer.OrdinalIgnoreCase("abc", "ABC")') == "V:number:0"
    assert evaluate_to_text('Text.Contains("abc", "B", Comparer.OrdinalIgnoreCase)') == "V:true"


def test_ordinal_titlecase_without_comparer_unchanged():
    assert evaluate_to_text('Text.Contains("ǅ", "ǆ")') == "V:false"


# Item 3: an engine refusal inside an error cell is not an error to replace, remove or select ----------------------

def test_refusal_cell_is_not_replaced():
    got = evaluate_to_text('Table.ReplaceErrorValues(Table.TransformColumnTypes(#table({"FR"},{{"1234,5"}}), '
                           '{{"FR", type number}}, "es-MX"), {{"FR", null}})')
    assert GAP in got, got


def test_refusal_cell_is_not_removed_or_selected():
    base = 'Table.TransformColumnTypes(#table({"FR"},{{"1234,5"}}), {{"FR", type number}}, "es-MX")'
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


def test_titlecase_in_haystack_only_measured():  # FIX22: c5_354 shape, the engine now answers (Power BI fold)
    assert evaluate_to_text('Text.Contains("ǅx", "x", Comparer.OrdinalIgnoreCase)') == "V:true"
