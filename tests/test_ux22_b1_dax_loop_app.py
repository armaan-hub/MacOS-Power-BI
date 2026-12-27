"""UX22.B1 OI-031: a loop that clears a group key and another column under an outer filter answers in the real app.

Power BI answer: tests/ux21_dax_loop_answers.json (key_and_non_key_as_outer_filter).
"""
from __future__ import annotations

import json
import tempfile
from pathlib import Path

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

from analytics_studio.controller import StudioController
from analytics_studio.inline_data import parse_pasted_table

ANSWERS = json.loads((Path(__file__).resolve().parent / "ux21_dax_loop_answers.json").read_text())
# The built-in Facts table of tools/dax_oracle_diff.py
FACTS = ("Sales,Quantity,Region,Note\n10.5,2,East,Paid\n20,3,West,\n-1.5,1,East,Paid\n"
         ",4,North,Late\n0,0,West,Paid\n2.5,5,East,")


def test_a_key_and_a_non_key_cleared_under_an_outer_filter_answers():
    app = QApplication.instance() or QApplication(["Analytics Studio tests"])
    case = ANSWERS["key_and_non_key_as_outer_filter"]
    with tempfile.TemporaryDirectory() as folder:
        controller = StudioController(app, QSettings(str(Path(folder) / "settings.ini"), QSettings.Format.IniFormat))
        assert controller._commit_inline(parse_pasted_table(FACTS, name="Facts"))
        assert controller.create_measure("Loop", case["expression"])
        assert controller.modelMeasures[-1]["value"] == case["powerbi"]
