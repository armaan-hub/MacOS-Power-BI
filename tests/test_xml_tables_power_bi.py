"""Xml.Tables against Power BI's saved answers (brief X2, rules T0-T12 of Team-Thinker TASK 85).

The rows come from tests/pq_xml_tables_answers.json (generated from Power BI answers: batches a1-a8, b1-b4, r1-r5,
k1 and x1; only plain Xml.Tables(Text.ToBinary(literal)[, options]) calls). Each row is evaluated in the M evaluator
as written, and the result is rendered as T[col:kind,...]{(cell, ...) ; ...}; text cells are repr() strings, nulls
are null, errors are ERR:<Reason>: <Message>. A row passes when the rendering equals Power BI's saved answer.
Rows in KNOWN_DIFFERENT must still differ (a guard against silently fixing or breaking them).
"""
import json
import os
import time

import pytest

from analytics_studio.file_import import ImportCandidate
from analytics_studio.m_engine import values as V
from analytics_studio.m_engine.evaluator import evaluate, root_env
from analytics_studio.m_engine.parser import parse
from analytics_studio.m_engine.stdlib import GLOBALS
from analytics_studio.m_engine.values import MError
from analytics_studio.m_engine.xml_tables import xml_tables
from analytics_studio.transformations import TransformationError, apply_transformations

ANSWERS = os.path.join(os.path.dirname(__file__), "pq_xml_tables_answers.json")

# id -> reason. Empty: every saved Power BI answer for Xml.Tables is matched.
KNOWN_DIFFERENT: dict = {}

with open(ANSWERS, encoding="utf-8") as handle:
    ROWS = json.load(handle)

ROW_BY_ID = {row["id"]: row for row in ROWS}


def _literal(xml: str) -> str:
    """An M text literal for xml (the same escapes the saved expressions use)."""
    return '"' + xml.replace('"', '""').replace("\r", "#(cr)").replace("\n", "#(lf)").replace("\t", "#(tab)") + '"'


def _expression(xml: str, options=None) -> str:
    source = "Xml.Tables(Text.ToBinary(" + _literal(xml) + ")"
    if options is not None:
        source += ", " + options
    return source + ")"


def render(value) -> str:
    """The rendering of an M value used by the saved answers (see the module docstring)."""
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


def run_row(row) -> str:
    return run_source(_expression(row["xml"], row["options"]))


def _table(value) -> V.Table:
    assert isinstance(value, V.Table), type(value).__name__
    return value


# ---- Power BI's saved answers ----------------------------------------------------------------------

@pytest.mark.parametrize("row_id", [row["id"] for row in ROWS])
def test_saved_power_bi_answer(row_id: str) -> None:
    row = ROW_BY_ID[row_id]
    got = run_row(row)
    if row_id in KNOWN_DIFFERENT:
        assert got != row["expected"], f"{row_id} is listed as different ({KNOWN_DIFFERENT[row_id]}) but now equals"
    else:
        assert got == row["expected"], f"{row_id}: Power BI {row['expected'][:300]} / ours {got[:300]}"


def test_saved_rows_by_batch() -> None:
    by_batch: dict = {}
    for row in ROWS:
        by_batch[row["batch"]] = by_batch.get(row["batch"], 0) + 1
    assert len(ROWS) == 498
    assert by_batch == {
        "a1": 21, "a2": 27, "a3": 28, "a4": 17, "a5": 11, "a7": 15, "a8": 17, "b1": 20, "b2": 18, "b3": 13,
        "b4": 11, "c1": 2, "e1": 2, "k1": 28, "r1": 50, "r2": 50, "r3": 50, "r4": 50, "r5": 50, "x1": 18,
    }
    assert sum(1 for row in ROWS if row["expected"].startswith("ERR:")) == 5
    assert all(row["id"] in ROW_BY_ID for row in ROWS)
    assert all(key in ROW_BY_ID for key in KNOWN_DIFFERENT)


# ---- own tests (rules and error texts; the Power BI answers above are the authority) ---------------

def test_binary_with_bom_and_text_give_the_same_table() -> None:
    plain = xml_tables(V.Text("<r><a>1</a><b>x</b></r>"))
    with_bom = xml_tables(V.Binary(b"\xef\xbb\xbf<r><a>1</a><b>x</b></r>"))
    assert render(with_bom) == render(plain) == "T[a:text,b:text]{('1', 'x')}"


def test_options_content_is_ignored_only_the_type_is_checked() -> None:
    base = run_source(_expression("<r><i><a>1</a></i><i><a>2</a></i></r>"))
    for options in ['[Implementation="1.0"]', "[Foo=1]", "[]", "null", '[Implementation="2.0", x=null]']:
        assert run_source(_expression("<r><i><a>1</a></i><i><a>2</a></i></r>", options)) == base, options
    assert base.startswith("T[Name:text,Table:table]{('i', T[a:text]{('1') ; ('2')})}")


def test_options_type_errors() -> None:
    xml = "<r><i><a>1</a><b>x</b></i><i><a>2</a><b>y</b></i></r>"
    assert run_source(_expression(xml, "{1}")) == "ERR:Expression.Error: We cannot convert a value of type List to type Record."
    assert run_source(_expression(xml, '"x"')) == 'ERR:Expression.Error: We cannot convert the value "x" to type Record.'


def test_encoding_argument() -> None:
    doc = "<r><a>1</a></r>"
    assert run_source(_expression(doc)) == run_source(
        "Xml.Tables(Text.ToBinary(" + _literal(doc) + "), null, 65001)")
    assert run_source("Xml.Tables(Text.ToBinary(" + _literal(doc) + "), null, 99999)") == \
        "ERR:Expression.Error: The text encoding is invalid."


def test_contents_type_error_and_arity() -> None:
    assert run_source("Xml.Tables(5)") == \
        "ERR:Expression.Error: The parameter is expected to be of type Text.Type or Binary.Type."
    assert run_source(_expression("<r/>")) == "T[Name:text,Table:table]{}"
    assert run_source("Xml.Tables(Text.ToBinary(\"<r/>\"), null, null, null)") == \
        "ERR:Expression.Error: 4 arguments were passed to a function which expects between 1 and 3."


def test_parser_error_texts_reach_the_user() -> None:
    assert run_source(_expression("<a/><b/>")) == (
        "ERR:DataFormat.Error: Xml processing failed. Either the input is invalid or it isn't supported. "
        "(Internal error: There are multiple root elements. Line 1, position 6.)")
    assert run_source(_expression("x<r/>")) == (
        "ERR:DataFormat.Error: Xml processing failed. Either the input is invalid or it isn't supported. "
        "(Internal error: Data at the root level is invalid. Line 1, position 1.)")


def test_table_schema_kinds() -> None:
    root = _table(xml_tables(V.Text("<r><i><a>1</a></i><i><a><d>x</d></a></i></r>")))
    assert root.columns == (("Name", "text"), ("Table", "table"))
    inner = _table(root.rows[0][1])
    assert inner.columns == (("a", "any"),)
    text_cell = _table(inner.rows[0][0])
    assert text_cell.columns == (("Element:Text", "text"),)
    assert render(text_cell) == "T[Element:Text:text]{('1')}"
    assert _table(_table(xml_tables(V.Text("<r><i><a><d>1</d></a></i><i><a><d>2</d></a></i></r>"))).rows[0][1]).columns == \
        (("a", "table"),)
    assert _table(_table(xml_tables(V.Text("<r><i><a>1</a></i><i><a>2</a></i></r>"))).rows[0][1]).columns == \
        (("a", "text"),)


def test_nested_table_access() -> None:
    value = run_source(_expression("<r><i><a>1</a></i><i><a>2</a></i></r>") + "{0}[Table]")
    assert value == "T[a:text]{('1') ; ('2')}"
    assert run_source(_expression("<r><i><a>1</a></i><i><a>2</a></i></r>") + "{0}[Name]") == "'i'"


def test_zero_column_table_row_count_is_the_instance_count() -> None:
    # brief T12: Power BI's row count of a zero-column table is not stable and is not tested; this rule is ours.
    table = _table(_table(xml_tables(V.Text("<r><i></i><i></i></r>"))).rows[0][1])
    assert table.columns == ()
    assert len(table.rows) == 2


def test_5000_row_document() -> None:
    body = "".join(f"<i><n>{k}</n><s>x</s></i>" for k in range(5000))
    root = _table(xml_tables(V.Text("<r>" + body + "</r>")))
    inner = _table(root.rows[0][1])
    assert len(inner.rows) == 5000
    assert inner.columns == (("n", "text"), ("s", "text"))


def test_2_mb_document_runs() -> None:
    body = "".join(f"<i><n>{k}</n><s>{'x' * 900}</s></i>" for k in range(2000))
    text = "<r>" + body + "</r>"
    started = time.perf_counter()
    root = _table(xml_tables(V.Text(text)))
    elapsed = time.perf_counter() - started
    print(f"\n2 MB document ({len(text.encode('utf-8'))} bytes): {elapsed:.2f} s")
    assert len(_table(root.rows[0][1]).rows) == 2000


def test_script_step_flat_result_and_nested_refusal() -> None:
    headers = ["Region", "Product", "Units", "Price", "Day"]
    initial = {"Region": "text", "Product": "text", "Units": "whole_number", "Price": "decimal_number", "Day": "date"}
    source = ImportCandidate("inline", list(headers),
                             [dict(zip(headers, ["North", "Pen", "2", "1.5", "2024-01-15"]))], {}, [])

    def step(script: str) -> list:
        return [{"op": "m_script", "script": script, "source_binding": "Source"}]

    flat = apply_transformations(source, step(
        'let Source = Sales, Doc = Xml.Tables(Text.ToBinary("<r><a>1</a><b>x</b></r>")) in Doc'), initial_types=initial)
    assert flat.headers == ["a", "b"]
    assert flat.rows == [{"a": "1", "b": "x"}]
    with pytest.raises(TransformationError, match="A table column cannot be stored by a Power Query script step."):
        apply_transformations(source, step(
            'let Source = Sales, Doc = Xml.Tables(Text.ToBinary("<r><i><a>1</a></i></r>")) in Doc'),
            initial_types=initial)


def test_registration() -> None:
    assert "Xml.Tables" in GLOBALS
    assert isinstance(GLOBALS["Xml.Tables"], V.Function)
