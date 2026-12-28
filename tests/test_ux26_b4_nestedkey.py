"""UX26.B4 OI-685: a rename or duplicate nested in another script call still only carries the file's numbers."""

import pytest

from test_ux25_b5_mergekey import CARRIED, app, script_step, studio  # noqa: F401
from test_ux25_b5_mergekey import test_a_step_that_carries_the_files_numbers_did_not_make_them as run
from test_ux25_b5_mergekey import (
    test_a_carried_number_key_beside_a_text_column_of_its_values_is_not_read as run_beside)

NESTED = {
    "rename around SelectRows": 'Table.RenameColumns(Table.SelectRows(Source, each [id] <> null), {{"id", "num"}})',
    "rename pair list around FirstN": 'Table.RenameColumns(Table.FirstN(Source, 10), {{"id", "num"}})',
    "duplicate around SelectRows": 'Table.DuplicateColumn(Table.SelectRows(Source, each [id] <> null), "id", "num")',
    "SelectRows around rename": 'Table.SelectRows(Table.RenameColumns(Source, {{"id", "num"}}), each [num] <> null)',
    "two renames nested":
        'Table.RenameColumns(Table.RenameColumns(Source, {{"id", "tmp"}}), {{"tmp", "num"}})',
}


@pytest.mark.parametrize("case", list(NESTED))
@pytest.mark.parametrize("kind", ["excel", "json"])
def test_a_nested_carry(studio, tmp_path, monkeypatch, kind, case) -> None:
    monkeypatch.setitem(CARRIED, case, (("id", "name"), script_step(NESTED[case])))
    run(studio, tmp_path, monkeypatch, kind, case)


@pytest.mark.parametrize("case", list(NESTED))
@pytest.mark.parametrize("kind", ["excel", "json"])
def test_a_nested_carry_beside_a_text_column(studio, tmp_path, monkeypatch, kind, case) -> None:
    monkeypatch.setitem(CARRIED, case, (("id", "name"), script_step(NESTED[case])))
    run_beside(studio, tmp_path, monkeypatch, kind, case)


@pytest.mark.parametrize("script", [
    'Table.RenameColumns(Source /* 12" pipe */, {{"num", "id"}})',
    'Table.RenameColumns(Source, {{"num", "id"}} // it\'s (new\n)',
    'Table.RenameColumns(Source, /* "a", */ {{"num", "id"}})',
])
def test_a_comment_in_the_call_does_not_hide_the_rename(script):
    from analytics_studio.transformations import _carried_source

    assert _carried_source([{"op": "m_script", "script": script}], "id") == "num"
