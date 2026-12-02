"""QREF1: a script step or custom column refuses a name the M engine cannot see.

The engine sees only the source binding, the script's own bindings, lambda parameters, record fields in scope and the
Power BI library names. A name that refers to another query or a parameter used to read as an error that
``try ... otherwise`` hid, so the stored cell was the fallback. Such a step is now refused before it runs.
"""

from __future__ import annotations

import pytest

from analytics_studio.file_import import ImportCandidate
from analytics_studio.m_custom_column import compile_m_formula, usable_m_formula
from analytics_studio.m_script_step import run_m_script
from analytics_studio.transformations import TransformationError, _add_custom_column

TYPES = {"Region": "text", "Qty": "whole_number"}


def _candidate() -> ImportCandidate:
    return ImportCandidate(
        kind="csv",
        headers=["Region", "Qty"],
        rows=[{"Region": "North", "Qty": "2"}, {"Region": "South", "Qty": "5"}, {"Region": "East", "Qty": "4"}],
        options={"path": "x.csv"},
        notices=[],
    )


def _script(body: str) -> str:
    return f'let\n    Source = #"Sales",\n{body}\nin\n    K'


def _run(script: str):
    return run_m_script(_candidate(), script, "Source", TYPES)


def _refused(script: str) -> str:
    with pytest.raises(TransformationError) as raised:
        _run(script)
    return str(raised.value)


# ---- scripts that read another query: refused -------------------------------------------------------------------

def test_script_inside_try_reading_other_query_is_refused():
    script = _script('    K = Table.SelectRows(Source, each (try List.Contains(Regions[Name], [Region]) otherwise false))')
    message = _refused(script)
    assert "Regions" in message
    assert "cannot read other queries or parameters" in message
    assert "is not supported by this engine yet" in message


def test_script_inside_try_item_access_of_other_query_is_refused():
    script = _script('    K = Table.AddColumn(Source, "X", each try Regions[Name]{0} otherwise 0)')
    message = _refused(script)
    assert "Regions" in message
    assert "cannot read other queries or parameters" in message
    assert "is not supported by this engine yet" in message


def test_script_parameter_name_inside_try_is_refused():
    script = _script('    K = Table.SelectRows(Source, each (try [Qty] > Threshold otherwise false))')
    message = _refused(script)
    assert "Threshold" in message


def test_script_name_bound_only_in_inner_let_does_not_excuse_outside_use():
    script = _script(
        '    Inner = (let Q = 1 in Q),\n'
        '    K = Table.AddColumn(Source, "X", each try Q otherwise 0)'
    )
    message = _refused(script)
    assert "Q" in message


def test_script_name_bound_only_in_lambda_does_not_excuse_outside_use():
    script = _script(
        '    F = (Regions) => Regions,\n'
        '    K = Table.AddColumn(Source, "X", each try Regions[Name]{0} otherwise 0)'
    )
    message = _refused(script)
    assert "Regions" in message


# ---- custom column: the same name is never stored --------------------------------------------------------------

def test_custom_column_try_other_query_item_access_is_refused_not_stored():
    with pytest.raises(TransformationError):
        _add_custom_column(_candidate(), "X", "try Regions[Name]{0} otherwise 0", {}, output_type="text",
                           column_types=TYPES)


def test_custom_column_try_other_query_list_contains_is_refused_not_stored():
    with pytest.raises(TransformationError):
        _add_custom_column(_candidate(), "X", "try List.Contains(Regions[Name], [Region]) otherwise false", {},
                           output_type="text", column_types=TYPES)


def test_custom_column_name_bound_only_in_inner_let_is_not_usable():
    expression = "(let f = (Regions) => Regions in try Regions[Name]{0} otherwise 0)"
    assert usable_m_formula(expression) is None
    assert "Regions" in compile_m_formula(expression).unknown


# ---- scripts that are legitimate still run ----------------------------------------------------------------------

def test_script_let_bindings_lambda_and_record_fields_still_run():
    script = _script(
        '    Double = (n) => n * 2,\n'
        '    R = [a = 1, b = a + 1],\n'
        '    K = Table.SelectRows(Source, each Double([Qty]) > 5 and R[b] = 2)'
    )
    out = _run(script)
    assert [row["Region"] for row in out.rows] == ["South", "East"]


def test_script_each_underscore_and_field_selector_still_run():
    script = _script('    K = Table.SelectRows(Source, each _[Qty] > 3)')
    out = _run(script)
    assert [row["Region"] for row in out.rows] == ["South", "East"]


def test_script_recursion_with_at_still_runs():
    script = _script(
        '    Fact = (n) => if n = 0 then 1 else n * @Fact(n - 1),\n'
        '    K = Table.AddColumn(Source, "F", each Fact([Qty]))'
    )
    out = _run(script)
    assert [row["F"] for row in out.rows] == [2, 120, 24]


def test_script_library_names_still_run():
    script = _script('    K = Table.AddColumn(Source, "U", each Text.Upper([Region]))')
    out = _run(script)
    assert [row["U"] for row in out.rows] == ["NORTH", "SOUTH", "EAST"]


def test_custom_column_scoped_bindings_still_usable():
    assert usable_m_formula("each let x = 1, y = @x in y") is not None
    assert usable_m_formula("each [a = 1, b = a]") is not None
    assert usable_m_formula("each Text.Upper([Region])") is not None
