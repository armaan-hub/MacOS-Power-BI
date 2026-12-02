"""Type.AddTableKey, Type.ReplaceTableKeys and Type.TableKeys keep the keys on a table type (SF2).

Source: the shipped Power BI engine's signatures and IL, then live Power BI answers (round D of TASK 117, saved in
tests/pq_type_keys_answers.json; each test names its probe ids). Measured rules: keys are
``[Columns = {names}, Primary = logical]`` records in key order; an unknown column gives the column-not-found error;
two primary keys give the primary-key error; ``{}`` clears the keys; a text for Columns is read as one column; empty and
repeated columns are kept as written. A case with no measured row is said so in its test.
"""

from __future__ import annotations

import pytest

from analytics_studio.file_import import ImportCandidate
from analytics_studio.m_engine import evaluate_to_text

GAP_PHRASE = "is not supported by this engine yet"
BASE = "type table [ID=number, Name=text]"
MEASURED = "type table [ID=number,Name=text]"  # spelled as in the saved Power BI answers
PRIMARY_EXISTS = "ERR:Expression.Error: A primary key already exists on the given table type."
SCRIPT_HEADERS = ["Region", "Day"]
SCRIPT_TYPES = {"Region": "text", "Day": "date"}
SCRIPT_RAW = [["North", "2024-01-15"], ["South", "2024-01-20"], ["East", "2024-02-03"]]


def _text(expr: str) -> str:
    return evaluate_to_text(expr)


def _error_fields(inner: str) -> str:
    """The wrapper used by the saved Power BI error-field rows (tests/pq_type_keys_answers.json)."""
    return (f'let e=(try {inner})[Error] in [R=e[Reason],M=e[Message],D=e[Detail],MF=e[#"Message.Format"],'
            f'MP=e[#"Message.Parameters"],C=e[ErrorCode]]')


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


def test_primary_then_non_primary_keeps_both_keys_in_order() -> None:
    # Power BI (round D, d0017): a primary key followed by a non-primary key is accepted, both kept in order.
    expr = ('Type.TableKeys(Type.AddTableKey(Type.AddTableKey(type table [a=number,b=text,c=logical],'
            '{"a"},true),{"b"},false))')
    assert _text(expr) == ('V:list:[record:["Columns"=list:[text:"a"],"Primary"=true],'
                           'record:["Columns"=list:[text:"b"],"Primary"=false]]')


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


def test_replace_keys_that_are_not_a_list_gives_conversion_error() -> None:
    # Power BI (round D, d0219, d0220): a record where the list of keys belongs is a type conversion error.
    assert _text(f'Type.ReplaceTableKeys({MEASURED}, [Columns={{"ID"}},Primary=true])') == (
        "ERR:Expression.Error: We cannot convert a value of type Record to type List.")
    assert _text(_error_fields(f'Type.ReplaceTableKeys({MEASURED},[Columns={{"ID"}},Primary=true])')) == (
        'V:record:["R"=text:"Expression.Error","M"=text:"We cannot convert a value of type Record to type List.",'
        '"D"=record:["Value"=record:["Columns"=list:[text:"ID"],"Primary"=true],"Type"=type],'
        '"MF"=text:"We cannot convert a value of type #{0} to type #{1}.",'
        '"MP"=list:[text:"Record",text:"List"],"C"=text:"10276"]')


def test_replace_element_that_is_not_a_record_gives_conversion_error() -> None:
    # Power BI (round D, d0190, d0193). No measured row for a text element such as {"ID"}.
    assert _text(_error_fields(f'Type.ReplaceTableKeys({MEASURED},{{1}})')) == (
        'V:record:["R"=text:"Expression.Error","M"=text:"We cannot convert the value 1 to type Record.",'
        '"D"=record:["Value"=number:1,"Type"=type],"MF"=text:"We cannot convert the value #{0} to type #{1}.",'
        '"MP"=list:[text:"1",text:"Record"],"C"=text:"10277"]')
    assert _text(_error_fields(f'Type.ReplaceTableKeys({MEASURED},{{null}})')) == (
        'V:record:["R"=text:"Expression.Error","M"=text:"We cannot convert the value null to type Record.",'
        '"D"=record:["Value"=null,"Type"=type],"MF"=text:"We cannot convert the value #{0} to type #{1}.",'
        '"MP"=list:[text:"null",text:"Record"],"C"=text:"10277"]')


def test_replace_record_missing_columns_or_primary_gives_field_not_found() -> None:
    # Power BI (round D, d0195, d0196, d0198, d0199).
    assert _text(f'Type.ReplaceTableKeys({MEASURED},{{[Primary=true]}})') == (
        "ERR:Expression.Error: The field 'Columns' of the record wasn't found.")
    assert _text(f'Type.ReplaceTableKeys({MEASURED},{{[Columns={{"ID"}}]}})') == (
        "ERR:Expression.Error: The field 'Primary' of the record wasn't found.")
    assert _text(_error_fields(f'Type.ReplaceTableKeys({MEASURED},{{[Columns={{"ID"}}]}})')) == (
        'V:record:["R"=text:"Expression.Error","M"=text:"The field \'Primary\' of the record wasn\'t found.",'
        '"D"=record:["Columns"=list:[text:"ID"]],"MF"=text:"The field \'#{0}\' of the record wasn\'t found.",'
        '"MP"=list:[text:"Primary"],"C"=text:"10071"]')
    assert _text(_error_fields(f'Type.ReplaceTableKeys({MEASURED},{{[Primary=true]}})')) == (
        'V:record:["R"=text:"Expression.Error","M"=text:"The field \'Columns\' of the record wasn\'t found.",'
        '"D"=record:["Primary"=true],"MF"=text:"The field \'#{0}\' of the record wasn\'t found.",'
        '"MP"=list:[text:"Columns"],"C"=text:"10071"]')


def test_replace_non_logical_or_null_primary_gives_conversion_error() -> None:
    # Power BI (round D, d0201, d0204, d0205). No measured row for Primary = "yes".
    assert _text(f'Type.ReplaceTableKeys({MEASURED},{{[Columns={{"ID"}},Primary=1]}})') == (
        "ERR:Expression.Error: We cannot convert the value 1 to type Logical.")
    assert _text(f'Type.ReplaceTableKeys({MEASURED},{{[Columns={{"ID"}},Primary=null]}})') == (
        "ERR:Expression.Error: We cannot convert the value null to type Logical.")
    assert _text(_error_fields(f'Type.ReplaceTableKeys({MEASURED},{{[Columns={{"ID"}},Primary=null]}})')) == (
        'V:record:["R"=text:"Expression.Error","M"=text:"We cannot convert the value null to type Logical.",'
        '"D"=record:["Value"=null,"Type"=type],"MF"=text:"We cannot convert the value #{0} to type #{1}.",'
        '"MP"=list:[text:"null",text:"Logical"],"C"=text:"10277"]')


def test_replace_columns_that_is_text_is_one_column() -> None:
    # Power BI (round D, d0207, d0209): Columns = "ID" is accepted and read as the one column ID.
    assert _text(f'Type.ReplaceTableKeys({MEASURED},{{[Columns="ID",Primary=true]}})') == "V:type"
    assert _text(f'try Type.TableKeys(Type.ReplaceTableKeys({MEASURED},{{[Columns="ID",Primary=true]}})) '
                 f'otherwise "ERR"') == 'V:list:[record:["Columns"=list:[text:"ID"],"Primary"=true]]'


def test_replace_empty_columns_list_is_kept() -> None:
    # Power BI (round D, d0213, d0215): Columns = {} is accepted and kept as an empty list.
    assert _text(f'Type.ReplaceTableKeys({MEASURED},{{[Columns={{}},Primary=true]}})') == "V:type"
    assert _text(f'try Type.TableKeys(Type.ReplaceTableKeys({MEASURED},{{[Columns={{}},Primary=true]}})) '
                 f'otherwise "ERR"') == 'V:list:[record:["Columns"=list:[],"Primary"=true]]'


def test_replace_repeated_column_in_one_key_follows_the_add_rows() -> None:
    # No measured ReplaceTableKeys row repeats a column inside one key. The closest measured rows are the
    # AddTableKey ones (round D, d0077, d0079): a repeated column in one key is accepted and kept as written.
    assert _text(f'Type.AddTableKey({MEASURED},{{"ID","ID"}},true)') == "V:type"
    assert _text(f'try Type.TableKeys(Type.AddTableKey({MEASURED},{{"ID","ID"}},false)) otherwise "ERR"') == (
        'V:list:[record:["Columns"=list:[text:"ID",text:"ID"],"Primary"=false]]')


def test_replace_same_column_in_two_keys_keeps_both() -> None:
    # Power BI (round D, d0043).
    expr = (f'Type.TableKeys(Type.ReplaceTableKeys({MEASURED},{{[Columns={{"ID"}},Primary=false],'
            f'[Columns={{"ID"}},Primary=false]}}))')
    assert _text(expr) == ('V:list:[record:["Columns"=list:[text:"ID"],"Primary"=false],'
                           'record:["Columns"=list:[text:"ID"],"Primary"=false]]')


@pytest.mark.parametrize("table", ["type [ID=number]", "type {number}", "type number", "[ID=number]"])
def test_replace_refuses_first_argument_that_is_not_a_table_type(table: str) -> None:
    _assert_refused(f'Type.ReplaceTableKeys({table}, {{}})')


# ---- AddTableKey refusals ------------------------------------------------------------------------------------------

def test_add_single_text_columns_gives_conversion_error() -> None:
    # Power BI (round D, d0089, d0090): the columns argument must be a list.
    assert _text(f'Type.AddTableKey({MEASURED},"ID",true)') == (
        'ERR:Expression.Error: We cannot convert the value "ID" to type List.')
    assert _text(_error_fields(f'Type.AddTableKey({MEASURED},"ID",true)')) == (
        'V:record:["R"=text:"Expression.Error","M"=text:"We cannot convert the value \\"ID\\" to type List.",'
        '"D"=record:["Value"=text:"ID","Type"=type],"MF"=text:"We cannot convert the value #{0} to type #{1}.",'
        '"MP"=list:[text:"\\"ID\\"",text:"List"],"C"=text:"10277"]')


def test_add_null_is_primary_gives_conversion_error() -> None:
    # Power BI (round D, d0110, d0111).
    assert _text(f'Type.AddTableKey({MEASURED},{{"ID"}},null)') == (
        "ERR:Expression.Error: We cannot convert the value null to type Logical.")
    assert _text(f'try Type.AddTableKey({MEASURED},{{"ID"}},null) otherwise "ERR"') == 'V:text:"ERR"'


def test_add_empty_columns_list_is_kept() -> None:
    # Power BI (round D, d0074, d0076).
    assert _text(f'Type.AddTableKey({MEASURED},{{}},true)') == "V:type"
    assert _text(f'try Type.TableKeys(Type.AddTableKey({MEASURED},{{}},false)) otherwise "ERR"') == (
        'V:list:[record:["Columns"=list:[],"Primary"=false]]')


def test_add_repeated_column_is_kept() -> None:
    # Power BI (round D, d0077, d0079).
    assert _text(f'Type.AddTableKey({MEASURED},{{"ID","ID"}},true)') == "V:type"
    assert _text(f'try Type.TableKeys(Type.AddTableKey({MEASURED},{{"ID","ID"}},false)) otherwise "ERR"') == (
        'V:list:[record:["Columns"=list:[text:"ID",text:"ID"],"Primary"=false]]')


def test_add_column_already_used_by_another_key_is_kept() -> None:
    # Power BI (round D, d0022): a column already in a primary key may be used again by a non-primary key.
    # No measured row adds a non-primary key twice on the same column.
    expr = ('Type.TableKeys(Type.AddTableKey(Type.AddTableKey(type table [a=number,b=text,c=logical],{"a"},true),'
            '{"a"},false))')
    assert _text(expr) == ('V:list:[record:["Columns"=list:[text:"a"],"Primary"=true],'
                           'record:["Columns"=list:[text:"a"],"Primary"=false]]')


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
    # Power BI (round D, d0063): the message template uses #{0}, the parameter is the column name, code 10224.
    assert _text(_error_fields(f'Type.AddTableKey({MEASURED},{{"Zed"}},true)')) == (
        'V:record:["R"=text:"Expression.Error","M"=text:"The column \'Zed\' of the table wasn\'t found.",'
        '"D"=text:"Zed","MF"=text:"The column \'#{0}\' of the table wasn\'t found.",'
        '"MP"=list:[text:"Zed"],"C"=text:"10224"]')
    expr = (f'let e=(try Type.AddTableKey({BASE},{{"Nope"}},true))[Error] '
            f'in [F=e[#"Message.Format"],P=e[#"Message.Parameters"],C=e[ErrorCode]]')
    assert _text(expr) == ('V:record:["F"=text:"The column \'#{0}\' of the table wasn\'t found.",'
                           '"P"=list:[text:"Nope"],"C"=text:"10224"]')


def test_primary_key_error_fields_are_filled() -> None:
    # Power BI (round D, d0238): the message has no placeholder, Message.Parameters is null, code 10195, and the
    # detail lists the keys that were given.
    expr = _error_fields(f'Type.ReplaceTableKeys({MEASURED},{{[Columns={{"ID"}},Primary=true],'
                         f'[Columns={{"Name"}},Primary=true],[Columns={{"Zed"}},Primary=false]}})')
    assert _text(expr) == (
        'V:record:["R"=text:"Expression.Error","M"=text:"A primary key already exists on the given table type.",'
        '"D"=list:[record:["Columns"=list:[text:"ID"],"Primary"=true],'
        'record:["Columns"=list:[text:"Name"],"Primary"=true],'
        'record:["Columns"=list:[text:"Zed"],"Primary"=false]],'
        '"MF"=text:"A primary key already exists on the given table type.","MP"=null,"C"=text:"10195"]')
    # The same error raised through AddTableKey (message measured in d0021): the format and null parameters match.
    expr = (f'let e=(try Type.AddTableKey(Type.AddTableKey({BASE},{{"ID"}},true),{{"Name"}},true))[Error] '
            f'in [F=e[#"Message.Format"],P=e[#"Message.Parameters"]]')
    assert _text(expr) == ('V:record:["F"=text:"A primary key already exists on the given table type.",'
                           '"P"=null]')
