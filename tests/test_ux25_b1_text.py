"""UX25.B1 OI-606, OI-615: Change Type to Text on a new import writes Power BI's en-US text of the value (saved answers
tests/pq_change_type_answers.json c0501 to c0573)."""
from __future__ import annotations

from decimal import Decimal

import pytest

from analytics_studio import transformations as T
from test_ux25_b1_typed_cells import app, make, rows_of  # noqa: F401


@pytest.mark.parametrize("column,expected", [  # c0561, c0543/c0549, c0537, numbers c0501/c0519, c0555
    ("flag", ["true", "false", None, "true"]),
    ("at", ["1/5/2026 8:30:00 AM", "12/31/2026 12:00:00 AM", None, "1/7/2026 1:45:30 PM"]),
    ("d", ["1/5/2026", "12/31/2026", None, "1/7/2026"]),
    ("n", ["5", "8", None, "5"]),
    ("x", ["1.5", "2.25", None, "1.5"]),
    ("t", ["1:05 PM", "9:00 AM", None, "1:05 PM"]),
])
def test_change_type_to_text_writes_the_en_us_text(app, tmp_path, column, expected) -> None:
    controller = make(tmp_path)
    assert controller.setColumnType(column, "text"), controller.statusMessage
    assert rows_of(controller, column) == expected


def test_power_bi_text_of_numbers_and_duration() -> None:
    from datetime import timedelta

    assert T.power_bi_text(1 / 3) == "0.33333333333333331"  # c0531
    assert T.power_bi_text(0.1) == "0.1" and T.power_bi_text(-1234567.891) == "-1234567.891"  # c0507, c0513
    assert T.power_bi_text(1000000000000) == "1000000000000"  # c0525
    assert T.power_bi_text(timedelta(days=1, hours=2, minutes=3, seconds=4)) == "1.02:03:04"  # c0573
    assert T.power_bi_text(Decimal("1.50")) == "1.5"
