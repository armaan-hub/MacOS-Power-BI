"""Power BI answer battery for the step engine's convert (Change type).

The answers in tests/pq_convert_answers.json were read from Power BI Desktop (en-US, +05:30). Each entry has
``target`` (whole_number, decimal_number, boolean, date, datetime or text), ``text`` (the cell text), ``power_bi``
(``value``, ``null`` or ``error``) and ``value`` (the canonical text of the Power BI value, else null).

Canonical text, applied to the Power BI value and to the engine value alike, so one rule decides equality:
- text: unchanged.
- boolean: upper case, ``TRUE`` or ``FALSE``.
- whole_number and decimal_number: Decimal, normalized, plain notation.
- date: YYYY-MM-DD.
- datetime: YYYY-MM-DDTHH:MM:SS, then ``.`` and the fraction with trailing zeros removed when the fraction is not zero.
- null is None; an error is the string ``error``.

The engine runs as the Change type step does: one column, one cell, ``apply_transformations`` with ``convert_type``.
Rows in KNOWN_DIFFERENT are measured differences: they must still differ, so a fix shows up as a failing row that
must then leave the list. Every other row must equal Power BI.
"""

from __future__ import annotations

import json
import re
import unittest
from decimal import Decimal
from pathlib import Path

from analytics_studio.file_import import ImportCandidate
from analytics_studio.power_query_values import PowerQueryCellError, cell_to_text
from analytics_studio.transformations import apply_transformations

ANSWERS = Path(__file__).with_name("pq_convert_answers.json")

# (target, text) keys where the engine still differs from Power BI. Grouped by what was measured:
# date and datetime: Power BI accepts day/month order, month names, AM/PM, a 1-digit or 2-digit year, a
#   trailing or spaced zone, fractions of 7+ digits, Z forms (read in the VM's +05:30 zone), week dates and
#   time-only text (dated on the measurement day), and the engine accepts ISO week dates and date-times that
#   Power BI rejects.
# whole_number and decimal_number: Power BI accepts thousands separators, currency, percent, parentheses,
#   trailing signs and NaN; the engine rejects those. Power BI rejects underscores and non-ASCII digits that
#   the engine accepts; Power BI gives 0 for -0 where the engine keeps -0.
# boolean: Power BI rejects the long s spelling of false that Python casefold accepts.
KNOWN_DIFFERENT: frozenset[tuple[str, str]] = frozenset({
    ('boolean', 'falſe'),
    ('date', '\t1.5'),
    ('date', ' 1.5 '),
    ('date', '01/05/2026'),
    ('date', '01/13/2026'),
    ('date', '05-01-2026'),
    ('date', '05.01.2026'),
    ('date', '05/01/26'),
    ('date', '1,2,3'),
    ('date', '1,5'),
    ('date', '1.2.3'),
    ('date', '1.4999'),
    ('date', '1.5'),
    ('date', '1.5\xa0'),
    ('date', '1/2'),
    ('date', '1/5/2026'),
    ('date', '1/5/26'),
    ('date', '12/31/2026'),
    ('date', '2.5'),
    ('date', '2026'),
    ('date', '2026 01 05'),
    ('date', '2026-01'),
    ('date', '2026-01-5'),
    ('date', '2026-1-05'),
    ('date', '2026-1-5'),
    ('date', '2026.01.05'),
    ('date', '2026/01/05'),
    ('date', '5 5'),
    ('date', '5 Jan 2026'),
    ('date', '5 January 2026'),
    ('date', '5,5,5'),
    ('date', '5-Jan-2026'),
    ('date', '5.5.5'),
    ('date', '5/1/2026'),
    ('date', 'JAN 5 2026'),
    ('date', 'Jan 5'),
    ('date', 'Jan 5 2026'),
    ('date', 'Jan-05-2026'),
    ('date', 'January 5, 2026'),
    ('date', 'Monday, January 5, 2026'),
    ('date', 'Sep 5 2026'),
    ('date', '\xa01.5'),
    ('datetime', '\t1.5'),
    ('datetime', ' 1.5 '),
    ('datetime', '01/05/2026'),
    ('datetime', '01/13/2026'),
    ('datetime', '05-01-2026'),
    ('datetime', '05.01.2026'),
    ('datetime', '05/01/26'),
    ('datetime', '1,2,3'),
    ('datetime', '1,5'),
    ('datetime', '1.2.3'),
    ('datetime', '1.4999'),
    ('datetime', '1.5'),
    ('datetime', '1.5\xa0'),
    ('datetime', '1/2'),
    ('datetime', '1/5/2026'),
    ('datetime', '1/5/2026 10:00 AM'),
    ('datetime', '1/5/2026 12:00:00 AM'),
    ('datetime', '1/5/2026 1:02:03 pm'),
    ('datetime', '1/5/26'),
    ('datetime', '10:00'),
    ('datetime', '10:00:00'),
    ('datetime', '12/31/2026'),
    ('datetime', '1:2'),
    ('datetime', '2.5'),
    ('datetime', '2026 01 05'),
    ('datetime', '2026-01'),
    ('datetime', '2026-01-05  10:00:00'),
    ('datetime', '2026-01-05 0:30 AM'),
    ('datetime', '2026-01-05 10'),
    ('datetime', '2026-01-05 10 AM'),
    ('datetime', '2026-01-05 10:00 AM'),
    ('datetime', '2026-01-05 10:00:00 GMT'),
    ('datetime', '2026-01-05 10:00:00 PM'),
    ('datetime', '2026-01-05 10:00:00 Z'),
    ('datetime', '2026-01-05 10:00:00,5'),
    ('datetime', '2026-01-05 10:00:00.'),
    ('datetime', '2026-01-05 10:00:00.1234567'),
    ('datetime', '2026-01-05 10:00:00.12345678'),
    ('datetime', '2026-01-05 10:00:00.123456789'),
    ('datetime', '2026-01-05 10:00:00Z'),
    ('datetime', '2026-01-05 10:00AM'),
    ('datetime', '2026-01-05 10:0:0'),
    ('datetime', '2026-01-05 12:00:00 AM'),
    ('datetime', '2026-01-05 12:30 PM'),
    ('datetime', '2026-01-05 13:00 PM'),
    ('datetime', '2026-01-05 1:02:03'),
    ('datetime', '2026-01-05 24:00'),
    ('datetime', '2026-01-05 24:00:00.000'),
    ('datetime', '2026-01-05+02:00'),
    ('datetime', '2026-01-05T10:00:00+02'),
    ('datetime', '2026-01-05T10:00:00+0200'),
    ('datetime', '2026-01-05T10:00:00+02:00'),
    ('datetime', '2026-01-05T10:00:00-05:30'),
    ('datetime', '2026-01-05T10:00:00.123+02:00'),
    ('datetime', '2026-01-05T10:00:00Z'),
    ('datetime', '2026-01-05T10:00:00z'),
    ('datetime', '2026-01-05T23:00:00-05:00'),
    ('datetime', '2026-01-05T24:00:00'),
    ('datetime', '2026-01-05Z'),
    ('datetime', '2026-01-5'),
    ('datetime', '2026-1-05'),
    ('datetime', '2026-1-5'),
    ('datetime', '2026-W02-1'),
    ('datetime', '2026.01.05'),
    ('datetime', '2026/01/05'),
    ('datetime', '20260105'),
    ('datetime', '5 5'),
    ('datetime', '5 Jan 2026'),
    ('datetime', '5 January 2026'),
    ('datetime', '5,5,5'),
    ('datetime', '5-Jan-2026'),
    ('datetime', '5.5.5'),
    ('datetime', '5/1/2026'),
    ('datetime', 'JAN 5 2026'),
    ('datetime', 'Jan 5'),
    ('datetime', 'Jan 5 2026'),
    ('datetime', 'Jan-05-2026'),
    ('datetime', 'January 5, 2026'),
    ('datetime', 'Monday, January 5, 2026'),
    ('datetime', 'Sep 5 2026'),
    ('datetime', '\xa01.5'),
    ('decimal_number', '$ 5'),
    ('decimal_number', '$-5'),
    ('decimal_number', '$1,000.50'),
    ('decimal_number', '$5'),
    ('decimal_number', '(1.5)'),
    ('decimal_number', '(5)'),
    ('decimal_number', '-$5'),
    ('decimal_number', '-0'),
    ('decimal_number', '-0.0'),
    ('decimal_number', '1,00'),
    ('decimal_number', '1,000'),
    ('decimal_number', '1,000,000'),
    ('decimal_number', '1,000.50'),
    ('decimal_number', '1,2,3'),
    ('decimal_number', '1,5'),
    ('decimal_number', '12,34'),
    ('decimal_number', '1_000'),
    ('decimal_number', '2026_01_05'),
    ('decimal_number', '5 %'),
    ('decimal_number', '5 -'),
    ('decimal_number', '5$'),
    ('decimal_number', '5%'),
    ('decimal_number', '5+'),
    ('decimal_number', '5,5,5'),
    ('decimal_number', '5-'),
    ('decimal_number', 'NaN'),
    ('decimal_number', '١٢'),
    ('decimal_number', '٥'),
    ('decimal_number', '۵'),
    ('decimal_number', '१'),
    ('decimal_number', '１２'),
    ('decimal_number', '５'),
    ('whole_number', '$ 5'),
    ('whole_number', '$-5'),
    ('whole_number', '$1,000.50'),
    ('whole_number', '$5'),
    ('whole_number', '(1.5)'),
    ('whole_number', '(5)'),
    ('whole_number', '-$5'),
    ('whole_number', '1,00'),
    ('whole_number', '1,000'),
    ('whole_number', '1,000,000'),
    ('whole_number', '1,000.50'),
    ('whole_number', '1,2,3'),
    ('whole_number', '1,5'),
    ('whole_number', '12,34'),
    ('whole_number', '1_000'),
    ('whole_number', '2026_01_05'),
    ('whole_number', '5 %'),
    ('whole_number', '5 -'),
    ('whole_number', '5$'),
    ('whole_number', '5%'),
    ('whole_number', '5+'),
    ('whole_number', '5,5,5'),
    ('whole_number', '5-'),
    ('whole_number', '١٢'),
    ('whole_number', '٥'),
    ('whole_number', '۵'),
    ('whole_number', '१'),
    ('whole_number', '１２'),
    ('whole_number', '５'),
})


def canon(target: str, text: str) -> str:
    """Canonical text for both sides (see the module docstring)."""
    if target == "text":
        return text
    if target == "boolean":
        return text.upper()
    if target in ("whole_number", "decimal_number"):
        return format(Decimal(text).normalize(), "f")
    if target == "datetime":
        match = re.fullmatch(r"(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(?:\.(\d+))?", text)
        if not match:
            return text
        fraction = (match.group(2) or "").rstrip("0")
        return match.group(1) + ("." + fraction if fraction else "")
    return text


def engine_result(target: str, text: str) -> str | None:
    """The engine's cell after one Change type step: None (null), ``error`` or the canonical text."""
    source = ImportCandidate("inline", ["Value"], [{"Value": text}], {}, [])
    result = apply_transformations(
        source, [{"op": "convert_type", "column": "Value", "type": target}]
    )
    value = result.rows[0]["Value"]
    if value is None:
        return None
    if isinstance(value, PowerQueryCellError):
        return "error"
    return canon(target, cell_to_text(value))


def power_bi_result(entry: dict) -> str | None:
    if entry["power_bi"] == "null":
        return None
    if entry["power_bi"] == "error":
        return "error"
    return entry["value"]


class PowerBiConvertBatteryTests(unittest.TestCase):
    def test_every_power_bi_answer_matches_or_is_a_known_difference(self) -> None:
        entries = json.loads(ANSWERS.read_text(encoding="utf-8"))
        keys = {(entry["target"], entry["text"]) for entry in entries}
        self.assertLessEqual(KNOWN_DIFFERENT, keys, "KNOWN_DIFFERENT names a row that is not in the battery")
        matched = 0
        for entry in entries:
            key = (entry["target"], entry["text"])
            same = engine_result(*key) == power_bi_result(entry)
            if key in KNOWN_DIFFERENT:
                with self.subTest(known=key):
                    self.assertFalse(same, "now matches Power BI: remove it from KNOWN_DIFFERENT")
            else:
                with self.subTest(row=key):
                    self.assertTrue(same, f"engine {engine_result(*key)!r} != Power BI {power_bi_result(entry)!r}")
                matched += 1
        self.assertEqual(matched, len(entries) - sum(
            1 for entry in entries if (entry["target"], entry["text"]) in KNOWN_DIFFERENT
        ))


if __name__ == "__main__":
    unittest.main()
