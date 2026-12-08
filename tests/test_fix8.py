"""FIX8: fixes from CORP5 (corpus4) against Power BI's saved answers.

1. try ... otherwise / try ... [Reason] never catch an engine refusal ("is not supported by this engine yet").
   A real M error is still caught. (c4_310 D2 was null where Power BI gives a date.)
Rule for every saved case: the engine equals the Power BI answer, or it raises the explicit gap. Never a different value.
"""
from analytics_studio.m_engine.evaluator import evaluate_to_text

GAP = "is not supported by this engine yet"


def _run(expr: str) -> str:
    return evaluate_to_text(expr)


# Item 1 ------------------------------------------------------------------------------------------------------------

def test_try_otherwise_does_not_catch_refusal():
    got = _run('try Date.FromText("1 January 2026","ja-JP") otherwise null')
    assert GAP in got, got
    assert "V:null" not in got


def test_try_record_form_does_not_hide_refusal():
    got = _run('try Date.FromText("1 January 2026","ja-JP")')
    assert GAP in got, got
    assert not got.startswith("V:record"), got


def test_try_catches_real_error():
    assert _run('try Number.FromText("abc") otherwise 7') == "V:number:7"
    assert _run('try error "x" otherwise 5') == "V:number:5"
    assert _run('try error "x"').startswith('V:record:["HasError"=true')

