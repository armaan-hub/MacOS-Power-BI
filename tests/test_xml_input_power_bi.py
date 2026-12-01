"""Xml input decoding and the strict XML parser against Power BI's saved answers.

The rows come from tests/pq_xml_input_answers.json (generated from Power BI answers for Xml.Tables;
input spec, encoding argument, outcome and exact error text). Row kinds:
- "error": the saved error text (DataFormat.Error: ...). Our error text must be the same.
- "cells": a text output: the code points of the first record's 'a' value. Our value must give the same list.
- "shape": a table output (Xml.Tables shapes are not built yet, X2/X3). Only accept or reject is compared.
- "per_byte": one row per code page: the 128 single-byte answers for bytes 0x80-0xFF inside <r><a>.
- "text" (older X1 rows): the saved document text and decoded text.

Two assertions per row:
- OUTCOME (accept or reject; for accepted rows the cells, text or table shape): equal for every row. The only
  exceptions are KNOWN_DIFFERENT_ERRORS (outcome differences by design, kept as saved) and KNOWN_OUTCOME_DIFFERENT,
  which must stay empty.
- TEXT (the error message of a rejected row): equal, except the rows in KNOWN_TEXT_DIFFERENT (outcome equal, generic
  wrapper text). Each listed row must still differ in text, so a later fix shrinks the list.
A decoded-text check (the text the parser receives) is a separate test.
"""
import json
import os

import pytest

from analytics_studio.m_engine import values as V
from analytics_studio.m_engine.values import MError
from analytics_studio.m_engine.xml_fns import CData, Node, Text, decode_xml_input, parse_xml

ANSWERS = os.path.join(os.path.dirname(__file__), "pq_xml_input_answers.json")

# id -> reason. These rows must still differ from Power BI's answer.
KNOWN_DIFFERENT_ERRORS = {
    "p_bin_20932_T": "code page 20932 is refused by name (Power BI's bytes differ from Python's codec)",
    "p_bin_65000_T": "code page 65000 is refused by name (UTF-7 differs from Python's codec)",
    "x1b_q2a_page_38598": "code page 38598 is refused by name (single-byte answers differ from Python's codec)",
    "x1b_q2a_page_65000": "code page 65000 is refused by name (UTF-7 differs from Python's codec)",
    "m_text_enc_T": "unexplained Power BI behaviour for a single non-ASCII character; text input ignores the encoding",
    "n_text_1252_T": "unexplained Power BI behaviour for a single non-ASCII character; text input ignores the encoding",
    "n_text_20127_T": "unexplained Power BI behaviour for a single non-ASCII character; text input ignores the encoding",
}

# Outcome differences that are not allowed: must stay empty (X1c). A row here is a failure of the outcome test.
KNOWN_OUTCOME_DIFFERENT: dict = {}

# id -> reason: the outcome equals Power BI's, the error text does not. Must shrink as the text is matched. Empty after
# X1c: every saved error text is reproduced exactly.
KNOWN_TEXT_DIFFERENT: dict = {}

# The saved rows above say "é" for these text inputs. Power BI's own cell values (batches k1 and k2 in the Team-Thinker
# TASK 87 set) are the code points listed here, so the saved text is not a Power BI answer for these rows.
POWER_BI_CELLS = {
    "m_text_enc_T": "195,169",
    "n_text_1252_T": "195,169",
    "n_text_20127_T": "63,63",
}

# Code pages refused by name: an M error, never a guessed value (brief X1b item 4).
REFUSED_CODE_PAGES = [38598, 65000, 932, 936, 949, 950, 20932, 51932, 50220]

# Rows left out of the saved file, counted by reason at generation time.
SKIPPED_BY_REASON = {
    "Xml.Document expression (a duplicate of a Tables row; not X1)": 143,
    "Power BI partition failure (NUL in M source)": 2,
    "output not representable (astral character in a value)": 2,
    "let-body error after a good parse (Character.ToNumber on astral text)": 2,
    "M input shape not read (concatenation, Text.Repeat)": 4,
    "options argument (Implementation, Foo, list, text)": 21,
    "Text.ToBinary invalid code page (M error before Xml)": 8,
    "9 rows with bytes built in Python (code pages 932, 936, 949, 950, 1251, 1253, 38598, 50220, 51932): Power BI bytes "
    "not saved, rows removed": 9,
    "M input not read (Text.Repeat, surrogate or other escapes), X1b generation": 4,
    "M-level error from the probe expression (We couldn't convert to Number), X1b generation": 3,
}

with open(ANSWERS, encoding="utf-8") as handle:
    ROWS = json.load(handle)


def _source(spec):
    kind = spec["kind"]
    if kind == "text":
        return V.Text(spec["value"])
    if kind == "binary":
        return V.Binary(bytes.fromhex(spec["hex"]))
    return {
        "number": V.Number(5.0), "logical": V.Logical(True), "list": V.List(()),
        "record": V.Record(()), "table": V.Table((), ()), "date": V.Null(), "null": V.Null(),
        "function": object(),  # not Text or Binary: any non-Text/Binary value takes the same path
    }[spec["type"]]


def _encoding(spec):
    if spec is None:
        return None
    if isinstance(spec, dict):
        if "text" in spec:
            return V.Text(spec["text"])
        if "list" in spec:
            return V.List(())
        return V.Logical(spec["logical"])
    return V.Number(float(spec))


def _run(row):
    """Return ('ok', text) or ('error', 'Reason: message') as the implementation gives them."""
    try:
        text = decode_xml_input(_source(row["source"]), _encoding(row.get("encoding")))
    except MError as err:
        return ("error", f"{err.reason}: {err.message}")
    try:
        parse_xml(text)
    except MError as err:
        return ("error", f"{err.reason}: {err.message}")
    return ("ok", text)


def _cells(text):
    """Code points of the first record's 'a' value, as the saved 'cells' rows give them."""
    root = [c for c in parse_xml(text).children if isinstance(c, Node)][0]
    a = [c for c in root.children if isinstance(c, Node) and c.name == "a"][0]
    return ",".join(str(ord(c)) for c in "".join(x.value for x in a.children if isinstance(x, (Text, CData))))


def _cells_of_row(row):
    """('cells', our code points) for a row that decodes and parses; otherwise the error result."""
    got = _run(row)
    if got[0] == "error":
        return got
    return ("cells", _cells(got[1]))


def _per_byte(row):
    lo, hi = row["byte_range"]
    head = bytes.fromhex(row["source"]["template_hex"])
    tail = bytes.fromhex(row["source"]["tail_hex"])
    results = []
    for b in range(lo, hi + 1):
        try:
            text = decode_xml_input(V.Binary(head + bytes([b]) + tail), _encoding(row.get("encoding")))
            parse_xml(text)
            results.append(_cells(text))
        except MError:
            results.append("E")
    return results


def _equal_to_power_bi(row):
    """True when our answer is the Power BI answer saved for the row."""
    if row["id"] in POWER_BI_CELLS:
        return _cells_of_row(row) == ("cells", POWER_BI_CELLS[row["id"]])
    if row["outcome"] == "per_byte":
        return _per_byte(row) == row["results"]
    if row["outcome"] == "error":
        return _run(row) == ("error", row["error"])
    got = _run(row)
    if "cells" in row:
        return got[0] == "ok" and _cells(got[1]) == row["cells"]
    if "shape" in row:
        return got[0] == "ok"
    return got == ("ok", row["text"])


def _outcome_equal(row):
    """Accept or reject, and for accepted rows the cells, the text or the table shape, as Power BI gives them."""
    if row["outcome"] == "per_byte":
        return _per_byte(row) == row["results"]
    got = _run(row)
    if row["outcome"] == "error":
        return got[0] == "error"
    if got[0] != "ok":
        return False
    if "cells" in row:
        return _cells(got[1]) == row["cells"]
    if "text" in row:
        return got[1] == row["text"]
    return True  # table shape: accepted is the comparison (Xml.Tables shapes are not built yet)


def _text_equal(row):
    """Error text of a rejected row, as Power BI gives it."""
    return _run(row) == ("error", row["error"])


@pytest.mark.parametrize("row", ROWS, ids=[r["id"] for r in ROWS])
def test_outcome_equal(row):
    if row["id"] in KNOWN_DIFFERENT_ERRORS:
        assert not _equal_to_power_bi(row), f"{row['id']} now matches; remove it from KNOWN_DIFFERENT_ERRORS"
        return
    if row["id"] in KNOWN_OUTCOME_DIFFERENT:
        assert not _outcome_equal(row), f"{row['id']} now matches; remove it from KNOWN_OUTCOME_DIFFERENT"
        return
    assert _outcome_equal(row)


@pytest.mark.parametrize("row", ROWS, ids=[r["id"] for r in ROWS])
def test_text_equal(row):
    if row["id"] in KNOWN_DIFFERENT_ERRORS:
        return
    if row["id"] in KNOWN_TEXT_DIFFERENT:
        assert row["outcome"] == "error" and not _text_equal(row), \
            f"{row['id']} now matches in text; remove it from KNOWN_TEXT_DIFFERENT"
        return
    if row["outcome"] == "error":
        assert _text_equal(row)


@pytest.mark.parametrize("row", [r for r in ROWS if "decoded" in r], ids=lambda r: r["id"])
def test_decoded_text(row):
    """The text the parser receives (decode_xml_input). Rows with a saved decoded text."""
    if row["id"] in KNOWN_DIFFERENT_ERRORS:
        return
    try:
        decoded = decode_xml_input(_source(row["source"]), _encoding(row.get("encoding")))
    except MError as err:
        decoded = f"{err.reason}: {err.message}"
    assert decoded == row["decoded"]


def test_entity_chain_5000_is_the_limit_error():
    """A 5,000-declaration entity chain must raise the entity-limit error, never RecursionError (X1c)."""
    decls = ['<!ENTITY e0 "x">'] + [f'<!ENTITY e{i} "&e{i - 1};">' for i in range(1, 5000)]
    text = "<!DOCTYPE r [" + "".join(decls) + "]><r>&e4999;</r>"
    with pytest.raises(MError) as info:
        parse_xml(text)
    assert info.value.reason == "DataFormat.Error"
    assert "exceeded a limit set by MaxCharactersFromEntities" in info.value.message


def test_bom_before_refused_page_is_decoded_by_the_bom():
    """The refusal of a code page happens after the BOM check (X1c): a UTF-8 BOM wins over page 932."""
    assert decode_xml_input(V.Binary(b"\xef\xbb\xbf<r/>"), V.Number(932.0)) == "<r/>"


@pytest.mark.parametrize("code", REFUSED_CODE_PAGES)
def test_refused_code_page_names_the_page(code):
    with pytest.raises(MError) as info:
        decode_xml_input(V.Binary(b"<r/>"), V.Number(float(code)))
    assert info.value.reason == "Expression.Error"
    assert info.value.message == f"The text encoding {code} is not supported by this engine yet."


def test_known_rows_exist_and_counts_are_reported(capsys):
    ids = {row["id"] for row in ROWS}
    assert set(KNOWN_DIFFERENT_ERRORS) <= ids
    assert KNOWN_OUTCOME_DIFFERENT == {}, "outcome differences are not allowed; the dict must be empty"
    assert set(KNOWN_TEXT_DIFFERENT) <= ids
    outcome_diff = [r["id"] for r in ROWS if not _outcome_equal(r) and r["id"] not in KNOWN_DIFFERENT_ERRORS]
    assert outcome_diff == []
    errors = [r for r in ROWS if r["outcome"] == "error"]
    text_diff = [r["id"] for r in errors if not _text_equal(r) and r["id"] not in KNOWN_DIFFERENT_ERRORS]
    assert sorted(text_diff) == sorted(KNOWN_TEXT_DIFFERENT)
    kinds = {}
    for row in ROWS:
        if row["outcome"] in ("error", "per_byte"):
            kind = row["outcome"]
        else:
            kind = "cells" if "cells" in row else "shape" if "shape" in row else "text"
        kinds[kind] = kinds.get(kind, 0) + 1
    by_design = sorted(KNOWN_DIFFERENT_ERRORS)
    print(f"\nXml input Power BI rows: total {len(ROWS)}, outcome equal {len(ROWS) - len(by_design)}, "
          f"text equal {len(errors) - len(text_diff) - len([i for i in by_design if i in {r['id'] for r in errors}])}, "
          f"known text different {len(KNOWN_TEXT_DIFFERENT)}, known outcome different {len(KNOWN_OUTCOME_DIFFERENT)}, "
          f"outcome different by design {len(by_design)}; by kind {kinds}")
    for reason, count in SKIPPED_BY_REASON.items():
        print(f"  skipped {count}: {reason}")
