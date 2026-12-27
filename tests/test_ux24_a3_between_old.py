"""UX24.A3 OI-540: a project saved by fix37 (range 2 to 5 on N, one bookmark holding the labels) opens and filters by the
bounds. N = i % 10 for 30 rows, Amount = 1. Expected: plain Python."""
from __future__ import annotations

import json
import re
from pathlib import Path

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

from analytics_studio.controller import StudioController

FIXTURE = Path(__file__).parent / "fixtures" / "ux24_a3_between_fix37.npa"


def test_a_fix37_range_and_bookmark_filter_by_the_bounds(tmp_path):
    app = QApplication.instance() or QApplication([])
    source = tmp_path / "between.csv"
    source.write_text("N,Amount\n" + "".join(f"{i % 10},1\n" for i in range(30)), encoding="utf-8")
    saved = tmp_path / "old.npa"
    saved.write_text(re.sub(r'"[^"]*between\.csv"', json.dumps(str(source)), FIXTURE.read_text(encoding="utf-8")),
                     encoding="utf-8")
    c = StudioController(app, QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat))
    assert c.open_project_path(saved), c.statusMessage
    want = sum(1 for i in range(30) if 2 <= i % 10 <= 5)  # 12
    card = lambda: int(float(str(c.visualCardData("k")["value"]).replace(",", "")))  # noqa: E731
    assert card() == want, c.statusMessage
    assert c.set_slicer_range("b", "", ""), c.statusMessage
    assert card() == 30
    assert c.applyBookmark(c._project["report"]["bookmarks"][0]["id"]), c.statusMessage
    assert card() == want, c.statusMessage
