"""Xml input decoding and the strict XML parser against Power BI's saved answers.

The rows come from tests/pq_xml_input_answers.json (generated from Power BI answers for Xml.Tables;
input spec, encoding argument, outcome and exact error text). A row passes when decode_xml_input and
parse_xml give the saved text or the saved error text. Rows listed in KNOWN_DIFFERENT_ERRORS must still
differ (a guard against silently fixing or breaking them).
"""
import json
import os

import pytest

from analytics_studio.m_engine import values as V
from analytics_studio.m_engine.values import MError
from analytics_studio.m_engine.xml_fns import decode_xml_input, parse_xml

ANSWERS = os.path.join(os.path.dirname(__file__), "pq_xml_input_answers.json")

# id -> one-line reason. Empty: every saved row matches.
KNOWN_DIFFERENT_ERRORS: dict = {}

# Rows left out of the saved file, counted by reason at generation time (182 in total).
SKIPPED_BY_REASON = {
    "Xml.Document expression (a duplicate of a Tables row; not X1)": 143,
    "Power BI partition failure (NUL in M source)": 2,
    "output not representable (astral character in a value)": 2,
    "let-body error after a good parse (Character.ToNumber on astral text)": 2,
    "M input shape not read (concatenation, Text.Repeat)": 4,
    "options argument (Implementation, Foo, list, text)": 21,
    "Text.ToBinary invalid code page (M error before Xml)": 8,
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


def _expected(row):
    if row["outcome"] == "ok":
        return ("ok", row["text"])
    return ("error", row["error"])


@pytest.mark.parametrize("row", ROWS, ids=[r["id"] for r in ROWS])
def test_power_bi_answer(row):
    got = _run(row)
    if row["id"] in KNOWN_DIFFERENT_ERRORS:
        assert got != _expected(row), f"{row['id']} now matches; remove it from KNOWN_DIFFERENT_ERRORS"
        return
    assert got == _expected(row)
    if "decoded" in row:
        try:
            decoded = decode_xml_input(_source(row["source"]), _encoding(row.get("encoding")))
        except MError as err:
            decoded = f"{err.reason}: {err.message}"
        assert decoded == row["decoded"]


def test_known_rows_exist_and_counts_are_reported(capsys):
    ids = {row["id"] for row in ROWS}
    assert set(KNOWN_DIFFERENT_ERRORS) <= ids
    differ = [row["id"] for row in ROWS if (_run(row) != _expected(row))]
    assert sorted(differ) == sorted(KNOWN_DIFFERENT_ERRORS)
    ok_rows = sum(1 for row in ROWS if row["outcome"] == "ok")
    print(f"\nXml input Power BI rows: total {len(ROWS)}, equal {len(ROWS) - len(differ)}, "
          f"known different {len(differ)}, skipped {sum(SKIPPED_BY_REASON.values())}; "
          f"saved ok {ok_rows}, saved error {len(ROWS) - ok_rows}")
    for reason, count in SKIPPED_BY_REASON.items():
        print(f"  skipped {count}: {reason}")
