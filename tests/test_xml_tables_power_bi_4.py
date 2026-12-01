"""Xml.Tables against Power BI's saved answers, set 4 (brief T2, Team-Thinker TASK 95).

The rows come from tests/pq_xml_tables_answers_4.json, taken from Power BI's saved answers at generation time (batch x4x):
the 12 text-literal forms that start with U+FEFF and then spaces or a newline before the root element (x4x-ws: one row
from b2 index 36 and eleven rows from b4 indexes 53 to 63, the 1 to 11 trailing-space rows). Each is a fresh
"Data at the root level is invalid" DataFormat error that was not a row of set 3.
A row has "expr" (the M expression exactly as Power BI saw it) and "expected" (Power BI's answer text). Each row is
evaluated with evaluate_to_text and must equal the saved answer text exactly. KNOWN_DIFFERENT must stay empty.
"""
import json
import os

import pytest

from analytics_studio.m_engine.evaluator import evaluate_to_text

ANSWERS = os.path.join(os.path.dirname(__file__), "pq_xml_tables_answers_4.json")

# id -> reason. Empty: every saved Power BI answer in this set is matched.
KNOWN_DIFFERENT: dict = {}

with open(ANSWERS, encoding="utf-8") as handle:
    ROWS = json.load(handle)

ROW_BY_ID = {row["id"]: row for row in ROWS}


@pytest.mark.parametrize("row_id", [row["id"] for row in ROWS])
def test_saved_power_bi_answer(row_id: str) -> None:
    row = ROW_BY_ID[row_id]
    got = evaluate_to_text(row["expr"])
    if row_id in KNOWN_DIFFERENT:
        assert got != row["expected"], f"{row_id} is listed as different ({KNOWN_DIFFERENT[row_id]}) but now equals"
    else:
        assert got == row["expected"], f"{row_id}: Power BI {row['expected'][:300]} / ours {got[:300]}"


def test_rows_by_batch_and_known_list() -> None:
    assert len(ROWS) == 12
    assert {row["batch"] for row in ROWS} == {"x4x-ws"}
    assert len({row["id"] for row in ROWS}) == len(ROWS)
    assert KNOWN_DIFFERENT == {}
    assert all(row["expected"].startswith("ERR:DataFormat.Error: Xml processing failed.") for row in ROWS)
    assert all("Data at the root level is invalid. Line 1, position 1." in row["expected"] for row in ROWS)


def test_own_one_space_before_root_is_a_root_level_error() -> None:
    # own test: a text with a leading U+FEFF and one space before the root is refused at the root level
    out = evaluate_to_text('Xml.Tables("﻿ <r/>")')
    assert "Data at the root level is invalid. Line 1, position 1." in out


def test_own_space_after_feff_in_binary_form_is_accepted() -> None:
    # own test (not a Power BI answer): the binary form is accepted (decoding removes the BOM, then the root is parsed)
    out = evaluate_to_text('Xml.Tables(Text.ToBinary("﻿  <r><a>1</a></r>"))')
    assert out == 'V:table:cols=["a":"text"];rows=[list:[text:"1"]]'
