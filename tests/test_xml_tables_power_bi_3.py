"""Xml.Tables against Power BI's saved answers, set 3 (brief X2c: xml:space="preserve", Team-Thinker TASK 93).

The rows come from tests/pq_xml_tables_answers_3.json, generated from Power BI answers at generation time (batch x4x):
28 xml:space probes (x4x-d), the 7 documents that differed before the preserve rule (x4x-fail7), and a seeded sample of
60 of the 241 documents that were already equal (x4x-sample60; the 2 truncated answers are not compared exactly),
and the leading-U+FEFF text rows (x4x-bom: the fresh text-literal errors and the binary forms; see EXCLUDED_CACHE_CONFOUND).
A row has "expr" (the M expression exactly as Power BI saw it) and "expected" (Power BI's answer text). Each row is
evaluated with evaluate_to_text and must equal the saved answer text exactly. KNOWN_DIFFERENT must stay empty.
"""
import json
import os

import pytest

from analytics_studio.m_engine.evaluator import evaluate_to_text

ANSWERS = os.path.join(os.path.dirname(__file__), "pq_xml_tables_answers_3.json")

# id -> reason. Empty: every saved Power BI answer in this set is matched.
KNOWN_DIFFERENT: dict = {}

# id -> reason. Two rows whose M source is malformed (an unescaped quote inside the literal): Power BI reports a partition
# error from its own parser, which is not an Xml.Tables answer; not compared.
EXCLUDED_MALFORMED_SOURCE: dict = {
    "x4x_bom_b3_18": "malformed M source (unescaped quote in the literal): Power BI partition error, not an Xml.Tables answer",
    "x4x_bom_b3_19": "malformed M source (unescaped quote in the literal): Power BI partition error, not an Xml.Tables answer",
}

# id -> reason. Accepted text literals that start with U+FEFF are a Power BI session cache confound (Planner
# decision 2026-12-01): a text literal is an error when measured fresh; a later literal that differs only by the
# invisible U+FEFF reuses an earlier cached answer. These rows are not compared; the reason is listed per id.
EXCLUDED_CACHE_CONFOUND: dict = {
    'x4x_b2_36': 'error, but a binary form of the same document was evaluated earlier in the run: not fresh',
    'x4x_b2_56': 'accepted text literal with leading U+FEFF: Power BI session cache confound (Planner decision 2026-12-01)',
    'x4x_b3_0': 'accepted text literal with leading U+FEFF: Power BI session cache confound (Planner decision 2026-12-01)',
    'x4x_b3_1': 'accepted text literal with leading U+FEFF: Power BI session cache confound (Planner decision 2026-12-01)',
    'x4x_b3_27': 'accepted text literal with leading U+FEFF: Power BI session cache confound (Planner decision 2026-12-01)',
    'x4x_b3_28': 'accepted text literal with leading U+FEFF: Power BI session cache confound (Planner decision 2026-12-01)',
    'x4x_b3_3': 'accepted text literal with leading U+FEFF: Power BI session cache confound (Planner decision 2026-12-01)',
    'x4x_b3_4': 'accepted text literal with leading U+FEFF: Power BI session cache confound (Planner decision 2026-12-01)',
    'x4x_b4_27': 'accepted text literal with leading U+FEFF: Power BI session cache confound (Planner decision 2026-12-01)',
    'x4x_b4_52': 'accepted text literal with leading U+FEFF: Power BI session cache confound (Planner decision 2026-12-01)',
    'x4x_b4_53': 'error, but a binary form of the same document was evaluated earlier in the run: not fresh',
    'x4x_b4_54': 'error, but a binary form of the same document was evaluated earlier in the run: not fresh',
    'x4x_b4_55': 'error, but a binary form of the same document was evaluated earlier in the run: not fresh',
    'x4x_b4_56': 'error, but a binary form of the same document was evaluated earlier in the run: not fresh',
    'x4x_b4_57': 'error, but a binary form of the same document was evaluated earlier in the run: not fresh',
    'x4x_b4_58': 'error, but a binary form of the same document was evaluated earlier in the run: not fresh',
    'x4x_b4_59': 'error, but a binary form of the same document was evaluated earlier in the run: not fresh',
    'x4x_b4_60': 'error, but a binary form of the same document was evaluated earlier in the run: not fresh',
    'x4x_b4_61': 'error, but a binary form of the same document was evaluated earlier in the run: not fresh',
    'x4x_b4_62': 'error, but a binary form of the same document was evaluated earlier in the run: not fresh',
    'x4x_b4_63': 'error, but a binary form of the same document was evaluated earlier in the run: not fresh',
    'x4x_b5_7': 'accepted text literal with leading U+FEFF: Power BI session cache confound (Planner decision 2026-12-01)',
    'x4x_b6_5': 'accepted text literal with leading U+FEFF: Power BI session cache confound (Planner decision 2026-12-01)',
    'x4x_b6_7': 'accepted text literal with leading U+FEFF: Power BI session cache confound (Planner decision 2026-12-01)',
    'x4x_b_0': 'accepted text literal with leading U+FEFF: Power BI session cache confound (Planner decision 2026-12-01)',
    'x4x_b_1': 'accepted text literal with leading U+FEFF: Power BI session cache confound (Planner decision 2026-12-01)',
    'x4x_b_38': 'accepted text literal with leading U+FEFF: Power BI session cache confound (Planner decision 2026-12-01)',
}

with open(ANSWERS, encoding="utf-8") as handle:
    ROWS = json.load(handle)

ROW_BY_ID = {row["id"]: row for row in ROWS}


def _literal(xml: str) -> str:
    return '"' + xml.replace('"', '""').replace("\r", "#(cr)").replace("\n", "#(lf)").replace("\t", "#(tab)") + '"'


def _expression(xml: str) -> str:
    return "Xml.Tables(Text.ToBinary(" + _literal(xml) + "))"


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
    assert len(ROWS) == 204
    assert by_batch == {"x4x-d": 28, "x4x-fail7": 7, "x4x-sample60": 60, "x4x-bom": 109}
    assert not set(EXCLUDED_MALFORMED_SOURCE) & set(ROW_BY_ID)
    assert not set(EXCLUDED_CACHE_CONFOUND) & set(ROW_BY_ID)
    assert len({row["id"] for row in ROWS}) == len(ROWS)
    assert KNOWN_DIFFERENT == {}


# ---- own tests (not Power BI answers): each mutant of the preserve rule must fail one of these ----------------
# Answer text: a whitespace-only text cell reads text:"  " (V:table form); a column name is quoted as "Element:Text".

def test_own_preserve_inherited_from_grandparent() -> None:
    # own test: preserve on the root reaches a grandchild; the whitespace-only text is real text
    out = evaluate_to_text(_expression('<g xml:space="preserve"><p><c>  </c></p></g>'))
    assert 'text:"  "' in out


def test_own_default_on_nearer_ancestor_cancels_preserve() -> None:
    # own test: xml:space="default" on the parent cancels the preserve of the grandparent
    out = evaluate_to_text(_expression('<g xml:space="preserve"><p xml:space="default"><c>  </c></p></g>'))
    assert 'text:"  "' not in out


def test_own_default_on_the_element_cancels_preserve() -> None:
    # own test: xml:space="default" on the element itself
    out = evaluate_to_text(_expression('<r><a xml:space="default">  </a></r>'))
    assert 'text:"  "' not in out


def test_own_whitespace_between_children_stays_ignored_under_preserve() -> None:
    # own test: whitespace between child elements is not text, even under preserve
    out = evaluate_to_text(_expression('<r xml:space="preserve"><a x="1"><b>1</b></a>  <a x="2"><b>2</b></a></r>'))
    assert '"Element:Text"' not in out
    assert 'text:"  "' not in out


def test_own_text_starting_with_feff_is_a_root_level_error() -> None:
    # own test: text input whose first character is U+FEFF is refused as Xml.Document refuses it (no stripping)
    out = evaluate_to_text('Xml.Tables("\ufeff<r/>")')
    assert out == ("ERR:DataFormat.Error: Xml processing failed. Either the input is invalid or it isn't supported. "
                   "(Internal error: Data at the root level is invalid. Line 1, position 1.)")


def test_own_the_same_bytes_as_binary_with_bom_parse() -> None:
    # own test: decoding removes the BOM, so the binary form of the same text is accepted
    out = evaluate_to_text('Xml.Tables(Text.ToBinary("\ufeff<r><a>x</a></r>"))')
    assert out == 'V:table:cols=["a":"text"];rows=[list:[text:"x"]]'


def test_own_feff_inside_element_text_is_kept() -> None:
    # own test: U+FEFF in the middle of element text is kept as a character
    out = evaluate_to_text('Xml.Tables("<r><a>x\ufeffy</a></r>")')
    assert out == 'V:table:cols=["a":"text"];rows=[list:[text:"x\ufeffy"]]'
