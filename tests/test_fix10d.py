"""FIX10d: en-US whitespace-only number text (measured null), and the refusals that keep Date/Time paths agreeing.

Measured answers: tests/pq_fix10d_answers.json (copied from the saved en-US number answers, FT = Number.FromText,
CT = Table.TransformColumnTypes type number). Shapes never measured refuse with the 'not supported by this engine
yet' message; they are asserted here as refusals, not as answers.
"""
import json
import os

import pytest

from analytics_studio.m_engine.evaluator import evaluate_to_text

GAP = "is not supported by this engine yet"
FIXTURE = json.load(open(os.path.join(os.path.dirname(__file__), "pq_fix10d_answers.json"), encoding="utf-8"))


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
    if got.startswith("ERR:"):
        return "error:" + got[4:].split(":")[0]
    if got == "V:null":
        return "null"
    if got.startswith("V:number:"):
        return "num:" + got[len("V:number:"):]
    return "OTHER:" + got


def _expr(function, text, culture):
    if function == "FT":
        return "Number.FromText(%s, %s)" % (_m_literal(text), _m_literal(culture))
    return ('Table.TransformColumnTypes(#table({"a"},{{%s}}), {{"a", type number}}, %s){0}[a]'
            % (_m_literal(text), _m_literal(culture)))


ITEMS = FIXTURE["en_us_whitespace"]


@pytest.mark.parametrize("item", ITEMS, ids=lambda i: i["function"] + ":" + repr(i["text"])[:14])
def test_en_us_number_text_equals_power_bi(item):
    got = _read(evaluate_to_text(_expr(item["function"], item["text"], item["culture"])))
    assert got == item["expect"], item


@pytest.mark.parametrize("culture", ["en-US", "en-GB", "de-DE"])
def test_spaces_only_text_is_null_for_en_us_and_refused_elsewhere(culture):
    # FIX18 (CULT2, measured): en-GB white-space-only text is null (was refused before FIX18), like en-US
    got = evaluate_to_text('Number.FromText("  ", "%s")' % culture)
    if culture in ("en-US", "en-GB"):
        assert got == "V:null"
    else:
        assert got.startswith("ERR:Expression.Error") and GAP in got, got


@pytest.mark.parametrize("text", ["#(0009)", "#(00a0)", "#(3000)"])
def test_other_white_space_only_text_refuses_for_number_from_text_en_us(text):
    got = evaluate_to_text('Number.FromText(%s, "en-US")' % _m_literal(text.replace("#(0009)", "\t")
                                                                        .replace("#(00a0)", " ")
                                                                        .replace("#(3000)", "　")))
    assert got.startswith("ERR:Expression.Error") and GAP in got, got


@pytest.mark.parametrize("text", ["2PM ", "2PM#(00a0)", "#(0009)2PM", "07am59 ", "2PM"])
def test_padded_glued_meridiem_time_refuses_like_unpadded(text):
    got = evaluate_to_text("Time.FromText(%s, \"fr-FR\")" % _m_literal(text.replace("#(0009)", "\t")
                                                                       .replace("#(00a0)", " ")))
    assert got.startswith("ERR:Expression.Error") and GAP in got and "glued" in got, got


@pytest.mark.parametrize("text", ["#(00a0)", "#(0009)"])
def test_fr_fr_white_space_only_date_refuses_in_date_from_text(text):
    lit = _m_literal(text.replace("#(0009)", "\t").replace("#(00a0)", "\u00a0"))
    got = evaluate_to_text("Date.FromText(%s, \"fr-FR\")" % lit)
    assert got.startswith("ERR:Expression.Error") and GAP in got and "white space only" in got, got


@pytest.mark.parametrize("text", ["#(00a0)", "#(0009)"])
def test_fr_fr_white_space_only_change_type_stays_measured_error(text):
    # Measured (fix3d supp rows): Change Type gives DataFormat.Error for these texts; it is pinned, not changed
    lit = _m_literal(text.replace("#(0009)", "\t").replace("#(00a0)", "\u00a0"))
    got = evaluate_to_text('Table.TransformColumnTypes(#table({"a"},{{%s}}), {{"a", type date}}, "fr-FR"){0}[a]' % lit)
    assert got.startswith("ERR:DataFormat.Error"), got


def test_fr_fr_number_with_separator_date_refuses_in_both_paths():
    for expr in ('Date.FromText("5,26", "fr-FR")',
                 'Table.TransformColumnTypes(#table({"a"},{{"5,26"}}), {{"a", type date}}, "fr-FR"){0}[a]'):
        got = evaluate_to_text(expr)
        assert got.startswith("ERR:Expression.Error") and GAP in got and "separator" in got, (expr, got)
