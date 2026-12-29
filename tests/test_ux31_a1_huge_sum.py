"""UX31.A1 (OI-763, sums): 1e30 on a large table. The small table adds it; a large card or table that cannot says so in
words and is never an empty visual without a reason."""
from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent), str(HERE.parent / "tools")]

import store_sweep as sweep  # noqa: E402
from ux28_b4_large_pair import pair  # noqa: E402


def test_large_card_and_table_say_why():
    app, _small, large = pair("G,A\nx,1e30\ny,8\n")
    sweep.reset(large)
    sweep.add(large, "card", [("Fields", "A")])
    card = sweep.settle(app, large, lambda c: c.visualCardData("v"))
    assert "large table" in card.get("message", "") and card.get("value") == ""
    sweep.reset(large)
    sweep.add(large, "table", [("Fields", "G"), ("Fields", "A")])
    table = sweep.settle(app, large, lambda c: c.visualTableData("v"))
    assert not table.get("rows")
    assert "outside the range a large table can add" in str(table.get("error", "")), table
