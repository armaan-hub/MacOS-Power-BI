"""UX23.B1 OI-518: the Power Query preview holds the same cells as the model after several columns go into one.

Expected values are plain Python on the synthetic rows id = 1, 2; tx = "q", "2"; n = one value per row. The custom
column w = [n] has a type of its own; the text column tx keeps the text "q"."""

from __future__ import annotations

import os
from pathlib import Path
from unittest.mock import patch

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QDialog

from analytics_studio.controller import StudioController
from analytics_studio.file_import import parse_file
from analytics_studio.local_table_dialogs import AppendQueriesDialog, TransformDataDialog
from analytics_studio.transformations import cell_to_text, column_types_after_steps

TX = ["q", "2"]
NUMBERS = {"whole_number": ["2", "3"], "decimal_number": ["2.5", "3.5"], "date": ["2026-01-02", "2026-01-03"]}


@pytest.fixture
def studio(tmp_path):
    app = QApplication.instance() or QApplication(["ux23 b1"])

    def make(name="a"):
        return StudioController(app, QSettings(str(tmp_path / f"{name}.ini"), QSettings.Format.IniFormat))

    with patch("analytics_studio.controller.QMessageBox"), patch("analytics_studio.local_table_dialogs.QMessageBox"):
        yield make


def _import(controller, path: Path, text: str) -> str:
    path.write_text(text, encoding="utf-8")
    assert controller._commit_import(path, parse_file(path)), controller.statusMessage
    return controller.activeTableId


def _grid(dialog) -> dict[str, list[str]]:
    model = dialog.preview.model()
    return {
        header: [str(model.data(model.index(row, column))) for row in range(model.rowCount())]
        for column, header in enumerate(model._headers)
    }


def _edit(controller, steps) -> dict[str, list[str]]:
    """Add ``steps`` in the editor, Close & Apply; the preview grid as the editor showed it before closing."""
    seen: dict[str, list[str]] = {}

    def session(dialog):
        for step in steps:
            assert dialog._add_step(dict(step)), dialog.error_label.text()
        seen.update(_grid(dialog))
        dialog._accept_candidate()
        return QDialog.DialogCode.Accepted

    with patch.object(TransformDataDialog, "exec", new=session):
        assert controller.transform_data_dialog(), controller.statusMessage
    return seen


def _reopened_grid(controller) -> dict[str, list[str]]:
    seen: dict[str, list[str]] = {}

    def session(dialog):
        seen.update(_grid(dialog))
        return QDialog.DialogCode.Rejected

    with patch.object(TransformDataDialog, "exec", new=session):
        controller.transform_data_dialog()
    return seen


def _model(controller, source_id) -> dict[str, list[str]]:
    candidate = controller._loaded_candidates[source_id]
    return {header: [cell_to_text(row.get(header)) for row in candidate.rows] for header in candidate.headers}


def _custom(kind: str) -> list[dict]:
    return [
        {"op": "add_custom_column", "name": "w", "expression": "[n]", "output_type": kind},
        {"op": "remove_column", "column": "n"},
    ]


UNPIVOTS = {
    "selected": {"op": "unpivot_columns", "columns": ["tx", "w"], "attribute_name": "a", "value_name": "c"},
    "other": {"op": "unpivot_other_columns", "columns": ["id"], "attribute_name": "a", "value_name": "c"},
}


@pytest.mark.parametrize("kind", NUMBERS)
@pytest.mark.parametrize("unpivot", UNPIVOTS)
def test_unpivot_of_text_and_typed_column(unpivot, kind, tmp_path: Path, studio) -> None:
    first, second = NUMBERS[kind]
    expected = ["q", first, "2", second]
    controller = studio()
    source_id = _import(controller, tmp_path / "a.csv", f"id,tx,n\n1,q,{first}\n2,2,{second}\n")

    shown = _edit(controller, [*_custom(kind), UNPIVOTS[unpivot]])

    assert shown["c"] == expected
    assert _model(controller, source_id)["c"] == expected
    assert _reopened_grid(controller)["c"] == expected
    path = tmp_path / "p.npa"
    assert controller._save_to(path), controller.statusMessage
    reopened = studio("reopened")
    assert reopened.open_project_path(path), reopened.statusMessage
    assert _model(reopened, source_id)["c"] == expected
    assert _reopened_grid(reopened)["c"] == expected


@pytest.mark.parametrize("unpivot", UNPIVOTS)
def test_unpivot_of_two_number_columns_stays_numbers(unpivot, tmp_path: Path, studio) -> None:
    controller = studio()
    source_id = _import(controller, tmp_path / "a.csv", "id,tx,n\n1,7,2\n2,8,3\n")
    steps = [{"op": "add_custom_column", "name": "w", "expression": "[n]", "output_type": "whole_number"},
             {"op": "remove_column", "column": "n"}, UNPIVOTS[unpivot]]

    shown = _edit(controller, steps)

    assert shown["c"] == ["7", "2", "8", "3"]
    candidate = controller._loaded_candidates[source_id]
    # an imported number cell is kept as the text read from the file
    assert [float(row["c"]) for row in candidate.rows] == [7.0, 2.0, 8.0, 3.0]
    table = controller._model_table_for_source(controller._project, source_id)
    assert table["column_types"]["c"] == "whole_number"


def test_transpose_keeps_every_cell(tmp_path: Path, studio) -> None:
    controller = studio()
    source_id = _import(controller, tmp_path / "a.csv", "tx,n\nq,2\n2,3\n")

    shown = _edit(controller, [{"op": "transpose_table"}])

    expected = {"Column1": ["q", "2"], "Column2": ["2", "3"]}
    assert shown == expected
    assert _model(controller, source_id) == expected


def test_merge_columns_of_text_and_typed_column(tmp_path: Path, studio) -> None:
    controller = studio()
    source_id = _import(controller, tmp_path / "a.csv", "id,tx,n\n1,q,2\n2,2,3\n")

    shown = _edit(controller, [*_custom("whole_number"),
                               {"op": "merge_columns", "columns": ["tx", "w"], "new_name": "c", "separator": "-"}])

    assert shown["c"] == ["q-2", "2-3"]
    assert _model(controller, source_id)["c"] == ["q-2", "2-3"]


def test_append_of_text_and_number_column(tmp_path: Path, studio) -> None:
    controller = studio()
    base_id = _import(controller, tmp_path / "base.csv", "c\nq\n2\n")
    _import(controller, tmp_path / "other.csv", "c\n2\n3\n")

    def accept(dialog):
        dialog._accept_query()
        return QDialog.DialogCode.Accepted

    controller.selectTable(base_id)
    with patch.object(AppendQueriesDialog, "exec", new=accept):
        assert controller.append_queries_dialog(), controller.statusMessage

    expected = ["q", "2", "2", "3"]
    child = next(s["id"] for s in controller._project["data_sources"] if s.get("kind") == "query")
    controller.selectTable(child)
    assert _model(controller, child)["c"] == expected
    assert _reopened_grid(controller)["c"] == expected


def test_promoted_headers_then_unpivot_keeps_the_text(tmp_path: Path, studio) -> None:
    """A user's own Promoted Headers step: tx has no known type, so it must not take the number column's type."""
    controller = studio()
    source_id = _import(controller, tmp_path / "a.csv", "id,tx,n\n1,q,2\n2,2,3\n")

    shown = _edit(controller, [
        {"op": "demote_headers"}, {"op": "promote_headers"}, *_custom("whole_number"), UNPIVOTS["selected"],
    ])

    assert shown["c"] == ["q", "2", "2", "3"]
    assert _model(controller, source_id)["c"] == ["q", "2", "2", "3"]


@pytest.mark.parametrize("reshape", ["transpose_table", "promote_headers"])
def test_unpivot_other_of_number_columns_after_a_reshape_stays_a_number(reshape) -> None:
    """Every unpivoted column is typed Whole Number after the headers changed: the value column is one too."""
    names = ["Column1", "Column2"] if reshape == "transpose_table" else ["x", "y"]
    steps = [
        {"op": reshape},
        {"op": "transform_column_types", "columns": [[name, "whole_number"] for name in names]},
        {"op": "unpivot_other_columns", "columns": [names[0]], "attribute_name": "a", "value_name": "c"},
    ]

    assert column_types_after_steps(["x", "y"], steps)["c"] == "whole_number"


def test_transposed_then_unpivot_selected_keeps_the_text(tmp_path: Path, studio) -> None:
    controller = studio()
    source_id = _import(controller, tmp_path / "a.csv", "tx,n\nq,2\n2,3\n")

    shown = _edit(controller, [
        {"op": "transpose_table"},
        {"op": "add_custom_column", "name": "w", "expression": "[Column2]", "output_type": "whole_number"},
        {"op": "unpivot_columns", "columns": ["Column1", "w"], "attribute_name": "a", "value_name": "c"},
    ])

    assert shown["c"] == ["q", "2", "2", "3"]
    assert _model(controller, source_id)["c"] == ["q", "2", "2", "3"]
