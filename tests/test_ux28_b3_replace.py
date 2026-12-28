"""UX28.B3 OI-718: Replace Values on a date/time column writes the column's spelling on a small and a large table.
Expected values are plain Python: the typed moment, written with the separator the column's cells use."""

import pytest
from PySide6.QtWidgets import QApplication

from test_ux24_b2_cleaning import large_column, make_controller, model_types, wait

MOMENT = ("2026-02-01", "10:00:00")


@pytest.mark.parametrize("cells_sep", [" ", "T"])
@pytest.mark.parametrize("typed_sep", [" ", "T"])
def test_large_replacement_takes_the_column_spelling(tmp_path, cells_sep, typed_sep):
    QApplication.instance() or QApplication(["ux28 b3"])
    cells = [f"2026-01-05{cells_sep}08:30:00", f"2026-01-06{cells_sep}09:00:00", ""]
    c, sid = make_controller(tmp_path, ["V", "W"], [[cells[i % 3], "1"] for i in range(30)])
    if model_types(c)["V"] != "datetime":
        assert c.convertStoreColumnType(sid, "V", "datetime"), c.statusMessage
        wait(c)
    assert c.replaceStoreValue(sid, "V", cells[0], typed_sep.join(MOMENT)), c.statusMessage
    wait(c)
    assert large_column(c, "V")[:2] == [cells_sep.join(MOMENT), cells[1]]
