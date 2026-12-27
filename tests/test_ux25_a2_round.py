"""UX25.A2 OI-611: decimal number to Whole number on a large table rounds half to even (saved answer c0609)."""
from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from analytics_studio.power_query_values import is_cell_error
from analytics_studio import transformations
from analytics_studio.file_import import ImportCandidate
from tests.store_value_menu_support import make_controller, record, wait_for_job
from ux25_b1_options import new_import_options

CELLS = ["2.5", "-2.5", "3.5", "-3.5", "0.5", "-0.5", "1.50", "-2.25", "2.51", "2.49999999999999999999", "10.0",
         "0.0", "-7.999", "4", "", "9223372036854775806.5", "99999999999999999999.5", "-99999999999999999999.5"]


@pytest.fixture(autouse=True)
def _qt():
    from PySide6.QtWidgets import QApplication

    yield QApplication.instance() or QApplication(["a2"])


def expected(cell: str):
    """Plain Python on the exact decimal: None for a blank, "ERR" when the whole number is out of range."""
    if not cell:
        return None
    value = round(Decimal(cell))
    return str(value) if -(2 ** 63) <= value < 2 ** 63 else "ERR"


def large_cells(controller, column: str):
    table = record(controller)["table"]
    with controller._project_store.read_lease() as store:
        mark = f"__failed:{column}"
        found = store.execute("SELECT count(*) FROM information_schema.columns WHERE table_name = ? AND column_name = ?",
                              [table, mark])
        flag = f'"{mark}"' if found[0][0] else "NULL"
        rows = store.execute(f'SELECT CAST("{column}" AS VARCHAR), {flag} FROM "{table}" ORDER BY "__rn"')
    return ["ERR" if failed else value for value, failed in rows]


def test_decimal_to_whole_number_rounds_half_to_even(tmp_path: Path) -> None:
    rows = [[str(i), cell] for i, cell in enumerate(CELLS)]
    controller, sid = make_controller(tmp_path, ["Id", "V"], rows)
    try:
        assert controller._active_store_candidate.model_types["V"] == "decimal_number"
        assert controller.convertStoreColumnType(sid, "V", "whole_number"), controller.statusMessage
        wait_for_job(controller)
        assert controller._active_store_candidate.model_types["V"] == "whole_number", controller.statusMessage
        assert large_cells(controller, "V") == [expected(c) for c in CELLS]
    finally:
        controller._close_project_store()


def test_the_small_table_gives_the_same_cells() -> None:
    candidate = ImportCandidate(kind="csv", headers=["V"], rows=[{"V": c} for c in CELLS],
                                options=new_import_options(), notices=[])
    result = transformations.apply_transformations(
        candidate, [{"op": "convert_type", "column": "V", "type": "whole_number"}],
        initial_types={"V": "decimal_number"})
    small = ["ERR" if is_cell_error(r["V"]) else None if r["V"] is None else str(r["V"]) for r in result.rows]
    assert small == [expected(c) for c in CELLS]


CHANGED = "Changed the type of 'V' to Whole number"
NOTE = (" values could not be converted and are now empty"
        " (forms that depend on a regional setting, such as 1.000,50, are not converted yet)")


@pytest.mark.parametrize("cells, said", [
    (["2.5", "99999999999999999999.5", "-3.5"], f"{CHANGED}; 1 of 3{NOTE}; 3 rows left."),
    (["99999999999999999999.5", "-99999999999999999999.5", ""], f"{CHANGED}; 2 of 2{NOTE}; 3 rows left."),
    (["2.5", "-3.5", ""], f"{CHANGED}; 3 rows left."),
])
def test_the_status_counts_the_out_of_range_cells(tmp_path: Path, cells: list, said: str) -> None:
    rows = [[str(i), cell] for i, cell in enumerate(cells)]
    controller, sid = make_controller(tmp_path, ["Id", "V"], rows)
    try:
        assert controller.convertStoreColumnType(sid, "V", "whole_number"), controller.statusMessage
        wait_for_job(controller)
        assert controller.statusMessage == said
        assert large_cells(controller, "V") == [expected(c) for c in cells]
    finally:
        controller._close_project_store()
