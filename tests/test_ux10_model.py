"""UX10.3: a measure in a matrix over related tables, a related column in a Table, Rename in the Data pane, a large-file card.

The real app offscreen. Values are plain Python on the synthetic rows. Pictures go to UX10_3_PNG_DIR.
"""

from __future__ import annotations

import os
import sys
import tempfile
from collections import defaultdict
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent))

import pytest
from PySide6.QtCore import QSettings

import test_ux6_analytics as ux6
import test_ux8_tooltip_pages as ux85
from analytics_studio.controller import StudioController
from analytics_studio.file_import import parse_file
from analytics_studio.relationships import RELATIONSHIP_VERSION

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
    for palette in ("dark", "light"):  # the report canvas has one theme: both pictures are the same
        assert win.window.grabWindow().save(str(PNG_DIR / f"{name}_{palette}.png"))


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
