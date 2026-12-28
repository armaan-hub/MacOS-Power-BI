"""UX26.A3 OI-629: a decimal column of a large table with +3.5, spaces or 1e3 converts to Whole number.

Expected values: plain Python Decimal, halves to even (saved answer c0609), on the cells below."""
from __future__ import annotations

from decimal import ROUND_HALF_EVEN, Decimal
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication

from store_convert_types_support import convert, make_controller, store_cells

_APP = QApplication.instance() or QApplication([])
UNUSUAL = "The column holds values in a form the store cannot convert exactly yet."
CELLS = {
    "brief": ["2.5", "+3.5", " 3.5 ", "1e3"],
    "halves": ["2.5", "25e-1", "35E-1", "-4.5e0", "1.5e+2", ""],
    "digits": ["2.5", "1.2345678901234567e18", "12345678901234567.5e0", "-1e-9"],
}


def _want(cell: str) -> str:
    return "" if not cell else str(int(Decimal(cell.strip()).to_integral_value(rounding=ROUND_HALF_EVEN)))


def _run(tmp_path: Path, cells: list[str]):
    controller, sid = make_controller(tmp_path, ["n", "v"], [[f"r{i}", v] for i, v in enumerate(cells)])
    assert controller._project["model"]["tables"][0]["column_types"]["v"] == "decimal_number"
    convert(controller, sid, "v", "whole_number")
    return controller


@pytest.mark.parametrize("case", CELLS)
def test_exponent_cells_are_read_by_value(tmp_path: Path, case: str) -> None:
    controller = _run(tmp_path, CELLS[case])
    try:
        got = [row[1] or "" for row in store_cells(controller)]
        assert got == [_want(c) for c in CELLS[case]], controller.statusMessage
    finally:
        controller._close_project_store()


def test_many_exponent_cells_go_through_the_join(tmp_path: Path) -> None:
    cells = ["0.5"] + [f"{i}5e-1" for i in range(1, 600)]
    controller = _run(tmp_path, cells)
    try:
        assert [row[1] for row in store_cells(controller)] == [_want(c) for c in cells], controller.statusMessage
    finally:
        controller._close_project_store()


def test_an_exponent_too_large_to_write_out_stays_refused(tmp_path: Path) -> None:
    controller = _run(tmp_path, ["2.5", "1e45"])
    try:
        assert controller.statusMessage == UNUSUAL
        assert [row[1] for row in store_cells(controller)] == ["2.5", "1e45"]
    finally:
        controller._close_project_store()
