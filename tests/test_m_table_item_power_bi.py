"""Table item access by record (``T{[a=1]}``, ``T{[a=1]}?``) and the numeric table-index texts, against Power BI's
saved answers (brief T1, Team-Thinker TASK 95).

The rows come from tests/pq_table_item_answers.json, generated from Power BI answers at generation time (batches a1,
a2 and h1: 154 expressions). Two batch entries were not used: b02 and b59 have the answer UNREPRESENTABLE (a record
with an error field, and a record key computed inside Table.AddColumn). Each row is evaluated with
evaluate_to_text and compared exactly with Power BI's saved answer. KNOWN_DIFFERENT must stay empty.

The own tests below (Table.AddColumn with a computed key, a nested Xml.Tables receiver, the list receiver text, a
100,000-row lookup) are derived from the brief's rules; they are not saved Power BI answers.
"""
import json
import os
import time

import pytest

from analytics_studio.m_engine.evaluator import evaluate_to_text

ANSWERS = os.path.join(os.path.dirname(__file__), "pq_table_item_answers.json")

# id -> reason. Empty: every saved Power BI answer in this set is matched.
KNOWN_DIFFERENT: dict = {}

with open(ANSWERS, encoding="utf-8") as handle:
    ROWS = json.load(handle)


def _xml_source(xml: str) -> str:
    literal = '"' + xml.replace('"', '""') + '"'
    return "Xml.Tables(Text.ToBinary(" + literal + "))"


def test_no_known_difference_listed():
    assert KNOWN_DIFFERENT == {}


def test_answer_rows_present():
    assert len(ROWS) == 154
    assert len({row["id"] for row in ROWS}) == len(ROWS)


@pytest.mark.parametrize("row", ROWS, ids=[row["id"] for row in ROWS])
def test_matches_power_bi_saved_answer(row):
    if row["id"] in KNOWN_DIFFERENT:
        pytest.fail(f"listed in KNOWN_DIFFERENT: {KNOWN_DIFFERENT[row['id']]}")
    assert evaluate_to_text(row["expr"]) == row["answer"]


def test_add_column_with_computed_record_key():
    # brief rule 14 (own test): the key is computed per row; rule 3 gives null for a row with no match.
    source = ('Table.AddColumn(#table({"a"},{{1},{2},{3}}),"b", '
              'each #table({"a","b"},{{1,"x"},{2,"y"},{3,"z"}}){[a=[a]+1]}?[b]?)')
    assert evaluate_to_text(source) == (
        'V:table:cols=["a":"any","b":"any"];rows=[list:[number:1,text:"y"],'
        'list:[number:2,text:"z"],list:[number:3,null]]')


def test_nested_xml_tables_receiver_returns_nested_table():
    # brief rule 13. The shape of the nested table is the one in tests/pq_xml_tables_answers.json.
    source = _xml_source('<r><i><a>1</a><b>2</b></i><i><a>3</a><c>4</c></i><j><z>9</z></j></r>')
    assert evaluate_to_text(source + '{[Name="j"]}[Table]') == 'V:table:cols=["z":"text"];rows=[list:[text:"9"]]'
    assert evaluate_to_text(source + '{[Name="zz"]}?[Table]') == \
        "ERR:Expression.Error: We cannot apply field access to the type Null."


@pytest.mark.parametrize("source, expected", [
    ("#table({\"a\"},{{1},{2}}){1.5}",
     "ERR:Expression.Error: The number is out of range of a 32 bit integer value."),
    ("#table({\"a\"},{{1},{2}}){-1}", "ERR:Expression.Error: The index cannot be negative."),
    ("#table({\"a\"},{{1},{2}}){3}",
     "ERR:Expression.Error: There weren't enough elements in the enumeration to complete the operation."),
    ("#table({\"a\"},{{1},{2}}){3}?", "V:null"),
    ("{1,2,3}{[a=1]}", "ERR:Expression.Error: We cannot convert a value of type Record to type Number."),
])
def test_numeric_and_list_receiver_texts(source, expected):
    assert evaluate_to_text(source) == expected


def test_large_table_lookup_runs_and_reports_seconds():
    # Not asserted on time (brief): the elapsed seconds are printed for the report.
    source = ('let T=Table.FromRows(List.Transform({1..100000}, each {_, "x"}), {"a","b"}) '
              'in T{[a=99999]}')
    started = time.perf_counter()
    result = evaluate_to_text(source)
    elapsed = time.perf_counter() - started
    print(f"\n100k-row lookup: {elapsed:.2f} s")
    assert result == 'V:record:["a"=number:99999,"b"=text:"x"]'


@pytest.mark.parametrize("expr", [
    'let T=#table({"a","b"},{{1,"x"},{2,"y"},{3,"x"}}) in T{[a=9,b=error "x"]}',
    'let T=#table({"a","b"},{{1,"x"},{2,"y"},{3,"x"}}) in T{[a=9,b=error "x"]}?',
])
def test_field_error_is_raised_when_nothing_matches(expr):
    # brief rule 1 (own test, from the saved rules): field values are evaluated first, so the error wins over no match.
    assert evaluate_to_text(expr) == "ERR:Expression.Error: x"
