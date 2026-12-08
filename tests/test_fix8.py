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


# Item 3 ------------------------------------------------------------------------------------------------------------
# Saved answers: c4_159 (#,##0;(#,##0) -1234567 -> (1,234,567); #,##0;(#,##0);- 0 -> -; #,##0, 1234567 -> 1,235;
# 0.00E+00 12345 -> 1.23E+04; "" 1 -> 1; Z -> refusal) and c4_329 (#,##0.0;(#,##0.0);- on 351, 22.5, -33.25, 12345.6).

def test_number_totext_custom_matches_saved_answers():
    assert _run('Number.ToText(-1234567, "#,##0;(#,##0)")') == 'V:text:"(1,234,567)"'
    assert _run('Number.ToText(0, "#,##0;(#,##0);-")') == 'V:text:"-"'
    assert _run('Number.ToText(1234567, "#,##0,")') == 'V:text:"1,235"'
    assert _run('Number.ToText(12345, "0.00E+00")') == 'V:text:"1.23E+04"'
    assert _run('Number.ToText(351, "#,##0.0;(#,##0.0);-")') == 'V:text:"351.0"'
    assert _run('Number.ToText(22.5, "#,##0.0;(#,##0.0);-")') == 'V:text:"22.5"'
    assert _run('Number.ToText(-33.25, "#,##0.0;(#,##0.0);-")') == 'V:text:"(33.3)"'
    assert _run('Number.ToText(12345.6, "#,##0.0;(#,##0.0);-")') == 'V:text:"12,345.6"'


def test_number_totext_unmeasured_custom_still_refuses():
    assert GAP in _run('Number.ToText(1, "Z")')
    assert GAP in _run('Number.ToText(1, "")')  # saved "" answer covers only the value 1; general format unmeasured
    assert _run('Number.ToText(-12345, "0.00E+00")') == 'V:text:"-1.23E+04"'  # measured by FIX8b (probe batch 3)


# Item 4 ------------------------------------------------------------------------------------------------------------
# Saved answers: c4_016 (quotes, é€, utf16 "A" = 22 00 41 00 22 00, #duration(1,2,3,4) = "P1DT2H3M4S", table rows) and
# c4_220 (東京 = 東京, "Refund \/ credit note", LF = \u000a).

def _mtext(s: str) -> str:
    return '"' + s.replace('"', '""') + '"'


def _json_is(value_expr: str, expected_json: str) -> bool:
    got = _run(f"Text.FromBinary(Json.FromValue({value_expr})) = {_mtext(expected_json)}")
    return got == "V:true"


def test_json_text_escaping_matches_saved_answers():
    assert _json_is('"he said ""hi"""', '"he said \\"hi\\""')
    assert _json_is('"é€"', '"\\u00e9\\u20ac"')
    assert _json_is('"東京 branch"', '"\\u6771\\u4eac branch"')
    assert _json_is('"Refund / credit note"', '"Refund \\/ credit note"')
    assert _json_is('"Line one#(lf)Line two"', '"Line one\\u000aLine two"')


def test_json_duration_and_table_match_saved_answers():
    assert _json_is("#duration(1,2,3,4)", '"P1DT2H3M4S"')
    assert _json_is('#table({"a","b"},{{1,"x"},{2,"y"}})', '[{"a":1,"b":"x"},{"a":2,"b":"y"}]')


def test_json_utf16_text_matches_saved_answer():
    assert _run('Binary.ToText(Json.FromValue("A", TextEncoding.Utf16), BinaryEncoding.Hex)') == 'V:text:"220041002200"'


def test_json_unmeasured_escapes_refuse():
    assert _run('Text.FromBinary(Json.FromValue("a\\b")) = """a\\\\b"""') == "V:true"  # backslash measured by FIX8b (p4_2)
    assert GAP in _run('Json.FromValue("a#(0001)b")')  # other control characters stay refused
