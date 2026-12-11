"""FIX33: Text.Repeat below -2^31 is the count range error; Text.PadStart / PadEnd refuse a result above the Text.Repeat
limit before building it (no hang). The rows of tests/pq_text3_answers.json are Power BI's answers and must all be equal."""
import json
import time
from pathlib import Path

import pytest

from analytics_studio.m_engine.evaluator import evaluate_to_text

ROWS = json.loads((Path(__file__).parent / "pq_text3_answers.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("row_id", [row["id"] for row in ROWS])
def test_text3_row_equals_power_bi(row_id):
    row = next(r for r in ROWS if r["id"] == row_id)
    assert evaluate_to_text(row["expr"]) == row["pbi"], row_id


@pytest.mark.parametrize("expr", [
    'Text.Repeat("c",-2147483649)',
    'Text.Repeat("",-2147483649)',
])
def test_repeat_below_the_32_bit_minimum_is_the_count_range_error(expr):
    assert evaluate_to_text(expr) == \
        'ERR:Expression.Error: The \'count\' argument is out of range.'


def test_repeat_with_a_null_text_is_null_even_below_the_minimum():
    assert evaluate_to_text('Text.Repeat(null,-2147483649)') == "V:null"


@pytest.mark.parametrize("expr", [
    'Text.PadStart("abc",2147483647)',
    'Text.PadEnd("abc",1000000000)',
    'Text.PadStart("",2147483647,"x")',
    'Text.PadEnd("",2147483647,"x")',
])
def test_huge_pad_width_refuses_quickly(expr):
    started = time.monotonic()
    got = evaluate_to_text(expr)
    assert time.monotonic() - started < 5.0, expr
    assert got.startswith("ERR:") and "not supported by this engine yet" in got, (expr, got[:120])


def test_ordinary_pad_widths_still_answer():
    assert evaluate_to_text('Text.PadStart("abc",10)') == 'V:text:"       abc"'
    assert evaluate_to_text('Text.PadEnd("abc",5)') == 'V:text:"abc  "'
    got = evaluate_to_text('Text.Length(Text.PadStart("abc",1000000))')
    assert got == "V:number:1000000"
