"""FILE1 pass 1: Csv.Document, Binary, Text.FromBinary, Lines.FromBinary and Json.Document over file bytes.

Replays the saved Power BI answers in tests/pq_file1_answers.json. File.Contents is a stub bound to the bytes in
tests/pq_file1_files.json (the same bytes as the synthetic probe files), keyed by the path tail after the fixture
folder. A row whose path is not in the fixture set gets Power BI's DataSource.NotFound text.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from analytics_studio.m_engine import stdlib
from analytics_studio.m_engine import values as V
from analytics_studio.m_engine.evaluator import evaluate_to_text

HERE = Path(__file__).resolve().parent
ROWS = json.loads((HERE / "pq_file1_answers.json").read_text(encoding="utf-8"))
FILES = {k: (bytes.fromhex(v) if v is not None else None) for k, v in
         json.loads((HERE / "pq_file1_files.json").read_text(encoding="utf-8")).items()}

# Rows that cannot be compared as text: the Power BI answer is a host error or an unrepresentable table.
SKIPPED_REASONS = {
    "b_combine": "PARTITION: a host (ODBC) error from Binary.Combine of two files",
    "n_tab_delim": "PARTITION: a host parser error for the literal #(tab) in a record (Power BI host text)",
}

# Folder, File.Contents options and error texts are FILE1 pass 2 (tests/test_file1_folder.py).
PASS2_ROWS = {"fc_meta", "fc_missing", "fc_missing_dir", "fc_isdir", "fc_relative", "fc_isres", "fc_opt_empty",
              "fc_opt_bad", "fc_null", "fc_empty"}

# Engine gaps: the row must raise the explicit "is not supported by this engine yet" error, never another value.
GAP_ROWS: dict = {}


def _tail(path: str) -> str:
    text = path.replace("\\", "/")
    for marker in ("/Fixtures/", "/fixtures/"):
        if marker in text:
            return text.split(marker, 1)[1]
    return text


def _file_contents(path: V.MValue) -> V.MValue:
    raw = V.force(path).value
    tail = _tail(raw)
    data = FILES.get(tail)
    if data is None:
        if tail.endswith("/"):
            tail = tail.rstrip("/")
        message = f"File or Folder: Could not find file '{raw}'."
        raise V.MError("DataSource.NotFound", message, detail=V.Text(raw))
    return V.Binary(data, solid=True)  # the bytes of a file are a whole file: the byte-order-mark refusal is lifted


@pytest.fixture(autouse=True)
def _stub_file_contents(monkeypatch):
    monkeypatch.setitem(stdlib.GLOBALS, "File.Contents", stdlib._native((("path", False),), lambda p: _file_contents(p)))


def _run(row: dict) -> str:
    return evaluate_to_text(row["m"])


@pytest.mark.parametrize("row", [r for r in ROWS if r["id"] not in SKIPPED_REASONS and r["id"] not in PASS2_ROWS],
                         ids=lambda r: r["id"])
def test_saved_power_bi_answer(row: dict) -> None:
    assert _run(row) == row["answer"]


@pytest.mark.parametrize("row_id", sorted(SKIPPED_REASONS))
def test_skipped_row_has_reason(row_id: str) -> None:
    assert SKIPPED_REASONS[row_id]


# ---- unit tests per measured CSV rule (no file, no Power BI answer needed) ------------------------------------------

from analytics_studio.m_engine import csv_document as CD  # noqa: E402


@pytest.mark.parametrize("text, delim, quote, style, expected", [
    ("a,b\n1,2\n", ",", "csv", "always", [["a", "b"], ["1", "2"]]),          # final terminator adds no row
    ("a,b\r\n1,2\r", ",", "csv", "always", [["a", "b"], ["1", "2"]]),       # \r\n and \r end rows
    ("a\n\nb", ",", "csv", "always", [["a"], [""], ["b"]]),                 # a blank line is a row of ""
    ('"x ""q"" y",2', ",", "csv", "afterdelim", [['x "q" y', "2"]]),         # doubled quote is one quote
    ('ab"cd,4', ",", "csv", "always", [["abcd,4"]]),                         # QuoteAlways toggles mid-field
    ('ab"cd,4', ",", "csv", "afterdelim", [['ab"cd', "4"]]),                 # QuoteAfterDelimiter: only at field start
    ('"multi\nline",3', ",", "csv", "always", [["multi\nline", "3"]]),       # a quoted line break stays in the field
    ('"multi\nline",3\n', ",", "none", "always", [["multi"], ["line,3"]]),  # QuoteStyle.None ends rows at breaks
    ("", ",", "csv", "always", []),                                          # empty text: no rows
])
def test_split_rows_measured_rules(text, delim, quote, style, expected) -> None:
    assert CD._split_csv_rows(text, delim, quote, style) == expected


def test_decode_strips_utf8_byte_order_mark_even_with_1252() -> None:
    assert CD._decode_source(False, b"\xef\xbb\xbfa,b", 1252) == "a,b"


def test_decode_invalid_utf8_is_replacement_character() -> None:
    assert CD._decode_source(False, b"a\xffb", None) == "a�b"


def test_decode_utf16_le_byte_order_mark_is_detected() -> None:
    assert CD._decode_source(False, b"\xff\xfea\x00,\x00b\x00", None) == "a,b"


def test_more_fields_than_first_row_is_a_row_error_with_count() -> None:
    from analytics_studio.m_engine.evaluator import evaluate_to_text

    text = evaluate_to_text('try Table.ToRows(Csv.Document(Text.ToBinary("a,b#(lf)1,2,3#(lf)4,5"))){1}')
    assert text.startswith('V:record:["HasError"=true')
    assert '"Count"=number:2' in text
    assert "There were more columns in the result than expected." in text
