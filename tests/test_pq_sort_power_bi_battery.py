"""The engine's Sort Rows step against Power BI's saved answers (tests/pq_sort_answers.json).

Each entry is one Power BI Table.Sort on one column of at most 16 cells: the rows are the cells in order with ids r0, r1, ...
and ``power_bi_ids`` is Power BI's order of those ids. Dates, datetimes and times are stored as ``{"m": "#date(...)"}``
and decoded here with a regex (no eval of M text). Decimal cells are stored as JSON numbers with the type "decimal".
Entries with 17 or more cells are not claimed (Power BI's tie order differs there). Decimal sets with #nan, #infinity
or Number.FromText cells are not in the file.

KNOWN_DIFFERENT lists the entries where the engine still differs from Power BI, each with a one-line reason. The test
asserts that every other entry is equal and that every listed entry still differs, so a later fix is noticed.

Known differences that are NOT in the data (not claimed here, so no entry exists for them): astral characters (U+10000
and above) in text, ties at 17 or more rows, error cells (Power BI fails the step; the engine does not), and the order
of the pivot step.
"""

from __future__ import annotations

import json
import re
from datetime import date, datetime, time
from pathlib import Path
from typing import Any

import pytest

from analytics_studio.file_import import ImportCandidate
from analytics_studio.transformations import apply_transformations

DATA = Path(__file__).with_name("pq_sort_answers.json")

# (name, order) -> reason the engine still differs from Power BI.
KNOWN_DIFFERENT: dict[tuple[str, str], str] = {
    ("text_numlike", "asc"): (
        "open limit: Power BI ascending puts a null cell before an empty text cell; the engine keeps the file order"
        " of the two (both are empty for the engine)"
    ),
    ("text_allnumeric", "asc"): (
        "open limit: the engine sorts an all-numeric text column by its number value; Power BI sorts the text"
    ),
    ("text_allnumeric", "desc"): (
        "open limit: the engine sorts an all-numeric text column by its number value; Power BI sorts the text"
    ),
    ("text_null_and_empty", "asc"): (
        "open limit: Power BI ascending puts null before an empty text cell; the engine keeps the file order of the two"
    ),
    ("text_null_and_empty", "desc"): (
        "open limit: Power BI descending puts an empty text cell before null; the engine keeps the file order of the two"
    ),
}
# text_numlike desc is NOT listed: it equals Power BI only because its null cell comes after its empty text cell in
# the file. A file with null first would differ in that direction too (see text_null_and_empty desc above).

TYPE_NAMES = {"text": "text", "number": "whole_number", "decimal": "decimal_number", "logical": "boolean",
              "date": "date", "datetime": "datetime", "time": "time"}
_DATE = re.compile(r"#date\((\d+),(\d+),(\d+)\)")
_DATETIME = re.compile(r"#datetime\((\d+),(\d+),(\d+),(\d+),(\d+),(\d+)\)")
_TIME = re.compile(r"#time\((\d+),(\d+),(\d+)\)")


def decode_cell(cell: Any) -> Any:
    """A stored cell as the engine sees it: None, text, int, float, bool, date, datetime or time."""
    if isinstance(cell, dict) and "m" in cell:
        literal = cell["m"]
        if match := _DATE.fullmatch(literal):
            return date(*map(int, match.groups()))
        if match := _DATETIME.fullmatch(literal):
            return datetime(*map(int, match.groups()))
        if match := _TIME.fullmatch(literal):
            return time(*map(int, match.groups()))
        raise ValueError(f"not a stored temporal literal: {literal}")
    if isinstance(cell, dict):
        raise ValueError(f"unknown cell form: {cell}")
    return cell


def load_entries() -> list[dict[str, Any]]:
    return json.loads(DATA.read_text(encoding="utf-8"))


def engine_ids(entry: dict[str, Any]) -> list[str]:
    headers = ["id", "v"]
    rows = [{"id": f"r{i}", "v": decode_cell(cell)} for i, cell in enumerate(entry["cells"])]
    source = ImportCandidate("csv", headers, rows, {"encoding": "utf-8"}, [])
    initial = {"id": "text", "v": TYPE_NAMES[entry["type"]]}
    step = {"op": "sort_rows", "column": "v", "direction": entry["order"]}
    result = apply_transformations(source, [step], initial_types=initial)
    return [row["id"] for row in result.rows]


def key(entry: dict[str, Any]) -> tuple[str, str]:
    return entry["name"], entry["order"]


ENTRIES = load_entries()


def test_the_battery_has_the_expected_size_and_the_known_list_names_real_entries() -> None:
    assert len(ENTRIES) == 28
    names = {key(e) for e in ENTRIES}
    assert set(KNOWN_DIFFERENT) <= names


@pytest.mark.parametrize("entry", ENTRIES, ids=[f"{e['name']}-{e['order']}" for e in ENTRIES])
def test_the_engine_matches_power_bi_except_the_known_different_entries(entry: dict[str, Any]) -> None:
    ids = engine_ids(entry)
    expected = entry["power_bi_ids"]
    assert sorted(ids) == sorted(expected)
    if key(entry) in KNOWN_DIFFERENT:
        assert ids != expected, f"{key(entry)} now equals Power BI: remove it from KNOWN_DIFFERENT"
    else:
        assert ids == expected, f"{key(entry)}: engine {ids} Power BI {expected}"


def test_the_counts_of_the_battery() -> None:
    results = {key(e): engine_ids(e) == e["power_bi_ids"] for e in ENTRIES}
    total = len(results)
    equal = sum(results.values())
    known = sum(1 for k in KNOWN_DIFFERENT if not results[k])
    assert (total, equal, known) == (28, 23, 5), (total, equal, known)
