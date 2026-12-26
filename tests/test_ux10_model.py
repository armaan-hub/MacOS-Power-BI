"""UX10.3: a measure in a matrix over related tables, a related column in a Table, Rename in the Data pane, a large-file card.

The real app offscreen. Values are plain Python on the synthetic rows. Pictures go to UX10_3_PNG_DIR.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
from collections import defaultdict
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent))

import pytest
from PySide6.QtCore import QSettings, Qt
from PySide6.QtTest import QTest

import test_ux6_analytics as ux6
import test_ux8_tooltip_pages as ux85
from analytics_studio.controller import StudioController
from analytics_studio.file_import import parse_file
from analytics_studio.relationships import RELATIONSHIP_VERSION
from tests.hide_windows import hide_new_windows  # noqa: F401  (autouse)

PNG_DIR = Path(os.environ.get("UX10_3_PNG_DIR") or Path(tempfile.gettempdir()) / "ux10_3_png")

CUSTOMERS = [("C1", "Online"), ("C2", "Retail"), ("C3", "Online"), ("C4", "Retail")]
PRODUCTS = [("P1", "Hardware"), ("P2", "Software"), ("P3", "Service")]
# customer, product, amount, units
ORDERS = [
    ("C1", "P1", 10, 2), ("C1", "P2", 7, 1), ("C2", "P1", 5, 5), ("C2", "P3", 8, 4), ("C3", "P2", 3, 3),
    ("C3", "P3", 9, 1), ("C4", "P1", 12, 6), ("C4", "P2", 1, 1),
]


def _load(controller: StudioController, tmp: Path, name: str, header: str, rows) -> str:
    source = tmp / f"{name}.csv"
    source.write_text(header + "\n" + "".join(",".join(str(v) for v in r) + "\n" for r in rows), encoding="utf-8")
    assert controller._commit_import(source, parse_file(source)), controller.statusMessage
    return next(str(t["id"]) for t in controller._project["model"]["tables"] if t["name"] == name)


def _relate(controller: StudioController, one: str, one_column: str, many: str, many_column: str, cross: str = "single") -> None:
    relationships = controller._project["model"].setdefault("relationships", [])
    relationships.append({
        "id": f"rel{len(relationships)}", "relationship_version": RELATIONSHIP_VERSION, "from_table_id": one, "from_column": one_column, "to_table_id": many,
        "to_column": many_column, "from": f"{one}[{one_column}]", "to": f"{many}[{many_column}]",
        "cardinality": "one_to_many", "cross_filter_direction": cross, "is_active": True,
    })
    controller._report_filter_context_cache.clear()


def _app_controller(tmp: Path) -> StudioController:
    return StudioController(ux6._app(), QSettings(str(tmp / "u.ini"), QSettings.Format.IniFormat))


def _shot(win: "ux85._Win", name: str) -> None:
    PNG_DIR.mkdir(parents=True, exist_ok=True)
    image = win.window.grabWindow()  # the report canvas has one theme: one grab, so both files are byte-equal
    # OI-384: other workers write the same names, so save and compare files of this process, then publish them
    files = [PNG_DIR / f"{name}_{palette}.{os.getpid()}.png" for palette in ("dark", "light")]
    for file in files:
        assert image.save(str(file))
    assert files[0].read_bytes() == files[1].read_bytes()
    for file, palette in zip(files, ("dark", "light")):
        os.replace(file, PNG_DIR / f"{name}_{palette}.png")


def test_the_shot_compare_reads_only_the_files_of_its_own_grab(tmp_path: Path, monkeypatch) -> None:
    """OI-384: the three cases of one test share PNG names; another worker writing them must not change this one's check."""
    folder = tmp_path / "shots"
    monkeypatch.setitem(globals(), "PNG_DIR", folder)

    class _Image:
        def save(self, path: str) -> bool:
            Path(path).write_bytes(b"own grab")
            if "light" in Path(path).name:
                (folder / "same_dark.png").write_bytes(b"another worker's grab")
            return True

    _shot(SimpleNamespace(window=SimpleNamespace(grabWindow=_Image)), "same")
    assert [(folder / f"same_{p}.png").read_bytes() for p in ("dark", "light")] == [b"own grab"] * 2


def _use(controller: StudioController, table_id: str) -> None:
    assert controller.selectTable(table_id), controller.statusMessage


# ---- B1: a DAX measure in a matrix whose Rows / Columns come from related tables --------------------------------------
def _star(tmp: Path, orders=ORDERS):
    controller = _app_controller(tmp)
    ids = {
        "orders": _load(controller, tmp, "orders", "CustomerID,ProductID,Amount,Units", orders),
        "customers": _load(controller, tmp, "customers", "CustomerID,Segment", CUSTOMERS),
        "products": _load(controller, tmp, "products", "ProductID,Category", PRODUCTS),
    }
    _relate(controller, ids["customers"], "CustomerID", ids["orders"], "CustomerID")
    _relate(controller, ids["products"], "ProductID", ids["orders"], "ProductID")
    controller.setCurrentView("Report")
    _use(controller, ids["orders"])
    assert controller.create_measure("Total", "SUM(orders[Amount])", home_table_id=ids["orders"]), controller.statusMessage
    assert controller.create_measure(
        "PerUnit", "DIVIDE(SUM(orders[Amount]), SUM(orders[Units]))", home_table_id=ids["orders"],
    ), controller.statusMessage
    return controller, ids


def _matrix(controller: StudioController, ids: dict, measure: str) -> dict:
    controller.add_visual("matrix", "m", 20, 20, 600, 320)
    controller.selectVisual("m")
    controller.set_visual_property("matrix_row_subtotals", True)
    controller.set_visual_property("matrix_column_subtotals", True)
    _use(controller, ids["customers"])
    controller.add_field_to_well("Rows", "Segment")
    _use(controller, ids["products"])
    controller.add_field_to_well("Columns", "Category")
    _use(controller, ids["orders"])
    controller.add_field_to_well("Values", f"__dax_measure__:{measure}")
    data = controller.visualMatrixData("m")
    header = data["columns"]
    return {(row["values"][0], header[i]): row["values"][i] for row in data["rows"] for i in range(1, len(header))}


def _expected(measure, orders=ORDERS) -> dict:
    segment, category = dict(CUSTOMERS), dict(PRODUCTS)
    groups: dict[tuple[str, str], list] = defaultdict(list)
    for order in orders:
        s, c = segment.get(order[0], "(null)"), category[order[1]]
        for key in ((s, c), (s, "Total"), ("Total", c), ("Total", "Total")):
            groups[key].append(order)
    return {key: measure(rows) for key, rows in groups.items()}


def _numbers(cells: dict) -> dict:
    return {key: float(str(value).replace(",", "")) for key, value in cells.items() if value != ""}


@pytest.mark.parametrize("name, measure", [
    ("Total", lambda rows: sum(r[2] for r in rows)),
    ("PerUnit", lambda rows: sum(r[2] for r in rows) / sum(r[3] for r in rows)),  # a ratio: a sum of cells would be wrong
])
def test_b1_matrix_over_two_related_tables_evaluates_the_measure_in_each_cell(tmp_path: Path, name, measure) -> None:
    controller, ids = _star(tmp_path)
    got = _numbers(_matrix(controller, ids, name))
    assert got == pytest.approx(_expected(measure), abs=0.006), controller.statusMessage
    win = ux85._Win(controller)
    _shot(win, f"b1_matrix_{name}")


def test_b1_blank_member_of_a_related_axis_holds_the_unmatched_rows(tmp_path: Path) -> None:
    orders = [*ORDERS, ("C9", "P1", 100, 1)]
    controller, ids = _star(tmp_path, orders)
    got = _numbers(_matrix(controller, ids, "Total"))
    assert got == pytest.approx(_expected(lambda rows: sum(r[2] for r in rows), orders), abs=0.006), got


# ---- D75: a related table's number column in a Table, over a bridge --------------------------------------------------
ACCOUNTS = [("A1", 100), ("A2", 250), ("A3", 40)]
PEOPLE = [("P1", "Ann"), ("P2", "Bo"), ("P3", "Cy")]
BRIDGE = [("P1", "A1"), ("P1", "A2"), ("P2", "A2"), ("P3", "A3")]  # A2 is a joint account


def _bridge(tmp: Path):
    controller = _app_controller(tmp)
    ids = {
        "accounts": _load(controller, tmp, "accounts", "AccountID,Balance", ACCOUNTS),
        "people": _load(controller, tmp, "people", "PersonID,Name", PEOPLE),
        "bridge": _load(controller, tmp, "bridge", "PersonID,AccountID", BRIDGE),
    }
    _relate(controller, ids["people"], "PersonID", ids["bridge"], "PersonID")
    _relate(controller, ids["accounts"], "AccountID", ids["bridge"], "AccountID", cross="both")
    controller.setCurrentView("Report")
    return controller, ids


def _table(controller: StudioController, ids: dict, fields) -> tuple[dict, list]:
    controller.add_visual("table", "t", 20, 20, 420, 260)
    controller.selectVisual("t")
    for table, field in fields:
        _use(controller, ids[table])
        controller.add_field_to_well("Fields", field)
    controller.set_visual_property("table_totals", True)
    data = controller.visualTableData("t")
    assert not data.get("error"), data
    at = {name: data["columns"].index(name) for name in data["columns"]}
    value = next(name for name in at if name != "Name")
    rows = {row["values"][at["Name"]]: float(row["values"][at[value]].replace(",", "")) for row in data["rows"]}
    cells = controller.visualTableTotals("t").get("cells", [])
    return rows, cells


def _balances() -> dict:
    balance, name = dict(ACCOUNTS), dict(PEOPLE)
    out: dict[str, float] = defaultdict(float)
    for person, account in BRIDGE:
        out[name[person]] += balance[account]
    return dict(out)


@pytest.mark.parametrize("order", [
    [("people", "Name"), ("accounts", "Balance")], [("accounts", "Balance"), ("people", "Name")],
])
def test_d75_related_column_is_summed_per_group_and_the_total_counts_a_joint_account_once(tmp_path: Path, order) -> None:
    controller, ids = _bridge(tmp_path)
    rows, cells = _table(controller, ids, order)
    assert rows == _balances(), controller.statusMessage
    total = sum(v for _a, v in ACCOUNTS)
    assert total != sum(_balances().values())  # the joint account makes a sum of rows wrong
    assert "Total" in cells and total in [float(c.replace(",", "")) for c in cells if c != "Total"], cells
    win = ux85._Win(controller)
    _shot(win, f"d75_table_{order[0][0]}_first")


def test_d75_the_same_with_a_dax_measure(tmp_path: Path) -> None:
    controller, ids = _bridge(tmp_path)
    assert controller.create_measure("Held", "SUM(accounts[Balance])", home_table_id=ids["accounts"]), controller.statusMessage
    rows, cells = _table(controller, ids, [("people", "Name"), ("accounts", "__dax_measure__:Held")])
    assert rows == _balances(), controller.statusMessage
    assert cells[0] == "Total" and float(cells[1].replace(",", "")) == sum(v for _a, v in ACCOUNTS), cells


# ---- D81: Rename a field in use ---------------------------------------------------------------------------------------
SALES = [("North", 10), ("South", 7), ("North", 5), ("East", 8)]


def _sales(tmp: Path):
    controller = _app_controller(tmp)
    table = _load(controller, tmp, "sales", "Region,Amount", SALES)
    controller.setCurrentView("Report")
    assert controller.create_measure("Total", "SUM(sales[Amount])", home_table_id=table), controller.statusMessage
    assert controller.create_measure("Twice", "[Total] * 2", home_table_id=table), controller.statusMessage
    controller.add_visual("column", "chart", 20, 20, 420, 300)
    controller.add_field_to_well("X-axis", "Region")
    controller.add_field_to_well("Y-axis", "Amount")
    controller.add_visual("card", "card", 460, 20, 200, 120)
    controller.add_field_to_well("Fields", "__dax_measure__:Total")
    controller.add_visual("table", "table", 460, 160, 300, 240)
    controller.add_field_to_well("Fields", "Region")
    controller.add_field_to_well("Fields", "__dax_measure__:Twice")
    assert controller.addPageMultiValueFilterInteractive(table, "Region", "is_any_of", '["North", "South"]'), controller.statusMessage
    return controller, table


def _view(controller: StudioController) -> tuple:
    return (
        [(row["category"], row["values"][1:]) for row in controller.visualTableData("table")["rows"]],
        controller.visualCardData("card")["value"],
        [(item["label"], item["value"]) for item in controller.visualSeries("chart")],
    )


def test_d81_renaming_columns_and_a_measure_keeps_every_number_and_survives_refresh_and_reopen(tmp_path: Path) -> None:
    controller, table = _sales(tmp_path)
    before = _view(controller)
    assert before[1] not in ("", None)
    assert controller.renameField(table, "Region", "Area"), controller.statusMessage
    assert controller.renameField(table, "Amount", "Sales"), controller.statusMessage
    assert controller.renameField(table, "__dax_measure__:Total", "Turnover"), controller.statusMessage
    assert controller._headers == ["Area", "Sales"]
    expressions = {m["name"]: m["expression"] for m in controller._project["model"]["measures"]}
    assert expressions == {"Turnover": "SUM(sales[Sales])", "Twice": "[Turnover] * 2"}
    assert _view(controller) == before
    steps = controller._project["data_sources"][0]["transform_steps"]
    assert [(s["column"], s["new_name"]) for s in steps if s["op"] == "rename_column"] == [("Region", "Area"), ("Amount", "Sales")]
    controller.refresh_all_sources()
    assert _view(controller) == before, controller.statusMessage
    target = tmp_path / "renamed.npa"
    assert controller._save_to(target), controller.statusMessage
    reopened = _app_controller(tmp_path)
    assert reopened.open_project_path(target), reopened.statusMessage
    reopened.setCurrentView("Report")
    assert _view(reopened) == before


def test_d81_a_refused_rename_changes_nothing(tmp_path: Path) -> None:
    controller, table = _sales(tmp_path)
    before = deepcopy(controller._project)
    for binding, name in (("Region", "  "), ("Region", "amount"), ("Region", "Total"), ("__dax_measure__:Total", "Twice"),
                          ("__dax_measure__:Total", "Region")):
        assert not controller.renameField(table, binding, name), (binding, name)
        assert controller.statusMessage.startswith("Could not rename"), controller.statusMessage
    assert controller._project == before


def test_d81_rename_from_the_data_pane_with_real_input(tmp_path: Path) -> None:
    controller, table = _sales(tmp_path)
    win = ux85._Win(controller)
    name = win.find("reportFieldName_Region")
    assert name is not None
    QTest.mouseClick(win.window, Qt.MouseButton.RightButton, Qt.KeyboardModifier.NoModifier, win.point(name))
    win.settle(0.4)
    entry = next(i for i in win.popup_items("fieldContextMenu") if i.objectName() == "fieldMenuRename")
    QTest.mouseClick(win.window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, win.point(entry))
    win.settle(0.4)
    _shot(win, "d81_rename_box")
    for character in "Area":
        QTest.keyClick(win.window, character)
    QTest.keyClick(win.window, Qt.Key.Key_Return)
    win.settle(0.6)
    assert controller._headers == ["Area", "Amount"], controller.statusMessage
    assert win.find("reportFieldName_Area") is not None
    _shot(win, "d81_renamed")


# ---- OI-083: Keep all filters carries a Between slicer range ----------------------------------------------------------
def test_oi083_keep_all_filters_carries_a_between_slicer_range(tmp_path: Path) -> None:
    rows = [("North", 1, 10), ("North", 2, 20), ("North", 3, 40), ("North", 4, 80), ("South", 2, 5)]
    controller = _app_controller(tmp_path)
    table = _load(controller, tmp_path, "sales", "Region,Qty,Amount", rows)
    controller.setCurrentView("Report")
    controller.add_visual("column", "chart", 20, 20, 420, 300)
    controller.add_field_to_well("X-axis", "Region")
    controller.add_field_to_well("Y-axis", "Amount")
    controller.add_visual("slicer", "qty", 460, 20, 200, 200)
    controller.add_field_to_well("Fields", "Qty")
    controller.selectVisual("qty")
    controller.set_visual_property("slicerStyle", "between")
    assert controller.set_slicer_range("qty", "2", "3"), controller.statusMessage
    controller.add_page()
    target = controller._active_page_id
    controller.selectVisual("")
    assert controller.addDrillThroughField("Region"), controller.statusMessage
    controller.add_visual("card", "amount", 20, 20, 200, 120)
    controller.add_field_to_well("Fields", "Amount")
    controller.setActivePage(0)
    assert controller.drillThrough("chart", "North", target), controller.statusMessage
    want = sum(amount for region, qty, amount in rows if region == "North" and 2 <= qty <= 3)
    assert float(str(controller.visualCardData("amount")["value"]).replace(",", "")) == want, table


def test_d81_rename_keeps_a_column_format_and_is_not_blocked_by_a_look_alike_table_name(tmp_path: Path) -> None:
    controller = _app_controller(tmp_path)
    product = _load(controller, tmp_path, "Product", "Code,Price", [("A", 1250)])
    _load(controller, tmp_path, "lines", "Product,ProductID", [("A", "1")])  # names the other table only as a column
    assert controller.setColumnFormat(product, "Price", "#,0.00"), controller.statusMessage
    assert controller.renameField(product, "Price", "Cost"), controller.statusMessage
    table = next(t for t in controller._project["model"]["tables"] if t["id"] == product)
    assert table.get("column_formats") == {"Cost": "#,0.00"}, table


# ---- UX10.3 r2: a rename keeps the live selection, and never breaks or wrongly rewrites a formula ----------------------
def _number(value) -> float:
    return float(str(value).replace(",", ""))


@pytest.mark.parametrize("kind", ["slicer", "click", "synced"])
def test_r2_a_column_rename_keeps_the_selection_on_that_column(tmp_path: Path, kind: str) -> None:
    controller, table = _sales(tmp_path)
    source = "chart"
    if kind != "click":
        source = "pick"
        controller.add_visual("slicer", source, 780, 20, 200, 200)
        controller.add_field_to_well("Fields", "Region")
    if kind == "synced":
        first = controller._active_page_id
        controller.add_page()
        second = controller._active_page_id
        controller.add_visual("card", "elsewhere", 20, 20, 200, 120)
        controller.add_field_to_well("Fields", "Amount")
        controller.setActivePage(0)
        assert controller.setSlicerSync(source, second, True), controller.statusMessage
        assert first != second
    win = ux85._Win(controller)
    controller.toggle_cross_filter(source, "North")
    want = sum(amount for region, amount in SALES if region == "North")
    assert _number(controller.visualCardData("card")["value"]) == want
    assert controller.renameField(table, "Region", "Area"), controller.statusMessage
    win.settle(0.4)
    assert controller.selectedCrossFiltersForVisual(source) == ["North"]
    assert _number(controller.visualCardData("card")["value"]) == want
    if kind == "synced":
        controller.setActivePage(1)
        assert _number(controller.visualCardData("elsewhere")["value"]) == want
    _shot(win, f"r2_selection_{kind}")


def test_r2_a_rename_keeps_the_drill_level_and_the_table_sort(tmp_path: Path) -> None:
    controller = _app_controller(tmp_path)
    table = _load(controller, tmp_path, "sales", "Region,Shop,Amount", [("North", "a", 1), ("North", "b", 2), ("South", "c", 4)])
    controller.setCurrentView("Report")
    controller.add_visual("column", "chart", 20, 20, 420, 300)
    for field in ("Region", "Shop"):
        controller.add_field_to_well("X-axis", field)
    controller.add_field_to_well("Y-axis", "Amount")
    controller.add_visual("table", "list", 460, 20, 300, 240)
    controller.add_field_to_well("Fields", "Shop")
    controller.toggleVisualTableSort("list", "Shop")
    controller.toggleVisualTableSort("list", "Shop")
    controller.selectVisual("chart")
    controller.drillToNextLevel()
    win = ux85._Win(controller)
    state = controller.visualDrillState("chart")["level"]
    series = [(item["label"], item["value"]) for item in controller.visualSeries("chart")]
    assert controller.renameField(table, "Shop", "Store"), controller.statusMessage
    win.settle(0.4)
    assert controller.visualDrillState("chart")["level"] == state == 1
    assert [(item["label"], item["value"]) for item in controller.visualSeries("chart")] == series
    data = controller.visualTableData("list")
    assert (data.get("sort_column"), data.get("sort_direction")) == ("Store", "desc")
    assert [row["values"][0] for row in data["rows"]] == ["c", "b", "a"]
    _shot(win, "r2_drill_level")


def test_r2_a_rename_keeps_a_running_drill_through(tmp_path: Path) -> None:
    controller, table = _sales(tmp_path)
    controller.add_page()
    target = controller._active_page_id
    controller.selectVisual("")
    assert controller.addDrillThroughField("Region"), controller.statusMessage
    controller.add_visual("card", "detail", 20, 20, 200, 120)
    controller.add_field_to_well("Fields", "__dax_measure__:Total")
    controller.setActivePage(0)
    controller.toggle_cross_filter("chart", "North")
    assert controller.drillThrough("chart", "North", target), controller.statusMessage
    win = ux85._Win(controller)
    want = sum(amount for region, amount in SALES if region == "North")
    for binding, new in (("Region", "Area"), ("Amount", "Sales"), ("__dax_measure__:Total", "Turnover")):
        assert controller.renameField(table, binding, new), controller.statusMessage
        win.settle(0.4)
        assert controller.drillThroughActive, new
        assert _number(controller.visualCardData("detail")["value"]) == want, new
    assert controller.activeDrillThroughFilters[0]["column"] == "Area"
    _shot(win, "r2_drill_through")
    assert controller.drillThroughBack()
    assert controller.selectedCrossFiltersForVisual("chart") == ["North"]


def _two_tables(tmp: Path):
    controller = _app_controller(tmp)
    orders = _load(controller, tmp, "orders", "Amount,Units", [(10, 1), (5, 2)])
    shops = _load(controller, tmp, "shops", "Shop,Size", [("a", 1), ("b", 2)])
    controller.setCurrentView("Report")
    return controller, orders, shops


def _unchanged_refusal(controller: StudioController, table: str, *words: str) -> None:
    before = deepcopy(controller._project)
    assert not controller.renameField(table, "Amount", "Sales")
    assert controller.statusMessage.startswith("Could not rename Amount"), controller.statusMessage
    for word in words:
        assert word in controller.statusMessage, controller.statusMessage
    assert controller._project == before


@pytest.mark.parametrize("formula", [
    "SUMX(orders, [Amount])", "COUNTROWS(FILTER('orders', [Amount] > 1))",
    "SUMX(VALUES(orders[Units]), CALCULATE(SUMX(orders, [Amount])))",
])
def test_r2_a_bare_column_in_another_tables_measure_refuses_the_rename(tmp_path: Path, formula: str) -> None:
    controller, orders, shops = _two_tables(tmp_path)
    assert controller.create_measure("Elsewhere", formula, home_table_id=shops), controller.statusMessage
    controller.add_visual("card", "card", 20, 20, 200, 120)
    controller.add_field_to_well("Fields", "__dax_measure__:Elsewhere")
    win = ux85._Win(controller)
    value = controller.visualCardData("card")["value"]
    _unchanged_refusal(controller, orders, 'the measure "Elsewhere"', "orders[Amount]")
    assert controller.visualCardData("card")["value"] == value != "Error"
    _shot(win, "r2_refused_measure")


def test_r2_a_calculated_table_that_would_break_refuses_the_rename(tmp_path: Path) -> None:
    """Calculated columns refuse table functions and calculated tables are DISTINCT(table[column]) only, so a bare column
    of another table cannot be saved in either; a calculated table over the renamed table blocks the rename."""
    controller, orders, _shops = _two_tables(tmp_path)
    _use(controller, orders)
    assert controller.save_calculated_table_formula("Big", "DISTINCT(orders[Amount])") == "", controller.statusMessage
    win = ux85._Win(controller)
    _unchanged_refusal(controller, orders, "reads this table")
    _shot(win, "r2_refused_calculated_table")


def test_r2_a_bare_column_that_may_belong_to_another_table_is_not_rewritten(tmp_path: Path) -> None:
    controller, orders, _shops = _two_tables(tmp_path)
    _load(controller, tmp_path, "returns", "Amount", [(1,), (2,)])
    assert controller.create_measure("Back", "SUMX(returns, [Amount])", home_table_id=orders), controller.statusMessage
    win = ux85._Win(controller)
    _unchanged_refusal(controller, orders, 'the measure "Back"')
    _shot(win, "r2_refused_ambiguous")


def test_r2_bare_columns_of_the_home_table_and_qualified_ones_are_still_rewritten(tmp_path: Path) -> None:
    controller, orders, shops = _two_tables(tmp_path)
    assert controller.create_measure("Here", "SUMX(orders, [Amount])", home_table_id=orders), controller.statusMessage
    assert controller.create_measure("There", "SUMX(orders, orders[Amount])", home_table_id=shops), controller.statusMessage
    for name in ("Here", "There"):
        controller.add_visual("card", name, 20 if name == "Here" else 240, 20, 200, 120)
        controller.add_field_to_well("Fields", f"__dax_measure__:{name}")
    win = ux85._Win(controller)
    assert controller.renameField(orders, "Amount", "Sales"), controller.statusMessage
    win.settle(0.4)
    assert [_number(controller.visualCardData(n)["value"]) for n in ("Here", "There")] == [15, 15]
    _shot(win, "r2_rewritten")


# ---- old projects (fixture written by fix37 code) ---------------------------------------------------------------------
def test_old_fix37_project_opens_with_the_same_values_visuals_and_slicer_selection(tmp_path: Path) -> None:
    fixtures = Path(__file__).resolve().parent / "fixtures"
    for name in ("old_project.npa", "orders.csv", "customers.csv", "products.csv"):
        shutil.copy(fixtures / f"ux103_{name}", tmp_path / f"ux103_{name}")
    want = json.loads((fixtures / "ux103_old_expected_fix37.json").read_text(encoding="utf-8"))
    controller = _app_controller(tmp_path)
    assert controller.open_project_path(tmp_path / "ux103_old_project.npa"), controller.statusMessage
    controller.setCurrentView("Report")
    win = ux85._Win(controller)
    assert len(controller._project["model"]["relationships"]) == 2
    matrix, table = controller.visualMatrixData("Old matrix"), controller.visualTableData("Measure table")
    assert (matrix["columns"], [r["values"] for r in matrix["rows"]]) == (want["matrix_columns"], want["matrix_rows"])
    assert (table["columns"], [r["values"] for r in table["rows"]]) == (want["table_columns"], want["table_rows"])
    assert controller.selectedCrossFiltersForVisual("Customer slicer") == want["picked"] == ["C1"]
    assert [[v["title"], v["type"]] for v in controller._active_page()["visuals"]] == want["visuals"]
    _shot(win, "r2_old_project")


# ---- UX15.4 (OI-157) ---------------------------------------------------------------------------------------------------
def test_oi157_the_region_box_refuses_a_rename_of_its_column(tmp_path: Path) -> None:
    controller, table = _sales(tmp_path)
    controller.setRegionFilter("North")
    before = deepcopy(controller._project)
    assert not controller.renameField(table, "Region", "Area")
    assert "the Region box filters by this column" in controller.statusMessage, controller.statusMessage
    assert controller._project == before
    controller.setRegionFilter("All regions")
    assert controller.renameField(table, "Region", "Area"), controller.statusMessage


@pytest.mark.parametrize("formula", [
    "SUMX(orders, orders[Amount]) + SUMX(returns, [Amount])",
    "SUMX(returns, [Amount] + COUNTROWS(orders))",
    "SUMX(orders, SUMX(returns, [Amount]))",
])
def test_oi157_a_bare_column_of_a_third_table_does_not_refuse_the_rename(tmp_path: Path, formula: str) -> None:
    controller, orders, shops = _two_tables(tmp_path)
    _load(controller, tmp_path, "returns", "Amount", [(1,), (2,)])
    assert controller.create_measure("Mixed", formula, home_table_id=shops), controller.statusMessage
    controller.setCurrentView("Report")
    controller.add_visual("card", "card", 20, 20, 200, 120)
    controller.add_field_to_well("Fields", "__dax_measure__:Mixed")
    value = controller.visualCardData("card")["value"]
    assert controller.renameField(orders, "Amount", "Sales"), controller.statusMessage
    text = next(m["expression"] for m in controller._project["model"]["measures"] if m["name"] == "Mixed")
    assert text == formula.replace("orders[Amount]", "orders[Sales]")  # the bare [Amount] is the returns column
    assert controller.visualCardData("card")["value"] == value != "Error"


@pytest.mark.parametrize("formula", [
    "SUMX(returns, SUMX(orders, [Amount]))",
    "SUMX(returns, SUMX(FILTER(orders, [Amount] > 1), [Amount]))",
    "SUMX(returns, MAXX(VALUES(orders[Amount]), [Amount]))",
])
def test_oi157_only_the_innermost_row_context_decides_a_bare_column(tmp_path: Path, formula: str) -> None:
    """An outer iterator over another table does not bind a bare [Amount] that sits in an inner row context over the
    renamed table (or one that cannot be told): the rename is refused and nothing changes."""
    controller, orders, shops = _two_tables(tmp_path)
    _load(controller, tmp_path, "returns", "Amount", [(1,), (2,)])
    assert controller.create_measure("Nested", formula, home_table_id=shops), controller.statusMessage
    _unchanged_refusal(controller, orders, 'the measure "Nested"', "[Amount]")


@pytest.mark.parametrize("picked", ["", "C1", "C2", "C3"])
def test_oi157_old_project_values_with_every_customer_picked(tmp_path: Path, picked: str) -> None:
    fixtures = Path(__file__).resolve().parent / "fixtures"
    for name in ("old_project.npa", "orders.csv", "customers.csv", "products.csv"):
        shutil.copy(fixtures / f"ux103_{name}", tmp_path / f"ux103_{name}")
    rows = [line.split(",") for line in (fixtures / "ux103_orders.csv").read_text().split()[1:]]
    controller = _app_controller(tmp_path)
    assert controller.open_project_path(tmp_path / "ux103_old_project.npa"), controller.statusMessage
    controller.setCurrentView("Report")
    if picked != "C1":  # C1 is the saved pick: toggle it off, then pick the other value
        controller.toggle_cross_filter("Customer slicer", "C1")
        if picked:
            controller.toggle_cross_filter("Customer slicer", picked)
    assert controller.selectedCrossFiltersForVisual("Customer slicer") == ([picked] if picked else [])
    customers = [picked] if picked else ["C1", "C2", "C3"]
    matrix = controller.visualMatrixData("Old matrix")
    table = controller.visualTableData("Measure table")

    def total(customer: str, product: str = "") -> str:
        return str(sum(int(a) for c, p, a in rows if c == customer and product in ("", p)) or "")

    products = sorted({p for c, p, _a in rows if c in customers})  # a product no picked customer bought has no column
    assert matrix["columns"][:len(products) + 1] == ["CustomerID", *products], matrix
    assert [r["values"][:len(products) + 1] for r in matrix["rows"] if r["values"][0] in customers] == [
        [c, *(total(c, p) for p in products)] for c in customers], matrix
    assert [r["values"] for r in table["rows"] if r["values"][0] in customers] == [[c, total(c)] for c in customers], table
    assert {r["values"][0] for r in matrix["rows"] + table["rows"]} <= {*customers, "Total"}
