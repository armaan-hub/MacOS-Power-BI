"""FIX5: silent wrong values found by corpus4 (function coverage), fixed against Power BI's saved answers.

1. List.FindText: null and number items never match (c4_053 numbers, null_items).
2. Json.Document: a whole number of 16 significant digits keeps its exact text (c4_015 bigint); other numbers beyond
   15 significant digits are refused, not rounded.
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
        if case["case"] in ("numbers", "null_items", "bigint", "null_record", "null"):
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
    assert _run('Json.Document("1000000000000000000")') == "V:number:1000000000000000000"


def test_json_unmeasured_big_numbers_refuse_not_round():
    assert GAP in _run('Json.Document("12345678901234567890")')  # 2^63 or more
    assert GAP in _run('Json.Document("1.2345678901234567")')    # decimal with 17 significant digits
    assert GAP in _run('Json.Document("9007199254740993.0")')    # fraction with 16 significant digits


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
