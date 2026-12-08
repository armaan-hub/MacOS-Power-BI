"""FIX4: exact integer conversion of large doubles, null -> false in logical columns, and Date.FromText with a
custom Format (month names, two-digit years) against Power BI's saved answers.

Item 1 (c3_122): Int64.From of a double above 2**53 keeps the double's exact integer value. The saved answer row with
UnitPrice 1.005 has Huge = number:100499999999999984; Python's int(float) gives the same integer.
Item 2 (c3_133): a null replaced by false in a logical column keeps the column logical (saved answer: "logical").
Item 3 (c3_214, c3_297): Date.FromText with Format "dd-MMM-yy" / "dd-MMM-yyyy" and Culture en-US. The engine must equal
the saved answer or raise the explicit gap; it must never give a different value.
"""
import json
import os
import re

import pytest

from analytics_studio.m_engine import date_fns
from analytics_studio.m_engine.evaluator import evaluate_to_text

ANSWERS = os.path.join(os.path.dirname(__file__), "pq_fix4_formats_answers.json")
GAP = "is not supported by this engine yet"

with open(ANSWERS, encoding="utf-8") as handle:
    DOC = json.load(handle)


def _run(expr: str) -> str:
    return evaluate_to_text(expr)


# Item 1 ------------------------------------------------------------------------------------------------------------

def test_int64_of_large_double_keeps_exact_integer():
    # Power BI (c3_122 saved answer, UnitPrice 1.005): number:100499999999999984
    assert _run("Int64.From(Number.Power(10,14)*1000*1.005)") == "V:number:100499999999999984"
    assert _run("Int64.From(Number.Power(10,14)*1000*1.005)") == "V:number:" + str(int(float(10 ** 14) * 1000 * 1.005))


def test_int64_of_large_double_in_range_check_and_rounding():
    # the whole-number double keeps its exact value; a non-integer double keeps the 15 significant digits
    assert _run("Int64.From(Number.Power(10,15)*1.005)") == "V:number:1005000000000000"
    assert _run("Int64.From(2.5)") == "V:number:2"
    assert _run("Int64.From(3.5)") == "V:number:4"
    assert _run("Int64.From(9007199254740993)") == "V:number:9007199254740993"


def test_int64_range_error_unchanged():
    out = _run("try Int64.From(1e19) otherwise -1")
    assert out == "V:number:-1"


# Item 2 ------------------------------------------------------------------------------------------------------------

def test_null_to_false_in_logical_column_keeps_logical():
    out = _run('let t = #table(type table [A=logical, B=logical, C=text], {{null, true, "x"}, {false, null, null}}), '
               'r = Table.ReplaceValue(t, null, false, Replacer.ReplaceValue, {"A", "B"}) in r')
    assert out == 'V:table:cols=["A":"logical","B":"logical","C":"text"];rows=[list:[false,true,text:"x"],' \
                  'list:[false,false,null]]'


# Item 3 ------------------------------------------------------------------------------------------------------------

def _date_expr(text: str, fmt: str, culture: str) -> str:
    return f'Date.FromText("{text}", [Format="{fmt}", Culture="{culture}"])'


@pytest.mark.parametrize("item", [i for i in DOC["items"] if "text" in i and not i["text"].startswith("__")],
                         ids=lambda i: f'{i["text"]}-{i["format"]}')
def test_date_from_text_format_equals_power_bi(item):
    got = _run(_date_expr(item["text"], item["format"], item["culture"]))
    assert got == "V:date:" + item["expected"]


def test_date_from_text_format_round_trip_c3_297():
    # Power BI: Date.FromText(Date.ToText(PostDate, "dd-MMM-yyyy"), Format) = PostDate for every saved Same=true row
    rows = [i for i in DOC["items"] if i["script"] == "c3_297"]
    assert len(rows) == 10
    for item in rows:
        expected = item["expected"]
        y, m, d = (int(x) for x in expected.split("-"))
        months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
        text = f"{d:02d}-{months[m - 1]}-{y:04d}"
        assert _run(_date_expr(text, item["format"], item["culture"])) == "V:date:" + expected


def test_date_from_text_format_gaps_are_never_different():
    for item in DOC["gap_or_equal_extra"]:
        got = _run(_date_expr(item["text"], item["format"], item["culture"]))
        assert GAP in got or got.startswith("ERR:"), got


def test_month_name_counts_pinned():
    # the replay set is the measured one: 6 c3_214 rows and 10 c3_297 rows
    assert sum(1 for i in DOC["items"] if i["script"] == "c3_214") == 6
    assert sum(1 for i in DOC["items"] if i["script"] == "c3_297") == 10
    assert all(not re.search(r"/Users", json.dumps(i)) for i in DOC["items"])


def test_date_fns_module_loads():
    assert date_fns._date_from_format("01-Jan-26", "dd-MMM-yy", date_fns._CULTURES["en-us"]).isoformat() == \
        "2026-01-01"
