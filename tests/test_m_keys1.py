"""Keys through table operations and Table.FromColumns with a table type (KEYS1).

Source: the Team-Thinker static reading of the shipped Power BI engine (TYPEEQ_evidence, no live Power BI answer yet).
Measured rules used here: Table.RemoveRowsWithErrors keeps the source's keys; Table.TransformColumnTypes and
Table.TransformColumns on a column of a key refuse (the engine gap); a table type given as the columns of
Table.FromColumns supplies the result's names and column types as given; a count mismatch raises the
"doesn't match" Expression.Error. Every case not measured must refuse with the engine gap, never store a guessed value.
"""

from __future__ import annotations

import pytest

from analytics_studio.file_import import ImportCandidate
from analytics_studio.m_engine import evaluate_to_text

GAP_PHRASE = "is not supported by this engine yet"
KEY_ID = 'V:list:[record:["Columns"=list:[text:"ID"],"Primary"=true]]'
SCRIPT_HEADERS = ["Region", "Day"]
SCRIPT_TYPES = {"Region": "text", "Day": "date"}
SCRIPT_RAW = [["North", "2024-01-15"], ["South", "2024-01-20"], ["East", "2024-02-03"]]
KEYED = 'Table.AddKey(#table(type table [ID=number, Name=text], {{1,"a"},{2,"b"}}), {"ID"}, true)'


def _text(expr: str) -> str:
    return evaluate_to_text(expr)


def _script(body: str) -> str:
    return "\n".join(["let", "    Source = Sales,", f'    Added = Table.AddColumn(Source, "N", {body}, type any)',
                      "in", "    Added"])


def _run_script(script: str):
    from analytics_studio.transformations import apply_transformations

    candidate = ImportCandidate("inline", list(SCRIPT_HEADERS),
                                [dict(zip(SCRIPT_HEADERS, row)) for row in SCRIPT_RAW], {}, [])
    step = [{"op": "m_script", "script": script, "source_binding": "Source"}]
    return apply_transformations(candidate, step, initial_types=SCRIPT_TYPES)


def _stored_values(script: str) -> list:
    return [row["N"] for row in _run_script(script).rows]


def _assert_refused(expr: str) -> None:
    """Plain evaluator and script step both refuse: an explicit gap, and no stored value."""
    actual = _text(expr)
    assert actual.startswith("ERR:") and GAP_PHRASE in actual, (expr, actual)
    from analytics_studio.transformations import TransformationError

    with pytest.raises(TransformationError) as raised:
        _run_script(_script(f"each try {expr} otherwise 0"))
    assert GAP_PHRASE in str(raised.value), (expr, str(raised.value))


def _assert_script_equal(expr: str, expected_expr: str) -> None:
    """The script step stores True: the value of ``expr`` equals the spelled-out expected value."""
    assert _stored_values(_script(f"each Value.Equals({expr}, {expected_expr})")) == [True, True, True], expr


# ---- Table.RemoveRowsWithErrors on a keyed table: keys carried but unmeasured, so the reads refuse -----------------

def test_remove_rows_with_errors_keyed_table_keys_refuse() -> None:
    _assert_refused(f"Table.Keys(Table.RemoveRowsWithErrors({KEYED}))")


def test_remove_rows_with_errors_keyed_table_value_type_refuses() -> None:
    _assert_refused(f"Type.TableKeys(Value.Type(Table.RemoveRowsWithErrors({KEYED})))")


def test_remove_rows_with_errors_two_keys_refuse() -> None:
    keyed = f'Table.AddKey({KEYED}, {{"Name"}}, false)'
    _assert_refused(f"Table.Keys(Table.RemoveRowsWithErrors({keyed}))")


def test_remove_rows_with_errors_unkeyed_table_has_no_keys() -> None:
    expr = 'Table.Keys(Table.RemoveRowsWithErrors(#table(type table [ID=number], {{1}})))'
    assert _text(expr) == "V:list:[]"


# ---- Table.TransformColumnTypes on a keyed table --------------------------------------------------------------------

def test_transform_column_types_on_key_column_gives_no_keys() -> None:
    # As the saved Power BI answers: retyping a key column drops that key.
    expr = f'Table.Keys(Table.TransformColumnTypes({KEYED}, {{{{"ID", Int64.Type}}}}))'
    assert _text(expr) == "V:list:[]"


def test_transform_column_types_on_non_key_column_keeps_key() -> None:
    keyed = 'Table.AddKey(#table(type table [ID=number, N=text], {{1,"2"},{2,"3"}}), {"ID"}, true)'
    expr = f'Table.Keys(Table.TransformColumnTypes({keyed}, {{{{"N", Int64.Type}}}}))'
    assert _text(expr) == KEY_ID


def test_transform_column_types_on_unkeyed_table_unchanged() -> None:
    expr = 'Table.Keys(Table.TransformColumnTypes(#table(type table [ID=number, N=text], '\
           '{{1,"2"}}), {{"N", Int64.Type}}))'
    assert _text(expr) == "V:list:[]"


# ---- Table.FromColumns with a table type ---------------------------------------------------------------------------

def test_from_columns_table_type_gives_names_and_types_as_given() -> None:
    expr = 'Table.ColumnNames(Table.FromColumns({{1,2},{"a","b"}}, type table [A=number, B=text]))'
    assert _text(expr) == _text('{"A", "B"}')


def test_from_columns_table_type_list_has_its_rows() -> None:
    expr = 'Table.FromColumns({{1,2},{"a","b"}}, type table [A=number, B=text])'
    _assert_script_equal(f'Table.ToRows({expr})', '{{1, "a"}, {2, "b"}}')


def test_from_columns_null_generates_names() -> None:
    _assert_script_equal('Table.ColumnNames(Table.FromColumns({{1},{2}}, null))', '{"Column1", "Column2"}')


def test_from_columns_number_generates_names() -> None:
    _assert_script_equal('Table.ColumnNames(Table.FromColumns({{1},{2}}, 2))', '{"Column1", "Column2"}')


def test_from_columns_names_list_unchanged() -> None:
    _assert_script_equal('Table.ColumnNames(Table.FromColumns({{1},{2}}, {"X", "Y"}))', '{"X", "Y"}')


def test_from_columns_empty_lists_with_null_or_zero_keep_empty_table() -> None:
    assert _text("Table.ColumnNames(Table.FromColumns({}, null))") == "V:list:[]"
    assert _text("Table.ColumnNames(Table.FromColumns({}, 0))") == "V:list:[]"
    assert _text("Table.ColumnNames(Table.FromColumns({}, type table []))") == "V:list:[]"


def test_from_columns_empty_lists_with_other_columns_count_error() -> None:
    # Power BI answer check (TASK 117 round E): the count error, lists first, then the type fields or the number.
    assert _text("Table.ColumnNames(Table.FromColumns({}, type table [A=number]))") == (
        "ERR:Expression.Error: The count of 'columns' (0) doesn't match that of 'columnNames' (1).")
    assert _text("Table.ColumnNames(Table.FromColumns({}, 2))") == (
        "ERR:Expression.Error: The count of 'columns' (0) doesn't match that of 'columnNames' (2).")
    _assert_refused('Table.FromColumns({}, {"a"})')


def test_from_columns_count_mismatch_table_type_is_power_bi_error() -> None:
    assert _text("Table.ColumnNames(Table.FromColumns({{1},{2}}, type table [A=number]))") == (
        "ERR:Expression.Error: The count of 'columns' (2) doesn't match that of 'columnNames' (1).")


def test_from_columns_count_mismatch_number_is_power_bi_error() -> None:
    assert _text("Table.ColumnNames(Table.FromColumns({{1},{2}}, 3))") == (
        "ERR:Expression.Error: The count of 'columns' (2) doesn't match that of 'columnNames' (3).")


def test_from_columns_ragged_table_type_has_longest_row_count() -> None:
    # Power BI answer check (TASK 117 round E): ragged lists with a table type; the row count is the longest list.
    assert _text('Table.RowCount(Table.FromColumns({{1,2},{"a"}}, type table [A=number, B=text]))') == "V:number:2"


def test_from_columns_ragged_number_pads_with_null() -> None:
    # FIX3a (corpus 2 Part B, measured): ragged lists with a column count are padded; the row count is the longest list
    assert _text('Table.RowCount(Table.FromColumns({{1,2},{"a"}}, 2))') == "V:number:2"


def test_from_columns_null_name_error() -> None:
    # FIX3a (corpus 2 Part B, measured): a null in the names list is the columns-argument error
    assert _text('Table.FromColumns({{1},{2}}, {null, "a"})').startswith(
        'ERR:Expression.Error: The columns parameter must be null')


@pytest.mark.parametrize("columns", ["true", '[a=1]', '{1, "a"}', "{type number, \"a\"}",
                                     '{{"a"}, {"b"}}'])
def test_from_columns_bad_columns_refuse(columns: str) -> None:
    _assert_refused(f"Table.FromColumns({{{{1}}, {{2}}}}, {columns})")


def test_from_columns_keyed_table_type_refuses() -> None:
    _assert_refused('Table.FromColumns({{1,2},{"a","b"}}, Type.AddTableKey(type table [A=number, B=text], {"A"}, true))')


def test_from_columns_text_argument_refuses() -> None:
    _assert_refused('Table.FromColumns({{1},{2}}, "X")')


def test_from_columns_non_table_type_refuses() -> None:
    _assert_refused('Table.FromColumns({{1},{2}}, type number)')
