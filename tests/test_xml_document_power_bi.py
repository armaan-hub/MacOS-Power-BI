"""Xml.Document against Power BI's saved answers (brief X3, rules D1-D8 of Team-Thinker TASK 85).

The rows come from tests/pq_xml_document_answers.json, generated from Power BI's saved batch answers (the Document rows of
the m_t85x batches c1, d1, e1, f1, g2, h1, rd1, rd2 and the x5x probes c4). A row has "expr" (the M expression exactly as
Power BI saw it), "expected" (Power BI's answer text), and for literal inputs "xml" or "bytes_hex" and "encoding". Rows
without "xml" or "bytes_hex" are let-expressions or computed inputs; they are compared as written. Each row is evaluated
with evaluate_to_text and must equal the saved answer text exactly. KNOWN_DIFFERENT lists the rows that differ, with the
reason; it must stay small (more than six rows is a stop).
"""
import json
import os

import pytest

from analytics_studio.m_engine import values as V
from analytics_studio.m_engine.evaluator import evaluate_to_text
from analytics_studio.m_engine.xml_document import xml_document

ANSWERS = os.path.join(os.path.dirname(__file__), "pq_xml_document_answers.json")

# id -> reason. Each entry is outside the Document rules (text engine or parser message), not a Document answer.
KNOWN_DIFFERENT: dict = {
    "g2_g04_astral_utf8_D": "text engine: Text.ToList splits an astral character into two UTF-16 units; Power BI "
                            "errors on Character.ToNumber of the surrogate (not an Xml.Document rule)",
    "g2_g05_charref_astral_D": "text engine: same as g2_g04_astral_utf8_D (character reference to an astral character)",
    "x5x_c4_D_lit_name": "parser message: U+FEFF inside a tag name is 'cannot be included in a name' in Power BI; the "
                         "shared parser reports 'not well-formed (invalid token)' (xml_fns.py, not a Document rule)",
}

with open(ANSWERS, encoding="utf-8") as handle:
    ROWS = json.load(handle)

ROW_BY_ID = {row["id"]: row for row in ROWS}

DOC_HEAD = 'V:table:cols=["Name":"text","Namespace":"text","Value":"any","Attributes":"table"];rows=[list:['


def _lit(text: str) -> str:
    return '"' + text.replace('"', '""').replace("﻿", "#(feff)").replace("\n", "#(lf)").replace("\r", "#(cr)") \
        .replace("\t", "#(tab)") + '"'


def _doc(xml: str) -> str:
    return evaluate_to_text("Xml.Document(" + _lit(xml) + ")")


# ---- Power BI's saved answers ----------------------------------------------------------------------

@pytest.mark.parametrize("row_id", [row["id"] for row in ROWS])
def test_saved_power_bi_answer(row_id: str) -> None:
    row = ROW_BY_ID[row_id]
    got = evaluate_to_text(row["expr"])
    if row_id in KNOWN_DIFFERENT:
        assert got != row["expected"], f"{row_id} is listed as different ({KNOWN_DIFFERENT[row_id]}) but now equals"
    else:
        assert got == row["expected"], f"{row_id}: Power BI {row['expected'][:300]} / ours {got[:300]}"


def test_rows_by_batch_and_known_list() -> None:
    by_batch: dict = {}
    for row in ROWS:
        by_batch[row["batch"]] = by_batch.get(row["batch"], 0) + 1
    assert len(ROWS) == 258
    assert by_batch == {"c1": 2, "d1": 30, "e1": 1, "f1": 30, "g2": 22, "h1": 51, "rd1": 50, "rd2": 50,
                        "x5x_c4": 22}
    assert len({row["id"] for row in ROWS}) == len(ROWS)
    assert set(KNOWN_DIFFERENT) <= set(ROW_BY_ID)
    assert len(KNOWN_DIFFERENT) <= 6


# ---- own tests (not Power BI answers): each mutant of the Document rules must fail one of these -----------------

def test_own_arity_third_argument_is_refused() -> None:
    # own test: Xml.Document takes two arguments; a third is refused as the Power BI answer text (x5x D_bin8_enc1252)
    out = evaluate_to_text('Xml.Document(Binary.FromList({60,114,47,62}), 1252, 2)')
    assert out == "ERR:Expression.Error: 3 arguments were passed to a function which expects between 1 and 2."


def test_own_null_number_and_list_inputs_are_errors() -> None:
    # own test: a null, number or list contents is a type error, not a document
    for expr in ("Xml.Document(null)", "Xml.Document(12)", "Xml.Document({1})"):
        out = evaluate_to_text(expr)
        assert out.startswith("ERR:"), (expr, out)
        assert not out.startswith("V:"), expr


def test_own_text_with_leading_feff_is_a_root_level_error() -> None:
    # own test: a text input whose first character is U+FEFF is refused (no stripping)
    out = evaluate_to_text('Xml.Document("#(feff)<r/>")')
    assert out == ("ERR:DataFormat.Error: Xml processing failed. Either the input is invalid or it isn't supported. "
                   "(Internal error: Data at the root level is invalid. Line 1, position 1.)")


def test_own_binary_with_bom_is_accepted() -> None:
    # own test: the BOM of binary input is removed by the decoding, so the document is accepted
    out = evaluate_to_text('Xml.Document(Text.ToBinary("#(feff)<r><a>x</a></r>"))')
    assert out.startswith(DOC_HEAD + 'text:"r",text:"",')
    assert out.count('text:"a"') == 1


def test_own_quotes_are_not_escaped_in_text() -> None:
    # own test (rule D3): " and ' stay as written in a text value; & < > are escaped
    out = _doc("<r>a&amp;b&lt;c&gt;d\"e'f</r>")
    assert 'text:"a&amp;b&lt;c&gt;d\\"e\'f"' in out


def test_own_whitespace_only_element_is_an_empty_table() -> None:
    # own test (D2): whitespace-only text gives an empty table of the four columns
    out = _doc("<r><c>  </c></r>")
    assert 'table:cols=["Name":"text","Namespace":"text","Value":"any","Attributes":"table"];rows=[]' in out


def test_own_whitespace_between_children_is_dropped() -> None:
    # own test (D2, D5): whitespace between child elements is not text (no mixed content, no whitespace node)
    out = _doc("<r>\n  <a>1</a>\n  <b>2</b>\n</r>")
    assert "\\n" not in out and "  " not in out


def test_own_mixed_content_keeps_leading_text_and_drops_comments() -> None:
    # own test (D5): text nodes are kept (leading whitespace too) and escaped; comments and PIs are dropped
    out = _doc("<r>\n  t\n  <a>1</a>\n</r>")
    assert 'text:"\\n  t\\n  <a>1</a>"' in out
    out = _doc("<r>a<!--c--><?p q?>b</r>")
    assert 'text:"ab"' in out and "<!--" not in out and "<?p" not in out


def test_own_mixed_content_drops_comments_and_processing_instructions() -> None:
    # own test (D5): with child elements, comments and processing instructions are left out of the inner XML
    out = _doc("<r>a<!--c--><b>1</b><?p q?>z</r>")
    assert 'text:"a<b>1</b>z"' in out
    assert "<!--" not in out and "<?p" not in out


def test_own_cdata_only_is_raw_and_mixed_keeps_the_wrapper() -> None:
    # own test (D7): a CDATA-only element is its raw text; in mixed content the section stays verbatim
    assert 'text:"<y>"' in _doc("<r><![CDATA[<y>]]></r>")
    assert "x<![CDATA[<y>]]>z" in _doc("<r>x<![CDATA[<y>]]>z</r>")


def test_own_xmlns_declarations_and_xml_lang_are_not_attributes() -> None:
    # own test (D4): xmlns declarations and xml:lang are not in the Attributes table; other namespaced attributes are
    out = _doc('<r xmlns="urn:d" xmlns:p="urn:p" xml:lang="en" p:k="v" j="1"/>')
    assert 'text:"k",text:"urn:p",text:"v"' in out
    assert 'text:"j",text:"",text:"1"' in out
    assert "xmlns" not in out and "lang" not in out


def test_own_child_namespace_is_inherited() -> None:
    # own test (D6): a child without its own declaration takes the namespace of its parent (default and prefix)
    out = _doc('<r xmlns="urn:d"><a>1</a></r>')
    assert 'text:"a",text:"urn:d"' in out
    out = _doc('<p:r xmlns:p="urn:p"><p:a>1</p:a></p:r>')
    assert 'text:"r",text:"urn:p"' in out and 'text:"a",text:"urn:p"' in out


def test_own_two_megabyte_document() -> None:
    # own test: a 2 MB document with 40000 children; the root row holds one row per child
    item = "<i><n>12345</n><s>abcdefghijklmnopqrstuvwxyzabcdefghijklmnopqrstuvwxyz</s></i>"
    count = -(-2 * 1024 * 1024 // len(item))  # ceiling: at least 2 MB
    text = "<r>" + item * count + "</r>"
    assert len(text) >= 2 * 1024 * 1024
    value = xml_document(V.Text(text), V.Null())
    root = value.rows[0]
    assert root[0].value == "r"
    assert len(root[2].rows) == count


def test_own_depth_500() -> None:
    # own test: 500 nested elements; the leaf text is reached through 500 nested tables
    depth = 500
    text = "<a>" * depth + "x" + "</a>" * depth
    value = xml_document(V.Text(text), V.Null())
    node = value.rows[0]
    for _ in range(depth - 1):
        assert isinstance(node[2], V.Table)
        node = node[2].rows[0]
    assert node[2].value == "x"


def test_own_depth_1000_through_evaluator() -> None:
    # own test: 1000 nested elements evaluated through evaluate_to_text (covers both xml_document and to_canonical)
    depth = 1000
    out = _doc("<a>" * depth + "x" + "</a>" * depth)
    prefix = (
        'table:cols=["Name":"text","Namespace":"text","Value":"any","Attributes":"table"];'
        'rows=[list:[text:"a",text:"",'
    )
    empty_attrs = ',table:cols=["Name":"text","Namespace":"text","Value":"text"];rows=[]]]'
    assert out == "V:" + prefix * depth + 'text:"x"' + empty_attrs * depth
