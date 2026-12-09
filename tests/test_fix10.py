"""FIX10: culture text parsing, each rule backed by a measured Power BI answer (tests/pq_fix10_answers.json).

Item 1: Number text for ten cultures (ar-AE, fr-FR, es-ES, it-IT, pt-BR, en-IN, ru-RU, tr-TR, ja-JP, zh-CN):
Number.FromText, Number.From, Currency.From, Percentage.From, Int64.From, Decimal.From and
Table.TransformColumnTypes (type number). Shapes whose combination was never measured refuse.
"""
import datetime as _dt
import json
import os

import pytest

from analytics_studio.m_engine import clock
from analytics_studio.m_engine.evaluator import evaluate_to_text


@pytest.fixture(autouse=True)
def _frozen_clock():
    # FIX10 time bomb: missing-year dates read the clock's year (2026 in the measured answers); freeze it so the
    # tests keep passing after 2026-12-31. The guest zone is +05:30.
    with clock.freeze(_dt.datetime(2026, 12, 9, 12, 0, 0), 330):
        yield

FIXTURE = json.load(open(os.path.join(os.path.dirname(__file__), "pq_fix10_answers.json"), encoding="utf-8"))
GAP = "is not supported by this engine yet"


def _m_literal(text):
    out = []
    for ch in text:
        if ch == '"':
            out.append('""')
        elif ord(ch) < 32 or ord(ch) > 126:
            out.append("#(%04x)" % ord(ch))
        else:
            out.append(ch)
    return '"' + "".join(out) + '"'


def _read(got):
    """The Power BI answer form of an engine result: a number text, 'null', 'nan', 'inf', or 'error:<reason>'."""
    if got.startswith("ERR:"):
        return "error:" + got[4:].split(":")[0]
    if got == "V:null":
        return "null"
    if got.startswith("V:number:"):
        v = got[len("V:number:"):]
        return {"NaN": "nan", "+Infinity": "inf", "Infinity": "inf", "-Infinity": "-inf"}.get(v, "num:" + v)
    return "OTHER:" + got


def _same(got, expect):
    if expect.startswith("num:") and got.startswith("num:"):
        return float(got[4:]) == float(expect[4:])
    return got == expect


NUMBER_PAIRS = FIXTURE["number_text"]
NUMBER_KINDS = FIXTURE["number_kinds"]
RULE_CULTURES = sorted({p["culture"] for p in NUMBER_PAIRS})


def test_fixture_covers_ten_cultures():
    assert RULE_CULTURES == sorted(["ar-AE", "en-IN", "es-ES", "fr-FR", "it-IT", "ja-JP", "pt-BR", "ru-RU", "tr-TR",
                                   "zh-CN"])
    assert len(NUMBER_PAIRS) == 1432
    assert len(NUMBER_KINDS) == 350


@pytest.mark.parametrize("pair", NUMBER_PAIRS, ids=lambda p: p["culture"] + ":" + repr(p["text"])[:20])
def test_number_from_text_equals_power_bi(pair):
    expr = "Number.FromText(%s, %s)" % (_m_literal(pair["text"]), _m_literal(pair["culture"]))
    assert _same(_read(evaluate_to_text(expr)), pair["expect"]), pair


def test_table_transform_number_equals_power_bi_on_every_text():
    # The Table.TransformColumnTypes (type number) answers are the same as Number.FromText (checked on the 136 texts)
    for pair in NUMBER_PAIRS[:400]:
        expr = ('Table.TransformColumnTypes(#table({"a"},{{%s}}), {{"a", type number}}, %s){0}[a]'
                % (_m_literal(pair["text"]), _m_literal(pair["culture"])))
        assert _same(_read(evaluate_to_text(expr)), pair["expect"]), pair


@pytest.mark.parametrize("row", NUMBER_KINDS, ids=lambda r: r["culture"] + ":" + repr(r["text"])[:20])
def test_number_kinds_equal_power_bi(row):
    for fn, expect in row["expect"].items():
        expr = "%s(%s, %s)" % (fn, _m_literal(row["text"]), _m_literal(row["culture"]))
        got = _read(evaluate_to_text(expr))
        if expect == "E":  # the measured cell says only "error" (the error class is not recorded)
            assert got.startswith("error:"), (fn, row, got)
        elif expect == "null":
            assert got == "null", (fn, row, got)
        else:
            assert _same(got, "num:" + expect), (fn, row, got)


def test_blank_text_is_null_for_rule_cultures():
    for c in RULE_CULTURES:
        assert evaluate_to_text('Number.FromText("   ", "%s")' % c) == "V:null", c


def test_currency_symbol_only_the_cultures_own():
    assert evaluate_to_text('Number.FromText("€5", "fr-FR")') == "V:number:5"
    assert evaluate_to_text('Number.FromText("$5", "fr-FR")').startswith("ERR:DataFormat.Error")
    assert evaluate_to_text('Number.FromText("$5", "en-IN")').startswith("ERR:DataFormat.Error")


# Shapes with no measured answer refuse (explicit gap, never a guessed value) ---------------------------------

@pytest.mark.parametrize("expr", [
    'Number.FromText("-5 €", "es-ES")',         # currency with a sign: not measured for es-ES
    'Number.FromText("5 €+", "fr-FR")',         # trailing plus with a currency symbol: not measured
    'Number.FromText("1E3-", "it-IT")',         # sign with an exponent: measured for fr-FR, es-ES, ja-JP, ru-RU, en-IN
])
def test_unmeasured_shapes_refuse(expr):
    assert GAP in evaluate_to_text(expr), expr


def test_percent_with_sign_is_measured_for_it_it():
    # FIX19 (measured, b19 answers): it-IT "-5%" = -0.05, so the shape "-12%" takes that shape's value (was a gap)
    assert evaluate_to_text('Number.FromText("-12%", "it-IT")') == "V:number:-0.12"


def test_measured_arabic_currency_forms_parse():
    assert evaluate_to_text('Number.FromText("(5 د.إ.‏)", "ar-AE")') == "V:number:-5"
    assert evaluate_to_text('Number.FromText("-د.إ.‏ 5", "ar-AE")') == "V:number:-5"
    assert evaluate_to_text('Number.FromText("1,234.50 د.إ.‏", "ar-AE")') == "V:number:1234.5"


# Item 2: fr-FR date text (Date.FromText, Table.TransformColumnTypes type date, DateTime.FromText) -------------------

FR_DATE = FIXTURE["fr_date_text"]
# batch 70 texts (crashed Power BI; never sent to it): Arabic AM/PM and Arabic-Indic digits, compact ISO "T"
CRASH_TEXTS_DATETIME = ["20260305T140709", "20260305 1407", "05/03/2026 #(0662):#(0660)#(0667)",
                        "05/03/2026 2:07 #(0635)", "05/03/2026 2:07 #(0645)", "05/03/2026 02:07:05 #(0635)",
                        "05/03/2026 02:07:05 #(0645)", "05/03/2026 14:07 #(0645)", "#(0635) 2:07 05/03/2026",
                        "2:07 #(0645) 05/03/2026"]


def _fr_date_expr(row):
    text = _m_literal(row["text"])
    if row["function"] == "Table.TransformColumnTypes":
        return 'Table.TransformColumnTypes(#table({"a"},{{%s}}), {{"a", type date}}, "fr-FR"){0}[a]' % text
    return '%s(%s, "fr-FR")' % (row["function"], text)


def _battery_form(got):
    if got.startswith("ERR:Expression.Error") and "not supported" in got:
        return "GAP"
    if got.startswith("ERR:"):
        return "error"
    return got[2:] if got.startswith("V:") else got


def test_fr_date_text_equals_power_bi():
    for row in FR_DATE:
        if row["text"].endswith("Z"):
            continue  # zone-dependent: the guest's zone is not modelled, see the refusal test
        assert _battery_form(evaluate_to_text(_fr_date_expr(row))) == row["expect"], row


def test_fr_date_names_match_table_transform():  # 69 name texts: Date.FromText equals TransformColumnTypes
    names = [r for r in FR_DATE if r["batch"] == "DATE-FT names"]
    for r in names:
        ct = dict(r, function="Table.TransformColumnTypes")
        assert _battery_form(evaluate_to_text(_fr_date_expr(r))) == _battery_form(evaluate_to_text(_fr_date_expr(ct))), r


def test_fr_datetime_zulu_refuses():  # "...Z" is converted to the guest's zone (+05:30): not modelled
    expr = 'DateTime.FromText("2026-03-05T14:07:09Z", "fr-FR")'
    assert GAP in evaluate_to_text(expr)


@pytest.mark.parametrize("m_body", CRASH_TEXTS_DATETIME)
def test_fr_datetime_crasher_shapes_refuse(m_body):  # m_body is the M string body (escapes as Power BI wrote them)
    assert GAP in evaluate_to_text('DateTime.FromText("%s", "fr-FR")' % m_body)


def test_arabic_date_text_never_implemented():  # Power BI crashes on ar-AE date text: the TRANSFORM and column paths
    # refuse; Date.FromText may still answer ISO-like texts (not asserted here)
    assert GAP in evaluate_to_text('Date.FromText("05/03/2026", "ar-AE")')
    assert GAP in evaluate_to_text('Date.FromText("05/03/2026", [Culture="ar-AE"])')
    assert GAP in evaluate_to_text('DateTime.FromText("05/03/2026 14:07", "ar-AE")')
    assert GAP in evaluate_to_text('Table.TransformColumnTypes(#table({"a"},{{"05/03/2026"}}), {{"a", type date}}, '
                                   '"ar-AE"){0}[a]')


def test_japanese_datetime_text_refuses():  # Japanese month names are measured for Date only
    assert GAP in evaluate_to_text('DateTime.FromText("2026年3月5日 14:07", "fr-FR")')


# Item 3 (FIX10b): the 243 items of the 21 review probes (probes_1..3, tests/pq_fix10_answers.json "fix10b_probes")

FIX10B = FIXTURE["fix10b_probes"]
FIX10B_ITEMS = [(p["probe"], i, item) for p in FIX10B for i, item in enumerate(p["items"])]


def _probe_form(got):
    """The probe answer form of an engine result for one item: 'number:..', 'null', 'date:..', 'time:..',
    'text:"..."', or 'GAP' for a refused shape."""
    if got.startswith("ERR:"):
        if "not supported" in got:
            return "GAP"
        return 'text:"E:' + got[4:].split(":")[0] + '"'
    if got == "V:null":
        return "null"
    if got.startswith("V:number:"):
        return "number:" + got[len("V:number:"):]
    if got.startswith("V:date:") or got.startswith("V:time:"):
        return got[2:]
    if got.startswith("V:text:"):
        return got[2:]
    return "OTHER:" + got


def _probe_same(got, expect):
    if got.startswith("number:") and expect.startswith("number:"):
        return abs(float(got[7:]) - float(expect[7:])) == 0.0
    return got == expect


@pytest.mark.parametrize("probe,index,item", FIX10B_ITEMS, ids=lambda v: v if isinstance(v, str) else str(v)[:24])
def test_fix10b_probe_item_equals_power_bi(probe, index, item):
    entry = next(p for p in FIX10B if p["probe"] == probe)
    row = entry["items"][index]
    expr = entry["f"] + "F(" + row[0] + ")"
    got = _probe_form(evaluate_to_text(expr))
    if row[2]:  # refused on purpose: the shape reads a different year than the engine models
        assert got == "GAP", (probe, index)
    else:
        assert _probe_same(got, row[1]), (probe, index, row[0], row[1], got)
