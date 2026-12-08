"""FIX8b: the 39 Power BI probes of review_fix8 (batches 1-3 Number/Date, p4 Json) and the try gap-counter rule.

Every case in pq_fix8b_answers.json: the engine equals Power BI's answer. Refusals are listed below with a reason.
"""
import json
import os

from analytics_studio.m_engine.evaluator import evaluate_to_text

CASES = json.load(open(os.path.join(os.path.dirname(__file__), "pq_fix8b_answers.json"), encoding="utf-8"))
GAP = "is not supported by this engine yet"


def test_all_probes_equal_power_bi():
    assert len(CASES) == 39
    for case in CASES:
        assert evaluate_to_text(case["expression"]) == case["power_bi_answer"], case["id"]


# Refused shapes (no measured answer) -------------------------------------------------------------------------------

def test_json_unmeasured_shapes_refuse():
    for expr in ('Text.FromBinary(Json.FromValue("a#(0001)b"))',   # other control character
                 'Text.FromBinary(Json.FromValue("a#(D83D)b"))',    # lone surrogate
                 'Text.FromBinary(Json.FromValue("a#(D83D)#(DE00)"))',  # astral pair (p4_6, not run)
                 'Text.FromBinary(Json.FromValue(#duration(-1,0,0,0)))',
                 'Text.FromBinary(Json.FromValue(#duration(0,0,0,0.25)))',
                 'Text.FromBinary(Json.FromValue(#duration(1,2,0,4)))',
                 'Text.FromBinary(Json.FromValue(#datetime(2026,3,5,1,2,3.5)))',
                 'Text.FromBinary(Json.FromValue(#datetimezone(2026,3,5,1,2,3,5,0)))'):
        assert GAP in evaluate_to_text(expr), expr


def test_number_totext_unmeasured_refuses():
    assert GAP in evaluate_to_text('Number.ToText(-0.4, "#,##0;(#,##0);-")')  # negative value that rounds to zero
    assert GAP in evaluate_to_text('Number.ToText(1, "Z")')
    assert GAP in evaluate_to_text('Number.ToText(1, "")')


# try: a refusal noted inside the body cannot be hidden (gap counter) --------------------------------------------

def test_real_errors_still_caught_by_try():
    assert evaluate_to_text('try Number.FromText("abc") otherwise 7') == "V:number:7"
    assert evaluate_to_text('try error "x" otherwise 5') == "V:number:5"
    assert evaluate_to_text('try error "x"').startswith('V:record:["HasError"=true')


def test_gap_hidden_by_inner_catch_is_refused_by_outer_try():
    got = evaluate_to_text('try (try Date.FromText("1 January 2026","ja-JP") otherwise null) otherwise 3')
    assert GAP in got, got
