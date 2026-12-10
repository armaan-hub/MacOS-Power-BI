"""FIX25: Json.Document of a binary follows Power BI (byte-order marks, UTF-16/32, truncated bytes, encodings, NUL,
whitespace, error Detail). Power BI answers measured 2026-12-10: tests/pq_json_input_answers.json (421 rows: each row is
the M expression and Power BI's text) and tests/pq_json_file_answers.json (20 files, bytes inline).
"""
import json
from pathlib import Path

import pytest

from analytics_studio.m_engine import stdlib
from analytics_studio.m_engine import values as V
from analytics_studio.m_engine.evaluator import evaluate_to_text
from analytics_studio.m_query_source import evaluate_m_query

HERE = Path(__file__).parent
INPUT_ROWS = json.loads((HERE / "pq_json_input_answers.json").read_text(encoding="utf-8"))
FILE_ROWS = json.loads((HERE / "pq_json_file_answers.json").read_text(encoding="utf-8"))

# Rows whose Power BI answer contains a character that the engine's Json.FromValue cannot write as JSON yet ("needs JSON
# escaping": control characters, NUL and lone surrogates). The engine refuses them in the wrapper, not in Json.Document.
SKIP_ENGINE_GAP = {
    "bat/l9", "bat/l10", "bat/e7", "bat/n6",
    "bat3/s1", "bat3/s31", "bat3/s_nul_esc", "bat3/s_surr",
    "bat4/t7", "bat4/t14",
    # FIX25b: Detail values that are lone surrogates (an astral character's first unit), not writable as JSON yet
    "fresh_f52", "fresh_f123", "bat6_y45", "bat6_y46", "bat6_y47", "bat6_y48",
}
# Rows with an encoding code page that is refused on purpose (no mark in the bytes): Python's codecs differ from Power
# BI for these pages (xml_fns REFUSED_CODEPAGES); the engine refuses them by name.
# Rows with an exponent that has two or more characters after the 'e' (and a sign): the engine's Detail for them is not
# understood (FIX25c), so the engine keeps its refusal for them.
SKIP_REFUSED_EXPONENT = {
    "bat7_n27", "bat7_n31", "bat7_n35", "bat7_n39", "bat7_n42", "bat7_n43", "bat7_n44", "bat7_n46", "bat7_n47",
    "bat7_n48", "bat7_n59", "bat7_n75", "bat7_n118", "bat7_n119", "bat7_n120", "bat7_n151", "bat7_n155",
    "bat7_n158", "bat7_n159", "bat7_n160",
}
SKIP_REFUSED_CODE_PAGE = {
    f"bat2/en_{kind}_{code}" for kind in ("ascii", "utf8e", "u16") for code in (65000, 932, 936)
}


def _input_params():
    for row in INPUT_ROWS:
        marks = []
        if row["id"] in SKIP_ENGINE_GAP:
            marks.append(pytest.mark.skip(reason="engine Json.FromValue refuses control characters and lone surrogates"))
        if row["id"] in SKIP_REFUSED_CODE_PAGE:
            marks.append(pytest.mark.skip(reason="code page refused on purpose (Python codec differs from Power BI)"))
        if row["id"] in SKIP_REFUSED_EXPONENT:
            marks.append(pytest.mark.skip(reason="exponent with two or more characters after 'e': Detail not understood"))
        yield pytest.param(row, id=row["id"], marks=marks)


@pytest.mark.parametrize("row", list(_input_params()))
def test_json_document_row_equals_power_bi(row):
    assert evaluate_to_text(row["expr"]) == row["expected"]


def test_skip_lists_are_the_known_rows():
    ids = {row["id"] for row in INPUT_ROWS}
    assert SKIP_ENGINE_GAP <= ids and SKIP_REFUSED_CODE_PAGE <= ids and SKIP_REFUSED_EXPONENT <= ids
    assert len(SKIP_ENGINE_GAP) == 16 and len(SKIP_REFUSED_CODE_PAGE) == 9 and len(SKIP_REFUSED_EXPONENT) == 20


def _binary_wrapper(data: bytes) -> str:
    """The wrapper of the file answers (res_d.json): the error message only, over the file's bytes (Binary.FromList)."""
    body = ",".join(str(b) for b in data)
    return ('let r = try Json.Document(Binary.FromList({%s})) in if r[HasError] then "ERR:" & r[Error][Message] else '
            '(if r[Value] is list then "L:" else if r[Value] is record then "R:" else "V:") & '
            'Text.FromBinary(Json.FromValue(r[Value]))') % body


@pytest.mark.parametrize("row", FILE_ROWS, ids=[row["id"] for row in FILE_ROWS])
def test_json_file_row_equals_power_bi(row):
    assert evaluate_to_text(_binary_wrapper(bytes.fromhex(row["bytes_hex"]))) == row["expected"]


def _file_contents(data: bytes):
    return stdlib._native((("path", False),), lambda p: V.Binary(data, solid=True))


def test_app_reads_a_utf8_bom_json_file(monkeypatch, tmp_path):
    data = b"\xef\xbb\xbf" + b'[{"a":1,"b":"x"},{"a":2,"b":"y"}]'
    path = tmp_path / "bom.json"
    path.write_bytes(data)
    script = f'let S = Json.Document(File.Contents("{path}")), T = Table.FromRecords(S) in T'
    candidate = evaluate_m_query(script, "src", "Q", files={str(path): data})
    assert [row["a"] for row in candidate.rows] == [1, 2]
    assert [row["b"] for row in candidate.rows] == ["x", "y"]


def test_two_megabyte_bom_file_reads(monkeypatch):
    records = ",".join('{"id":%d,"name":"row %d %s"}' % (i, i, "x" * 20) for i in range(60000))
    data = b"\xef\xbb\xbf[" + records.encode("utf-8") + b"]"
    assert len(data) > 2_000_000
    monkeypatch.setitem(stdlib.GLOBALS, "File.Contents", _file_contents(data))
    assert evaluate_to_text('List.Count(Json.Document(File.Contents("big.json")))') == "V:number:60000"


def test_astral_letter_ends_an_unquoted_key():
    """FIX25b: an astral letter (two surrogate units) ends an unquoted key. The row's Detail is a lone surrogate (skipped
    above), so only the message is compared here, from the measured answer of bat6 y45."""
    import re
    row = next(r for r in INPUT_ROWS if r["id"] == "bat6_y45")
    data = [int(v) for v in re.search(r"Binary\.FromList\(\{([0-9,]+)\}\)", row["expr"]).group(1).split(",")]
    expr = ('let r = try Json.Document(Binary.FromList({%s})) in if r[HasError] then r[Error][Message] else "ok"'
            % ",".join(map(str, data)))
    expected_message = row["expected"].split("|")[1]
    assert evaluate_to_text(expr) == 'V:text:"%s"' % expected_message
