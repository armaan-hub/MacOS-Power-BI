"""UX28.B1 OI-626: Change Type to Text writes a tiny number and a .25 s date/time as Power BI does, on a small and on a
large table. Expected: saved Power BI answers (briefs/ux27_pbi/m_pbi.json 'OI-626 numbers to text', 'OI-626 datetime to
text', cited in tests/ux27_b5_pbi_fixtures.json); "1E-07" and "1E-05" are saved answers of tests/pq_*answers*.json."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from ux28_b1_large_pair import column, pair, settle  # noqa: E402

CASES = {
    # cell -> (small table, large table); a large table keeps the text of a spelling the store cannot read
    "number": [("0.0000001234", "1.234E-07", "1.234E-07"), ("1.234E-07", "1.234E-07", "1.234E-07"),
               ("-0.0000001", "-1E-07", "-1E-07"), ("0.00001", "1E-05", "1E-05"), ("0.0001", "0.0001", "0.0001"),
               ("1.50", "1.5", "1.5"), ("0.12345678901234567", None, "0.12345678901234567")],
    "datetime": [(c, "1/5/2026 8:30:00 AM", "1/5/2026 8:30:00 AM")
                 for c in ("2026-01-05 08:30:00.25", "2026-01-05 08:30:00.250", "2026-01-05T08:30:00.25")]
    + [("2026-01-05 13:45:30", "1/5/2026 1:45:30 PM", "1/5/2026 1:45:30 PM"),
       ("2026-01-05 08:30:00.5", None, "2026-01-05 08:30:00.5")],
}


@pytest.mark.parametrize("name", CASES)
def test_change_type_to_text(name):
    cases = CASES[name]
    app, small, large = pair("V,Qty\n" + "".join(f"{cell},1\n" for cell, _, _ in cases))
    for controller, at in ((small, 1), (large, 2)):
        assert controller.setColumnType("V", "text"), controller.statusMessage
        settle(app, controller)
        got = column(app, controller, "V")
        for cell, value in zip(cases, got):
            if cell[at] is not None:
                assert value == cell[at], (at, cell[0], value)


def test_an_exponent_number_is_written_out():
    """1.5E+15 is the saved value 1500000000000000 (small table; a large table keeps the file's spelling)."""
    from decimal import Decimal

    from analytics_studio.transformations import power_bi_text

    assert power_bi_text(Decimal("1.5E+15")) == "1500000000000000"
    assert power_bi_text(1.234e-7) == "1.234E-07"
