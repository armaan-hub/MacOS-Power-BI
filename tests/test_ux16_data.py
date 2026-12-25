"""UX16.3: the data-side rows of the UX16.1 hunt (OI-305 .. OI-309).

Expected values come from briefs/UX16_pbi_answers.md (Power BI answer check, UX16.1 rows 1-8) and from plain Python on
synthetic rows of the same shape as the hunt file; never from the app under test.
"""

from __future__ import annotations

from datetime import date
import json
from pathlib import Path

import pytest

from analytics_studio.file_import import ImportCandidate
from analytics_studio.power_query_m import parse_m_query_script
from analytics_studio.power_query_values import is_cell_error
from analytics_studio.transformations import apply_transformations


def _change_type_date(values: list):
    script = 'let Source = #"S", T = Table.TransformColumnTypes(Source,{{"a", type date}}) in T'
    _, steps = parse_m_query_script(script, "S", initial_column_types={"a": "text"})
    result = apply_transformations(
        ImportCandidate(kind="csv", headers=["a"], rows=[{"a": v} for v in values], options={}, notices=[]),
        steps,
        initial_types={"a": "text"},
    )
    return [row["a"] for row in result.rows]


# OI-305: Power BI answers, UX16_pbi_answers.md rows 1-4 (en-US default culture; guess for the guest model).
def test_oi305_text_dates_power_bi_converts():
    got = _change_type_date(["10/02/2026", "Jan 5 2026", "Dec 5 2026", "1/2/2024", "Mar 15 2026", "2026-03-04"])
    assert got == [
        date(2026, 10, 2), date(2026, 1, 5), date(2026, 12, 5), date(2024, 1, 2), date(2026, 3, 15), date(2026, 3, 4),
    ]


def test_oi305_day_over_twelve_stays_an_error():
    got = _change_type_date(["28/01/2026"])
    assert is_cell_error(got[0])


# Saved Power BI answers: tests/pq_convert_answers.json, key (target, text).
# No saved key, and no converting key of the same shape: the test below keeps "stays an error".
# "2026/10/02", "10-02-2026", "10.02.2026", "10/02/26" have no key either, but the same shapes convert
# (("date", "2026/01/05"), "05-01-2026", "05.01.2026", "05/01/26"), so no error is asserted for them.
@pytest.mark.parametrize("text", [
    "13/13/2026", "02/30/2026", "Foo 5 2026", "Jan 32 2026", "10/02/2026 10:00",
])
def test_oi305_shapes_without_a_saved_value_stay_errors(text):
    assert is_cell_error(_change_type_date([text])[0])


def _saved_date(text):
    entries = json.loads((Path(__file__).with_name("pq_convert_answers.json")).read_text(encoding="utf-8"))
    (entry,) = [e for e in entries if (e["target"], e["text"]) == ("date", text)]
    assert entry["power_bi"] == "value"
    return date.fromisoformat(entry["value"])


# Power BI converts these (saved key ("date", text)); the app reads them since UX18.1 (OI-322).
@pytest.mark.parametrize("text", [
    "2026/01/05", "05-01-2026", "05.01.2026", "05/01/26", "5 Jan 2026",
])
def test_oi305_more_shapes_power_bi_converts(text):
    assert _change_type_date([text]) == [_saved_date(text)]


# NEEDS-PBI-CHECK: does a date text without a year take the current year, or a fixed one?
@pytest.mark.xfail(strict=True, reason="a date text without a year is not read until Power BI's year rule is measured")
@pytest.mark.parametrize("text", ["Jan 5"])
def test_oi305_date_without_a_year(text):
    assert _change_type_date([text]) == [_saved_date(text)]


def test_oi305_blank_and_real_dates_unchanged():
    got = _change_type_date(["", None, date(2026, 5, 1)])
    assert got[0] is None and got[1] is None and got[2] == date(2026, 5, 1)


# OI-306: Trim after Remove top rows / Use first row as headers shows its M (Power BI answers rows 5-6: Text.Trim on text and
# on an any column is valid M).
def _rows_after(steps, headers, rows):
    result = apply_transformations(
        ImportCandidate(kind="csv", headers=headers, rows=rows, options={}, notices=[]), steps,
        initial_types={h: "text" for h in headers},
    )
    return result.headers, [dict(r) for r in result.rows]


@pytest.mark.parametrize("reshape", [
    [{"op": "remove_top_rows", "count": 1}, {"op": "promote_headers"}],
    [{"op": "demote_headers"}],
    [{"op": "remove_top_rows", "count": 1}, {"op": "promote_headers"}, {"op": "demote_headers"}, {"op": "promote_headers"}],
])
def test_oi306_trim_after_reshaping_has_m_and_reads_back(reshape):
    from analytics_studio.power_query_m import steps_to_m_script

    headers = ["c1", "c2"]
    rows = [{"c1": "Title", "c2": "x"}, {"c1": "Region", "c2": "Item"}, {"c1": " East ", "c2": "a "}, {"c1": "West", "c2": " b"}]
    pre = _rows_after(reshape, headers, rows)
    col = pre[0][0]
    steps = list(reshape) + [{"op": "trim_text", "column": col}]
    m = steps_to_m_script(steps, "Sales", initial_column_types={h: "text" for h in headers})
    assert "Text.Trim" in m
    _, parsed = parse_m_query_script(m, "Sales", initial_column_types={h: "text" for h in headers})
    assert [s["op"] for s in parsed] == [s["op"] for s in steps]
    want = _rows_after(steps, headers, rows)
    got = _rows_after(parsed, headers, rows)
    assert got == want
    # plain Python on the same rows: the column holds no leading / trailing blanks
    assert all(r[col] == r[col].strip() for r in want[1] if isinstance(r[col], str))


# OI-307: Manage relationships Add refuses a non-unique one-side column with the app's own text (controller.py _require_unique...)
def _model_with_three_csv(tmp_path):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication

    from analytics_studio.controller import StudioController
    from analytics_studio.file_import import parse_file

    app = QApplication.instance() or QApplication(["ux16 data"])
    controller = StudioController(app, QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    ids = {}
    files = {
        "Products": "Product,Group\nA,x\nB,y\nC,x\n",
        "Targets": "Region,Target\n" + "".join(f"{r},{i}\n" for r in ("East", "West") for i in range(3)),
        "Sales": "Product,Region,Amount\nA,East,1\nB,West,2\nC,East,3\n",
    }
    for name, text in files.items():
        path = tmp_path / f"{name}.csv"
        path.write_text(text, encoding="utf-8")
        assert controller._commit_import(path, parse_file(path))
        ids[name] = str(controller.activeTableId)
    return controller, ids


def _fill_form(dialog, from_id, from_col, to_id, to_col, cardinality="many_to_one"):
    dialog.from_table.setCurrentIndex(dialog.from_table.findData(from_id))
    dialog.from_column.setCurrentIndex(dialog.from_column.findData(from_col))
    dialog.to_table.setCurrentIndex(dialog.to_table.findData(to_id))
    dialog.to_column.setCurrentIndex(dialog.to_column.findData(to_col))
    dialog.cardinality.setCurrentIndex(dialog.cardinality.findData(cardinality))


def test_oi307_add_refuses_non_unique_one_side_and_valid_one_still_saves(tmp_path):
    from unittest.mock import patch

    from PySide6.QtWidgets import QDialog, QMessageBox

    from analytics_studio.relationship_dialog import RelationshipDialog

    controller, ids = _model_with_three_csv(tmp_path)
    dialog = RelationshipDialog(
        controller._table_catalog, controller._project["model"].get("relationships", []),
        lambda items: controller._validate_relationship_candidate(items),
    )
    shown = []
    with patch.object(QMessageBox, "warning", side_effect=lambda *a, **k: shown.append(a[2])):
        _fill_form(dialog, ids["Sales"], "Region", ids["Targets"], "Region")  # Targets[Region]: East x3, West x3
        dialog._apply_form()
        assert dialog._relationships == []
        assert shown and "Targets[Region] must contain unique values, including blanks" in shown[-1]
        assert "Targets[Region]" in dialog.status_label.text() or "unique" in dialog.status_label.text()
        _fill_form(dialog, ids["Sales"], "Product", ids["Products"], "Product")
        dialog._apply_form()
    assert len(dialog._relationships) == 1
    with patch.object(dialog, "exec", side_effect=lambda: (dialog._save(), dialog.result())[1]), \
            patch("analytics_studio.controller.RelationshipDialog", return_value=dialog):
        assert controller.manage_relationships(), controller.statusMessage
    saved = controller._project["model"]["relationships"]
    assert len(saved) == 1 and saved[0]["from_column"] == "Product" and saved[0]["to_column"] == "Product"


# OI-308: a refresh after a source column was renamed names the column (Power BI answers row 7).
PBI_MISSING = "The column 'Product' of the table wasn't found."


def test_oi308_changed_type_step_names_the_missing_column():
    from analytics_studio.transformations import TransformationError

    steps = [{"op": "transform_column_types", "columns": [["Product", "text"]]}]
    cand = ImportCandidate(kind="csv", headers=["Item"], rows=[{"Item": "x"}], options={}, notices=[])
    with pytest.raises(TransformationError) as info:
        apply_transformations(cand, steps, initial_types={"Item": "text"})
    assert str(info.value) == PBI_MISSING


def _write_book(path, product_header):
    import openpyxl

    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "Sales"
    sheet.append(["Sales report"])
    sheet.append([product_header, "Region", "Amount"])
    for i in range(4):
        sheet.append([f"P{i % 2}", "East" if i < 2 else "West", i + 1])
    other = book.create_sheet("Products")
    other.append(["Product", "Group"])
    other.append(["P0", "x"])
    other.append(["P1", "y"])
    book.save(path)


@pytest.mark.parametrize("with_type_step", [True, False])
def test_oi308_refresh_after_rename_says_the_pbi_text_and_keeps_old_data(tmp_path, with_type_step):
    from unittest.mock import patch

    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication, QMessageBox

    from analytics_studio.controller import StudioController
    from analytics_studio.file_import import parse_file

    app = QApplication.instance() or QApplication(["ux16 data"])
    path = tmp_path / "source.xlsx"
    _write_book(path, "Product")
    controller = StudioController(app, QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat))
    for sheet in ("Sales", "Products"):
        raw = parse_file(path, options={"sheet_name": sheet, "raw_rows": True, "header_row": None})
        assert controller._commit_import(path, controller._stage_transform_import(path, raw)[0])
    by_sheet = {s["parser_options"]["sheet_name"]: s for s in controller._project["data_sources"]}
    steps = [{"op": "remove_top_rows", "count": 1}, {"op": "promote_headers"}]
    if with_type_step:
        steps.append({"op": "transform_column_types", "columns": [["Product", "text"], ["Region", "text"], ["Amount", "whole_number"]]})
    by_sheet["Sales"]["transform_steps"] = steps
    by_sheet["Products"]["transform_steps"] = [{"op": "promote_headers"}]
    sales_id, products_id = str(by_sheet["Sales"]["id"]), str(by_sheet["Products"]["id"])
    controller._refresh_sources([sales_id, products_id], refresh_all=True)
    assert controller._loaded_candidates[sales_id].headers == ["Product", "Region", "Amount"]
    rel = {
        "relationship_version": 1, "id": "r1", "from": "x", "to": "y", "from_table_id": sales_id, "from_column": "Product",
        "to_table_id": products_id, "to_column": "Product", "cardinality": "many_to_one",
        "cross_filter_direction": "single", "is_active": True,
    }
    controller._project["model"]["relationships"] = controller._validate_relationship_candidate([rel])
    before = [dict(r) for r in controller._loaded_candidates[sales_id].rows]
    _write_book(path, "Item")
    shown = []
    with patch.object(QMessageBox, "critical", side_effect=lambda *a, **k: shown.append(a[2])):
        controller._refresh_sources([sales_id, products_id], refresh_all=True)
    assert shown and PBI_MISSING in shown[-1], shown
    assert controller._loaded_candidates[sales_id].headers == ["Product", "Region", "Amount"]
    assert [dict(r) for r in controller._loaded_candidates[sales_id].rows] == before


# OI-309: the Navigator box text says what Transform does. With the box ticked the editor starts from the raw rows
# (Column1, Column2, ...) and the first two steps are Promoted Headers and Changed Type (UX2.3, UX16_1_findings F-pq-5:
# Power BI's Navigator Transform also promotes headers, so the text was the defect). Unticked is not touched.
def test_oi309_navigator_box_text_matches_the_steps_transform_starts_with(tmp_path):
    import time

    from PySide6.QtWidgets import QApplication

    from analytics_studio.controller import StudioController
    from analytics_studio.file_import import parse_file
    from analytics_studio.import_preview_dialog import FileImportPreviewDialog
    from PySide6.QtCore import QSettings

    path = tmp_path / "source.xlsx"
    _write_book(path, "Product")
    app = QApplication.instance() or QApplication(["ux16 data"])
    dialog = FileImportPreviewDialog(path, replacing=False, initial_options={"sheet_name": "Sales", "header_row": None})
    deadline = time.monotonic() + 5
    while not dialog.import_button.isEnabled() and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.005)
    assert dialog.transform_raw_rows_checkbox.isChecked()
    controller = StudioController(app, QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat))
    raw = parse_file(path, options={"sheet_name": "Sales", "raw_rows": True, "header_row": None})
    steps = controller._stage_transform_import(path, raw)[1]["transform_steps"]
    assert [s["op"] for s in steps] == ["promote_headers", "transform_column_types"]
    texts = (dialog.transform_raw_rows_checkbox.text() + " " + dialog.transform_start_note.text())
    assert "no headers" not in texts and "without promoting headers" not in texts
    assert "Promoted Headers" in texts and "Changed Type" in texts


# UX16.3 round 2: a project written by the fix37 code (tests/fixtures/ux163_dates_project.npa + ux163_dates.csv), one
# Change type to Date step and nothing after it. The values fix37 loaded were read from that run: rows 1-2 are dates,
# rows 3-8 are error cells (blank once loaded), row 9 is empty. The new dates are plain month/day/year and "Mon d yyyy"
# readings of the source text (Power BI's reading, keys ("date", "01/13/2026") and ("date", "Jan 5 2026")).
def test_oi305_old_project_opens_with_the_same_values_except_old_errors(tmp_path):
    import shutil

    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication

    from analytics_studio.controller import StudioController

    fixtures = Path(__file__).with_name("fixtures")
    for name in ("ux163_dates_project.npa", "ux163_dates.csv"):
        shutil.copy(fixtures / name, tmp_path / name)
    app = QApplication.instance() or QApplication(["ux16 data"])
    controller = StudioController(app, QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat))
    assert controller.open_project_path(tmp_path / "ux163_dates_project.npa"), controller.statusMessage

    (candidate,) = controller._loaded_candidates.values()
    assert candidate.headers == ["Id", "When"]
    got = {row["Id"]: row["When"] for row in candidate.rows}
    fix37 = {str(i): None for i in range(1, 10)}
    fix37.update({"1": date(2026, 3, 4), "2": date(2026, 12, 31)})
    assert len(candidate.rows) == len(fix37)
    changed = {
        "3": date(2026, 10, 2), "4": date(2024, 1, 2), "5": date(2026, 1, 28),  # 10/02/2026, 1/2/2024, 01/28/2026
        "7": date(2026, 1, 5), "8": date(2026, 12, 15),  # Jan 5 2026, Dec 15 2026
    }
    assert got == {**fix37, **changed}  # row 6 (28/01/2026) stays blank, row 9 stays empty
