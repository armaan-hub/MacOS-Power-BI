"""UX29.B1: Change Type on a large table gives the small table's cells.

OI-743: the reference is the small table's cell on fix37 (no saved answer for these forms); the expected texts below
are the source digits, ``'%.17g' % x``, ``'%.15g' % x`` with a capital E (date/times: see CASES). The fixtures in
tests/fixtures/ux29_b1 are projects saved by the fix37 code with a step that has no ``cells: pbi_text`` mark."""
import json
import os
import random
import shutil
import sys
from datetime import datetime
from decimal import Decimal
from pathlib import Path

import duckdb
import pytest

sys.path.insert(0, str(Path(__file__).parent))
from ux28_b4_large_pair import column, pair, settle  # noqa: E402

from analytics_studio import transformations as engine  # noqa: E402
from analytics_studio.store import pq_facts, pq_plan  # noqa: E402

FRACTIONS = ("2026-01-05 08:30:00.5", "2026-01-05 08:30:00.025", "2026-01-05 08:30:00.75",
             "2026-01-05 08:30:00.999", "2026-01-05T08:30:00.5", "2026-01-05 00:00:00.000001")
CASES = {
    # OI-767: the source digits of the four long inputs (UX30_A1_1 items 0 to 3)
    "long": [("0.123456789012345670", "0.123456789012345670"), ("1.2345678901234567e-7", "0.00000012345678901234567"),
             ("12e-8", "1.2E-07"), ("0.1234e-4", "1.234E-05"), ("0.1234567890123456", "0.1234567890123456"),
             ("0.123456789012345678", "0.123456789012345678"), ("1.234e-7", "1.234E-07"), ("1e-7", "1E-07"),
             ("0.0000001", "1E-07"), ("1e-30", "1E-30"), ("-1e-7", "-1E-07"), ("00.000001", "1E-06"),
             ("-0.0", "0"), ("0.0", "0"), ("007.10", "7.1"), ("123456789012345678.5", "123456789012345678.5")],
    "big": [("1.5E+15", "1500000000000000"), ("1e16", "1E+16"), ("1e30", "1E+30"), ("2.5", "2.5")],
    # UX30.A3: the fraction is dropped (saved answers UX30_A1_1 items 25 to 30)
    "datetime": [(c, engine.power_bi_text(datetime.fromisoformat(c).replace(microsecond=0))) for c in FRACTIONS]
    + [("2026-01-05 08:30:00.25", "1/5/2026 8:30:00 AM"), ("2026-01-05 13:45:30", "1/5/2026 1:45:30 PM")],
}


@pytest.mark.parametrize("name", CASES)
def test_change_type_to_text_small_and_large(name):
    cases = CASES[name]
    app, small, large = pair("V,Qty\n" + "".join(f"{cell},1\n" for cell, _ in cases))
    for controller in (small, large):
        assert controller.setColumnType("V", "text"), controller.statusMessage
        settle(app, controller)
        assert column(app, controller, "V") == [value for _, value in cases]


def test_sql_and_joined_text_equal_the_small_tables_function():
    random.seed(29)
    digits = lambda n: "".join(random.choice("0123456789") for _ in range(n))
    numbers = set()
    while len(numbers) < 6000:
        whole = random.choice(["0", digits(random.randint(1, 4)), digits(random.randint(12, 17)), "999999999999999"])
        fraction = random.choice(["", "0" * random.randint(0, 6) + digits(random.randint(1, 18)), "9999999999999999"])
        numbers.add(random.choice(["", "-"]) + whole + ("." + fraction if fraction else "")
                    + random.choice([""] * 6 + ["e-7", "E+15", f"e-{random.randint(1, 30)}", "e-320"]))
    moments = {f"{random.choice(['2026', '1000', '0999'])}-{random.randint(1, 12):02}-{random.randint(1, 31):02}"
               f"{random.choice(' T')}{random.randint(0, 24):02}:{random.randint(0, 59):02}:00"
               f"{random.choice(['', '.0', '.25', '.5', '.' + digits(random.randint(1, 7))])}" for _ in range(3000)}
    con = duckdb.connect()
    for source, cells in (("decimal_number", sorted(numbers)), ("datetime", sorted(moments))):
        con.execute("CREATE OR REPLACE TABLE t (c VARCHAR, __rn BIGINT)")
        con.executemany("INSERT INTO t VALUES (?, ?)", [(c, i) for i, c in enumerate(cells)])
        query = pq_facts.convert_facts_query("t", "c", f"text_{source}")
        facts = query.read(con.execute(query.counts_sql).fetchall(), lambda: iter(con.execute(query.odd_sql).fetchall()))
        plan = pq_plan._plan_typed_convert("t", ["c"], "c", source, "text", facts, {}, {"c": source}, True)
        expected = []
        for cell in cells:
            value = engine._read_cell(cell, source, 1, "c")
            # True = the new step's text: year 999 is 0999 (UX32_A2_1, briefs/UX32_pbi_answers.md)
            expected.append(value if value is None or isinstance(value, str) else engine._new_step_text(value, True))
        assert [row[0] for row in con.execute(plan.select_sql).fetchall()] == expected


def test_change_type_to_decimal_writes_the_small_tables_text_on_a_large_table():
    """OI-714: expected texts are ``str(Decimal(cell))``; a cell that is no number is blank."""
    cells = ["1e3", "1e-7", "0.0000001", "1e30", "+2E2", "-1.5e-9", "2.5"]
    app, small, large = pair("V,Qty\n" + "".join(f"{cell},1\n" for cell in cells + ["abc"]))
    for controller in (small, large):
        assert controller.setColumnType("V", "decimal_number"), controller.statusMessage
        settle(app, controller)
        shown = [None if value is None else str(value) for value in column(app, controller, "V")]
        # OI-785: a new step writes plain whole numbers (tests/pq_convert_answers.json "1e3")
        assert shown == ["1000", "1E-7", "1E-7", "1E+30", "200", "-1.5E-9", "2.5", None], controller.statusMessage


@pytest.mark.parametrize("size", ["small", "large"])
@pytest.mark.parametrize("name", ["number", "datetime"])
def test_a_project_saved_by_fix37_keeps_its_cells(name, size, tmp_path):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication
    from unittest.mock import patch

    from analytics_studio.controller import StudioController

    app = QApplication.instance() or QApplication([])
    for file in (Path(__file__).parent / "fixtures" / "ux29_b1").glob(f"{name}_unmarked_{size}.npa*"):
        shutil.copy(file, tmp_path / file.name)
    # the CSV the project was saved from, with the saved time, so that the source counts as unchanged
    source = shutil.copy(Path(__file__).parent / "fixtures" / "ux29_b1" / f"{name}_sales.csv", tmp_path)
    saved = json.loads((tmp_path / f"{name}_unmarked_large.npa").read_text("utf-8")) if size == "large" else None
    if saved:
        mtime = saved["data_sources"][0]["store"]["fingerprint"]["mtime_ns"]
        os.utime(source, ns=(mtime, mtime))
    c = StudioController(app, QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat))
    c._effective_app_data_dir = lambda: str(tmp_path)
    with patch("analytics_studio.controller.QMessageBox"):
        assert c.open_project_path(tmp_path / f"{name}_unmarked_{size}.npa"), c.statusMessage
        settle(app, c)
    expected = {  # the cells fix37 showed before the project was saved
        ("number", "small"): ["0.12345678901234566", "1.2345678901234567E-7", "1.2E-7", "0.12345678901234559",
                              "1.234E-7", "-0", "0.00001", "1.5"],
        ("number", "large"): ["0.123456789012345670", "1.2345678901234567e-7", "12e-8", "0.1234567890123456",
                              "0.0000001234", "0", "0.00001", "1.5"],
        ("datetime", "small"): ["2026-01-05T08:30:00.500000", "2026-01-05T08:30:00.025000",
                                "2026-01-05T08:30:00.250000", "1/5/2026 1:45:30 PM"],
        ("datetime", "large"): ["2026-01-05 08:30:00.5", "2026-01-05 08:30:00.025", "2026-01-05 08:30:00.25",
                                "1/5/2026 1:45:30 PM"],
    }
    assert column(app, c, "V") == expected[name, size]


def _same_numbers(app, small, large):
    """The large cells are the small table's, and a visual groups them by number: one item for each."""
    texts = lambda c: [None if v is None else str(v) for v in column(app, c, "V")]
    assert texts(large) == texts(small), large.statusMessage
    from test_ux19_a3_large import sweep

    sweep.reset(large)
    sweep.add(large, "slicer", [("Fields", "V")])
    labels = sweep.settle(app, large, lambda c: [item["label"] for item in c.slicerItems("v", "")])
    numbers = {v for v in column(app, small, "V") if v is not None}
    assert len([x for x in labels if x not in ("", "<blank>", "(Blank)", "(null)")]) == len(numbers), labels


@pytest.mark.parametrize("first,second", [("1000", "1e3"), ("1e3", "10e2"), ("+2E2", "200.0"), ("1e30", "1" + "0" * 30),
                                          ("1,000", "1e3"), ("1000\n", "1e3"),
                                          ("0.0000001", "0.00000010")])
def test_a_large_table_converts_one_number_written_twice_as_the_small_table_does(first, second):  # UX31 OI-760
    """A large slicer groups by the number, so two texts of one number are one item."""
    app, small, large = pair(f'V,Qty\n"{first}",1\n{second},1\nabc,1\n')
    for controller in (small, large):
        controller.setColumnType("V", "decimal_number")
        settle(app, controller)
    shown = column(app, small, "V")
    assert shown[2] is None and shown[0] == shown[1], small.statusMessage
    _same_numbers(app, small, large)


@pytest.mark.parametrize("first,second,texts", [
    ("1000", "1e3", ["1000", "1000"]), ("1e3", "10e2", ["1000", "1000"]), ("+2E2", "200.0", ["200", "200.0"]),
    ("1,000", "1e3", ["1000", "1000"]), ("1000\n", "1e3", ["1000", "1000"]),
])
def test_a_new_step_writes_one_number_once_on_both_sizes(first, second, texts):
    """OI-785: "1e3" is written 1000 (tests/pq_convert_answers.json), so these pairs are no longer two items."""
    app, small, large = pair(f'V,Qty\n"{first}",1\n{second},1\nabc,1\n')
    for controller in (small, large):
        assert controller.setColumnType("V", "decimal_number"), controller.statusMessage
        settle(app, controller)
        shown = [None if value is None else str(value) for value in column(app, controller, "V")]
        assert shown == texts + [None], controller.statusMessage


@pytest.mark.parametrize("cells", [("-0", "0", ".5")])
def test_a_column_fix37_refused_never_shows_two_texts_of_one_number(cells):
    """UX31 OI-760: converted now; the visual groups by the number."""
    app, small, large = pair("V,Qty\n" + "".join(f"{cell},1\n" for cell in cells + ("abc",)))
    for controller in (small, large):
        assert controller.setColumnType("V", "decimal_number"), controller.statusMessage
        settle(app, controller)
    _same_numbers(app, small, large)


def test_a_new_step_converts_a_column_fix37_refused():
    """OI-785: 1000 and "1e3" are both written 1000 (tests/pq_convert_answers.json)."""
    app, small, large = pair("V,Qty\n1000,1\n1e3,1\n5.,1\nabc,1\n")
    for controller in (small, large):
        assert controller.setColumnType("V", "decimal_number"), controller.statusMessage
        settle(app, controller)
        shown = [None if value is None else str(value) for value in column(app, controller, "V")]
        assert shown == ["1000", "1000", "5", None], controller.statusMessage


@pytest.mark.parametrize("cells, items, texts", [
    ((".5", "0.50"), ["0.5"], None), ((".5", ".50"), ["0.5"], None), (("5.", "5.0"), ["5"], None),
    (("1" * 31, "1" * 31 + ".0"), ["1" * 31], None),
    (("2.5", "2.50", "1e3"), ["1000", "2.5"], ["2.5", "2.50", "1000"]),  # OI-785
    (("7", "007.0", "5."), ["5", "7"], None),
])
def test_trailing_zero_texts_of_one_number_convert_and_show_as_one_item(cells, items, texts):
    """OI-760: ``items`` are the distinct numbers of the cells, written without trailing decimal zeros."""
    from test_ux19_a3_large import sweep

    app, small, large = pair("V,Qty\n" + "".join(f"{cell},1\n" for cell in cells + ("abc",)))
    expected = (texts or [str(Decimal(cell)) for cell in cells]) + [None]
    for controller in (small, large):
        assert controller.setColumnType("V", "decimal_number"), controller.statusMessage
        settle(app, controller)
        shown = [None if value is None else str(value) for value in column(app, controller, "V")]
        assert shown == expected, controller.statusMessage
    for kind, wells, read in (
            ("column", [("X-axis", "V"), ("Y-axis", "Qty")], lambda c: [row["label"] for row in c.visualSeries("v")]),
            ("slicer", [("Fields", "V")], lambda c: [item["label"] for item in c.slicerItems("v", "")])):
        sweep.reset(large)
        sweep.add(large, kind, wells)
        labels = [label for label in sweep.settle(app, large, read) if label not in ("", "(Blank)", "(null)")]
        assert sorted(Decimal(label) for label in labels) == sorted(map(Decimal, items)), (kind, labels)


@pytest.mark.parametrize("cells", [
    (".5", "5.", "2.50", "0.0000001", "1" * 31, "1,000", "1000", "007"),  # no number has two texts
    ("1.50e1", "15", "2.5", "2.50", "1e-3", "0.0010"),  # fix37 converted it: its two texts stay
])
def test_a_column_without_a_new_conflict_still_converts_on_a_large_table(cells):
    app, small, large = pair("V,Qty\n" + "".join(f'"{cell}",1\n' for cell in cells + ("abc",)))
    for controller in (small, large):
        assert controller.setColumnType("V", "decimal_number"), controller.statusMessage
        settle(app, controller)
        shown = [None if value is None else str(value) for value in column(app, controller, "V")]
        assert shown == [str(Decimal(cell.replace(",", ""))) for cell in cells] + [None], controller.statusMessage


def test_one_text_for_a_number_still_converts_on_a_large_table():
    """No split: the same text twice ("1e-7" and "0.0000001" are both 1E-7)."""
    cells = ["1e-7", "0.0000001", "1e3", "+1e3", "1000.5", "2.5", "1e-3", "0.001"]
    app, small, large = pair("V,Qty\n" + "".join(f"{cell},1\n" for cell in cells + ["abc"]))
    for controller in (small, large):
        assert controller.setColumnType("V", "decimal_number"), controller.statusMessage
        settle(app, controller)
        shown = [None if value is None else str(value) for value in column(app, controller, "V")]
        assert shown == ["1E-7", "1E-7", "1000", "1000", "1000.5", "2.5", "0.001", "0.001", None], controller.statusMessage


@pytest.mark.parametrize("target, cells, expected", [
    ("whole_number", ["1,234.50", "-1,234,567.50", "1,235.5", "7", "abc", ""],
     ["1234", "-1234568", "1236", "7", None, None]),  # half to even (saved answer c0609)
    ("datetime", ["2026-01-05 08:30:00.5", "2026-01-05T08:30:00.025", "2026-01-05 09:00:00", "abc", ""],
     ["2026-01-05T08:30:00.500000", "2026-01-05T08:30:00.025000", "2026-01-05T09:00:00", None, None]),
])
def test_change_type_takes_grouped_decimals_and_fractions_on_a_large_table(target, cells, expected):
    """OI-764: expected values are the cells by hand (``datetime.isoformat()`` for date/times)."""
    app, small, large = pair("V,Qty\n" + "".join(f'"{cell}",1\n' for cell in cells))
    for controller in (small, large):
        assert controller.setColumnType("V", target), controller.statusMessage
        settle(app, controller)
        shown = [value.isoformat() if isinstance(value, datetime) else None if value is None else str(value)
                 for value in column(app, controller, "V")]
        assert shown == expected, controller.statusMessage


@pytest.mark.parametrize("command", ["sort", "filter"])
def test_a_converted_exponent_column_sorts_and_filters_on_a_large_table(command):
    """OI-763: expected rows are the numbers of the cells in plain Python."""
    cells = ["1e3", "7", "2000", "-2.5e+2", "1e-7", "9.99999999e-10", "1e10"]
    app, small, large = pair("V,Qty\n" + "".join(f"{cell},1\n" for cell in cells + ["abc"]))
    assert large.filterStoreRows(large._active_source_id, "V", "not_equals", "abc"), large.statusMessage
    settle(app, large)
    assert large.setColumnType("V", "decimal_number"), large.statusMessage
    settle(app, large)
    if command == "sort":
        assert large.sortStoreRows(large._active_source_id, "V", "asc"), large.statusMessage
        expected = sorted(map(Decimal, cells))
    else:
        assert large.filterStoreRows(large._active_source_id, "V", "greater_than", "100"), large.statusMessage
        expected = [value for value in map(Decimal, cells) if value > 100]
    settle(app, large)
    assert [Decimal(value) for value in column(app, large, "V")] == expected, large.statusMessage
