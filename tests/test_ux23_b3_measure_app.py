"""UX23.B3 OI-416: a measure that was refused for its number-type test of a conditional is accepted by the real controller and shows its value
in a card and in a small table. Power BI answer of the expression: the saved one behind tests/test_ux23_b3_taken_branch.py."""
from __future__ import annotations

import tempfile
from pathlib import Path

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

from analytics_studio.controller import StudioController
from analytics_studio.inline_data import parse_pasted_table

FACTS = ("Sales,Quantity,Region,Note\n10.5,2,East,Paid\n20,3,West,\n-1.5,1,East,Paid\n"
         ",4,North,Late\n0,0,West,Paid\n2.5,5,East,")


def test_the_measure_shows_its_value_in_a_card_and_a_table():
    app = QApplication.instance() or QApplication(["Analytics Studio tests"])
    with tempfile.TemporaryDirectory() as folder:
        controller = StudioController(app, QSettings(str(Path(folder) / "settings.ini"), QSettings.Format.IniFormat))
        assert controller._commit_inline(parse_pasted_table(FACTS, name="Facts"))
        assert controller.create_measure("Kind", "ISDOUBLE(IF(TRUE(),MIN(Facts[Sales]),TRUE()))")
        assert controller.modelMeasures[-1]["value"] == "True"
        controller.add_visual("card", "Kind card", 14, 14, 120, 80)
        controller.add_field_to_well("Fields", "__dax_measure__:Kind")
        assert controller.visualCardData("Kind card")["value"] == "True"
        controller.add_visual("table", "Kind table", 14, 114, 300, 200)
        controller.add_field_to_well("Fields", "Region")
        controller.add_field_to_well("Fields", "__dax_measure__:Kind")
        # plain Python: East and West hold a Sales value (a double), North holds none (a BLANK branch answers False)
        assert [row["values"] for row in controller.visualTableData("Kind table")["rows"]] == [["East", "True"], ["West", "True"], ["North", "False"]]
