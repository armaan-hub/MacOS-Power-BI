"""FIX16 (CORP9 c9_066, c9_173, c9_196): Table.Group with no key columns (the total row).

An empty key list groups all rows into one group when the table has at least one row, and gives zero rows when it has
none. Aggregations, typing and errors follow the keyed group path. Expected values are the Power BI answers measured on
2026-12-09 (table T = {1,"a"}, {2,"b"}, {null,"c"}). Synthetic data only.
"""
import re
import sys

import pytest

from analytics_studio.m_engine import evaluator
from analytics_studio.m_engine.evaluator import evaluate_to_text

T = '#table(type table [x = number, y = text], {{1,"a"},{2,"b"},{null,"c"}})'
E = '#table(type table [x = number, y = text], {})'


@pytest.fixture(autouse=True)
def _default_recursion_limit(monkeypatch):
    previous = sys.getrecursionlimit()
    sys.setrecursionlimit(1000)
    monkeypatch.setattr(evaluator, "_RECURSION_LIMIT", 1000)
    yield
    sys.setrecursionlimit(previous)


def _schema_types(table_expr: str) -> dict:
    """Name -> (TypeName, IsNullable) from Table.Schema."""
    out = evaluate_to_text(f"Table.Schema({table_expr})")
    rows = re.findall(r'list:\[text:"(\w+)",number:\d+,text:"([^"]+)",text:"[^"]*",(true|false)', out)
    return {name: (type_name, nullable == "true") for name, type_name, nullable in rows}


def _cols(text: str) -> str:
    return re.search(r"cols=\[([^\]]*)\]", text).group(1)


# 1. typed total row, zero rows -> one row; 2. the same on an empty table -> zero rows
def test_row1_typed_total_row_has_one_row():
    out = evaluate_to_text(f'Table.Group({T}, {{}}, {{{{"S", each List.Sum([x]), type number}}, {{"C", each Table.RowCount(_), Int64.Type}}}})')
    assert out == 'V:table:cols=["S":"number","C":"number"];rows=[list:[number:3,number:3]]', out


def test_row2_empty_table_gives_zero_rows():
    out = evaluate_to_text(f'Table.Group({E}, {{}}, {{{{"S", each List.Sum([x]), type number}}, {{"C", each Table.RowCount(_), Int64.Type}}}})')
    assert out == 'V:table:cols=["S":"number","C":"number"];rows=[]', out


def test_row1_schema_kinds_number_and_int64():
    types = _schema_types(f'Table.Group({T}, {{}}, {{{{"S", each List.Sum([x]), type number}}, {{"C", each Table.RowCount(_), Int64.Type}}}})')
    assert types["S"][0] == "Number.Type"
    assert types["C"][0] == "Int64.Type"


# 3. no type given -> one row, kind any
def test_row3_untyped_aggregation_is_any():
    out = evaluate_to_text(f'Table.Group({T}, {{}}, {{{{"S", each List.Sum([x])}}}})')
    assert out == 'V:table:cols=["S":"any"];rows=[list:[number:3]]', out


# 4. GroupKind.Local and the default (global) behave the same; empty table gives zero rows
def test_row4_local_kind_one_row_and_empty_zero_rows():
    assert evaluate_to_text(f'Table.Group({T}, {{}}, {{{{"S", each List.Sum([x])}}}}, GroupKind.Local)') == \
        'V:table:cols=["S":"any"];rows=[list:[number:3]]'
    assert evaluate_to_text(f'Table.Group({E}, {{}}, {{{{"S", each List.Sum([x])}}}}, GroupKind.Local)') == \
        'V:table:cols=["S":"any"];rows=[]'


# 5. no aggregations -> one row with no columns; empty table -> zero rows with no columns
def test_row5_no_aggregations():
    assert evaluate_to_text(f"Table.Group({T}, {{}}, {{}})") == "V:table:cols=[];rows=[list:[]]"
    assert evaluate_to_text(f"Table.Group({E}, {{}}, {{}})") == "V:table:cols=[];rows=[]"


# 6. a table-valued aggregation: the whole table in one cell
def test_row6_table_cell_holds_the_whole_table():
    out = evaluate_to_text(f'Table.Group({T}, {{}}, {{{{"R", each _, type table}}}})')
    assert out.startswith('V:table:cols=["R":"table"];rows=[list:[table:cols=["x":"number","y":"text"]'), out
    assert out.count("number:1") >= 1 and 'text:"c"' in out


# 7. several aggregations with a nullable ascription
def test_row7_list_count_and_nullable_max():
    out = evaluate_to_text(f'Table.Group({T}, {{}}, {{{{"L", each List.Count([y])}}, {{"M", each List.Max([x]), type nullable number}}}})')
    assert out == 'V:table:cols=["L":"any","M":"number"];rows=[list:[number:3,number:2]]', out
    types = _schema_types(f'Table.Group({T}, {{}}, {{{{"L", each List.Count([y])}}, {{"M", each List.Max([x]), type nullable number}}}})')
    assert types["L"][0] == "Any.Type"
    assert types["M"] == ("Number.Type", True)


# 8. mixed ascriptions: number, Int64, untyped -> number, number, any
def test_row8_mixed_ascriptions():
    out = evaluate_to_text(f'Table.Group({T}, {{}}, {{{{"S", each List.Sum([x]), type number}}, {{"C", each Table.RowCount(_), Int64.Type}}, {{"U", each List.Sum([x])}}}})')
    assert out == 'V:table:cols=["S":"number","C":"number","U":"any"];rows=[list:[number:3,number:3,number:3]]', out


def test_fifty_row_typed_table_total_row_of_three_aggregations():
    values = [((i * 37) % 101 - 50) for i in range(50)]
    rows = ",".join(f'{{{v}, "r{i}"}}' for i, v in enumerate(values))
    script = (f'let A = #table(type table [x = number, y = text], {{{rows}}}) in '
              'Table.Group(A, {}, {{"S", each List.Sum([x]), type number}, {"C", each Table.RowCount(_), Int64.Type}, '
              '{"Mx", each List.Max([x]), type nullable number}})')
    out = evaluate_to_text(script)
    assert out == (f'V:table:cols=["S":"number","C":"number","Mx":"number"];rows=[list:[number:{sum(values)},'
                   f'number:50,number:{max(values)}]]'), out


def test_all_null_column_total_row():
    script = ('let A = #table(type table [x = number], {{null},{null}}) in '
              'Table.Group(A, {}, {{"S", each List.Sum([x]), type number}, {"N", each List.NonNullCount([x]), Int64.Type}})')
    # List.Sum of only nulls is null here (as the keyed path gives); the count of non-nulls is 0
    assert evaluate_to_text(script) == 'V:table:cols=["S":"number","N":"number"];rows=[list:[null,number:0]]'


def test_total_row_then_add_column():
    script = f'Table.AddColumn(Table.Group({T}, {{}}, {{{{"S", each List.Sum([x]), type number}}}}), "D", each [S] * 2, type number)'
    assert evaluate_to_text(script) == 'V:table:cols=["S":"number","D":"number"];rows=[list:[number:3,number:6]]'


# Keyed groups are unchanged (outputs as on fix15)
def test_keyed_group_unchanged_one_key():
    out = evaluate_to_text(f'Table.Group({T}, {{"y"}}, {{{{"S", each List.Sum([x]), type number}}}})')
    assert out == ('V:table:cols=["y":"text","S":"number"];rows=[list:[text:"a",number:1],'
                   'list:[text:"b",number:2],list:[text:"c",null]]'), out


def test_keyed_group_on_empty_table_unchanged():
    out = evaluate_to_text(f'Table.Group({E}, {{"y"}}, {{{{"S", each List.Sum([x]), type number}}}})')
    assert out == 'V:table:cols=["y":"text","S":"number"];rows=[]', out


def test_null_key_columns_still_refuse():
    msg = evaluate_to_text(f'try Table.Group({T}, null, {{{{"S", each List.Sum([x])}}}}) catch (e) => e[Message]')
    assert "We cannot convert the value null to type List." in msg, msg
