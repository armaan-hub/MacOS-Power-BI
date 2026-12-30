"""UX30.A3 audit: Change Type to Text of a date/time drops the fraction of a second, on a small and a large table.

Expected text: Power BI saved answers UX30_A1_1 items 25 to 30 (.5, .025, .75, .999, .25, .0000001 all give the text
without the fraction)."""
from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from analytics_studio import transformations as engine  # noqa: E402
from tests.store_convert_types_support import (  # noqa: E402
    FIXTURES, convert, make_controller, no_blocking_dialogs, qapp, store_cells,
)
from tests.ux28_b4_large_pair import column, pair, settle  # noqa: E402

USED_FIXTURES = (FIXTURES, qapp, no_blocking_dialogs)
FRACTIONS = ["", ".5", ".025", ".75", ".999", ".25"]
CELLS = [f"2026-01-05 08:30:00{part}" for part in FRACTIONS]
TEXT = "1/5/2026 8:30:00 AM"


def test_a_new_import_drops_the_fraction_on_both_sizes() -> None:
    app, small, large = pair("q,c\n" + "".join(f"{i},{cell}\n" for i, cell in enumerate(CELLS)))
    assert small.setColumnType("c", "text"), small.statusMessage
    large.setColumnType("c", "text")
    settle(app, large)
    assert column(app, small, "c") == [TEXT] * len(CELLS)
    assert column(app, large, "c") == [TEXT] * len(CELLS), large.statusMessage


def test_a_large_table_with_the_old_options_drops_the_fraction_on_a_new_step(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path, ["id", "stamp"], [[f"r{i}", cell] for i, cell in enumerate(CELLS)])
    try:
        for type_name in ("datetime", "text"):
            assert convert(controller, sid, "stamp", type_name) is True, controller.statusMessage
        # a new step is marked pbi_decimal under the old options too: fractions dropped (UX30_A1_1 items 25-30)
        assert [row[1] for row in store_cells(controller)] == [TEXT] * len(CELLS)
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("micros", [500_000, 25_000, 999_999])
def test_an_unmarked_step_and_a_year_below_1000_keep_their_text(micros: int) -> None:
    moment = datetime(2026, 1, 5, 8, 30, 0, micros)
    assert engine.power_bi_text(moment) == moment.isoformat()  # steps saved without the mark pbi_text
    early = moment.replace(year=9)
    assert engine._new_step_text(early) == early.isoformat()
    assert engine._new_step_text(moment) == TEXT
