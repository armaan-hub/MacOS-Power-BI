"""UX11.5: the NaN cell of Square Root (OI-051) and Duration on a large table (OI-102)."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest
from PySide6.QtWidgets import QApplication, QMessageBox

from analytics_studio import file_import
from analytics_studio.controller import StudioController
from analytics_studio.transformations import TransformationError, apply_transformations

SQRT = {"op": "transform_column_function", "column": "N", "function": "number_sqrt", "args": []}


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication(["ux11 types"])


def make(tmp_path: Path, name: str) -> StudioController:
    controller = StudioController()
    controller._effective_app_data_dir = lambda: str(tmp_path / name)  # type: ignore[method-assign]
    return controller


def test_nan_cell_is_kept_by_save_and_reopen_and_no_number_is_shown(app, tmp_path: Path):
    path = tmp_path / "t.csv"
    path.write_text("K,N\na,4\nb,-1\nc,16\nd,\ne,0\n")
    controller = make(tmp_path, "one")
    with patch.object(QMessageBox, "critical", lambda *args: None):
        assert controller._commit_import(path, file_import.parse_file(path))
    controller.setActivePage(0)
    source = controller._project["data_sources"][0]
    raw = controller._raw_candidate_for_edit(source)
    steps = [{"op": "convert_type", "column": "N", "type": "decimal_number"}, SQRT]
    result = apply_transformations(
        raw, steps, initial_types=controller._source_initial_column_types(source, controller._project, raw))
    assert controller._commit_transform_steps(source["id"], steps, result, previewed_source=raw)

    def check(current: StudioController) -> None:
        assert [None if r["N"] is None else str(r["N"]) for r in current._rows] == ["2", "NaN", "4", None, "0"]
        assert current.visualSeries("col") == []
        assert "holds NaN" in current.visualCardData("card")["error"]
        assert current.visualTableData("tab")["rows"] == []
        card = current.visualCardData("card")
        assert card["kind"] == "message" and "holds NaN" in card["message"]
        assert "holds NaN" in current.visualErrorMessage("col")

    for vtype, title, wells in (("card", "card", [("Fields", "N")]), ("column", "col", [("X-axis", "K"), ("Y-axis", "N")]),
                                ("table", "tab", [("Fields", "K"), ("Fields", "N")])):
        controller.add_visual(vtype, title, 20, 20, 300, 200)
        for well, field in wells:
            controller.selectVisual(title)
            controller.add_field_to_well(well, field)
    check(controller)
    for target in ("whole_number", "text"):
        with pytest.raises(TransformationError, match="NaN .* is not measured"):
            apply_transformations(raw, steps + [{"op": "convert_type", "column": "N", "type": target}],
                                  initial_types=controller._source_initial_column_types(source, controller._project, raw))
    saved = tmp_path / "nan.npa"
    assert controller._save_to(saved), controller.statusMessage
    again = make(tmp_path, "two")
    assert again.open_project_path(saved), again.statusMessage
    check(again)


def test_data_view_type_list_offers_duration_and_loads_days(app, tmp_path: Path):
    path = tmp_path / "w.csv"
    path.write_text("K,Wait\na,1.06:00:00\nb,0.12:00:00\n")
    controller = make(tmp_path, "wait")
    with patch.object(QMessageBox, "critical", lambda *args: None):
        assert controller._commit_import(path, file_import.parse_file(path))
    qml = (Path(__file__).resolve().parents[1] / "analytics_studio" / "qml" / "DataView.qml").read_text()
    assert '{ label: "Duration", value: "duration" }' in qml
    assert controller.setColumnType("Wait", "duration"), controller.statusMessage
    assert [float(row["Wait"]) for row in controller._rows] == [1.25, 0.5]


def test_a_measure_that_calls_a_nan_measure_says_the_sentence_on_every_visual(app, tmp_path: Path):
    path = tmp_path / "m.csv"
    path.write_text("K,N\na,4\nb,-1\nc,16\n")
    controller = make(tmp_path, "nested")
    with patch.object(QMessageBox, "critical", lambda *args: None):
        assert controller._commit_import(path, file_import.parse_file(path))
    controller.setActivePage(0)
    for name, expression in (("M1", "SUM(m[N])"), ("M2", "[M1] + 1"), ("M3", "[M2] * 2")):
        assert controller.create_measure(name, expression), controller.statusMessage
    source = controller._project["data_sources"][0]
    raw = controller._raw_candidate_for_edit(source)
    steps = [{"op": "convert_type", "column": "N", "type": "decimal_number"}, SQRT]
    result = apply_transformations(
        raw, steps, initial_types=controller._source_initial_column_types(source, controller._project, raw))
    assert controller._commit_transform_steps(source["id"], steps, result, previewed_source=raw)

    measure = "__dax_measure__:M3"
    for vtype, title, wells in (("card", "card", [("Fields", measure)]),
                                ("column", "col", [("X-axis", "K"), ("Y-axis", measure)]),
                                ("matrix", "mat", [("Rows", "K"), ("Values", measure)]),
                                ("table", "tab", [("Fields", "K"), ("Fields", measure)])):
        controller.add_visual(vtype, title, 20, 20, 300, 200)
        for well, field in wells:
            controller.selectVisual(title)
            controller.add_field_to_well(well, field)

    sentence = "column N holds NaN (Square Root of a negative number)"
    assert sentence in controller.visualCardData("card")["message"]
    assert controller.visualSeries("col") == []
    assert sentence in controller.visualErrorMessage("col")
    for data in (controller.visualMatrixData("mat"), controller.visualTableData("tab")):
        assert sentence in data["message"] and data["rows"] == []
