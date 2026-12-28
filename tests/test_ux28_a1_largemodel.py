"""UX28.A1: large table and model. Expected values: plain Python on the synthetic rows AND the small table."""

from __future__ import annotations

from decimal import Decimal

import pytest

from tests.test_ux19_a3_large import pair, same, sweep

HEADERS = ["V", "Region", "Amount", "Qty"]


@pytest.mark.parametrize("cells", [
    ["1e3", "abc", "2.5"],  # OI-714's own
    ["-1e3", " 1e3 ", "+2E2", "1.50e1", "0e0", "1e-3", "1.2345678901234567e3", "", "null", "abc", "1,000", "-7.50"],
    [f"{i}e1" for i in range(1500)] + ["abc"],  # over CONVERT_JOIN_ABOVE engine answers
], ids=["own", "forms", "many"])
def test_oi714_change_type_to_decimal_takes_exponent_text(tmp_path_factory, cells):
    rows = [[cells[i % len(cells)], f"R{i % 3}", "1", "1"] for i in range(max(900, len(cells)))]
    both = pair(tmp_path_factory, HEADERS, rows, [("V", "decimal_number")])

    def number(text):
        text = text.strip().replace(",", "")
        return None if text in ("", "null", "abc") else Decimal(text)

    expected = sum(n for n in (number(r[0]) for r in rows) if n is not None)
    shown = same(both, "gauge", [("Value", "V")])
    assert shown["value"] == pytest.approx(float(expected))
    same(both, "table", [("Fields", "Region"), ("Fields", "V")])


def test_oi714_a_tiny_exponent_is_still_refused(tmp_path_factory):
    rows = [["1e-7" if i % 2 else "abc", "R", "1", "1"] for i in range(900)]
    _app, _memory, large = pair(tmp_path_factory, HEADERS, rows, [("V", "decimal_number")])
    assert "cannot convert exactly" in large.statusMessage
