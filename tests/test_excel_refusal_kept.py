"""The refusals for a script that names Excel.Workbook keep their pre-engine texts (XL2a gate; the app wiring that lets
user scripts run it is XL2c). The texts were recorded from the tree before the engine knew the function (9354ab4):
through a query, the friendly "Reading files from a query..." text; through a step, a preview and a custom column, the
gap text "The function Excel.Workbook is not supported by this engine yet.". The engine's own tests are unaffected
(test_excel_workbook_*.py call the engine directly)."""
from __future__ import annotations

import pytest

from analytics_studio import m_query_source as query_source
from analytics_studio.file_import import ImportCandidate
from analytics_studio.m_custom_column import compile_m_formula
from analytics_studio.m_script_step import run_m_script
from analytics_studio.m_script_view import preview_step
from analytics_studio.transformations import TransformationError

QUERY_TEXT = 'Reading an Excel workbook is only supported as Excel.Workbook(File.Contents("path"), ...).'
GAP_TEXT = "The function Excel.Workbook is not supported by this engine yet."
SCRIPTS = [
    'let S = Excel.Workbook(File.Contents("x")) in S',
    'let S = Excel.Workbook("x") in S',
    "let S = Excel.Workbook(#binary({})) in S",
]


def _candidate() -> ImportCandidate:
    return ImportCandidate(kind="csv", headers=["a"], rows=[{"a": "1"}], options={"name": "Sales"}, notices=[],
                           column_types={"a": "text"})


@pytest.mark.parametrize("script", SCRIPTS[1:])
def test_query_keeps_the_friendly_refusal(script: str) -> None:
    # XL2c: Excel.Workbook(File.Contents("path"), ...) is a query read; any other shape is refused with the Excel shape text
    with pytest.raises(TransformationError) as caught:
        query_source.evaluate_m_query(script, "src", "Bad")
    assert str(caught.value) == QUERY_TEXT


@pytest.mark.parametrize("script", SCRIPTS[1:])
def test_query_scan_refuses_up_front(script: str) -> None:
    # the identifier scan (the one place names are collected) refuses before any evaluation or file read
    with pytest.raises(TransformationError) as caught:
        query_source.script_file_paths(script)
    assert str(caught.value) == QUERY_TEXT


def test_query_file_read_asks_for_the_file_choice() -> None:
    # XL2c: the accepted shape is a file read: the query asks the user to choose the workbook
    script = SCRIPTS[0]
    assert query_source.script_file_paths(script) == ("x",)
    assert query_source.script_file_reads(script) == {"x": "excel"}
    with pytest.raises(query_source.FileChoiceNeeded):
        query_source.evaluate_m_query(script, "src", "Bad")


@pytest.mark.parametrize("script", SCRIPTS)
def test_step_keeps_the_gap_text(script: str) -> None:
    step = script.replace("let S =", "let Source = Source, S =")
    with pytest.raises(TransformationError) as caught:
        run_m_script(_candidate(), step, "Source", {"a": "text"})
    assert str(caught.value) == GAP_TEXT


def test_preview_keeps_the_gap_text() -> None:
    script = "let Source = Source, S = Excel.Workbook(\"x\") in S"
    with pytest.raises(TransformationError) as caught:
        preview_step(_candidate(), script, "Source", {"a": "text"}, "S")
    assert str(caught.value) == GAP_TEXT


def test_custom_column_keeps_the_gap_text() -> None:
    compiled = compile_m_formula('Excel.Workbook("x")')
    assert compiled.unsupported == (GAP_TEXT,)
