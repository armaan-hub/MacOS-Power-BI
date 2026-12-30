"""UX34.A2 OI-824: Change Type reads amounts as Power BI does (answers: tests/ux34_change_type_answers.json)."""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]

from PySide6.QtCore import QSettings  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from analytics_studio.controller import StudioController  # noqa: E402
from test_ux22_a2_mixed import _edit, _import  # noqa: E402
from ux28_b4_large_pair import column, pair, settle  # noqa: E402

LOST = "values in {!r} could not be converted and are now empty"
HINT = "Amounts with AED: use Change Type, Using Locale, en-AE."


def _small(text: str) -> StudioController:
    app = QApplication.instance() or QApplication([])
    folder = Path(tempfile.mkdtemp())
    path = folder / "sales.csv"
    path.write_text(text, encoding="utf-8")
    c = StudioController(app, QSettings(str(folder / "s.ini"), QSettings.Format.IniFormat))
    c._effective_app_data_dir = lambda: str(folder)
    with patch("analytics_studio.controller.QMessageBox"):
        _import(c, path)
    return c


def test_words_after_change_type_count_lost_cells_not_blanks():
    for cells, lost in ((["1", "2", ""], 0), (["1", "x", ""], 1), (["y", "1", "x", ""], 2)):
        c = _small("id,c\n" + "".join(f"{i},{v}\n" for i, v in enumerate(cells)))
        if c._active_column_type_map()["c"] != "text":
            assert c.setColumnType("c", "text"), c.statusMessage
        assert c.setColumnType("c", "decimal_number"), c.statusMessage
        if lost:
            assert f"; {lost} of {len(cells) - 1} " + LOST.format("c") in c.statusMessage, c.statusMessage
        else:
            assert "could not be converted" not in c.statusMessage
        assert HINT not in c.statusMessage


def test_words_name_en_ae_when_an_aed_cell_is_lost():
    c = _small("id,c\n1,AED 5\n2,7\n")
    assert c.setColumnType("c", "whole_number"), c.statusMessage
    assert "1 of 2 " + LOST.format("c") in c.statusMessage and HINT in c.statusMessage, c.statusMessage


def test_words_after_close_and_apply_two_columns_rename_and_later_steps():
    c = _small("id,c,d\n1,x,y\n2,7,z\n3,8,4\n")
    _edit(c, [{"op": "convert_type", "column": "c", "type": "decimal_number"},
              {"op": "convert_type", "column": "d", "type": "whole_number"},
              {"op": "rename_column", "column": "c", "new_name": "e"}])
    assert "; 1 of 3 " + LOST.format("e") in c.statusMessage, c.statusMessage
    assert "; 2 of 3 " + LOST.format("d") in c.statusMessage, c.statusMessage
    _edit(c, [{"op": "rename_column", "column": "d", "new_name": "f"}])  # a later step says nothing about old ones
    assert "could not be converted" not in c.statusMessage, c.statusMessage


def test_words_after_refresh_with_an_unreadable_cell():
    c = _small("id,c\n1,5\n2,7\n")
    assert c.setColumnType("c", "decimal_number"), c.statusMessage
    Path(c._project["data_sources"][0]["path"]).write_text("id,c\n1,5\n2,oops\n", encoding="utf-8")
    with patch("analytics_studio.controller.QMessageBox"):
        c.refresh_source()
    assert "; 1 of 2 " + LOST.format("c") in c.statusMessage, c.statusMessage
