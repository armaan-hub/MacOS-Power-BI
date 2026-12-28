"""UX26.A3 OI-628: the note about cells too large for a whole number does not blame a regional setting.

Expected: plain Python: of 2.5, 99999999999999999999.5, -3.5 one value is beyond 64 bits."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import QApplication

from store_convert_types_support import convert, make_controller

_APP = QApplication.instance() or QApplication([])
HEAD = "Changed the type of 'v' to Whole number; "


def _said(tmp_path: Path, cells: list[str]) -> str:
    controller, sid = make_controller(tmp_path, ["n", "v"], [[f"r{i}", v] for i, v in enumerate(cells)])
    try:
        convert(controller, sid, "v", "whole_number")
        return controller.statusMessage
    finally:
        controller._close_project_store()


def test_too_large_cells_are_counted_without_the_regional_clause(tmp_path: Path) -> None:
    said = _said(tmp_path, ["2.5", "99999999999999999999.5", "-3.5"])
    assert said == HEAD + "1 of 3 values could not be converted and are now empty; 3 rows left."


def test_a_text_cell_in_another_form_keeps_the_regional_clause(tmp_path: Path) -> None:
    said = _said(tmp_path, ["2", "1.000,50", "3"])
    assert "1 of 3 values could not be converted" in said and "regional setting" in said, said
