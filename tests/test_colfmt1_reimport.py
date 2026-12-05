"""COLFMT1: importing a source again prunes saved column formats the same way Refresh does.

Invented data only, no windows, no network, no stored passwords.
"""

from __future__ import annotations

import os
import threading
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QDialog, QToolButton

from analytics_studio.controller import StudioController
from analytics_studio.file_import import ImportCandidate, parse_file
from analytics_studio.local_table_dialogs import TransformDataDialog
from analytics_studio.sql_server import SUPPORTED_DRIVERS
from tests.test_colfmt1_drops import _controller, _settings

FULL = "Category,Amount,Units\nA,5,3\n"
GONE = "Category,Other,Units\nA,6,3\n"
TEXT = "Category,Amount,Units\nA,x1,3\n"


@pytest.fixture
def app() -> QApplication:
    return QApplication.instance() or QApplication(["colfmt1 reimport tests"])


@pytest.fixture(autouse=True)
def no_message_boxes():
    with patch("analytics_studio.controller.QMessageBox") as box, \
            patch("analytics_studio.local_table_dialogs.QMessageBox"):
        box.question.return_value = box.StandardButton.Yes
        yield


def _table_of(controller: StudioController, source_id: str) -> dict:
    return next(item for item in controller._project["model"]["tables"] if item["source_id"] == source_id)


def _formats_of(controller: StudioController, source_id: str) -> dict:
    return _table_of(controller, source_id).get("column_formats", {})


def _format(controller: StudioController, source_id: str, column: str, pattern: str = "0.00%") -> None:
    assert controller.setColumnFormat(_table_of(controller, source_id)["id"], column, pattern), controller.statusMessage


def _import_again(controller: StudioController, tmp_path: Path, text: str) -> None:
    path = tmp_path / "sales.csv"
    path.write_text(text, encoding="utf-8")
    before = controller._active_source_id
    assert controller._commit_import(path, parse_file(path)), controller.statusMessage
    assert controller._active_source_id == before


# ----------------------------------------------------------------- file import

def test_importing_the_same_columns_again_keeps_the_format(app: QApplication, tmp_path: Path) -> None:
    """Guard: passes before this change too."""
    controller = _controller(app, tmp_path, FULL)
    source_id = controller._active_source_id
    _format(controller, source_id, "Amount")
    _import_again(controller, tmp_path, "Category,Amount,Units\nB,9,1\n")
    assert _formats_of(controller, source_id) == {"Amount": "0.00%"}


@pytest.mark.parametrize("changed", [GONE, TEXT], ids=["gone", "text"])
def test_importing_again_drops_the_format_for_good(app: QApplication, tmp_path: Path, changed: str) -> None:
    controller = _controller(app, tmp_path, FULL)
    source_id = controller._active_source_id
    _format(controller, source_id, "Amount")
    _format(controller, source_id, "Units", "#,0")
    _import_again(controller, tmp_path, changed)
    assert _formats_of(controller, source_id) == {"Units": "#,0"}
    _import_again(controller, tmp_path, FULL)
    assert _formats_of(controller, source_id) == {"Units": "#,0"}


def test_importing_again_prunes_the_formats_of_dependent_queries(app: QApplication, tmp_path: Path) -> None:
    controller = _controller(app, tmp_path, FULL)
    first = controller._active_source_id
    for name, parent in (("Ref", first), ("RefOfRef", None)):
        parent = parent or str(controller._project["data_sources"][-1]["id"])
        assert controller._create_saved_query(
            name, [parent], controller._loaded_candidates[parent],
            {"operation": "reference", "source_ids": [parent]}, {},
        ), controller.statusMessage
    ref, ref_of_ref = (str(item["id"]) for item in controller._project["data_sources"][1:])
    assert controller.selectTable(first)
    _import_again(controller, tmp_path, FULL)  # gives the references their parent's column types
    for source_id in (ref, ref_of_ref):
        _format(controller, source_id, "Amount")
        _format(controller, source_id, "Units", "#,0")
    _import_again(controller, tmp_path, GONE)
    assert _formats_of(controller, ref) == {"Units": "#,0"}
    assert _formats_of(controller, ref_of_ref) == {"Units": "#,0"}


# ----------------------------------------------------------------- connectors

def _remote(kind: str, header: str, options: dict) -> ImportCandidate:
    return ImportCandidate(kind, ["id", header], [{"id": "1", header: "10"}], dict(options), [])


def _web(controller: StudioController, header: str) -> bool:
    options = {"resource_type": "json", "json_path": ["data"]}
    return controller._commit_web_import(
        {"url": "https://data.example.test/metrics.json"}, _remote("web", header, options),
    )


def _odata(controller: StudioController, header: str) -> bool:
    root = "https://api.example.test/odata/"
    options = {"entity_set_name": "Metrics", "entity_url": f"{root}Metrics"}
    return controller._commit_odata_import({"service_root": root}, _remote("odata", header, options))


def _sql_server(controller: StudioController, header: str) -> bool:
    connection = {
        "server": "db.example.test", "port": 1433, "database": "sales", "username": "reader",
        "encrypt": True, "driver": SUPPORTED_DRIVERS[0],
    }
    options = {"schema": "sales", "table_name": "orders", "object_type": "TABLE"}
    with patch("analytics_studio.controller.set_sql_server_password"):
        return controller._commit_sql_server_import(connection, "not-a-real-password", _remote("sql_server", header, options))


@pytest.mark.parametrize("load", [_web, _odata, _sql_server], ids=["web", "odata", "sql_server"])
def test_connecting_again_drops_the_format_of_a_column_that_is_gone(app: QApplication, tmp_path: Path, load) -> None:
    controller = StudioController(app, _settings(tmp_path))
    assert load(controller, "amount"), controller.statusMessage
    source_id = controller._active_source_id
    _format(controller, source_id, "amount")
    assert load(controller, "amount"), controller.statusMessage
    assert _formats_of(controller, source_id) == {"amount": "0.00%"}
    assert load(controller, "other"), controller.statusMessage
    assert controller._active_source_id == source_id
    assert _formats_of(controller, source_id) == {}


# ----------------------------------------------------------------- the same file as a large table

def test_importing_the_same_file_as_a_large_table_drops_its_formats(
    app: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    pytest.importorskip("duckdb")
    from analytics_studio.store.large_import import run_large_import

    controller = _controller(app, tmp_path, FULL)
    source_id = controller._active_source_id
    assert controller._create_saved_query(
        "Ref", [source_id], controller._loaded_candidates[source_id],
        {"operation": "reference", "source_ids": [source_id]}, {"Amount": "whole_number"},
    ), controller.statusMessage
    ref = str(controller._project["data_sources"][-1]["id"])
    _format(controller, ref, "Amount")
    _format(controller, source_id, "Amount")
    monkeypatch.setattr(controller, "_effective_app_data_dir", lambda: str(tmp_path / "appdata"))
    project_store = controller._ensure_project_store()
    try:
        with project_store.job():
            result = run_large_import(
                project_store.store, tmp_path / "sales.csv", "csv", {}, source_id=source_id,
                cancel_event=threading.Event(), max_rows=1_000,
            )
        assert controller._commit_store_import(tmp_path / "sales.csv", result, project_store), controller.statusMessage
        assert _formats_of(controller, source_id) == {}
        assert _formats_of(controller, ref) == {}
    finally:
        project_store.close()


# ----------------------------------------------------------------- source settings change

def test_the_editor_refuses_a_replacement_file_with_other_columns_and_the_format_stays(
    app: QApplication, tmp_path: Path,
) -> None:
    """Guard: passes before this change too. The columns are not replaced, so nothing is pruned."""
    old_path, new_path = tmp_path / "old.json", tmp_path / "new.json"
    old_path.write_text('[{"id": "a", "amount": 5}]', encoding="utf-8")
    new_path.write_text('[{"id": "a", "other": 6}]', encoding="utf-8")
    controller = StudioController(app, _settings(tmp_path))
    assert controller._commit_import(old_path, parse_file(old_path)), controller.statusMessage
    source_id = controller._active_source_id
    _format(controller, source_id, "amount")
    preview = MagicMock()
    preview.exec.return_value = QDialog.DialogCode.Accepted
    preview.candidate = parse_file(new_path)

    def accept(dialog: TransformDataDialog) -> QDialog.DialogCode:
        dialog.query_list.setCurrentRow(dialog._query_order.index(source_id))
        dialog.findChild(QToolButton, "powerQueryEditSourceSettingsButton").click()
        dialog._accept_candidate()
        return QDialog.DialogCode.Accepted

    with patch("analytics_studio.controller.QFileDialog.getOpenFileName", return_value=(str(new_path), "")), \
            patch("analytics_studio.import_preview_dialog.FileImportPreviewDialog", return_value=preview), \
            patch.object(TransformDataDialog, "exec", new=accept):
        assert controller.transform_data_dialog(), controller.statusMessage
    assert controller._headers == ["id", "amount"]
    assert _formats_of(controller, source_id) == {"amount": "0.00%"}
