"""Expression.Evaluate sees only the environment record's fields (and the #-intrinsics), not the library.

Expected answers are Power BI Desktop's measured answers (round C1 of TASK 117, rows e00-e28). Rows e02, e08, e11,
e24 and e26 are left out: their probe text was not valid M, so they say nothing about the rule.
"""

from __future__ import annotations

import pytest

from analytics_studio.m_engine.evaluator import evaluate_to_text

GAP_PHRASE = "is not supported by this engine yet"
NAME_NOT_FOUND = "Expression.Error: [1,1-1,{end}] The name '{name}' doesn't exist in the current context."

MEASURED = [
    ('Expression.Evaluate("1+1")', "V:number:2"),
    ('Expression.Evaluate("List.Sum({1,2})")', "ERR:" + NAME_NOT_FOUND.format(end=9, name="List.Sum")),
    ('Expression.Evaluate("#date(2024,1,1)")', "V:date:2024-01-01"),
    ('Expression.Evaluate("{1,2}")', "V:list:[number:1,number:2]"),
    ('Expression.Evaluate("each _")', "V:function"),
    ('Expression.Evaluate("(x)=>x")', "V:function"),
    ('Expression.Evaluate("Number.Abs")', "ERR:" + NAME_NOT_FOUND.format(end=11, name="Number.Abs")),
    ('Expression.Evaluate("#shared") <> null', "V:true"),
    ('Expression.Evaluate("#shared[Number.Abs]")', "ERR:Expression.Error: The field 'Number.Abs' of the record wasn't found."),
    ('Expression.Evaluate("List.Sum({1,2})",[])', "ERR:" + NAME_NOT_FOUND.format(end=9, name="List.Sum")),
    ('Expression.Evaluate("List.Sum({1,2})",#shared)', "V:number:3"),
    ('Expression.Evaluate("Number.Abs(-1)",[Number.Abs=Number.Abs])', "V:number:1"),
    ('Expression.Evaluate("x+1",[x=1])', "V:number:2"),
    ('Expression.Evaluate("x[List.Sum]",[x=#shared]) = List.Sum', "V:true"),
    ('Expression.Evaluate("#shared[a]",[a=1])', "V:number:1"),
    ('Expression.Evaluate("#shared[a]?")', "V:null"),
    ('Expression.Evaluate("#shared[a]?",[a=1])', "V:number:1"),
    ('Expression.Evaluate("[a=1][a]")', "V:number:1"),
    ('Expression.Evaluate("true and false")', "V:false"),
    ('Expression.Evaluate("type number")', "V:type"),
    ('Expression.Evaluate("Int64.Type")', "ERR:" + NAME_NOT_FOUND.format(end=11, name="Int64.Type")),
    ('Expression.Evaluate("Comparer.Ordinal")', "ERR:" + NAME_NOT_FOUND.format(end=17, name="Comparer.Ordinal")),
    ('try Expression.Evaluate("List.Sum({1,2})") otherwise "ERR"', 'V:text:"ERR"'),
    ('(try Expression.Evaluate("List.Sum({1,2})"))[Error][Message]',
     'V:text:"[1,1-1,9] The name \'List.Sum\' doesn\'t exist in the current context."'),
]


@pytest.mark.parametrize("expression, expected", MEASURED)
def test_measured_power_bi_answer(expression: str, expected: str) -> None:
    assert evaluate_to_text(expression) == expected


DANGEROUS_ERROR = "ERR:Expression.Error: [1,21-1,29] The name 'List.Sum' doesn't exist in the current context."


@pytest.mark.parametrize("expression", [
    # Power BI errors on the library name inside the text; the engine used to store true
    'Expression.Evaluate("#shared[List.Sum] = List.Sum")',
    # Power BI errors on the field lookup; the engine used to store 3
    'Expression.Evaluate("#shared[List.Sum]")({1,2})',
])
def test_dangerous_expression_is_an_error(expression: str) -> None:
    result = evaluate_to_text(expression)
    assert result.startswith("ERR:")
    assert "V:" not in result


def test_dangerous_expression_error_text() -> None:
    assert evaluate_to_text('Expression.Evaluate("#shared[List.Sum] = List.Sum")') == DANGEROUS_ERROR


def test_environment_field_access_is_not_a_library_lookup() -> None:
    # Power BI: #shared[a]? with [a=1] is 1, and without an environment the optional field is null
    assert evaluate_to_text('Expression.Evaluate("#shared[a]?",[a=1])') == "V:number:1"
    assert evaluate_to_text('Expression.Evaluate("#shared[a]")') != "V:number:1"


def test_name_at_a_later_column_is_positioned() -> None:
    # "1 + " is four characters, so Number.Abs starts at column 5 and ends (exclusive) at column 15
    assert evaluate_to_text('Expression.Evaluate("1 + Number.Abs(-1)")') == \
        "ERR:Expression.Error: [1,5-1,15] The name 'Number.Abs' doesn't exist in the current context."


def test_multi_line_text_with_a_library_name_is_an_engine_gap() -> None:
    expression = 'Expression.Evaluate("1 +\n List.Sum({1,2})")'
    result = evaluate_to_text(expression)
    assert result.startswith("ERR:")
    assert GAP_PHRASE in result
