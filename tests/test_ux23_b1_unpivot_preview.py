"""UX23.B1 OI-518: the Power Query preview holds the same cells as the model after several columns go into one.

Expected values are plain Python on the synthetic rows id = 1, 2; tx = "q", "2"; n = one value per row. The custom
column w = [n] has a type of its own; the text column tx keeps the text "q"."""

from __future__ import annotations

import os
import json
from pathlib import Path
from unittest.mock import patch

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QDialog

from analytics_studio.controller import StudioController
from analytics_studio.file_import import parse_file
from analytics_studio.local_table_dialogs import AppendQueriesDialog, TransformDataDialog
from analytics_studio.transformations import apply_transformations, cell_to_text, column_types_after_steps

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
def test_unpivot_other_of_number_columns_after_a_reshape_stays_a_number(reshape, tmp_path: Path) -> None:
    """Every unpivoted column is typed Whole Number after the headers changed: the value column is one too, for the
    replay and for a caller that gives the type function the names the replay read."""
    path = tmp_path / "a.csv"
    path.write_text("x,y,z\n1,2,3\n4,5,6\n", encoding="utf-8")
    candidate = parse_file(path)
    names = ["Column1", "Column2"] if reshape == "transpose_table" else ["1", "2", "3"]
    steps = [
        {"op": reshape},
        {"op": "transform_column_types", "columns": [[name, "whole_number"] for name in names]},
        {"op": "unpivot_other_columns", "columns": [names[0]], "attribute_name": "a", "value_name": "c"},
    ]

    replayed = apply_transformations(candidate, steps)
    values = [row["c"] for row in replayed.rows]

    assert values == ([4, 5, 6] if reshape == "transpose_table" else [5, 6])
    assert all(type(value) is int for value in values)
    types = column_types_after_steps(candidate.headers, steps, unpivot_sources=replayed.unpivot_sources)
    assert types["c"] == "whole_number"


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


UNPIVOT_OTHER = {"op": "unpivot_other_columns", "columns": ["Column1"], "attribute_name": "a", "value_name": "c"}


@pytest.mark.parametrize("kind", ["date", "whole_number"])
def test_transposed_then_unpivot_other_keeps_the_text(kind, tmp_path: Path, studio) -> None:
    """Transpose hides the column count from the type function: the unlisted text column must still count."""
    first, second = {"date": ("2026-03-05", "2026-04-09"), "whole_number": ("5", "9")}[kind]
    expected = ["apple", first, "42", second]
    controller = studio()
    source_id = _import(controller, tmp_path / "a.csv", f"x,y\n10,11\napple,42\n{first},{second}\n")

    shown = _edit(controller, [
        {"op": "transpose_table"},
        {"op": "transform_column_types", "columns": [["Column3", kind]]},
        UNPIVOT_OTHER,
    ])

    assert shown["c"] == expected
    assert _model(controller, source_id)["c"] == expected
    assert _reopened_grid(controller)["c"] == expected


def test_split_by_each_delimiter_then_unpivot_other_keeps_the_text(tmp_path: Path, studio) -> None:
    controller = studio()
    source_id = _import(controller, tmp_path / "a.csv", "id,t\n1,apple;5\n2,pear;9\n")

    shown = _edit(controller, [
        {"op": "split_column_by_each_delimiter", "column": "t", "delimiter": ";"},
        {"op": "transform_column_types", "columns": [["t.2", "whole_number"]]},
        {"op": "unpivot_other_columns", "columns": ["id"], "attribute_name": "a", "value_name": "c"},
    ])

    assert shown["c"] == ["apple", "5", "pear", "9"]
    assert _model(controller, source_id)["c"] == ["apple", "5", "pear", "9"]


@pytest.mark.parametrize("kind, shown", [("whole_number", "61"), ("decimal_number", "62")])
def test_fix37_project_filtered_on_the_value_column_keeps_its_type(kind, shown, tmp_path: Path, studio) -> None:
    """Saved by fix37: Transpose of x,y over three rows, all typed, Unpivot Other keeping Column1, card v, v > 25.
    The values over 25 are 30 and 31 (decimal: 30.5 and 31.5), so the card shows 61 (62)."""
    rows = {"whole_number": "x,y\n10,11\n20,21\n30,31\n", "decimal_number": "x,y\n10.5,11.5\n20.5,21.5\n30.5,31.5\n"}
    data = tmp_path / "n.csv"
    data.write_text(rows[kind], encoding="utf-8")
    document = json.loads((Path(__file__).parent / "fixtures" / f"ux23_b1_fix37_{kind}.npa").read_text(encoding="utf-8"))
    document["data_sources"][0]["path"] = str(data)
    path = tmp_path / "p.npa"
    path.write_text(json.dumps(document), encoding="utf-8")
    controller = studio()
    assert controller.open_project_path(path), controller.statusMessage
    source_id = controller.activeTableId

    def check() -> None:
        assert controller._model_table_for_source(controller._project, source_id)["column_types"]["v"] == kind
        assert controller.visualCardData("f1")["value"] == shown

    check()

    def accept(dialog):
        dialog._accept_candidate()
        return QDialog.DialogCode.Accepted

    with patch.object(TransformDataDialog, "exec", new=accept):
        assert controller.transform_data_dialog(), controller.statusMessage
    check()
    assert controller.addVisualFilterRule("f1", source_id, "v", "greater_than", "25", "", "", "and")
