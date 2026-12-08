"""FIX5: silent wrong values found by corpus4 (function coverage), fixed against Power BI's saved answers.

1. List.FindText: null and number items never match (c4_053 numbers, null_items).
2. Json.Document: a number keeps its exact digits (c4_015 bigint; FIX5b: 15 measured decimals, c4_221 float noise);
   a number with 16 to 20 significant digits keeps its exact text, but only a whole number of 16 digits or a decimal;
   the other unmeasured shapes (17-20 digit whole numbers, 21+ digits, exponents, infinity) are refused, not rounded.
3. Record.FieldOrDefault of a null record gives the default (c4_096 null_record).
4. Character.FromNumber(null) gives null (c4_023 null).

Rule for every saved case: the engine equals the Power BI answer, or it raises the explicit gap. Never a different value.
"""
import json
import os

from analytics_studio.m_engine.evaluator import evaluate_to_text

ANSWERS = os.path.join(os.path.dirname(__file__), "pq_fix5_answers.json")
GAP = "is not supported by this engine yet"

with open(ANSWERS, encoding="utf-8") as handle:
    CASES = json.load(handle)


def _run(expr: str) -> str:
    return evaluate_to_text(expr)


def test_saved_answers_equal_or_refuse():
    for case in CASES:
        got = _run(case["expression"])
        want = case["power_bi_answer"]
        # an ERR answer is compared by its Reason: the engine's message text is not part of the saved answer here
        ok = got.startswith(want) if want.startswith("ERR:") else got == want
        assert ok or GAP in got, f"{case['id']} {case['name']}/{case['case']}: {got!r} vs {want!r}"


def test_saved_answers_fixed_cases_equal():
    # the cases this fix changes must equal Power BI exactly (not just refuse)
    for case in CASES:
        if case["case"] in ("numbers", "null_items", "bigint", "null_record", "null", "json_exact"):
            assert _run(case["expression"]) == case["power_bi_answer"], case["id"]


# Item 1 ------------------------------------------------------------------------------------------------------------

def test_findtext_skips_number_and_null_items():
    assert _run('List.Count(List.FindText({1, 21, 3}, "1"))') == "V:number:0"
    assert _run('List.Count(List.FindText({"a", null, "ab"}, "a"))') == "V:number:2"


def test_findtext_text_items_still_match():
    assert _run('List.Count(List.FindText({"Apple","banana","Cherry"}, "an"))') == "V:number:1"


# Item 2 ------------------------------------------------------------------------------------------------------------

def test_json_bigint_exact():
    assert _run('Json.Document("9007199254740993")') == "V:number:9007199254740993"
    assert _run('Json.Document("-9007199254740993")') == "V:number:-9007199254740993"


def test_json_small_numbers_unchanged():
    assert _run('Json.Document("{""n"":123456789012345}")[n]') == "V:number:123456789012345"
    assert _run('Json.Document("1.5e3")') == "V:number:1500"
    assert _run('Json.Document("-0")') == "V:number:0"


def test_json_unmeasured_big_numbers_refuse_not_round():
    assert GAP in _run('Json.Document("12345678901234567890")')   # 2^63 or more
    assert GAP in _run('Json.Document("12345678901234567")')      # whole number of 17 digits: no measured answer
    assert GAP in _run('Json.Document("1000000000000000000")')    # whole number of 19 digits: no measured answer
    assert GAP in _run('Json.Document("1.23456789012345678901")') # decimal of 21 significant digits: no measured answer
    assert GAP in _run('Json.Document("1.2345678901234567e3")')   # exponent with 17 significant digits
    assert GAP in _run('Json.Document("1e400")')                  # infinite when parsed


def test_json_decimal_over_28_places_refuses_not_rounded():
    # 34 decimal places and 17 significant digits: number_from_literal would round to 28 places, so refuse
    assert GAP in _run('Json.Document("-0.0000000000000000012345678901234567")')
    assert GAP in _run('Json.Document("0.00000000000000000000000000001234567890123456789")')


def test_json_28_place_decimal_with_17_digits_still_exact():
    # exactly 28 decimal places and 17 significant digits: still the exact text, as before
    assert _run('Json.Document("0.000000000012345678901234567")') == "V:number:0.000000000012345678901234567"


def test_json_decimals_keep_exact_digits():
    # measured (j_out1/j_out2): a decimal prints its own digits; trailing fraction zeros do not count
    assert _run('Json.Document("1.2345678901234567")') == "V:number:1.2345678901234567"
    assert _run('Json.Document("9007199254740993.0")') == "V:number:9007199254740993"
    assert _run('Json.Document("12.50000000000000000")') == "V:number:12.5"


# Item 3 ------------------------------------------------------------------------------------------------------------

def test_fieldordefault_null_record_gives_default():
    assert _run('Record.FieldOrDefault(null, "a", 7)') == "V:number:7"
    assert _run('Record.FieldOrDefault(null, "a")') == "V:null"


def test_fieldordefault_existing_behaviour_kept():
    assert _run('Record.FieldOrDefault([a=1], "b", -1)') == "V:number:-1"
    assert _run('Record.FieldOrDefault([a=1], "A", -1)') == "V:number:-1"


# Item 4 ------------------------------------------------------------------------------------------------------------

def test_character_fromnumber_null_is_null():
    assert _run("Character.FromNumber(null)") == "V:null"
    assert _run("Character.FromNumber(65)") == 'V:text:"A"'


# FIX5b: Json.Document keeps exact decimal digits (measured 2026-12-08) -----------------------------------------------

def test_json_float_noise_round_trip_c4_221_shape():
    # c4_221: Json.FromValue of a record with a float-noise price, then Json.Document (saved answer: the table matches)
    assert _run('Json.Document(Text.FromBinary(Json.FromValue([a = 50, b = {99.90000000000001, 4995}])))'
                '[b]{0}') == "V:number:99.90000000000001"
    assert _run('Json.Document(Json.FromValue(99.90000000000001))') == "V:number:99.90000000000001"
    assert _run('Json.Document(Json.FromValue(0.1+0.2))') == "V:number:0.30000000000000004"


def test_json_float_noise_arithmetic_is_double():
    assert _run('Json.Document("0.1")+Json.Document("0.2")') == "V:number:0.30000000000000004"
    assert _run('Json.Document("9007199254740993")+1') == "V:number:9007199254740992"

