"""UX12.3: several tables beside a large one. Expected values are plain Python over the same rows."""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import patch

import pytest
from PySide6.QtWidgets import QApplication, QMessageBox

from test_ux11_store_relationship import (
    CUSTOMERS, SALES, TOTAL, LargeDialog, add, build, by_segment, pump, relate, series, total_by,
)

from analytics_studio import file_import
from analytics_studio.controller import StudioController

PRODUCTS = [["Product", "Stock"], ["Anvil", "5"], ["Gasket", "7"], ["Hammer", "7"]]


class SmallDialog:  # the Load button of the ordinary preview
    action = "load"

    def __init__(self, source, **_kwargs) -> None:
        self.candidate = file_import.parse_file(source)
        self.selected_action = self.action
        self.large_request = None

    def exec(self) -> int:
        return 1


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication(["ux12 tables"])


def write(path, rows):
    path.write_text("".join(",".join(row) + "\n" for row in rows), encoding="utf-8")
    return path


def large_first(app, work) -> StudioController:
    controller = StudioController()
    controller._effective_app_data_dir = lambda: str(work)  # type: ignore[method-assign]
    sales = write(work / "sales.csv", [["CustomerID", "Channel", "Amount"], *SALES])
    with patch.object(file_import, "MAX_DATA_ROWS", 500), \
            patch("analytics_studio.import_preview_dialog.FileImportPreviewDialog", new=LargeDialog), \
            patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes), \
            patch.object(StudioController, "_run_store_summary_dialog", lambda self, candidate: None):
        assert controller._import_file_path(sales) is True
        while controller._large_import_job is not None:
            app.processEvents()
    return controller


def get_small(controller, path, rows) -> bool:
    write(path, rows)
    with patch("analytics_studio.import_preview_dialog.FileImportPreviewDialog", new=SmallDialog):
        return controller.import_csv_path(path)


def test_large_first_gives_the_numbers_of_small_first(app, tmp_path):
    first, second = tmp_path / "a", tmp_path / "b"
    first.mkdir(), second.mkdir()
    small_first = build(app, first)
    after = large_first(app, second)
    assert get_small(after, second / "customers.csv", CUSTOMERS), after.statusMessage
    got = []
    for controller in (small_first, after):
        relate(controller)
        controller.create_measure("Total", "SUM(sales[Amount])")
        add(controller, "column", "c", [("X-axis", "customers", "Segment"), ("Y-axis", "sales", TOTAL)])
        got.append(series(app, controller, "c"))
    assert got[0] == got[1] == total_by(by_segment)


def test_get_data_beside_large_stays_refused_for_transform(app, tmp_path):
    controller = large_first(app, tmp_path)
    with patch.object(SmallDialog, "action", "transform"):
        assert not get_small(controller, tmp_path / "customers.csv", CUSTOMERS)
    assert "Power Query" in controller.statusMessage and len(controller.modelTables) == 1


def test_unrelated_table_switches_nothing_off(app, tmp_path):
    controller = large_first(app, tmp_path)
    assert get_small(controller, tmp_path / "products.csv", PRODUCTS), controller.statusMessage
    controller.selectTable(next(t["sourceId"] for t in controller._table_catalog if t["name"] == "sales"))
    controller.create_measure("Total", "SUM(sales[Amount])")
    add(controller, "column", "c", [("X-axis", "sales", "Channel"), ("Y-axis", "sales", TOTAL)])
    assert series(app, controller, "c") == total_by(lambda row: row[1]), controller.statusMessage
    add(controller, "column", "mix", [("X-axis", "products", "Product"), ("Y-axis", "sales", TOTAL)])
    assert series(app, controller, "mix") == {}
    assert "not related" in pump(app, controller, lambda c: c.visualErrorMessage("mix"))  # in the visual itself
    controller.selectVisual("mix")  # a click on it keeps the sentence
    assert "not related" in controller.visualErrorMessage("mix")
    assert series(app, controller, "c") == total_by(lambda row: row[1])


def table_rows(app, controller, title) -> list:
    return pump(app, controller, lambda c: c.visualTableData(title))["rows"]


def test_small_only_visual_beside_the_large_table_with_a_slicer(app, tmp_path):
    controller = build(app, tmp_path)
    relate(controller)
    add(controller, "column", "credit", [("X-axis", "customers", "Segment"), ("Y-axis", "customers", "Credit")])

    def want(keep=lambda row: True) -> dict:
        out: dict = {}
        for row in CUSTOMERS[1:]:
            if keep(row):
                out[row[1]] = out.get(row[1], Decimal(0)) + Decimal(row[4])
        return out

    assert series(app, controller, "credit") == want(), controller.statusMessage
    add(controller, "slicer", "s", [("Fields", "customers", "Country")])
    controller.toggle_cross_filter("s", "UK")
    assert series(app, controller, "credit") == want(lambda row: row[2] == "UK")
    # a pick in the large table gives the small visual nothing to filter: refused in words
    controller.toggle_cross_filter("s", "UK")
    add(controller, "slicer", "ch", [("Fields", "sales", "Channel")])
    controller.toggle_cross_filter("ch", "Web")
    assert series(app, controller, "credit") == {}
    assert "small table to the large table only" in controller.visualErrorMessage("credit") + controller.statusMessage


def test_pasted_table_loads_beside_the_large_table(app, tmp_path):
    controller = large_first(app, tmp_path)
    from PySide6.QtWidgets import QDialog

    from analytics_studio.local_table_dialogs import EnterDataDialog

    def accept(dialog):
        dialog._accept_candidate()
        assert dialog.candidate is not None
        return QDialog.DialogCode.Accepted

    QApplication.clipboard().setText("Product\tStock\nAnvil\t5\nGasket\t7")
    with patch.object(EnterDataDialog, "exec", accept):
        assert controller.enter_data_dialog(use_clipboard=True), controller.statusMessage
    assert len(controller.modelTables) == 2 and controller._star_fact() is not None


def test_refresh_of_a_small_table_rebuilds_the_wide_copy(app, tmp_path):
    controller = large_first(app, tmp_path)
    assert get_small(controller, tmp_path / "customers.csv", CUSTOMERS), controller.statusMessage
    relate(controller)
    controller.create_measure("Total", "SUM(sales[Amount])")
    add(controller, "column", "c", [("X-axis", "customers", "Segment"), ("Y-axis", "sales", TOTAL)])
    assert series(app, controller, "c") == total_by(by_segment)
    changed = [CUSTOMERS[0], *([row[0], "Trade", *row[2:]] for row in CUSTOMERS[1:])]
    write(tmp_path / "customers.csv", changed)
    controller.selectTable(next(t["sourceId"] for t in controller._table_catalog if t["name"] == "customers"))
    controller.refresh_source()
    names = {row[0].casefold() for row in CUSTOMERS[1:]}
    want = total_by(lambda row: "Trade" if row[0].casefold() in names else "")
    assert series(app, controller, "c") == want, controller.statusMessage


def test_save_and_reopen_keeps_the_related_and_the_unrelated_table(app, tmp_path):
    controller = large_first(app, tmp_path)
    assert get_small(controller, tmp_path / "customers.csv", CUSTOMERS), controller.statusMessage
    assert get_small(controller, tmp_path / "products.csv", PRODUCTS), controller.statusMessage
    relate(controller)
    controller.selectTable(next(t["sourceId"] for t in controller._table_catalog if t["name"] == "sales"))
    controller.create_measure("Total", "SUM(sales[Amount])")
    add(controller, "column", "c", [("X-axis", "customers", "Segment"), ("Y-axis", "sales", TOTAL)])
    saved = tmp_path / "p.npa"
    assert controller._save_to(saved), controller.statusMessage
    controller._close_project_store()
    again = StudioController()
    again._effective_app_data_dir = lambda: str(tmp_path / "again")  # type: ignore[method-assign]
    assert again.open_project_path(saved), again.statusMessage
    assert len(again.modelTables) == 3
    assert series(app, again, "c") == total_by(by_segment), again.statusMessage


def test_mixed_visual_says_why_inside_the_visual_also_after_reopen(app, tmp_path):
    controller = large_first(app, tmp_path)
    assert get_small(controller, tmp_path / "customers.csv", CUSTOMERS), controller.statusMessage
    assert get_small(controller, tmp_path / "products.csv", PRODUCTS), controller.statusMessage
    relate(controller)
    controller.selectTable(next(t["sourceId"] for t in controller._table_catalog if t["name"] == "sales"))
    controller.create_measure("Total", "SUM(sales[Amount])")
    add(controller, "column", "mix", [("X-axis", "products", "Product"), ("Y-axis", "sales", TOTAL)])
    assert "products, which is not related to the large table" in pump(app, controller, lambda c: c.visualErrorMessage("mix"))
    saved = tmp_path / "m.npa"
    assert controller._save_to(saved), controller.statusMessage
    controller._close_project_store()
    again = StudioController()
    again._effective_app_data_dir = lambda: str(tmp_path / "again")  # type: ignore[method-assign]
    assert again.open_project_path(saved), again.statusMessage
    assert "products, which is not related to the large table" in pump(app, again, lambda c: c.visualErrorMessage("mix"))
    again.selectVisual("mix")
    assert "not related" in again.visualErrorMessage("mix")


def test_full_disk_refuses_the_wide_copy_in_words_and_builds_it_once_there_is_space(app, tmp_path):
    controller = large_first(app, tmp_path)
    assert get_small(controller, tmp_path / "customers.csv", CUSTOMERS), controller.statusMessage
    controller.selectTable(next(t["sourceId"] for t in controller._table_catalog if t["name"] == "sales"))
    controller.create_measure("Total", "SUM(sales[Amount])")
    add(controller, "column", "c", [("X-axis", "customers", "Segment"), ("Y-axis", "sales", TOTAL)])
    with patch("shutil.disk_usage", return_value=type("U", (), {"free": 0})()):
        relate(controller)
        message = pump(app, controller, lambda c: c.visualErrorMessage("c"))
    assert "Not enough free disk space" in message
    assert series(app, controller, "c") == total_by(by_segment)  # space is back: the copy is built, nothing half-built
