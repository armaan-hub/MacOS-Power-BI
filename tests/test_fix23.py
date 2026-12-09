"""FIX23: every cell error loads as blank in the model (any reason), and a file query with error cells is not refused.

Power BI answers (measured 2026-12-09 on the guest, table loaded into the unsaved model and read back):
E1 raw Excel sheet with #DIV/0! #VALUE! #N/A #NUM! cells: 10 rows, the error cells blank.
E2 AddColumn with error "boom", a conversion error, a missing field and a custom Reason: 3 rows, errors blank.
E3 sheet with an error date and a footer: 5 rows; the error date blank, the text "x" in a number column blank.
Workbooks are built with openpyxl in a temporary folder; no answer file is read at run time.
"""
from __future__ import annotations

import datetime
from decimal import Decimal

import pytest

openpyxl = pytest.importorskip("openpyxl")

from analytics_studio.controller import _model_candidate_with_format_errors_as_blank  # noqa: E402
from analytics_studio.m_query_source import evaluate_m_query  # noqa: E402
from analytics_studio.transformations import TransformationError  # noqa: E402


def _xlsx(path, sheets):
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for name, rows in sheets:
        ws = wb.create_sheet(name)
        for row in rows:
            ws.append(list(row))
    wb.save(path)
    return path


def _read(script: str, path):
    return evaluate_m_query(script, "src", "Q", files={str(path): path.read_bytes()})


def _rows_as_lists(candidate):
    return [[row[h] for h in candidate.headers] for row in _model_candidate_with_format_errors_as_blank(candidate).rows]


ERRS_ROWS = [
    ["Id", "Amount", "Name"],
    [1, 10, "n0"], [2, "#DIV/0!", "n1"], [3, 30, "n2"], [4, "#VALUE!", "#N/A"], [5, 50, "n4"],
    [6, 60, "n5"], [7, "#NUM!", "n6"], [8, 80, "n7"], [9, "#DIV/0!", "n8"], [10, 100, "n9"],
]


def _errs_script(path) -> str:
    return (f'let Source = Excel.Workbook(File.Contents("{path}"), null, true), '
            f'S = Source{{[Item="Errs",Kind="Sheet"]}}[Data], '
            f'P = Table.PromoteHeaders(S, [PromoteAllScalars=true]) in P')


def test_e1_raw_sheet_with_excel_errors_loads_10_rows_with_blank_errors(tmp_path):
    path = _xlsx(tmp_path / "errs.xlsx", [("Errs", ERRS_ROWS)])
    candidate = _read(_errs_script(path), path)
    assert candidate.headers == ["Id", "Amount", "Name"]
    assert len(candidate.rows) == 10
    model = _rows_as_lists(candidate)
    assert [r[1] for r in model] == [Decimal("10"), None, Decimal("30"), None, Decimal("50"),
                                     Decimal("60"), None, Decimal("80"), None, Decimal("100")]
    assert model[3][2] is None  # the #N/A name in row 4
    assert [r[0] for r in model] == [Decimal(str(i)) for i in range(1, 11)]


def test_e1_model_amount_counts_the_six_numbers_and_sums_to_330(tmp_path):
    path = _xlsx(tmp_path / "errs.xlsx", [("Errs", ERRS_ROWS)])
    model = _rows_as_lists(_read(_errs_script(path), path))
    amounts = [r[1] for r in model]
    assert sum(1 for a in amounts if a is not None) == 6  # COUNT of the model column
    assert sum(a for a in amounts if a is not None) == Decimal("330")  # SUM over the numbers


def test_e2_literal_table_error_reasons_all_load_blank():
    script = (
        'let S = #table(type table [a = number], {{1},{2},{3}}), '
        'T = Table.AddColumn(S, "e", each if [a]=2 then error "boom" else "ok", type text), '
        'U = Table.AddColumn(T, "f", each if [a]=3 then Number.FromText("zz") else 1, type number), '
        'V = Table.AddColumn(U, "g", each if [a]=1 then [Missing] else "m", type text), '
        'W = Table.AddColumn(V, "h", each if [a]=2 then error [Reason="MyReason", Message="my msg", Detail=null] '
        'else "d", type text) in W'
    )
    candidate = evaluate_m_query(script, "src", "Q", files={})
    assert _rows_as_lists(candidate) == [
        [Decimal("1"), "ok", Decimal("1"), None, "d"],
        [Decimal("2"), None, Decimal("1"), "m", None],
        [Decimal("3"), "ok", None, "m", "d"],
    ]


def test_e3_footer_and_error_date_load_blank(tmp_path):
    day = datetime.datetime
    path = _xlsx(tmp_path / "s.xlsx", [("S", [
        ["Date", "Amount"],
        [day(2026, 1, 5), 10], [day(2026, 1, 6), 20], [day(2026, 1, 7), 30],
        ["Total", 60],
        ["#N/A", "x"],
    ])])
    script = (f'let Source = Excel.Workbook(File.Contents("{path}"), null, true), '
              f'S = Source{{[Item="S",Kind="Sheet"]}}[Data], '
              f'P = Table.PromoteHeaders(S, [PromoteAllScalars=true]), '
              f'T = Table.TransformColumnTypes(P, {{{{"Date", type date}}, {{"Amount", type number}}}}) in T')
    candidate = _read(script, path)
    assert len(candidate.rows) == 5
    assert _rows_as_lists(candidate) == [
        [datetime.date(2026, 1, 5), Decimal("10")],
        [datetime.date(2026, 1, 6), Decimal("20")],
        [datetime.date(2026, 1, 7), Decimal("30")],
        [None, Decimal("60")],
        [None, None],
    ]


def test_file_query_without_error_cells_is_unchanged(tmp_path):
    path = _xlsx(tmp_path / "ok.xlsx", [("Sheet1", [["Name", "Amount"], ["a", 1], ["b", 2]])])
    script = (f'let S = Excel.Workbook(File.Contents("{path}"), null, false)'
              f'{{[Item="Sheet1",Kind="Sheet"]}}[Data], P = Table.PromoteHeaders(S, [PromoteAllScalars=true]) in P')
    candidate = _read(script, path)
    assert candidate.headers == ["Name", "Amount"]
    assert candidate.rows == [{"Name": "a", "Amount": Decimal("1")}, {"Name": "b", "Amount": Decimal("2")}]


def test_script_that_removes_errors_still_returns_the_cleaned_table(tmp_path):
    path = _xlsx(tmp_path / "errs.xlsx", [("Errs", ERRS_ROWS)])
    base = _errs_script(path)[:-len(" in P")]
    removed = _read(base + ", R = Table.RemoveRowsWithErrors(P, {\"Amount\"}) in R", path)
    assert len(removed.rows) == 6
    replaced = _read(base + ", R = Table.ReplaceErrorValues(P, {{\"Amount\", -1}}) in R", path)
    assert [row["Amount"] for row in replaced.rows][1] == -1


def test_a_file_error_now_gives_a_candidate_instead_of_a_refusal(tmp_path):
    path = _xlsx(tmp_path / "errs.xlsx", [("Errs", ERRS_ROWS)])
    try:
        _read(_errs_script(path), path)
    except TransformationError as exc:  # pragma: no cover - the refusal is gone
        pytest.fail(f"file query with error cells was refused: {exc}")


# ---- the app path: the model store (controller._loaded_candidates) and the project round trip ----------------

from unittest.mock import patch  # noqa: E402
from pathlib import Path  # noqa: E402
import tempfile  # noqa: E402

from PySide6.QtCore import QSettings  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from analytics_studio.controller import StudioController  # noqa: E402


@pytest.fixture
def app_env():
    app = QApplication.instance() or QApplication(["Analytics Studio tests"])
    tmp = tempfile.TemporaryDirectory()
    root = Path(tmp.name)
    patches = [patch(t) for t in ("analytics_studio.controller.QMessageBox", "analytics_studio.power_query_m.QMessageBox")]
    for p in patches:
        p.start()
    yield app, root
    for p in patches:
        p.stop()
    tmp.cleanup()


def _controller(app, root, name="settings.ini"):
    return StudioController(app, QSettings(str(root / name), QSettings.Format.IniFormat))


def test_app_create_apply_model_rows_are_blank_for_errors(app_env, tmp_path):
    app, root = app_env
    path = _xlsx(root / "errs.xlsx", [("Errs", ERRS_ROWS)])
    script = _errs_script(path)
    controller = _controller(app, root)
    assert controller.create_query_from_script("Query1", script, files={str(path): str(path)})
    source_id = str(controller.activeTableId)
    model = controller._loaded_candidates[source_id]
    assert len(model.rows) == 10
    assert sum(1 for row in model.rows if row["Amount"] is not None) == 6
    assert model.rows[1]["Amount"] is None and model.rows[3]["Name"] is None


def test_app_save_reopen_keeps_model_blanks(app_env, tmp_path):
    app, root = app_env
    path = _xlsx(root / "errs.xlsx", [("Errs", ERRS_ROWS)])
    controller = _controller(app, root)
    assert controller.create_query_from_script("Query1", _errs_script(path), files={str(path): str(path)})
    source_id = str(controller.activeTableId)
    project_path = root / "errs.aproj"
    assert controller._save_to(project_path)
    reopened = _controller(app, root, "reopen.ini")
    assert reopened.open_project_path(project_path)
    rows = reopened._loaded_candidates[source_id].rows
    assert len(rows) == 10
    assert rows[1]["Amount"] is None and rows[3]["Name"] is None
    assert sum(1 for row in rows if row["Amount"] is not None) == 6


def test_app_refresh_keeps_model_blanks(app_env, tmp_path):
    app, root = app_env
    path = _xlsx(root / "errs.xlsx", [("Errs", ERRS_ROWS)])
    controller = _controller(app, root)
    assert controller.create_query_from_script("Query1", _errs_script(path), files={str(path): str(path)})
    source_id = str(controller.activeTableId)
    _xlsx(path, [("Errs", ERRS_ROWS)])
    controller.refresh_all_sources()
    rows = controller._loaded_candidates[source_id].rows
    assert len(rows) == 10 and rows[1]["Amount"] is None


# ---- review fixes: reference queries read the raw output; Data view and export show blanks; real measures -------

def _typed_errs_script(path) -> str:
    return _errs_script(path)[:-len(" in P")] + (
        ', P2 = Table.TransformColumnTypes(P, {{"Id", Int64.Type}, {"Amount", type number}, {"Name", type text}}) in P2'
    )


def _amounts(rows):
    return [row["Amount"] for row in rows]


def _create_errs_chain(controller, path):
    """Q1 (typed E1 file query) and the three reference queries; returns their table ids."""
    assert controller.create_query_from_script("Q1", _typed_errs_script(path), files={str(path): str(path)})
    ids = {"Q1": str(controller.activeTableId)}
    for name, body in (
        ("Q2", "R = Table.RemoveRowsWithErrors(Source, {\"Amount\"}) in R"),
        ("Q3", "R = Table.SelectRowsWithErrors(Source, {\"Amount\"}) in R"),
        ("Q4", "R = Table.ReplaceErrorValues(Source, {{\"Amount\", -1}}) in R"),
    ):
        assert controller.create_query_from_script(name, "let Source = Q1, " + body, files={})
        ids[name] = str(controller.activeTableId)
    return ids


def test_reference_queries_see_the_error_cells_not_blanks(app_env, tmp_path):
    app, root = app_env
    path = _xlsx(root / "errs.xlsx", [("Errs", ERRS_ROWS)])
    controller = _controller(app, root)
    ids = _create_errs_chain(controller, path)
    assert len(controller._loaded_candidates[ids["Q2"]].rows) == 6
    assert len(controller._loaded_candidates[ids["Q3"]].rows) == 4
    assert _amounts(controller._loaded_candidates[ids["Q4"]].rows).count(Decimal("-1")) == 4


def test_reference_queries_after_refresh_all_and_save_reopen(app_env, tmp_path):
    app, root = app_env
    path = _xlsx(root / "errs.xlsx", [("Errs", ERRS_ROWS)])
    controller = _controller(app, root)
    ids = _create_errs_chain(controller, path)
    controller.refresh_all_sources()
    assert len(controller._loaded_candidates[ids["Q2"]].rows) == 6
    assert len(controller._loaded_candidates[ids["Q3"]].rows) == 4
    assert _amounts(controller._loaded_candidates[ids["Q4"]].rows).count(Decimal("-1")) == 4
    project_path = root / "chain.aproj"
    assert controller._save_to(project_path)
    reopened = _controller(app, root, "chain_reopen.ini")
    assert reopened.open_project_path(project_path)
    assert len(reopened._loaded_candidates[ids["Q2"]].rows) == 6
    assert len(reopened._loaded_candidates[ids["Q3"]].rows) == 4
    assert _amounts(reopened._loaded_candidates[ids["Q4"]].rows).count(Decimal("-1")) == 4


def test_literal_table_reference_queries_see_the_error_row(app_env, tmp_path):
    app, root = app_env
    controller = _controller(app, root)
    lit = ('let S = #table(type table [a = number], {{1},{2},{3}}), '
           'T = Table.AddColumn(S, "b", each if [a]=2 then error "x" else [a], type number) in T')
    assert controller.create_query_from_script("Lit", lit, files={})
    assert controller.create_query_from_script("Sel", "let Source = Lit, R = Table.SelectRowsWithErrors(Source, {\"b\"}) in R", files={})
    assert len(controller._loaded_candidates[str(controller.activeTableId)].rows) == 1
    assert controller.create_query_from_script("Rem", "let Source = Lit, R = Table.RemoveRowsWithErrors(Source, {\"b\"}) in R", files={})
    assert [row["b"] for row in controller._loaded_candidates[str(controller.activeTableId)].rows] == [1, 3]
    assert controller.create_query_from_script("Rep", "let Source = Lit, R = Table.ReplaceErrorValues(Source, {{\"b\", -1}}) in R", files={})
    assert [row["b"] for row in controller._loaded_candidates[str(controller.activeTableId)].rows] == [1, -1, 3]


def test_data_view_export_and_preview_for_the_error_query(app_env, tmp_path):
    app, root = app_env
    path = _xlsx(root / "errs.xlsx", [("Errs", ERRS_ROWS)])
    controller = _controller(app, root)
    assert controller.create_query_from_script("Query1", _errs_script(path), files={str(path): str(path)})
    source_id = str(controller.activeTableId)
    # Data view rows are the model rows: the error cells are blank
    assert _amounts(controller._rows)[1] is None and _amounts(controller._rows)[3] is None
    assert controller._rows[3]["Name"] is None
    # CSV export writes the blank cells as empty fields
    out = root / "export.csv"
    assert controller.export_data_path(out)
    lines = out.read_text(encoding="utf-8-sig").splitlines()
    assert lines[2] == "2,,n1"
    assert "Error" not in out.read_text(encoding="utf-8-sig")
    # the Power Query output still holds the error cells (previews and steps)
    raw = controller._query_candidates[source_id]
    assert type(raw.rows[1]["Amount"]).__name__ == "PowerQueryCellError"


def test_dax_measures_on_the_error_query_through_the_app_path(app_env, tmp_path):
    app, root = app_env
    path = _xlsx(root / "errs.xlsx", [("Errs", ERRS_ROWS)])
    controller = _controller(app, root)
    assert controller.create_query_from_script("Q1", _typed_errs_script(path), files={str(path): str(path)})
    source_id = str(controller.activeTableId)
    assert controller._preview_measure_expression("Pv", "SUM(Q1[Amount])") == "330"
    assert controller._preview_measure_expression("Pv", "COUNT(Q1[Amount])") == "6"
    assert controller._preview_measure_expression("Pv", "COUNTROWS(Q1)") == "10"
    table = next(t for t in controller._project["model"]["tables"] if t.get("source_id") == source_id)
    assert table["column_types"]["Amount"] == "decimal_number"  # the model column type after the Amount type step


# ---- re-review: installing the model copy must not replace the raw query output -----------------------------------

def _assert_chain_counts(controller, ids):
    """The reference queries over Q1 see the error rows: SelectRowsWithErrors 4, RemoveRowsWithErrors 6."""
    assert len(controller._loaded_candidates[ids["Q2"]].rows) == 6
    assert len(controller._loaded_candidates[ids["Q3"]].rows) == 4


def _reference_counts(controller, base_name: str, name: str):
    assert controller.create_query_from_script(name, f"let Source = {base_name}, R = Table.SelectRowsWithErrors(Source, {{\"Amount\"}}) in R", files={})
    select = len(controller._loaded_candidates[str(controller.activeTableId)].rows)
    assert controller.create_query_from_script(name + "R", f"let Source = {base_name}, R = Table.RemoveRowsWithErrors(Source, {{\"Amount\"}}) in R", files={})
    remove = len(controller._loaded_candidates[str(controller.activeTableId)].rows)
    return select, remove


def test_select_table_away_and_back_keeps_the_raw_error_rows(app_env, tmp_path):
    app, root = app_env
    path = _xlsx(root / "errs.xlsx", [("Errs", ERRS_ROWS)])
    controller = _controller(app, root)
    assert controller.create_query_from_script("Query1", _typed_errs_script(path), files={str(path): str(path)})
    q1 = str(controller.activeTableId)
    assert controller.create_query_from_script("Query2", "let Source = #table(type table [a = number], {{1}}) in Source", files={})
    assert controller.selectTable(q1)
    assert controller.selectTable(q1)
    assert sum(1 for row in controller._query_candidates[q1].rows if type(row["Amount"]).__name__ == "PowerQueryCellError") == 4
    assert _reference_counts(controller, "Query1", "RefA") == (4, 6)


def test_calculated_column_save_keeps_the_raw_error_rows(app_env, tmp_path):
    app, root = app_env
    path = _xlsx(root / "errs.xlsx", [("Errs", ERRS_ROWS)])
    controller = _controller(app, root)
    assert controller.create_query_from_script("Query1", _typed_errs_script(path), files={str(path): str(path)})
    q1 = str(controller.activeTableId)
    assert controller.save_calculated_column("Dbl", "[Amount]*2") == ""
    assert controller.selectTable(q1)
    assert _reference_counts(controller, "Query1", "RefB") == (4, 6)


def test_deleting_the_second_table_keeps_the_raw_error_rows(app_env, tmp_path):
    app, root = app_env
    path = _xlsx(root / "errs.xlsx", [("Errs", ERRS_ROWS)])
    controller = _controller(app, root)
    assert controller.create_query_from_script("Query1", _typed_errs_script(path), files={str(path): str(path)})
    assert controller.create_query_from_script("Query2", "let Source = #table(type table [a = number], {{1}}) in Source", files={})
    second = str(controller.activeTableId)
    from analytics_studio import controller as ctl  # the fixture mocks the message box; the user answers Yes here
    ctl.QMessageBox.question.return_value = ctl.QMessageBox.StandardButton.Yes
    assert controller.removeTable(second)
    assert _reference_counts(controller, "Query1", "RefC") == (4, 6)


def test_error_rows_after_refresh_and_save_reopen_with_the_second_query(app_env, tmp_path):
    app, root = app_env
    path = _xlsx(root / "errs.xlsx", [("Errs", ERRS_ROWS)])
    controller = _controller(app, root)
    assert controller.create_query_from_script("Query1", _typed_errs_script(path), files={str(path): str(path)})
    q1 = str(controller.activeTableId)
    assert controller.create_query_from_script("Query2", "let Source = #table(type table [a = number], {{1}}) in Source", files={})
    assert controller.selectTable(q1)
    controller.refresh_all_sources()
    assert _reference_counts(controller, "Query1", "RefD") == (4, 6)
    project_path = root / "two.aproj"
    assert controller._save_to(project_path)
    reopened = _controller(app, root, "two_reopen.ini")
    assert reopened.open_project_path(project_path)
    assert reopened.selectTable(q1)
    assert _reference_counts(reopened, "Query1", "RefE") == (4, 6)
