"""UX6.4: data transfer leftovers DT-016 .. DT-020 (real controller and dialogs, offscreen, synthetic files in a temp folder).

Power BI rules named here (all "from docs, not measured"; the Power BI answer check on the VM is parked):
- the Navigator of a SQLite database is a tree with a tick box per table or view; Load imports every ticked item (DT-016);
- the Navigator of an Excel workbook lists the sheets, the Excel Tables and the defined names (Kind = Sheet, Table,
  DefinedName); a Table or a name loads its own range with the first row as the header row (DT-017);
- a refresh whose source lost a typed column fails with "The column '<x>' of the table wasn't found." and keeps the last good data (DT-018);
- Web.Contents accepts an http:// address; this app allows it only for localhost (DT-019, planner decision for security);
- Parquet, JSON, XML and SQLite queries start with Source and Navigation steps (DT-020).
Expected values are computed here by plain Python from the same synthetic lists the files are written from.
"""

from __future__ import annotations

import os
import sqlite3
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

import openpyxl
import pytest
from openpyxl.workbook.defined_name import DefinedName
from openpyxl.worksheet.table import Table

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QDialog, QStyle, QStyleOptionViewItem  # noqa: E402

from analytics_studio.file_import import (  # noqa: E402
    IMPORT_RULES_CURRENT,
    list_excel_ranges,
    parse_file,
)

SHOT_DIR = Path(os.environ.get("UX6_SHOT_DIR") or Path(tempfile.gettempdir()) / "ux6_shots") / "ux6_4_ui"  # env var, else a temp folder

REGIONS = ["North", "South", "East", "West"]
SALES = [[REGIONS[i % 4], i + 1] for i in range(6)]  # source list of the Table SalesTable (A1:B7 of "Data")
CODES = ["x", "y"]  # source list of the name CodeList (D1:D3 of "Data", header "Code")
OFFSET = [["Item", "Qty", "Cost"], ["pen", 3, 1.5], ["cup", 4, 2.5], ["pad", 5, 3.5]]  # Table "Offset" at C3:E6 of "Other"
CUSTOMERS = [[1, "Ann"], [2, "Ben"], [3, "Cy"]]
ORDERS = [[10, 1, 99], [11, 2, 45]]


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication(["ux6 transfer tests"])


@pytest.fixture()
def root():
    with tempfile.TemporaryDirectory() as folder:
        yield Path(folder)


def _book(root: Path) -> Path:
    path = root / "book.xlsx"
    book = openpyxl.Workbook()
    data = book.active
    data.title = "Data"
    data.append(["Region", "Units"])
    for row in SALES:
        data.append(row)
    data.add_table(Table(displayName="SalesTable", ref="A1:B7"))
    data["D1"] = "Code"
    for index, code in enumerate(CODES):
        data.cell(row=index + 2, column=4, value=code)
    book.defined_names["CodeList"] = DefinedName("CodeList", attr_text="Data!$D$1:$D$3")
    book.defined_names["TwoAreas"] = DefinedName("TwoAreas", attr_text="Data!$A$1:$A$2,Data!$D$1:$D$2")  # not a single area
    book.defined_names["Rate"] = DefinedName("Rate", attr_text="0.05")  # a constant, not a range
    other = book.create_sheet("My Sheet")
    other["A1"], other["B1"] = "noise", "noise"
    for row_index, row in enumerate(OFFSET):
        for column_index, value in enumerate(row):
            other.cell(row=row_index + 3, column=column_index + 3, value=value)
    other["G3"] = "outside right"
    other["C8"] = "outside below"
    other.add_table(Table(displayName="Offset", ref="C3:E6"))
    book.defined_names["Quoted"] = DefinedName("Quoted", attr_text="'My Sheet'!$C$3:$D$5")
    other.print_area = "C3:E6"  # an _xlnm.Print_Area name, never listed
    book.save(path)
    return path


def _sqlite(root: Path) -> Path:
    path = root / "two.sqlite"
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE customers (id INTEGER, name TEXT)")
    con.executemany("INSERT INTO customers VALUES (?, ?)", CUSTOMERS)
    con.execute("CREATE TABLE orders (id INTEGER, customer_id INTEGER, amount INTEGER)")
    con.executemany("INSERT INTO orders VALUES (?, ?, ?)", ORDERS)
    con.commit()
    con.close()
    return path


def _controller(qapp, root: Path):
    from PySide6.QtCore import QSettings

    from analytics_studio.controller import StudioController

    return StudioController(qapp, QSettings(str(root / "settings.ini"), QSettings.Format.IniFormat))


def _tables(controller) -> dict[str, dict]:
    out = {}
    for table in controller._project["model"]["tables"]:
        cand = controller._loaded_candidates.get(table.get("source_id") or table.get("id"))
        out[table["name"]] = {"headers": list(cand.headers), "rows": [dict(r) for r in cand.rows]}
    return out


def _spin(qapp, n: int = 5) -> None:
    for _ in range(n):
        qapp.processEvents()


def _wait_ready(qapp, dialog) -> None:
    deadline = time.monotonic() + 15
    while not dialog.import_button.isEnabled() and time.monotonic() < deadline:
        qapp.processEvents()
        time.sleep(0.005)
    _spin(qapp)


def _item(dialog, name: str, kind: str | None = None):
    root = dialog.navigator_tree.topLevelItem(0)
    for i in range(root.childCount()):
        child = root.child(i)
        info = dialog._item_info(child)
        if child.text(0) == name and (kind is None or info.get("kind") == kind):
            return child
    raise AssertionError(f"{name!r} ({kind}) is not in the Navigator")


def _row_rect(qapp, dialog, item):
    dialog.navigator_tree.scrollToItem(item)
    _spin(qapp, 2)
    return dialog.navigator_tree.visualItemRect(item)


def _click_name(qapp, dialog, name: str, kind: str | None = None) -> None:
    item = _item(dialog, name, kind)
    QTest.mouseClick(
        dialog.navigator_tree.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
        _row_rect(qapp, dialog, item).center(),
    )
    _spin(qapp)
    _wait_ready(qapp, dialog)


def _click_tick(qapp, dialog, name: str, kind: str | None = None) -> None:
    item = _item(dialog, name, kind)
    option = QStyleOptionViewItem()
    option.rect = _row_rect(qapp, dialog, item)
    option.features = QStyleOptionViewItem.ViewItemFeature.HasCheckIndicator
    rect = dialog.navigator_tree.style().subElementRect(
        QStyle.SubElement.SE_ItemViewItemCheckIndicator, option, dialog.navigator_tree
    )
    QTest.mouseClick(dialog.navigator_tree.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, rect.center())
    _spin(qapp, 3)


def _click_select_multiple(qapp, dialog) -> None:
    box = dialog.navigator_select_multiple
    QTest.mouseClick(box, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(8, box.height() // 2))
    _spin(qapp, 3)


def _shot(dialog, name: str) -> None:
    SHOT_DIR.mkdir(parents=True, exist_ok=True)
    assert dialog.grab().save(str(SHOT_DIR / f"{name}_light.png"))


def _import(qapp, controller, path: Path, drive, action: str = "load", expected_kind: str | None = None):
    """Run the real _import_file_path; ``drive(dialog)`` clicks the real widgets, then Load or Transform Data is clicked."""
    from analytics_studio.import_preview_dialog import FileImportPreviewDialog

    seen: dict = {}

    def navigator(dialog) -> int:
        dialog.show()
        _wait_ready(qapp, dialog)
        seen["dialog"] = dialog
        drive(dialog)
        button = dialog.import_button if action == "load" else dialog.transform_button
        ready = time.monotonic() + 15  # OI-401: a tick starts that table's preview, and the button is off until it answers
        while not button.isEnabled() and time.monotonic() < ready:
            qapp.processEvents()
            time.sleep(0.005)
        assert button.isEnabled()
        QTest.mouseClick(button, Qt.MouseButton.LeftButton)
        deadline = time.monotonic() + 20
        while dialog.result() != QDialog.DialogCode.Accepted and time.monotonic() < deadline:
            qapp.processEvents()
            time.sleep(0.005)
        return int(dialog.result())

    messages: list[str] = []
    boxes = [
        patch("analytics_studio.controller.QMessageBox.warning", new=lambda *a, **k: messages.append(str(a[2])) or 0),
        patch("analytics_studio.controller.QMessageBox.critical", new=lambda *a, **k: messages.append(str(a[2])) or 0),
    ]
    with patch.object(FileImportPreviewDialog, "exec", new=navigator):
        for box in boxes:
            box.start()
        try:
            seen["result"] = controller._import_file_path(path, expected_kind=expected_kind)
        finally:
            for box in boxes:
                box.stop()
    _spin(qapp)
    seen["messages"] = messages
    return seen


# ------------------------------------------------------------------ DT-017: Tables and defined names (file level)


def test_list_excel_ranges_finds_tables_and_names_and_skips_the_rest(root):
    found = list_excel_ranges(_book(root))
    by_name = {item["name"]: item for item in found}
    assert set(by_name) == {"SalesTable", "Offset", "CodeList", "Quoted"}
    assert by_name["SalesTable"] == {"kind": "Table", "name": "SalesTable", "sheet": "Data", "ref": "A1:B7"}
    assert by_name["Offset"] == {"kind": "Table", "name": "Offset", "sheet": "My Sheet", "ref": "C3:E6"}
    assert by_name["CodeList"] == {"kind": "DefinedName", "name": "CodeList", "sheet": "Data", "ref": "D1:D3"}
    assert by_name["Quoted"] == {"kind": "DefinedName", "name": "Quoted", "sheet": "My Sheet", "ref": "C3:D5"}


def test_list_excel_ranges_other_files_have_none(root):
    csv = root / "a.csv"
    csv.write_text("a,b\n1,2\n", encoding="utf-8")
    assert list_excel_ranges(_sqlite(root)) == []
    plain = root / "plain.xlsx"
    book = openpyxl.Workbook()
    book.active.append(["h"])
    book.save(plain)
    assert list_excel_ranges(plain) == []


def _range_options(item: dict) -> dict:
    first_row = int("".join(ch for ch in item["ref"].split(":")[0] if ch.isdigit()))
    return {
        "sheet_name": item["sheet"], "header_row": first_row,
        "range_ref": item["ref"], "range_name": item["name"], "range_kind": item["kind"],
    }


def test_a_table_and_a_name_load_exactly_their_range_with_the_first_row_as_header(root):
    path = _book(root)
    items = {item["name"]: item for item in list_excel_ranges(path)}
    sales = parse_file(path, options=_range_options(items["SalesTable"]), import_rules=IMPORT_RULES_CURRENT)
    assert sales.headers == ["Region", "Units"]
    assert [[r["Region"], r["Units"]] for r in sales.rows] == [[a, b] for a, b in SALES]
    codes = parse_file(path, options=_range_options(items["CodeList"]), import_rules=IMPORT_RULES_CURRENT)
    assert codes.headers == ["Code"]
    assert [r["Code"] for r in codes.rows] == CODES
    # a Table that starts at C3 reads only C3:E6: the noise in A1:B1, G3 and C8 is not part of it
    offset = parse_file(path, options=_range_options(items["Offset"]), import_rules=IMPORT_RULES_CURRENT)
    assert offset.headers == OFFSET[0]
    assert [[r[h] for h in offset.headers] for r in offset.rows] == OFFSET[1:]
    quoted = parse_file(path, options=_range_options(items["Quoted"]), import_rules=IMPORT_RULES_CURRENT)
    assert quoted.headers == ["Item", "Qty"]
    assert [[r["Item"], r["Qty"]] for r in quoted.rows] == [[row[0], row[1]] for row in OFFSET[1:3]]
    assert offset.options["range_kind"] == "Table" and quoted.options["range_kind"] == "DefinedName"


def test_a_sheet_import_has_no_range_keys_and_still_reads_the_whole_sheet(root):
    path = _book(root)
    sheet = parse_file(path, options={"sheet_name": "Data", "header_row": 1}, import_rules=IMPORT_RULES_CURRENT)
    assert "range_ref" not in sheet.options and "range_name" not in sheet.options
    assert sheet.headers[:2] == ["Region", "Units"] and len(sheet.rows) == len(SALES)


# ------------------------------------------------------------------ DT-017: the real Navigator and Load


def test_navigator_lists_sheets_tables_and_names_with_their_kind_and_loads_them(qapp, root):
    path = _book(root)
    controller = _controller(qapp, root)

    def drive(dialog):
        tree = dialog.navigator_tree
        top = tree.topLevelItem(0)
        listed = {(top.child(i).text(0), top.child(i).text(1)) for i in range(top.childCount())}
        assert listed == {
            ("Data", "Sheet"), ("My Sheet", "Sheet"),
            ("SalesTable", "Table"), ("Offset", "Table"),
            ("CodeList", "DefinedName"), ("Quoted", "DefinedName"),
        }
        assert not tree.isHeaderHidden()
        _click_name(qapp, dialog, "Offset", "Table")
        assert list(dialog._preview_candidate.headers) == OFFSET[0]
        assert dialog.navigator_item_title.text() == "Offset"
        _shot(dialog, "dt017_navigator_offset_table")
        _click_select_multiple(qapp, dialog)
        assert dialog.navigator_select_multiple.isChecked()
        _click_tick(qapp, dialog, "SalesTable", "Table")
        _click_tick(qapp, dialog, "CodeList", "DefinedName")
        _click_tick(qapp, dialog, "Data", "Sheet")
        assert {i["name"] for i in dialog.checked_items} == {"Data", "SalesTable", "CodeList"}
        _shot(dialog, "dt017_navigator_ticked")

    seen = _import(qapp, controller, path, drive, expected_kind="excel")
    assert seen["result"] is True, seen["messages"]
    tables = _tables(controller)
    assert set(tables) == {"Data", "SalesTable", "CodeList"}
    assert [[r["Region"], r["Units"]] for r in tables["SalesTable"]["rows"]] == [[a, b] for a, b in SALES]
    assert [r["Code"] for r in tables["CodeList"]["rows"]] == CODES
    assert len(tables["Data"]["rows"]) == len(SALES)  # the whole sheet, not the range
    # a second import of the same Table replaces its source, it does not add a table
    sources_before = len(controller._project["data_sources"])
    again = _import(qapp, controller, path, lambda d: _click_name(qapp, d, "SalesTable", "Table"), expected_kind="excel")
    assert again["result"] is True
    assert len(controller._project["data_sources"]) == sources_before


def test_a_loaded_table_keeps_its_range_options_so_a_refresh_reads_the_same_range(qapp, root):
    path = _book(root)
    controller = _controller(qapp, root)
    _import(qapp, controller, path, lambda d: _click_name(qapp, d, "Offset", "Table"), expected_kind="excel")
    source = next(s for s in controller._project["data_sources"] if s["parser_options"].get("range_name") == "Offset")
    assert source["parser_options"]["range_ref"] == "C3:E6" and source["parser_options"]["header_row"] == 3
    reparsed = parse_file(path, options=source["parser_options"], import_rules=IMPORT_RULES_CURRENT)
    assert [[r[h] for h in reparsed.headers] for r in reparsed.rows] == OFFSET[1:]


# ------------------------------------------------------------------ DT-016: SQLite tick tree


def test_sqlite_navigator_is_a_tick_tree_and_load_imports_every_ticked_table(qapp, root):
    path = _sqlite(root)
    controller = _controller(qapp, root)

    def drive(dialog):
        top = dialog.navigator_tree.topLevelItem(0)
        assert sorted(top.child(i).text(0) for i in range(top.childCount())) == ["customers", "orders"]
        assert dialog.windowTitle() == "Navigator"
        _click_select_multiple(qapp, dialog)
        _click_tick(qapp, dialog, "customers")
        _click_tick(qapp, dialog, "orders")
        assert sorted(dialog.checked_sheets) == ["customers", "orders"]
        _shot(dialog, "dt016_sqlite_ticked")

    seen = _import(qapp, controller, path, drive, expected_kind="sqlite")
    assert seen["result"] is True, seen["messages"]
    tables = _tables(controller)
    assert set(tables) == {"customers", "orders"}
    assert [[r["id"], r["name"]] for r in tables["customers"]["rows"]] == [[a, b] for a, b in CUSTOMERS]
    assert [[r["id"], r["customer_id"], r["amount"]] for r in tables["orders"]["rows"]] == [[a, b, c] for a, b, c in ORDERS]


def test_sqlite_single_click_import_still_loads_the_selected_table_only(qapp, root):
    path = _sqlite(root)
    controller = _controller(qapp, root)
    seen = _import(qapp, controller, path, lambda d: _click_name(qapp, d, "orders"), expected_kind="sqlite")
    assert seen["result"] is True, seen["messages"]
    assert set(_tables(controller)) == {"orders"}


def test_sqlite_ticking_two_tables_then_transform_data_stages_both(qapp, root):
    path = _sqlite(root)
    controller = _controller(qapp, root)
    staged: dict = {}

    def fake_transform(self, pending_source=None, pending_sources=None, **kwargs):
        staged["sources"] = pending_sources
        return True

    def drive(dialog):
        _click_select_multiple(qapp, dialog)
        _click_tick(qapp, dialog, "customers")
        _click_tick(qapp, dialog, "orders")

    with patch.object(type(controller), "transform_data_dialog", new=fake_transform):
        seen = _import(qapp, controller, path, drive, action="transform", expected_kind="sqlite")
    assert seen["result"] is True, seen["messages"]
    assert sorted(record["parser_options"]["table_name"] for _cand, record in staged["sources"]) == ["customers", "orders"]


def test_the_import_helper_waits_for_a_late_preview_after_a_tick(qapp, root, monkeypatch):
    """OI-401: ticking a table starts its preview; the buttons stay off until that reply, here held back 300 ms."""
    from analytics_studio import import_preview_dialog

    real_run = import_preview_dialog._ImportParseTask.run

    def late_run(task):
        time.sleep(0.3)
        real_run(task)

    monkeypatch.setattr(import_preview_dialog._ImportParseTask, "run", late_run)
    test_sqlite_ticking_two_tables_then_transform_data_stages_both(qapp, root)


def test_sqlite_source_settings_keep_the_table_drop_down(qapp, root):
    from analytics_studio.import_preview_dialog import FileImportPreviewDialog

    path = _sqlite(root)
    dialog = FileImportPreviewDialog(path, replacing=False, initial_options={"table_name": "orders"}, source_editing=True)
    _wait_ready(qapp, dialog)
    assert dialog.windowTitle() == "Edit source settings"
    assert dialog.table_combo.currentData() == "orders"
    assert dialog.checked_sheets == ["orders"]


# ------------------------------------------------------------------ DT-018: a refresh that loses a typed column


def _refresh_book(path: Path, header: list[str], rows: list[list]) -> None:
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "Sales"
    sheet.append(header)
    for row in rows:
        sheet.append(row)
    book.save(path)


def _refresh_all(qapp, controller) -> list[str]:
    messages: list[str] = []
    with patch("analytics_studio.controller.QMessageBox.critical", new=lambda *a, **k: messages.append(str(a[2])) or 0), patch(
        "analytics_studio.controller.QMessageBox.warning", new=lambda *a, **k: messages.append(str(a[2])) or 0
    ):
        controller.refresh_all_sources()
        _spin(qapp, 20)
    return messages


def _load_sales(qapp, root: Path):
    path = root / "refresh.xlsx"
    rows = [[REGIONS[i % 4], i + 1] for i in range(4)]
    _refresh_book(path, ["Region", "Units"], rows)
    controller = _controller(qapp, root)
    seen = _import(qapp, controller, path, lambda d: None, expected_kind="excel")
    assert seen["result"] is True, seen["messages"]
    return controller, path, rows


def test_refresh_that_renames_a_typed_column_fails_with_the_column_named_and_keeps_the_last_good_data(qapp, root):
    controller, path, rows = _load_sales(qapp, root)
    before = _tables(controller)["Sales"]
    assert before["headers"] == ["Region", "Units"]
    _refresh_book(path, ["Area", "Units"], rows)  # the header Region is renamed on disk
    messages = _refresh_all(qapp, controller)
    assert any("The column 'Region' of the table wasn't found." in m for m in messages), messages
    after = _tables(controller)["Sales"]
    assert after["headers"] == ["Region", "Units"]
    assert [[r["Region"], r["Units"]] for r in after["rows"]] == [[a, b] for a, b in rows]
    # the error stays on the source: a later good file refreshes it again
    _refresh_book(path, ["Region", "Units"], rows + [["North", 99]])
    assert _refresh_all(qapp, controller) == []
    assert len(_tables(controller)["Sales"]["rows"]) == len(rows) + 1


def test_refresh_that_adds_a_column_still_works_for_a_new_import(qapp, root):
    controller, path, rows = _load_sales(qapp, root)
    _refresh_book(path, ["Region", "Units", "Notes"], [row + ["n"] for row in rows])
    assert _refresh_all(qapp, controller) == []
    assert _tables(controller)["Sales"]["headers"] == ["Region", "Units", "Notes"]


def test_a_saved_project_without_import_rules_refreshes_a_renamed_header_as_before(qapp, root):
    controller, path, rows = _load_sales(qapp, root)
    for source in controller._project["data_sources"]:
        source.pop("import_rules", None)  # a project saved before UX4.1: rules 1
    _refresh_book(path, ["Area", "Units"], rows)
    assert _refresh_all(qapp, controller) == []
    assert _tables(controller)["Sales"]["headers"] == ["Area", "Units"]


# ------------------------------------------------------------------ DT-019: http:// for the local machine only

CSV_ROWS = [[REGIONS[i % 4], i + 1] for i in range(5)]


def _serve_csv(root: Path):
    import functools
    import http.server
    import threading

    (root / "served.csv").write_text("Region,Units\n" + "".join(f"{a},{b}\n" for a, b in CSV_ROWS), encoding="utf-8")
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(root))
    handler.log_message = lambda *a, **k: None  # type: ignore[attr-defined]
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def test_http_is_accepted_for_localhost_only_and_never_with_credentials():
    from analytics_studio.web_import import WebImportError, is_local_http_url, validate_web_url

    assert validate_web_url("http://127.0.0.1:8080/a.csv") == "http://127.0.0.1:8080/a.csv"
    assert validate_web_url("http://localhost/a.csv?x=1") == "http://localhost/a.csv?x=1"
    assert validate_web_url("http://[::1]:9/a.csv") == "http://[::1]:9/a.csv"
    assert validate_web_url("https://data.example.test/a.csv") == "https://data.example.test/a.csv"
    for bad in (
        "http://data.example.test/a.csv",
        "http://127.0.0.1.evil.test/a.csv",
        "http://192.168.1.5/a.csv",
        "http://user:pw@127.0.0.1/a.csv",
        "http://127.0.0.1/a.csv#frag",
        "ftp://127.0.0.1/a.csv",
    ):
        with pytest.raises(WebImportError):
            validate_web_url(bad)
    assert is_local_http_url("http://localhost:3/x") and not is_local_http_url("https://localhost/x")
    assert not is_local_http_url("http://example.test/x")


def test_a_redirect_never_leaves_a_local_http_address_for_a_remote_http_one_nor_comes_from_a_remote_one():
    from urllib.request import Request

    from analytics_studio import web_import

    handler = web_import._HttpsOnlyRedirectHandler()
    with pytest.raises(web_import.WebImportError):
        handler.redirect_request(Request("http://127.0.0.1:5/a"), None, 302, "Found", {}, "http://data.example.test/b")
    with pytest.raises(web_import.WebImportError):
        handler.redirect_request(Request("https://data.example.test/a"), None, 302, "Found", {}, "http://127.0.0.1:5/b")
    assert handler.redirect_request(Request("http://127.0.0.1:5/a"), None, 302, "Found", {}, "http://127.0.0.1:5/b") is not None


def test_web_dialog_loads_a_local_http_csv_and_says_it_is_not_encrypted(qapp, root):
    from analytics_studio.web_import_dialog import WebImportDialog

    server = _serve_csv(root)
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}/served.csv"
        dialog = WebImportDialog()
        dialog.show()
        assert not dialog.insecure_label.isVisible()
        QTest.keyClicks(dialog.url_edit, url)
        _spin(qapp)
        assert dialog.insecure_label.isVisible()
        assert dialog.insecure_label.text() == "This address is not encrypted (local only)"
        QTest.mouseClick(dialog.connect_button, Qt.MouseButton.LeftButton)
        _spin(qapp, 20)
        assert dialog.object_combo.count() == 1, dialog.status_label.text()
        assert dialog.preview_model.rowCount() == len(CSV_ROWS)
        SHOT_DIR.mkdir(parents=True, exist_ok=True)
        assert dialog.grab().save(str(SHOT_DIR / "dt019_web_local_http_light.png"))
        QTest.mouseClick(dialog.import_button, Qt.MouseButton.LeftButton)
        _spin(qapp, 20)
        assert dialog.result() == QDialog.DialogCode.Accepted
        assert dialog.url == url
        assert [[r["Region"], r["Units"]] for r in dialog.candidate.rows] == [[a, str(b)] for a, b in CSV_ROWS]  # a CSV cell is text
        dialog.url_edit.setText("https://data.example.test/a.csv")
        _spin(qapp)
        assert not dialog.insecure_label.isVisible()
    finally:
        server.shutdown()


def test_web_dialog_refuses_a_remote_http_address_with_the_https_message(qapp):
    from analytics_studio.web_import_dialog import WebImportDialog

    dialog = WebImportDialog()
    dialog.url_edit.setText("http://data.example.test/a.csv")
    dialog._connect()
    assert "HTTPS" in dialog.status_label.text()
    assert dialog.object_combo.count() == 0


# ------------------------------------------------------------------ DT-020: Source and Navigation for Parquet, JSON, XML, SQLite

import json  # noqa: E402
from tests.hide_windows import hide_new_windows  # noqa: F401  (autouse)

DT20_ROWS = [{"Region": REGIONS[i % 4], "Units": i + 1} for i in range(3)]


def _dt20_files(root: Path) -> dict[str, Path]:
    import pyarrow as pa
    import pyarrow.parquet as pq

    files = {"parquet": root / "t.parquet", "json": root / "t.json", "xml": root / "t.xml", "sqlite": root / "t.sqlite"}
    pq.write_table(pa.table({"Region": [r["Region"] for r in DT20_ROWS], "Units": [r["Units"] for r in DT20_ROWS]}), files["parquet"])
    files["json"].write_text(json.dumps(DT20_ROWS), encoding="utf-8")
    files["xml"].write_text(
        "<rows>" + "".join(f"<row><Region>{r['Region']}</Region><Units>{r['Units']}</Units></row>" for r in DT20_ROWS) + "</rows>",
        encoding="utf-8",
    )
    con = sqlite3.connect(files["sqlite"])
    con.execute("CREATE TABLE sales (Region TEXT, Units INTEGER)")
    con.executemany("INSERT INTO sales VALUES (?, ?)", [(r["Region"], r["Units"]) for r in DT20_ROWS])
    con.commit()
    con.close()
    return files


def _expected_m(kind: str, path: Path) -> list[tuple[str, str]]:
    quoted = '"' + str(path.resolve()).replace('"', '""') + '"'
    return {
        "parquet": [("Source", f"Parquet.Document(File.Contents({quoted}))"), ("Navigation", "Source")],
        "json": [("Source", f"Json.Document(File.Contents({quoted}))"), ("Navigation", "Table.FromRecords(Source)")],
        "xml": [("Source", f"Xml.Tables(File.Contents({quoted}))"), ("Navigation", "Source{0}[Table]")],
        "sqlite": [
            ("Source", f"Sqlite.Database(File.Contents({quoted}), [CreateNavigationProperties=true])"),
            ("Navigation", 'Source{[Name="sales",Kind="Table"]}[Data]'),
        ],
    }[kind]


def _editor_labels(controller) -> tuple[list[str], str]:
    """Open Transform Data on the loaded table; return the step list and the Advanced Editor text (Done applied unchanged)."""
    from analytics_studio.local_table_dialogs import TransformDataDialog
    from analytics_studio.power_query_m import PowerQueryMEditorDialog

    out: dict = {}

    def editor_exec(dialog) -> int:
        out["labels"] = [dialog.step_list.item(i).text() for i in range(dialog.step_list.count())]

        def advanced_exec(editor) -> int:
            out["m"] = editor.editor.toPlainText()
            editor.done_button.click()
            out["advanced_result"] = int(editor.result())
            return int(editor.result())

        with patch.object(PowerQueryMEditorDialog, "exec", advanced_exec):
            dialog._open_advanced_editor()
        out["labels_after"] = [dialog.step_list.item(i).text() for i in range(dialog.step_list.count())]
        out["steps_after"] = list(dialog._steps)
        return int(QDialog.DialogCode.Rejected)

    with patch.object(TransformDataDialog, "exec", new=editor_exec), patch(
        "analytics_studio.controller.QMessageBox.warning", new=lambda *a, **k: 0
    ), patch("analytics_studio.controller.QMessageBox.critical", new=lambda *a, **k: 0):
        controller.transform_data_dialog()
    return out["labels"], out


@pytest.mark.parametrize("kind", ["parquet", "json", "xml", "sqlite"])
def test_a_new_import_shows_source_and_navigation_and_the_advanced_editor_applies_them_unchanged(qapp, root, kind):
    pytest.importorskip("pyarrow")
    path = _dt20_files(root)[kind]
    controller = _controller(qapp, root)
    seen = _import(qapp, controller, path, lambda d: None, expected_kind=kind)
    assert seen["result"] is True, seen["messages"]
    labels, out = _editor_labels(controller)
    assert labels == ["Source", "Navigation"]
    expected = _expected_m(kind, path)
    for name, rhs in expected:
        assert f"    {name} = {rhs}" in out["m"], out["m"]
    assert out["labels_after"] == ["Source", "Navigation"] and out["steps_after"] == []
    table = _tables(controller)[next(iter(_tables(controller)))]
    assert [(r["Region"], int(r["Units"])) for r in table["rows"]] == [(r["Region"], r["Units"]) for r in DT20_ROWS]


@pytest.mark.parametrize("kind", ["parquet", "json", "xml", "sqlite"])
def test_a_saved_query_without_the_key_keeps_its_step_list_and_a_new_one_keeps_it_after_save_and_reopen(qapp, root, kind):
    pytest.importorskip("pyarrow")
    path = _dt20_files(root)[kind]
    controller = _controller(qapp, root)
    _import(qapp, controller, path, lambda d: None, expected_kind=kind)
    saved = root / "p.npa"
    assert controller._save_to(saved)
    reopened = _controller(qapp, root)
    assert reopened.open_project_path(saved)
    assert _editor_labels(reopened)[0] == ["Source", "Navigation"]
    # a project saved before this change has no import_steps key: the query shows no generated rows, as before
    old = _controller(qapp, root)
    _import(qapp, old, path, lambda d: None, expected_kind=kind)
    for source in old._project["data_sources"]:
        source.pop("import_steps", None)
    assert old._save_to(root / "old.npa")
    old_reopened = _controller(qapp, root)
    assert old_reopened.open_project_path(root / "old.npa")
    assert _editor_labels(old_reopened)[0] == []
    assert _tables(old_reopened) == _tables(old)


def test_transform_path_import_gets_source_and_navigation_for_parquet(qapp, root):
    pytest.importorskip("pyarrow")
    from transfer_sweep import Harness

    path = _dt20_files(root)["parquet"]
    harness = Harness()
    seen = harness.run(harness.controller(), path, kind="parquet", action="transform")
    labels = next(iter(seen["queries"].values()))["labels"]
    assert labels == ["Source", "Navigation"]


def test_ticking_two_sheets_and_a_table_then_transform_data_stages_each_with_the_import_steps(qapp, root):
    path = _book(root)
    controller = _controller(qapp, root)
    staged: dict = {}

    def fake_transform(self, pending_source=None, pending_sources=None, **kwargs):
        staged["sources"] = pending_sources
        return True

    def drive(dialog):
        _click_select_multiple(qapp, dialog)
        _click_tick(qapp, dialog, "Data", "Sheet")
        _click_tick(qapp, dialog, "My Sheet", "Sheet")
        _click_tick(qapp, dialog, "SalesTable", "Table")

    with patch.object(type(controller), "transform_data_dialog", new=fake_transform):
        seen = _import(qapp, controller, path, drive, action="transform", expected_kind="excel")
    assert seen["result"] is True, seen["messages"]
    records = {record["query_name"]: record for _cand, record in staged["sources"]}
    assert set(records) == {"Data", "My Sheet", "SalesTable"}
    for name in ("Data", "My Sheet"):  # a sheet starts from raw rows with Promoted Headers and Changed Type, as before
        assert records[name]["parser_options"].get("raw_rows") is True
        assert [step["op"] for step in records[name]["transform_steps"]] == ["promote_headers", "transform_column_types"]
    assert records["SalesTable"]["parser_options"]["range_ref"] == "A1:B7"
    assert records["SalesTable"]["transform_steps"] == []
