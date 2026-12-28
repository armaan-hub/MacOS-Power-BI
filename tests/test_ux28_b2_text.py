"""UX28.B2 OI-732: the text commands on a mixed Custom Column of a plain query, by the ribbon and by the Advanced Editor.
Expected: the saved Power BI answer of OI-519 (2) for the number cell; "X" is plain Python str.upper."""
from unittest.mock import patch

import pytest

from test_ux28_b1_text_cmd import (  # noqa: F401  (studio is a fixture)
    MIXED, QDialog, TransformDataDialog, _edit, _source, studio, upper_in_editor,
)
from test_ux27_b5_upper_mixed import PBI
from analytics_studio.local_table_dialogs import PowerQueryMEditorDialog


def cells(controller, source_id):
    return [row["c"] for row in controller._loaded_candidates[source_id].rows]


def test_text_upper_in_the_editor_on_a_plain_query(tmp_path, studio):
    c = studio()
    source_id = _source(tmp_path, c)
    _edit(c, [MIXED])
    shown = []

    def session(dialog):
        dialog._open_advanced_editor()
        shown.extend(getattr(row["c"], "message", row["c"]) for row in dialog._preview_candidate.rows)
        dialog._accept_candidate()
        return QDialog.DialogCode.Accepted

    with patch.object(PowerQueryMEditorDialog, "exec", new=upper_in_editor), \
            patch.object(TransformDataDialog, "exec", new=session):
        assert c.transform_data_dialog(), c.statusMessage
    assert shown == [PBI, "X", "X"]
    assert cells(c, source_id) == [None, "X", "X"]  # an error cell loads as empty
    c.refresh_all_sources()
    assert cells(c, source_id) == [None, "X", "X"], c.statusMessage
    assert c._save_to(tmp_path / "p.npa"), c.statusMessage
    again = studio()
    assert again.open_project_path(tmp_path / "p.npa"), again.statusMessage
    assert cells(again, source_id) == [None, "X", "X"]


@pytest.mark.parametrize("op,text", [("uppercase_text", "X"), ("lowercase_text", "x"), ("proper_case_text", "X"),
                                     ("reverse_text", "x"), ("clean_text", "x"), ("trim_text", "x")])
@pytest.mark.parametrize("other", ["2", "true"])
def test_ribbon_text_command_on_a_plain_query(tmp_path, studio, op, text, other):
    c = studio()
    source_id = _source(tmp_path, c)
    _edit(c, [{**MIXED, "expression": f'if [a] > 1 then "x" else {other}'}])
    _edit(c, [{"op": op, "column": "c"}])
    assert cells(c, source_id) == [None, text, text]


@pytest.mark.parametrize("made", ["same_session", "earlier_session"])
def test_reference_query_does_not_inherit_the_mixed_mark(tmp_path, studio, made):
    c = studio()
    source_id = _source(tmp_path, c)
    _edit(c, [MIXED])
    before = set(c._loaded_candidates)

    def child_of():
        return next(key for key in c._loaded_candidates if key not in before)

    if made == "earlier_session":
        def make(dialog):
            dialog._create_reference_query()
            dialog._accept_candidate()
            return QDialog.DialogCode.Accepted

        with patch.object(TransformDataDialog, "exec", new=make):
            assert c.transform_data_dialog(), c.statusMessage
        c.selectTable(child_of())
    accepted = []

    def session(dialog):
        if made == "same_session":
            dialog._create_reference_query()
        accepted.append(dialog._add_step({"op": "uppercase_text", "column": "c"}))
        accepted.append(dialog.error_label.text())
        dialog._accept_candidate()
        return QDialog.DialogCode.Accepted

    with patch.object(TransformDataDialog, "exec", new=session):
        assert c.transform_data_dialog(), c.statusMessage
    assert accepted[0] is False and "text-typed" in accepted[1], accepted
    loaded = cells(c, child_of())
    assert c._save_to(tmp_path / "p.npa"), c.statusMessage
    again = studio()
    assert again.open_project_path(tmp_path / "p.npa"), again.statusMessage
    assert cells(again, child_of()) == loaded
