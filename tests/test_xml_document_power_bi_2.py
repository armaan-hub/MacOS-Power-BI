"""Xml.Document against Power BI's saved answers, second set (MF1 brief, rules A-D of the fix pass).

The rows come from tests/pq_xml_document_answers_2.json, generated from the x6x batches (Power BI answers): c0..c7 (the
200 documents, minus 8 astral documents recorded UNREPRESENTABLE) and the probe batches p0..p4 (105 probes, minus 2
probe-form errors recorded UNREPRESENTABLE). Each row is evaluated with evaluate_to_text and must equal the saved answer
text exactly. TRUNCATED_RECORD lists rows whose saved answer was cut at 16383 characters when Power BI's answer was
recorded; for those only the saved prefix is compared, and the length of the saved answer is checked. KNOWN_DIFFERENT
must stay empty; more than six rows is a stop.

The BRIEF_EXAMPLES below are the Power BI answers quoted in the fix brief (not rows of the saved file); they are checked
on the Value of the root row.
"""
import json
import os

import pytest

from analytics_studio.m_engine import values as V
from analytics_studio.m_engine.values import MError
from analytics_studio.m_engine.evaluator import evaluate_to_text
from analytics_studio.m_engine.xml_document import xml_document

ANSWERS = os.path.join(os.path.dirname(__file__), "pq_xml_document_answers_2.json")

KNOWN_DIFFERENT: dict = {}

TRUNCATED_RECORD: dict = {
    "x6x_c7_L000": "Power BI's recorded answer is cut at 16383 characters (the recording cap); the engine text is longer",
    "x6x_c7_L002": "Power BI's recorded answer is cut at 16383 characters (the recording cap); the engine text is longer",
}
RECORD_CAP = 16383

with open(ANSWERS, encoding="utf-8") as handle:
    ROWS = json.load(handle)

ROW_BY_ID = {row["id"]: row for row in ROWS}


def _value(xml: str):
    """Value of the root row (Power BI's Value column) for the given text input."""
    return xml_document(V.Text(xml), V.Null()).rows[0][2]


# ---- Power BI's saved answers ----------------------------------------------------------------------

@pytest.mark.parametrize("row_id", [row["id"] for row in ROWS])
def test_saved_power_bi_answer(row_id: str) -> None:
    row = ROW_BY_ID[row_id]
    got = evaluate_to_text(row["expr"])
    if row_id in KNOWN_DIFFERENT:
        assert got != row["expected"], f"{row_id} is listed as different but now equals"
    elif row_id in TRUNCATED_RECORD:
        assert len(row["expected"]) == RECORD_CAP, row_id
        assert got.startswith(row["expected"]), f"{row_id}: prefix differs"
    else:
        assert got == row["expected"], f"{row_id}: Power BI {row['expected'][:300]} / ours {got[:300]}"


def test_rows_by_batch_and_lists() -> None:
    by_batch: dict = {}
    for row in ROWS:
        by_batch[row["batch"]] = by_batch.get(row["batch"], 0) + 1
    assert len(ROWS) == 295
    assert by_batch == {"x6x_c0": 25, "x6x_c1": 25, "x6x_c2": 25, "x6x_c3": 23, "x6x_c4": 22, "x6x_c5": 24,
                        "x6x_c6": 25, "x6x_c7": 23, "x6x_p0": 23, "x6x_p1": 25, "x6x_p2": 25, "x6x_p3": 25,
                        "x6x_p4": 5}
    assert len({row["id"] for row in ROWS}) == len(ROWS)
    assert KNOWN_DIFFERENT == {}
    assert set(TRUNCATED_RECORD) <= set(ROW_BY_ID)
    assert len(KNOWN_DIFFERENT) + len(TRUNCATED_RECORD) <= 6


# ---- Power BI answers quoted in the fix brief (rules A-D) -----------------------------------------------

BRIEF_EXAMPLES = [
    # rule A (D8): added declarations after the source-order attributes, reverse order of first use
    ('<r xmlns:p="u">t<a p:k="1"/></r>', 'text', 't<a p:k="1" xmlns:p="u" />'),
    ('<r xmlns:p="u" xmlns:q="v">t<a p:k="1" q:j="2"/></r>', 'text', 't<a p:k="1" q:j="2" xmlns:q="v" xmlns:p="u" />'),
    ('<r xmlns:p="u" xmlns:q="v">t<p:a q:j="1"/></r>', 'text', 't<p:a q:j="1" xmlns:q="v" xmlns:p="u" />'),
    ('<r xmlns:p="u" xmlns:q="v">t<q:a p:k="1"><p:b/></q:a></r>', 'text',
     't<q:a p:k="1" xmlns:p="u" xmlns:q="v"><p:b /></q:a>'),
    ('<r xmlns:p="u">t<a xmlns:q="v" p:k="1"/></r>', 'text', 't<a xmlns:q="v" p:k="1" xmlns:p="u" />'),
    ('<r xmlns="d">t<a k="1"/></r>', 'text', 't<a k="1" xmlns="d" />'),
    # rule C (D7): a CDATA node before any non-blank text gives the first CDATA content only
    ('<r><![CDATA[a]]><![CDATA[b]]></r>', 'text', 'a'),
    ('<r><![CDATA[a]]>t</r>', 'text', 'a'),
    ('<r><![CDATA[a]]><b/></r>', 'text', 'a'),
    ('<r><b/><![CDATA[a]]></r>', 'text', 'a'),
    ('<r><b/> <![CDATA[a]]></r>', 'text', 'a'),
    ('<r><![CDATA[]]><![CDATA[a]]></r>', 'text', ''),
    ('<r><b/><![CDATA[]]></r>', 'text', ''),
    ('<r><![CDATA[a]]> <![CDATA[b]]></r>', 'text', 'a'),
    # rule C: a non-blank text before the first CDATA keeps the wrappers
    ('<r>t<![CDATA[a]]></r>', 'text', 't<![CDATA[a]]>'),
    ('<r><b/>t<![CDATA[a]]></r>', 'text', '<b />t<![CDATA[a]]>'),
    ('<r>x<b/><![CDATA[a]]>y</r>', 'text', 'x<b /><![CDATA[a]]>y'),
    ('<r>&amp;<![CDATA[a]]></r>', 'text', '&amp;<![CDATA[a]]>'),
    # rule D: xml:space preserve keeps whitespace-only text nodes in the inner XML
    ('<r xml:space="preserve">t<b/> </r>', 'text', 't<b /> '),
    ('<r xml:space="preserve"> <b/>t</r>', 'text', ' <b />t'),
    ('<r xml:space="preserve">t<b> </b></r>', 'text', 't<b> </b>'),
    ('<r xml:space="preserve">t<b/>  <c/></r>', 'text', 't<b />  <c />'),
    ('<r>t<b xml:space="preserve"> </b></r>', 'text', 't<b xml:space="preserve"> </b>'),
    ('<r xml:space="preserve"> </r>', 'table', 0),
]


@pytest.mark.parametrize("xml,kind,expected", BRIEF_EXAMPLES)
def test_brief_example_power_bi_answer(xml: str, kind: str, expected) -> None:
    value = _value(xml)
    if kind == "table":
        assert isinstance(value, V.Table) and len(value.rows) == expected, xml
    else:
        assert isinstance(value, V.Text), xml
        assert value.value == expected, (xml, value.value)


# ---- own tests (not Power BI answers) -----------------------------------------------------------------

def test_own_d8_first_use_not_repeated_under_ancestor_that_declared_inside() -> None:
    # own test: p is declared inside the inner XML by <a>, so the descendant <p:b> does not get it again
    value = _value('<r xmlns:p="u">t<a xmlns:p="u"><p:b/></a></r>')
    assert value.value == 't<a xmlns:p="u"><p:b /></a>'


def test_own_d8_two_prefixes_on_one_element() -> None:
    # own test: element prefix first, then attributes left to right, reversed on output
    # first use: s (element), p, q; reversed on output: q, p, s
    value = _value('<r xmlns:p="u" xmlns:q="v" xmlns:s="w">t<s:a p:k="1" q:j="2"/></r>')
    assert value.value == 't<s:a p:k="1" q:j="2" xmlns:q="v" xmlns:p="u" xmlns:s="w" />'


def test_own_d8_default_namespace_with_prefix() -> None:
    # own test: a inherits the default namespace d (first use: its own prefix '', then p:k); reversed: p, then ''
    value = _value('<r xmlns="d" xmlns:p="u">t<a p:k="1"/></r>')
    assert value.value == 't<a p:k="1" xmlns:p="u" xmlns="d" />'


def test_own_b_rule_b_escapes_in_attribute_value() -> None:
    # own test (rule B): newline, carriage return and > are written as &#xA; &#xD; &gt;
    value = _value('<r>t<a v="x&#10;y&#13;z&gt;"/></r>')
    assert value.value == 't<a v="x&#xA;y&#xD;z&gt;" />'


def test_own_b_quote_in_attribute_is_escaped_and_tab_stays_raw() -> None:
    # own test (rule B): " becomes &quot;; a tab in an attribute value is written raw
    value = _value('<r>t<a v="&quot;q&quot;&#9;x"/></r>')
    assert value.value == 't<a v="&quot;q&quot;\tx" />'


def test_own_c_cdata_after_text_keeps_wrappers() -> None:
    # own test (rule C): a CDATA after a non-blank text keeps the wrapper, even when a later node is a CDATA too
    value = _value('<r>t<![CDATA[a]]><![CDATA[b]]></r>')
    assert value.value == 't<![CDATA[a]]><![CDATA[b]]>'


def test_own_d_space_default_cancels_preserve() -> None:
    # own test (rule D): "default" on the element cancels an inherited preserve
    value = _value('<r xml:space="preserve">t<b xml:space="default"> </b></r>')
    assert value.value == 't<b xml:space="default"></b>'


def test_own_d_space_other_value_is_a_parser_error() -> None:
    # own test: an xml:space value other than default or preserve is refused by the shared parser (unchanged)
    with pytest.raises(MError) as info:
        _value('<r xml:space="preserve">t<b xml:space="foo"> </b></r>')
    assert "'foo' is an invalid xml:space value" in str(info.value)


def test_own_d_space_element_only_container_ignores_whitespace() -> None:
    # own test (rule D): element-only container: whitespace between children is ignored even under preserve
    value = _value('<r xml:space="preserve">\n <a>1</a>\n <b>2</b>\n</r>')
    assert isinstance(value, V.Table) and len(value.rows) == 2
