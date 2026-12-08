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


# Item 2 ------------------------------------------------------------------------------------------------------------
# Saved answers: c4_149 (dmy_gb, dmy_de, fr), c4_310 / c4_363 (en-US month text), c4_327 (S2 en-GB), c4_136 (Time, de-DE, en-US).

def test_date_fromtext_text_culture_matches_saved_answers():
    assert _run('Date.FromText("05/03/2026", "en-GB")') == "V:date:2026-03-05"
    assert _run('Date.FromText("05.03.2026", "de-DE")') == "V:date:2026-03-05"
    assert _run('Date.FromText("5 mars 2026", "fr-FR")') == "V:date:2026-03-05"
    assert _run('Date.FromText("1 January 2026", "en-US")') == "V:date:2026-01-01"
    assert _run('Date.FromText("19/04/2025", "en-GB")') == "V:date:2025-04-19"


def test_time_fromtext_text_culture_matches_saved_answers():
    assert _run('Time.FromText("1:45 PM", "en-US")') == "V:time:13:45:00.0000000"
    assert _run('Time.FromText("13:45", "de-DE")') == "V:time:13:45:00.0000000"


def test_text_culture_unmeasured_culture_refuses():
    assert GAP in _run('Date.FromText("5/3/2026", "ja-JP")')


def test_text_culture_datetime_refuses_until_measured():
    assert GAP in _run('DateTime.FromText("05/03/2026 10:20", "en-GB")')
    assert GAP in _run('DateTimeZone.FromText("05/03/2026 10:20Z", "en-GB")')


def test_record_culture_still_matches_text_culture():
    assert _run('Date.FromText("05/03/2026", [Culture="en-GB"])') == _run('Date.FromText("05/03/2026", "en-GB")')

