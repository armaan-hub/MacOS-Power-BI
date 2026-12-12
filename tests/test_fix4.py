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


# Restrictions (FIX4 review): every behaviour without a saved Power BI answer stays a refusal -----------------------

def _gap(expr: str) -> bool:
    return GAP in _run(expr) or _run(expr).startswith("UNREPRESENTABLE")


def test_logical_replace_only_null_to_false():
    # measured (c3_133): null -> false only; every other logical replacement keeps the old refusal
    base = 'Table.ReplaceValue(#table(type table [A=logical],{{false},{true}}), %s, %s, Replacer.ReplaceValue, {"A"})'
    assert _gap(base % ("true", "false"))
    assert _gap(base % ("null", "true"))
    assert _gap(base % ("false", "true"))
    assert _gap(base % ("false", "false"))
    assert _gap('Table.ReplaceValue(#table(type table [A=logical],{{false},{true}}), "x", false, '
                'Replacer.ReplaceValue, {"A"})')
    assert _run(base % ("null", "false")).startswith("V:table:cols=[\"A\":\"logical\"]")


_NAME_NEIGHBOURS = [
    ("01-01-26", "dd-MM-yy"), ("1/1/26", "d/M/yy"), ("26-Jan-01", "yy-MMM-dd"), ("01.Jan.26", "dd.MMM.yy"),
    ("01/Jan/2026", "dd/MMM/yyyy"),
    ("01 January 2026", "dd MMMM yyyy"), ("Mar 4, 2026", "MMM d, yyyy"),
]


@pytest.mark.parametrize("text,fmt", _NAME_NEIGHBOURS)
def test_date_format_neighbours_keep_the_gap(text, fmt):
    assert _gap(f'Date.FromText("{text}", [Format="{fmt}", Culture="en-US"])'), (text, fmt)


def test_date_format_d_month_shapes_now_measured():
    # FIX13 (corpus8 c8_197): Power BI answers these as 2026-03-05 for en-US
    assert _run('Date.FromText("1-Jan-26", [Format="d-MMM-yy", Culture="en-US"])') == "V:date:2026-01-01"
    assert _run('Date.FromText("1 Jan 2026", [Format="d MMM yyyy", Culture="en-US"])') == "V:date:2026-01-01"


def test_date_format_measured_shapes_need_exact_culture_and_year_range():
    assert _gap('Date.FromText("01-Jan-26", [Format="dd-MMM-yy", Culture="en-us"])')  # lower-case name
    assert _gap('Date.FromText("01-Jan-26", [Format="dd-MMM-yy", Culture="de-DE"])')
    assert _gap('Date.FromText("01-Jan-30", [Format="dd-MMM-yy", Culture="en-US"])')  # pivot unmeasured from 30
    assert _gap('Date.FromText("01-Jan-99", [Format="dd-MMM-yy"])')
    assert _run('Date.FromText("01-Jan-29", [Format="dd-MMM-yy", Culture="en-US"])') == "V:date:2029-01-01"
    assert _run('Date.FromText("01-Jan-26", [Format="dd-MMM-yy"])') == "V:date:2026-01-01"


def test_date_format_case_and_spacing_as_measured_in_e2():
    # e2 (MMM d, yyyy): upper- and lower-case month names are read; a trailing or leading space, a leading "0" or
    # a text with the wrong shape is a parse error (not a value)
    assert _run('Date.FromText("01-JAN-26", [Format="dd-MMM-yy", Culture="en-US"])') == "V:date:2026-01-01"
    assert _run('Date.FromText("01-jan-26", [Format="dd-MMM-yy", Culture="en-US"])') == "V:date:2026-01-01"
    assert "We couldn't parse" in _run('Date.FromText("01-Jan-26 ", [Format="dd-MMM-yy", Culture="en-US"])')
    assert "We couldn't parse" in _run('Date.FromText(" 01-Jan-26", [Format="dd-MMM-yy", Culture="en-US"])')
    assert "We couldn't parse" in _run('Date.FromText("001-Jan-26", [Format="dd-MMM-yy", Culture="en-US"])')


def test_month_and_day_names_only_for_measured_pairs():
    assert _run("Date.MonthName(#date(2026,4,7), \"es-ES\")") == 'V:text:"abril"'  # c3_270
    assert _run('Date.DayOfWeekName(#date(2026,4,7), "es-ES")') == 'V:text:"martes"'  # S2.3 R9
    assert _run('Date.MonthName(#date(2026,4,7), "it-IT")') == 'V:text:"aprile"'  # S2.3 R9
    assert _run('Date.DayOfWeekName(#date(2026,4,7), "it-IT")') == 'V:text:"martedì"'  # S2.3 R9
    assert _run('Date.MonthName(#date(2026,4,7), "en-US")') == 'V:text:"April"'
    assert _run('Date.DayOfWeekName(#date(2026,4,7), "de-DE")') == 'V:text:"Dienstag"'


def test_percentage_and_int64_under_de_de_measured_shapes_only():
    def conv(value: str, type_name: str) -> str:
        return _run(f'Table.TransformColumnTypes(#table({{"A"}},{{{{{value}}}}}), {{{{"A", {type_name}}}}}, "de-DE")')

    assert conv('"10%"', "Percentage.Type") == 'V:table:cols=["A":"number"];rows=[list:[number:0.1]]'
    assert conv('"5,5%"', "Percentage.Type") == 'V:table:cols=["A":"number"];rows=[list:[number:0.055]]'
    assert conv('""', "Percentage.Type") == 'V:table:cols=["A":"number"];rows=[list:[null]]'
    for neighbour in ['"5.5%"', '"1.234,5%"', '"-5%"', '" 5%"', '"  "', '"5,5"']:
        assert _gap(f'Table.TransformColumnTypes(#table({{"A"}},{{{{{neighbour}}}}}), {{{{"A", Percentage.Type}}}}, "de-DE")'), neighbour
    assert conv('"12"', "Int64.Type") == 'V:table:cols=["A":"number"];rows=[list:[number:12]]'
    assert conv('""', "Int64.Type") == 'V:table:cols=["A":"number"];rows=[list:[null]]'
    for neighbour in ['"1.234"', '"-3"', '"+3"', '"3 "', '"  "']:
        assert _gap(f'Table.TransformColumnTypes(#table({{"A"}},{{{{{neighbour}}}}}), {{{{"A", Int64.Type}}}}, "de-DE")'), neighbour


def test_en_us_is_no_culture_only_for_number_to_text():
    assert _run('Table.TransformColumnTypes(#table({"A"},{{0.75}}), {{"A", type text}}, "en-US")') == \
        'V:table:cols=["A":"text"];rows=[list:[text:"0.75"]]'
    # any other pair under en-US keeps its previous behaviour: the fractional number to a date is refused
    assert _gap('Table.TransformColumnTypes(#table({"A"},{{0.5}}), {{"A", type date}}, "en-US")')
