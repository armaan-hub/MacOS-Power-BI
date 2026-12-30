"""UX28.B4 OI-626: a Change Type to Text step added now writes Power BI's text on a small and a large table; a step
saved by fix37 (no mark) keeps the text it had. Expected: briefs/ux27_pbi/m_pbi.json 'OI-626 numbers to text' and
'OI-626 datetime to text'; "1E-05" is a saved answer of tests/pq_*answers*.json; the fix37 texts are those measured in
briefs/UX28_B1_review.log."""
import sys
from datetime import datetime
from decimal import Decimal
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from ux28_b4_large_pair import column, pair, settle  # noqa: E402

from analytics_studio import transformations as engine  # noqa: E402

CASES = {
    "number": [("0.0000001234", "1.234E-07"), ("1.234e-7", "1.234E-07"), ("-0.0000001", "-1E-07"),
               ("0.00001", "1E-05"), ("0.0001", "0.0001"), ("1.50", "1.5"),
               ("0.12345678901234567", "0.12345678901234567"),
               ("0.10000000000000000", "0.1"), ("0.50000000000000000", "0.5"), ("00.000001", "1E-06"),
               ("1.2345678901234567E-7", "0.00000012345678901234567")],  # OI-767: source digits (UX30_A1_1 item 3)
    "big": [("1.5E+15", "1500000000000000"), ("2.5", "2.5"), ("7", "7")],
    "datetime": [(c, "1/5/2026 8:30:00 AM")
                 for c in ("2026-01-05 08:30:00.25", "2026-01-05 08:30:00.250", "2026-01-05T08:30:00.25")]
    + [("2026-01-05 13:45:30", "1/5/2026 1:45:30 PM")],
}


@pytest.mark.parametrize("name", CASES)
def test_new_change_type_to_text(name):
    cases = CASES[name]
    app, small, large = pair("V,Qty\n" + "".join(f"{cell},1\n" for cell, _ in cases))
    for controller in (small, large):
        assert controller.setColumnType("V", "text"), controller.statusMessage
        settle(app, controller)
        assert column(app, controller, "V") == [value for _, value in cases]


def test_a_step_saved_by_fix37_keeps_its_text():
    """fix37 wrote no mark: the same rows give the same cells."""
    step = {"op": "convert_type", "column": "V", "type": "text"}
    for cell, kind, fix37 in (("0.0000001234", "decimal_number", "1.234E-7"), ("0.00001", "decimal_number", "0.00001"),
                              ("2026-01-05 08:30:00.25", "datetime", "2026-01-05T08:30:00.250000")):
        app, small, _ = pair(f"V,Qty\n{cell},1\n{cell},1\n{cell},1\n{cell},1\n")
        source = small._loaded_candidates[small._active_source_id]
        assert source.options.get("power_bi_typed")
        out = engine.apply_transformations(source, [step])
        assert out.rows[0]["V"] == fix37, (cell, out.rows[0]["V"])


def test_only_added_steps_are_marked():
    old = [{"op": "convert_type", "column": "V", "type": "text"}]
    options = {"power_bi_typed": True}
    marked, added = engine.mark_new_steps(old, old, options, lambda *_: {})
    assert marked == old and not added
    marked, added = engine.mark_new_steps([], old, options, lambda *_: {})
    assert marked[0]["cells"] == "pbi_decimal" and added == [0]  # UX32.A2 mark rule (briefs/Q_UX32_A2_text.md)
    assert engine.validate_steps(marked)[0]["cells"] == "pbi_decimal"


def test_the_mark_survives_the_m_text_round_trip():
    """The Advanced Editor reads the steps back from M: a saved step keeps its own mark or none."""
    from analytics_studio.local_table_dialogs import _canonical_m_steps

    options = {"power_bi_typed": True}
    for old in ({"op": "convert_type", "column": "V", "type": "text"},
                {"op": "convert_type", "column": "V", "type": "text", "cells": "pbi_text"}):
        plain = {key: value for key, value in old.items() if key != "cells"}
        read_back = _canonical_m_steps([plain])
        marked, added = engine.mark_new_steps(
            [old], read_back, options, lambda *_: {}, lambda step: _canonical_m_steps([step]))
        assert not added and [s.get("cells") for s in marked] == [old.get("cells")], marked
