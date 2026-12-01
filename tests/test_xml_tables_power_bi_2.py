"""Xml.Tables against Power BI's saved answers, set 2 (brief X2b, Team-Thinker TASK 91 and 92).

The rows come from tests/pq_xml_tables_answers_2.json, generated from Power BI answers at generation time (batches
x2: 180 Xml.Tables documents; x3: 75 parser inputs whose Power BI answer is a table; x6: 25 newest probes). A row has
either "xml" + "options" (the Text.ToBinary(literal) form) or "expr" (the M expression exactly as Power BI saw it).
Each row is evaluated in the M evaluator and rendered as in test_xml_tables_power_bi.py; a row passes when the rendering
equals Power BI's saved answer. KNOWN_DIFFERENT must stay empty: a row that cannot be matched is listed there with its
reason, and the test then fails until it is fixed or the list is reviewed.

Skipped Power BI answers (counted at generation time, not in the file): 117 error outcomes (parser error rows, covered
by tests/pq_xml_input_answers.json), 55 UNREPRESENTABLE outputs, and 3 table answers truncated at 16,383 characters
(their prefix equals ours; a truncated table cannot be compared as a whole).
"""
import json
import os

import pytest

from analytics_studio.m_engine import values as V
from analytics_studio.m_engine.evaluator import evaluate, root_env
from analytics_studio.m_engine.parser import parse
from analytics_studio.m_engine.values import MError

ANSWERS = os.path.join(os.path.dirname(__file__), "pq_xml_tables_answers_2.json")

# id -> reason. Empty: every saved Power BI answer in this set is matched.
KNOWN_DIFFERENT: dict = {}

# id -> reason, rows removed from the saved set on 2026-12-01 (brief X2c, Planner decision): an accepted text literal
# that starts with U+FEFF is a Power BI session cache confound, not an answer; the row is not compared.
EXCLUDED_CACHE_CONFOUND = {
    "x6_b6": "accepted text literal with leading U+FEFF: Power BI session cache confound (x2x t6 b6, "
             "after the binary form of the same document was evaluated)",
}

SKIPPED_FROM_POWER_BI = {
    "error outcome (parser error rows, tests/pq_xml_input_answers.json)": 117,
    "UNREPRESENTABLE output": 55,
    "table answer truncated at 16,383 characters (prefix equal)": 3,
}

with open(ANSWERS, encoding="utf-8") as handle:
    ROWS = json.load(handle)

ROW_BY_ID = {row["id"]: row for row in ROWS}


def _literal(xml: str) -> str:
    return '"' + xml.replace('"', '""').replace("\r", "#(cr)").replace("\n", "#(lf)").replace("\t", "#(tab)") + '"'


def _expression(xml: str, options=None) -> str:
    source = "Xml.Tables(Text.ToBinary(" + _literal(xml) + ")"
    if options is not None:
        source += ", " + options
    return source + ")"


def _source(row) -> str:
    return row["expr"] if "expr" in row else _expression(row["xml"], row["options"])


def render(value) -> str:
    """The rendering of an M value used by the saved answers (see test_xml_tables_power_bi.py)."""
    if isinstance(value, V.Null):
        return "null"
    if isinstance(value, V.Text):
        return repr(value.value)
    if isinstance(value, V.Table):
        if not value.columns:
            return "T[]"
        cols = ",".join(f"{name}:{kind}" for name, kind in value.columns)
        if not value.rows:
            return f"T[{cols}]{{}}"
        body = " ; ".join("(" + ", ".join(render(cell) for cell in row) + ")" for row in value.rows)
        return f"T[{cols}]{{{body}}}"
    raise AssertionError(f"unexpected M value {type(value).__name__}")


def run_source(source: str) -> str:
    try:
        return render(evaluate(parse(source), root_env()))
    except MError as err:
        return f"ERR:{err.reason}: {err.message or ''}"


# ---- Power BI's saved answers ----------------------------------------------------------------------

@pytest.mark.parametrize("row_id", [row["id"] for row in ROWS])
def test_saved_power_bi_answer(row_id: str) -> None:
    row = ROW_BY_ID[row_id]
    got = run_source(_source(row))
    if row_id in KNOWN_DIFFERENT:
        assert got != row["expected"], f"{row_id} is listed as different ({KNOWN_DIFFERENT[row_id]}) but now equals"
    else:
        assert got == row["expected"], f"{row_id}: Power BI {row['expected'][:300]} / ours {got[:300]}"


def test_rows_by_batch_and_known_list() -> None:
    by_batch: dict = {}
    for row in ROWS:
        by_batch[row["batch"]] = by_batch.get(row["batch"], 0) + 1
    assert len(ROWS) == 279
    assert by_batch == {"x2": 180, "x3": 75, "x6": 24}
    assert not set(EXCLUDED_CACHE_CONFOUND) & set(ROW_BY_ID)
    assert len({row["id"] for row in ROWS}) == len(ROWS)
    assert KNOWN_DIFFERENT == {}
    assert sum(SKIPPED_FROM_POWER_BI.values()) == 175


def test_the_parser_blockers_are_rows() -> None:
    # brief X2b Part B: the five outcome and text blockers from TASK 92 are in this set
    for row_id in ["x3_A3_06", "x3_B1_01", "x3_B1_02", "x3_B1_04", "x3_B1_23"]:
        assert row_id in ROW_BY_ID, row_id


# ---- own tests (not Power BI answers): a mutant of each rule must change one of these or a row above ----------

def test_own_self_closing_empty_pair_mix_is_stable() -> None:
    # own test: an empty pair <i></i> and a self-closing <i/> in one group: both read '' in Element:Text
    assert run_source(_expression("<r><i></i><i/></r>")) == \
        "T[Name:text,Table:table]{('i', T[Element:Text:text]{('') ; ('')})}"


def test_own_self_closing_with_quoted_gt_in_attribute_keeps_its_tag() -> None:
    # own test: a '>' inside a single-quoted attribute value does not end the start tag
    assert run_source(_expression("<r a='>'/>")) == "T[Attribute:a:text]{('>')}"
    out = run_source(_expression("<r><i a='>'/><i/></r>"))
    assert out.startswith("T[Name:text,Table:table]{('i', T[Attribute:a:text,")
    assert "('>', null)" in out and "(null, '')" in out
