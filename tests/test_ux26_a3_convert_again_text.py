"""UX26.A3 OI-631: a converted column of a large table converts again, to Text.

Expected texts: the en-US text of the value (tests/pq_change_type_answers.json c0501, c0537, c0543, c0561)."""
from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication

from store_convert_types_support import convert, make_controller, record, store_cells

HEADERS = ["n", "v"]
_APP = QApplication.instance() or QApplication([])
CASES = {
    "whole_number": (["007", "-3", "", "12"], ["7", "-3", None, "12"]),
    "decimal_number": (["1234.50", "-0.0", "", "2.25"], ["1234.5", "0", None, "2.25"]),
    "date": (["2024-01-05", "2024-12-31", "", "2026-03-02"], ["1/5/2024", "12/31/2024", None, "3/2/2026"]),
    "datetime": (["2024-01-05T13:45:30", "2024-12-31T00:00:00", "", "2026-03-02T09:05:00"],
                 ["1/5/2024 1:45:30 PM", "12/31/2024 12:00:00 AM", None, "3/2/2026 9:05:00 AM"]),
    "boolean": (["true", "FALSE", "", "True"], ["true", "false", None, "true"]),
}


# OI-762: what setColumnType(first) then setColumnType(text) gives on a SMALL table (ux30_data/OI-762_cases_run.py)
AGAIN = {
    "whole_number": ["007", "-3", None, "12"],
    # this fixture imports with empty options (no power_bi_typed), so the Text step is not marked pbi_text: the number's
    # text "0", the same as before OI-762 (CASES). A new typed import writes "-0" on both sizes (OI-762_cases_run.py)
    "decimal_number": CASES["decimal_number"][1],
    "date": ["1/5/2024", "12/31/2024", None, "3/2/2026"],
    "datetime": ["1/5/2024 1:45:30 PM", "12/31/2024 12:00:00 AM", None, "3/2/2026 9:05:00 AM"],
    "boolean": ["true", "false", None, "true"],
}


def _make(tmp_path: Path, values: list[str]):
    return make_controller(tmp_path, HEADERS, [[f"r{i}", v] for i, v in enumerate(values)])


def _column(controller) -> list:
    return [None if row[1] in (None, "") else row[1] for row in store_cells(controller)]


@pytest.mark.parametrize("first", CASES)
def test_a_converted_column_converts_to_text(tmp_path: Path, first: str) -> None:
    values, _converted = CASES[first]
    controller, sid = _make(tmp_path, values)
    try:
        assert convert(controller, sid, "v", first) is True, controller.statusMessage
        assert convert(controller, sid, "v", "text") is True, controller.statusMessage
        assert _column(controller) == AGAIN[first]  # OI-762: the small table's cells (the file's cell is read again)
        assert [s["type"] for s in record(controller)["derived"]["steps"]] == ["text"]
    finally:
        controller._close_project_store()


def test_a_second_type_after_error_cells_reads_the_file_again(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path, ["1", "abc", "3"])
    try:
        assert convert(controller, sid, "v", "whole_number") is True, controller.statusMessage
        assert convert(controller, sid, "v", "text") is True, controller.statusMessage
        assert _column(controller) == ["1", "abc", "3"]  # OI-762: the small table's cells
        assert len(record(controller)["derived"]["steps"]) == 1
        assert convert(controller, sid, "v", "decimal_number") is True, controller.statusMessage
        assert _column(controller) == ["1", None, "3"]
    finally:
        controller._close_project_store()
