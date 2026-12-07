"""FILE1 pass 1: Csv.Document, Binary, Text.FromBinary, Lines.FromBinary and Json.Document over file bytes.

Replays the saved Power BI answers in tests/pq_file1_answers.json. File.Contents is a stub bound to the bytes in
tests/pq_file1_files.json (the same bytes as the synthetic probe files), keyed by the path tail after the fixture
folder. A row whose path is not in the fixture set gets Power BI's DataSource.NotFound text.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from analytics_studio.m_engine import files as F
from analytics_studio.m_engine import values as V
from analytics_studio.m_engine.evaluator import evaluate_to_text

HERE = Path(__file__).resolve().parent
ROWS = json.loads((HERE / "pq_file1_answers.json").read_text(encoding="utf-8"))
FILES = {k: bytes.fromhex(v) for k, v in
         json.loads((HERE / "pq_file1_files.json").read_text(encoding="utf-8")).items() if v is not None}

# Rows that cannot be compared as text: the Power BI answer is a host error or an unrepresentable table.
SKIPPED_REASONS = {
    "b_combine": "PARTITION: a host (ODBC) error from Binary.Combine of two files",
    "n_tab_delim": "PARTITION: a host parser error for the literal #(tab) in a record (Power BI host text)",
}

# Folder, File.Contents options and error texts are FILE1 pass 2 (tests/test_file1_folder.py).
PASS2_ROWS: set = set()  # FILE1 pass 2: the File.Contents rows run through the engine's file provider

# Engine gaps: the row must raise the explicit "is not supported by this engine yet" error, never another value.
GAP_ROWS: dict = {}


def _tail(path: str) -> str | None:
    """The fixture path inside the fixture folder, with '/' separators; None outside the fixture folder."""
    text = path.replace("/", "\\")
    low = text.lower()
    at = low.find("\\fixtures\\")
    if at < 0:
        return None
    return text[at + len("\\fixtures\\"):].strip("\\").replace("\\", "/")


class FixtureProvider(F.FileProvider):
    """A file provider over tests/pq_file1_files.json: the same bytes as the synthetic probe files."""

    def kind(self, path: str):
        tail = _tail(path)
        if tail is None:
            return None
        if FILES.get(tail) is not None:
            return "file"
        if tail == "" or any(key.startswith(tail + "/") for key in FILES):
            return "dir"
        return None

    def read_file(self, path: str) -> bytes:
        data = FILES.get(_tail(path))
        if data is None:
            raise FileNotFoundError(path)
        return data

    def list_dir(self, path: str) -> list:
        tail = _tail(path)
        prefix = "" if tail == "" else tail + "/"
        names: list = []
        for key in FILES:
            if key.startswith(prefix):
                head = key[len(prefix):].split("/", 1)[0]
                if head not in names:
                    names.append(head)
        out = []
        for name in names:
            is_dir = any(key.startswith(prefix + name + "/") for key in FILES)
            size = 0 if is_dir else len(FILES[prefix + name] or b"")
            out.append(dict(name=name, is_dir=is_dir, size=size, hidden=False, readonly=False,
                            mtime=None, btime=None, atime=None))
        return out


@pytest.fixture(autouse=True)
def _provider():
    with F.use_provider(FixtureProvider()):
        yield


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
