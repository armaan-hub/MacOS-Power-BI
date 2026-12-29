"""UX29.B1: Change Type on a large table gives the small table's cells.

OI-743: the reference is the small table's cell on fix37 (no saved answer for these forms); the expected texts below
are the source digits, ``'%.17g' % x``, ``'%.15g' % x`` with a capital E, and ``datetime.isoformat()``. The fixtures in
tests/fixtures/ux29_b1 are projects saved by the fix37 code with a step that has no ``cells: pbi_text`` mark."""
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
    "long": [("0.123456789012345670", "0.12345678901234567"), ("1.2345678901234567e-7", "1.2345678901234567E-7"),
             ("12e-8", "1.2E-07"), ("0.1234e-4", "1.234E-05"), ("0.1234567890123456", "%.17g" % 0.1234567890123456),
             ("0.123456789012345678", "%.17g" % 0.123456789012345678), ("1.234e-7", "1.234E-07"), ("1e-7", "1E-07"),
             ("0.0000001", "1E-07"), ("1e-30", "1E-30"), ("-1e-7", "-1E-07"), ("00.000001", "1E-06"),
             ("-0.0", "-0"), ("0.0", "0"), ("007.10", "7.1"), ("123456789012345678.5", "123456789012345678.5")],
    "big": [("1.5E+15", "1500000000000000"), ("1e16", "1E+16"), ("1e30", "1E+30"), ("2.5", "2.5")],
    "datetime": [(c, datetime.fromisoformat(c).isoformat()) for c in FRACTIONS]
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
            expected.append(value if value is None or isinstance(value, str) else engine._new_step_text(value))
        assert [row[0] for row in con.execute(plan.select_sql).fetchall()] == expected


def test_change_type_to_decimal_writes_the_small_tables_text_on_a_large_table():
    """OI-714: expected texts are ``str(Decimal(cell))``; a cell that is no number is blank."""
    cells = ["1e3", "1e-7", "0.0000001", "1e30", "1" + "0" * 30, "+2E2", "-1.5e-9", "2.5"]
    app, small, large = pair("V,Qty\n" + "".join(f"{cell},1\n" for cell in cells + ["abc"]))
    for controller in (small, large):
        assert controller.setColumnType("V", "decimal_number"), controller.statusMessage
        settle(app, controller)
        shown = [None if value is None else str(value) for value in column(app, controller, "V")]
        assert shown == [str(Decimal(cell)) for cell in cells] + [None], controller.statusMessage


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


SECOND = ["2.5", "007", "1.50", "1e3", "abc", "2026-01-05", "null", "007"]


NUMBERS = ["2.5", "007", "1.50", "1e3", "null", "007"]


def _cells(app, controller):
    return [None if value is None else str(value) for value in column(app, controller, "V")]


def _do(app, controller, action):
    assert action(), controller.statusMessage
    settle(app, controller)


@pytest.mark.parametrize("chain", [
    ["decimal_number", "whole_number"], ["decimal_number", "text"], ["whole_number", "decimal_number"],
    ["decimal_number", "text", "whole_number"], ["whole_number", "decimal_number", "whole_number", "text"],
])
def test_oi485_a_second_change_type_answers_as_the_small_table(chain):
    """OI-485: the reference is the small table, which reads the original text again."""
    app, small, large = pair("V,Qty\n" + "".join(f"{cell},1\n" for cell in SECOND))
    for controller in (small, large):
        for kind in chain:
            _do(app, controller, lambda: controller.setColumnType("V", kind))
    assert _cells(app, large) == _cells(app, small), large.statusMessage
    if chain[-1] == "text":
        assert _cells(app, large) == SECOND  # the file's text again


def test_oi485_undo_save_and_remove_duplicates_after_a_second_change_type(tmp_path):
    from unittest.mock import patch

    app, _small, large = pair("V,Qty\n" + "".join(f"{cell},1\n" for cell in NUMBERS))
    original = _cells(app, large)
    _do(app, large, lambda: large.setColumnType("V", "decimal_number"))
    _do(app, large, lambda: large.setColumnType("V", "whole_number"))
    source = next(s for s in large._project["data_sources"] if s["id"] == large._active_source_id)
    assert [s["type"] for s in source["store"]["derived"]["steps"]] == ["whole_number"]
    _do(app, large, lambda: large.undoLastStoreStep(large._active_source_id))
    assert _cells(app, large) == original

    _do(app, large, lambda: large.setColumnType("V", "decimal_number"))
    _do(app, large, lambda: large.setColumnType("V", "whole_number"))
    _do(app, large, lambda: large.removeStoreDuplicates(large._active_source_id, ["V"]))
    # plain Python: 2.5 -> 2 (half to even), 007 -> 7, 1.50 -> 2, 1e3 -> 1000, null -> blank
    assert _cells(app, large) == ["2", "7", "1000", None], large.statusMessage

    saved = tmp_path / "p.npa"
    with patch("analytics_studio.controller.QMessageBox"):
        assert large._save_to(saved), large.statusMessage
        assert large.open_project_path(saved), large.statusMessage
        settle(app, large)
    assert _cells(app, large) == ["2", "7", "1000", None], large.statusMessage


def test_oi485_still_refused_in_words_when_the_last_step_is_another_one():
    app, _small, large = pair("V,Qty\n" + "".join(f"{cell},1\n" for cell in SECOND))
    _do(app, large, lambda: large.setColumnType("V", "decimal_number"))
    _do(app, large, lambda: large.setColumnType("Qty", "text"))
    before = _cells(app, large)
    assert not large.setColumnType("V", "whole_number")
    assert "already converted" in large.statusMessage
    assert _cells(app, large) == before
