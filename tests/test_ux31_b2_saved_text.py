"""UX31.B2 OI-767 / OI-790: Change Type to Text of the saved Power BI questions, small and large table.
Each row is (item, input, Power BI's answer): ux30_data/pbi_answers/UX30_A1_1_in.json and _out.json, same order. Item 31
(List.Distinct of -0 and 0 counts 1) is not a text conversion: it is the slicer test below."""
import sys
from pathlib import Path

import pytest

import test_ux11_store_relationship as star

sys.path.insert(0, str(Path(__file__).parent))
from ux28_b4_large_pair import column, pair, settle  # noqa: E402

NUMBERS = [
    (0, "0.1234567890123456", "0.1234567890123456"),
    (1, "0.123456789012345670", "0.123456789012345670"),
    (2, "0.123456789012345678", "0.123456789012345678"),
    (3, "1.2345678901234567e-7", "0.00000012345678901234567"),
    (4, "1.234e-7", "1.234E-07"),
    (5, "12e-8", "1.2E-07"),
    (6, "0.1234e-4", "1.234E-05"),
    (7, "1e-7", "1E-07"),
    (8, "0.0000001", "1E-07"),
    (9, "1e-30", "1E-30"),
    (10, "-1e-7", "-1E-07"),
    (11, "00.000001", "1E-06"),
    (12, "0.000001", "1E-06"),
    (13, "0.00001", "1E-05"),
    (14, "0.0001", "0.0001"),
    (15, "0.10000000000000000", "0.1"),
    (16, "0.50000000000000000", "0.5"),
    (17, "123456789012345.67", "123456789012345.67"),
    (18, "1234567890123456.7", "1234567890123456.7"),
    (19, "999999999999999", "999999999999999"),
    (20, "1e15", "1000000000000000"),
    (21, "1e3", "1000"),
    (22, "-0", "0"),
    (23, "0e-3", "0"),
    (24, "-0.00e0", "0"),
]
DATETIMES = [
    (25, "2026-01-05 08:30:00.5", "1/5/2026 8:30:00 AM"),
    (26, "2026-01-05 08:30:00.025", "1/5/2026 8:30:00 AM"),
    (27, "2026-01-05 08:30:00.75", "1/5/2026 8:30:00 AM"),
    (28, "2026-01-05 08:30:00.999", "1/5/2026 8:30:00 AM"),
    (29, "2026-01-05 08:30:00.25", "1/5/2026 8:30:00 AM"),
    (30, "2026-01-05 08:30:00.0000001", "1/5/2026 8:30:00 AM"),
]
# OI-767, both sizes: Power BI keeps the 16 to 18 source digits, the app writes the double's (0 to 2) or an exponent (3).
# A large table writes such cells in SQL (store/pq_plan.py, held by UX31.A2), so the small text is kept the same as it.
DIFFERS = {0, 1, 2, 3}


@pytest.mark.parametrize("first,items", [("decimal_number", NUMBERS), ("datetime", DATETIMES), (None, NUMBERS),
                                         (None, DATETIMES)], ids=["number", "datetime", "number-direct", "datetime-direct"])
def test_the_saved_text_answers_on_both_sizes(first, items):
    app, small, large = pair("V,Qty\n" + "".join(f"{value},1\n" for _, value, _ in items))
    for size, controller in (("small", small), ("large", large)):
        for kind in [first, "text"] if first else ["text"]:
            assert controller.setColumnType("V", kind), controller.statusMessage
            settle(app, controller)
        differs = {item for (item, _, want), got in zip(items, column(app, controller, "V")) if got != want}
        assert differs == (DIFFERS if items is NUMBERS else set()), size


def test_the_slicer_shows_minus_zero_and_zero_as_one_item():
    """ux30_data/pbi_answers/UX30_A1_2_dax_out.json: 0:3|7:2|8:1."""
    app, small, large = pair("V,Qty\n-0,1\n0,1\n0.0,1\n7,1\n7,1\n8,1\n")
    for controller in (small, large):
        star.add(controller, "slicer", "s", [("Fields", "sales", "V")])
        found = star.pump(app, controller, lambda c: c.slicerItems("s", ""))
        assert [str(item["label"]) for item in found] == ["0", "7", "8"], (found, controller.statusMessage)
