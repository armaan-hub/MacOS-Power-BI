"""Type.AddTableKey, Type.ReplaceTableKeys and Type.TableKeys keep the keys on a table type (SF2).

Source: the shipped Power BI engine's signatures and IL (static reading, no live Power BI answer yet). The measured
rules are: keys are ``[Columns = {names}, Primary = logical]`` records in key order; an unknown column gives the
column-not-found error; two primary keys give the primary-key error; ``{}`` clears the keys. Every other case (a single
text for Columns, a null or non-table argument, a repeated column, a non-primary key added to a type with a primary
key, a missing or wrong field) is not measured: it must refuse with the engine gap, never store a guessed value.
"""

from __future__ import annotations

import pytest

from analytics_studio.file_import import ImportCandidate
from analytics_studio.m_engine import evaluate_to_text

GAP_PHRASE = "is not supported by this engine yet"
BASE = "type table [ID=number, Name=text]"
PRIMARY_EXISTS = "ERR:Expression.Error: A primary key already exists on the given table type."
SCRIPT_HEADERS = ["Region", "Day"]
SCRIPT_TYPES = {"Region": "text", "Day": "date"}
SCRIPT_RAW = [["North", "2024-01-15"], ["South", "2024-01-20"], ["East", "2024-02-03"]]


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


# ---- Type.TableKeys after Type.AddTableKey -------------------------------------------------------------------------

def test_add_one_primary_key_is_listed() -> None:
    expr = f'Type.TableKeys(Type.AddTableKey({BASE}, {{"ID"}}, true))'
    assert _text(expr) == 'V:list:[record:["Columns"=list:[text:"ID"],"Primary"=true]]'
    _assert_script_equal(expr, '{[Columns={"ID"}, Primary=true]}')


def test_two_keys_keep_order_non_primary_then_primary() -> None:
    expr = (f'Type.TableKeys(Type.AddTableKey(Type.AddTableKey({BASE}, {{"ID"}}, false), {{"Name"}}, true))')
    assert _text(expr) == (
        'V:list:[record:["Columns"=list:[text:"ID"],"Primary"=false],'
        'record:["Columns"=list:[text:"Name"],"Primary"=true]]')
    _assert_script_equal(expr, '{[Columns={"ID"}, Primary=false], [Columns={"Name"}, Primary=true]}')


def test_primary_then_non_primary_is_refused() -> None:
    # The evidence lists "a primary key plus isPrimary=false" as a row that needs a live Power BI answer.
    _assert_refused(f'Type.AddTableKey(Type.AddTableKey({BASE}, {{"ID"}}, true), {{"Name"}}, false)')


def test_add_table_key_result_is_still_a_table_type() -> None:
    assert _text(f'Type.AddTableKey({BASE}, {{"ID"}}, true)') == "V:type"


def test_add_unknown_column_gives_column_not_found() -> None:
    assert _text(f'Type.AddTableKey({BASE}, {{"Nope"}}, true)') == (
        "ERR:Expression.Error: The column 'Nope' of the table wasn't found.")


def test_add_primary_when_primary_exists_gives_primary_error() -> None:
    expr = f'Type.AddTableKey(Type.AddTableKey({BASE}, {{"ID"}}, true), {{"Name"}}, true)'
    assert _text(expr) == PRIMARY_EXISTS


# ---- Type.ReplaceTableKeys -----------------------------------------------------------------------------------------

def test_replace_documented_example_round_trips() -> None:
    expr = ('Type.TableKeys(Type.ReplaceTableKeys(type table [ID = number, FirstName = text, LastName = text], '
            '{[Columns = {"ID"}, Primary = true], [Columns = {"FirstName", "LastName"}, Primary = false]}))')
    assert _text(expr) == (
        'V:list:[record:["Columns"=list:[text:"ID"],"Primary"=true],'
        'record:["Columns"=list:[text:"FirstName",text:"LastName"],"Primary"=false]]')
    _assert_script_equal(
        expr, '{[Columns={"ID"}, Primary=true], [Columns={"FirstName","LastName"}, Primary=false]}')


def test_replace_drops_old_keys() -> None:
    expr = (f'Type.TableKeys(Type.ReplaceTableKeys(Type.AddTableKey({BASE}, {{"ID"}}, true), '
            f'{{[Columns = {{"Name"}}, Primary = false]}}))')
    assert _text(expr) == 'V:list:[record:["Columns"=list:[text:"Name"],"Primary"=false]]'


def test_replace_with_empty_list_clears_keys() -> None:
    expr = f'Type.TableKeys(Type.ReplaceTableKeys(Type.AddTableKey({BASE}, {{"ID"}}, true), {{}}))'
    assert _text(expr) == "V:list:[]"
    _assert_script_equal(expr, "{}")


def test_replace_two_primaries_gives_primary_error() -> None:
    expr = (f'Type.ReplaceTableKeys({BASE}, {{[Columns = {{"ID"}}, Primary = true], '
            f'[Columns = {{"Name"}}, Primary = true]}})')
    assert _text(expr) == PRIMARY_EXISTS


def test_replace_unknown_column_gives_column_not_found() -> None:
    expr = f'Type.ReplaceTableKeys({BASE}, {{[Columns = {{"Nope"}}, Primary = true]}})'
    assert _text(expr) == "ERR:Expression.Error: The column 'Nope' of the table wasn't found."


def test_replace_refuses_keys_that_are_not_a_list() -> None:
    _assert_refused(f'Type.ReplaceTableKeys({BASE}, [Columns = {{"ID"}}, Primary = true])')


def test_replace_refuses_element_that_is_not_a_record() -> None:
    _assert_refused(f'Type.ReplaceTableKeys({BASE}, {{"ID"}})')


def test_replace_refuses_record_missing_columns_or_primary() -> None:
    _assert_refused(f'Type.ReplaceTableKeys({BASE}, {{[Primary = true]}})')
    _assert_refused(f'Type.ReplaceTableKeys({BASE}, {{[Columns = {{"ID"}}]}})')


def test_replace_refuses_non_logical_or_null_primary() -> None:
    _assert_refused(f'Type.ReplaceTableKeys({BASE}, {{[Columns = {{"ID"}}, Primary = "yes"]}})')
    _assert_refused(f'Type.ReplaceTableKeys({BASE}, {{[Columns = {{"ID"}}, Primary = null]}})')


def test_replace_refuses_columns_that_is_text_not_list() -> None:
    _assert_refused(f'Type.ReplaceTableKeys({BASE}, {{[Columns = "ID", Primary = true]}})')


def test_replace_refuses_empty_columns_list() -> None:
    _assert_refused(f'Type.ReplaceTableKeys({BASE}, {{[Columns = {{}}, Primary = false]}})')


def test_replace_refuses_repeated_column_in_one_key() -> None:
    _assert_refused(f'Type.ReplaceTableKeys({BASE}, {{[Columns = {{"ID", "ID"}}, Primary = true]}})')


def test_replace_refuses_same_column_in_two_keys() -> None:
    _assert_refused(f'Type.ReplaceTableKeys({BASE}, '
                    f'{{[Columns = {{"ID"}}, Primary = false], [Columns = {{"ID"}}, Primary = false]}})')


@pytest.mark.parametrize("table", ["type [ID=number]", "type {number}", "type number", "[ID=number]"])
def test_replace_refuses_first_argument_that_is_not_a_table_type(table: str) -> None:
    _assert_refused(f'Type.ReplaceTableKeys({table}, {{}})')


# ---- AddTableKey refusals ------------------------------------------------------------------------------------------

def test_add_refuses_single_text_columns() -> None:
    _assert_refused(f'Type.AddTableKey({BASE}, "ID", true)')


def test_add_refuses_null_is_primary() -> None:
    _assert_refused(f'Type.AddTableKey({BASE}, {{"ID"}}, null)')


def test_add_refuses_empty_columns_list() -> None:
    _assert_refused(f'Type.AddTableKey({BASE}, {{}}, true)')


def test_add_refuses_repeated_column() -> None:
    _assert_refused(f'Type.AddTableKey({BASE}, {{"ID", "ID"}}, false)')


def test_add_refuses_column_already_used_by_another_key() -> None:
    _assert_refused(f'Type.AddTableKey(Type.AddTableKey({BASE}, {{"ID"}}, false), {{"ID"}}, false)')


# ---- Value.Type of a table with keys (not measured: refuse, never drop the keys) ----------------------------------

def test_value_type_of_keyed_table_is_refused() -> None:
    _assert_refused('Value.Type(Table.AddKey(#table({"ID"}, {{1}}), {"ID"}, true))')


def test_value_type_of_table_without_keys_still_works() -> None:
    assert _text('Type.TableKeys(Value.Type(#table({"ID"}, {{1}})))') == "V:list:[]"


# ---- No keys stays empty ---------------------------------------------------------------------------------------------

def test_table_keys_of_type_without_keys_is_empty() -> None:
    assert _text(f"Type.TableKeys({BASE})") == "V:list:[]"


# ---- SF2b: a table type with keys applied to a table value refuses (never stores an empty key list) -----------------

KEYED = 'Type.AddTableKey(type table [ID=number,Name=text],{"ID"},true)'


@pytest.mark.parametrize("expr", [
    f"Table.Keys(#table({KEYED},{{}}))",
    f"Table.Keys(#table({KEYED},{{{{1,\"x\"}}}}))",
    f"Type.TableKeys(Value.Type(#table({KEYED},{{}})))",
    f'Table.Keys(Value.ReplaceType(#table({{"ID","Name"}},{{}}),{KEYED}))',
    f'Type.TableKeys(Value.Type(Value.ReplaceType(#table({{"ID","Name"}},{{}}),{KEYED})))',
])
def test_keyed_type_applied_to_table_value_refuses(expr: str) -> None:
    _assert_refused(expr)


def test_replace_facets_of_keyed_table_type_refuses() -> None:
    _assert_refused(f"Type.TableKeys(Type.ReplaceFacets({KEYED},Type.Facets(type table [ID=number,Name=text])))")


def test_replace_facets_of_table_type_without_keys_still_works() -> None:
    assert _text(f"Type.TableKeys(Type.ReplaceFacets({BASE},Type.Facets(type table [ID=number,Name=text])))") == (
        "V:list:[]")


def test_type_without_keys_applied_to_table_still_works() -> None:
    assert _text('Type.TableKeys(Value.Type(#table(type table [ID=number],{{1}})))') == "V:list:[]"
    assert _text('Type.TableKeys(Value.Type(Value.ReplaceType(#table({"ID"},{{1}}),type table [ID=number])))') == (
        "V:list:[]")


def test_unknown_column_error_fields_are_filled() -> None:
    expr = (f'let e=(try Type.AddTableKey({BASE},{{"Nope"}},true))[Error] '
            f'in [F=e[#"Message.Format"],P=e[#"Message.Parameters"]]')
    assert _text(expr) == ('V:record:["F"=text:"The column \'{0}\' of the table wasn\'t found.",'
                           '"P"=list:[text:"Nope"]]')


def test_primary_key_error_fields_are_filled() -> None:
    expr = (f'let e=(try Type.AddTableKey(Type.AddTableKey({BASE},{{"ID"}},true),{{"Name"}},true))[Error] '
            f'in [F=e[#"Message.Format"],P=e[#"Message.Parameters"]]')
    assert _text(expr) == ('V:record:["F"=text:"A primary key already exists on the given table type.",'
                           '"P"=list:[]]')
