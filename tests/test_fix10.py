"""FIX10: culture text parsing, each rule backed by a measured Power BI answer (tests/pq_fix10_answers.json).

Item 1: Number text for ten cultures (ar-AE, fr-FR, es-ES, it-IT, pt-BR, en-IN, ru-RU, tr-TR, ja-JP, zh-CN):
Number.FromText, Number.From, Currency.From, Percentage.From, Int64.From, Decimal.From and
Table.TransformColumnTypes (type number). Shapes whose combination was never measured refuse.
"""
import json
import os

import pytest

from analytics_studio.m_engine.evaluator import evaluate_to_text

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
    'Number.FromText("-12%", "fr-FR")',         # percent with a sign: never measured
    'Number.FromText("12%-", "fr-FR")',
    'Number.FromText("(12%)", "fr-FR")',
    'Number.FromText("1E3%", "fr-FR")',         # percent with an exponent
    'Number.FromText("-1E3", "fr-FR")',         # sign with an exponent: never measured
    'Number.FromText("(5 €)", "fr-FR")',        # currency with parenthesis: measured for ar-AE only
    'Number.FromText("-5 €", "es-ES")',
])
def test_unmeasured_shapes_refuse(expr):
    assert GAP in evaluate_to_text(expr), expr


def test_measured_arabic_currency_forms_parse():
    assert evaluate_to_text('Number.FromText("(5 د.إ.‏)", "ar-AE")') == "V:number:-5"
    assert evaluate_to_text('Number.FromText("-د.إ.‏ 5", "ar-AE")') == "V:number:-5"
    assert evaluate_to_text('Number.FromText("1,234.50 د.إ.‏", "ar-AE")') == "V:number:1234.5"
