"""UX25.A1: a large table reads the cells of a typed column as values (OI-608, OI-611, OI-606, OI-615).

Expected cells are plain Python on the synthetic rows; en-US text and ties to even follow the saved Power BI answers
tests/pq_change_type_answers.json c0501-c0525 (numbers), c0537, c0543, c0549, c0561, c0599, c0603, c0609, c0613."""
from __future__ import annotations

from datetime import date, datetime

import duckdb
import pytest
from PySide6.QtWidgets import QApplication

from analytics_studio.store import pq_facts
from analytics_studio.store.pq_plan import (
    CONVERT_UNUSUAL_TEXT, PlanNeedsFacts, PlanRefusal, PlanSql, plan_step, quote_identifier,
)
from test_controller_store_remove_column import make_controller, record
from test_ux24_b2_cleaning import (
    LARGE_COMMANDS, LARGE_KINDS, CannotAsk, check_large, model_types, wait,
)


@pytest.fixture(autouse=True)
def _qt():
    yield QApplication.instance() or QApplication(["a1"])


# ---- the plan on a small DuckDB table ------------------------------------------------------------------------------

def table(columns, rows):
    db = duckdb.connect()
    db.execute(f"CREATE TABLE t ({', '.join(quote_identifier(c) + ' VARCHAR' for c in columns)}, \"__rn\" BIGINT)")
    if rows:
        marks = ", ".join("?" * (len(columns) + 1))
        db.executemany(f"INSERT INTO t VALUES ({marks})", [[*row, n] for n, row in enumerate(rows)])
    return db


def run(db, columns, step, types, facts=None):
    """The rows (without __rn) the step leaves, planned as the controller plans it: facts when the plan asks."""
    plan = plan_step("t", columns, step, types=types, facts=facts)
    if isinstance(plan, PlanNeedsFacts):
        assert facts is None
        query = pq_facts.convert_facts_query("t", plan.column, plan.target)
        counts = db.execute(query.counts_sql).fetchall()
        return run(db, columns, step, types, query.read(counts, lambda: db.execute(query.odd_sql).fetchall()))
    if isinstance(plan, PlanRefusal):
        return plan.reason
    assert isinstance(plan, PlanSql)
    return [list(row[:-1]) for row in db.execute(plan.select_sql).fetchall()]


BLANKS = [["5", "a"], ["", ""], [None, "b"], ["null", "c"], ["  ", "d"], ["5", "a"]]
TYPED = {"n": "whole_number", "s": "text"}


def test_a_blank_typed_cell_is_null_and_blank_text_stays():
    want = [["5", "a"], [None, ""], [None, "b"], [None, "c"], [None, "d"], ["5", "a"]]
    db = table(["n", "s"], BLANKS)
    for step in ({"op": "keep_columns", "columns": ["n", "s"]}, {"op": "keep_top_rows", "count": 10}):
        assert run(db, ["n", "s"], step, TYPED) == want
    assert run(db, ["n", "s"], {"op": "convert_type", "column": "n", "type": "text"}, TYPED) == want


def test_remove_blank_rows_and_duplicates_read_blank_typed_cells_as_null():
    db = table(["n", "s"], BLANKS + [["null", ""]])
    kept = [r for r in BLANKS if not (r[0] in ("", None) and r[1] == "")]
    want = [[None if (r[0] or "").strip() in ("", "null") else r[0], r[1]] for r in kept]
    assert run(db, ["n", "s"], {"op": "remove_blank_rows"}, TYPED) == want
    got = run(db, ["n", "s"], {"op": "remove_duplicates", "columns": ["n"]}, TYPED)
    assert [r[0] for r in got] == ["5", None]


@pytest.mark.parametrize("rows", [[], [["", ""], ["null", ""], ["", ""]]], ids=["no-rows", "all-blank"])
def test_empty_and_all_blank_tables(rows):
    db = table(["n", "s"], rows)
    assert run(db, ["n", "s"], {"op": "remove_blank_rows"}, TYPED) == []
    assert run(db, ["n", "s"], {"op": "convert_type", "column": "n", "type": "text"}, TYPED) == [[None, ""]] * len(rows)


def test_512_typed_columns():
    names = [f"c{i}" for i in range(512)]
    db = table(names, [["1"] * 512, [""] * 512])
    types = {n: "whole_number" for n in names}
    assert run(db, names, {"op": "remove_blank_rows"}, types) == [["1"] * 512]
    assert run(db, names, {"op": "remove_duplicates"}, types) == [["1"] * 512, [None] * 512]


def test_no_types_keeps_the_cell_text():
    db = table(["n", "s"], BLANKS)
    assert run(db, ["n", "s"], {"op": "keep_columns", "columns": ["n", "s"]}, None) == BLANKS


def one(source, target, cells):
    db = table(["v"], [[c] for c in cells])
    got = run(db, ["v"], {"op": "convert_type", "column": "v", "type": target}, {"v": source})
    return got if isinstance(got, str) else [r[0] for r in got]


@pytest.mark.parametrize("source,cells,want", [
    ("decimal_number", ["1234.50", "0.10", "-1,234,567.891", "5.000", "1000000000000", "-0.0", "", None],
     ["1234.5", "0.1", "-1234567.891", "5", "1000000000000", "0", None, None]),
    ("decimal_number", ["1234567890.1234567", "1e20", "0.0000001"], ["1234567890.1234567", "1e20", "0.0000001"]),
    ("whole_number", [" 007", "1,000", "-5", "null"], ["7", "1000", "-5", None]),
    ("boolean", ["true", "FALSE", " True ", ""], ["true", "false", "true", None]),
    ("date", ["2024-01-05", "1/5/2024", "", "soon"], ["1/5/2024", "1/5/2024", None, "soon"]),
    ("datetime", ["2024-01-05 13:45:30", "2024-12-31", "2024-12-31T12:00:00", "2024-01-05 13:45:30.250"],
     ["1/5/2024 1:45:30 PM", "12/31/2024 12:00:00 AM", "12/31/2024 12:00:00 PM", "2024-01-05 13:45:30.250"]),
])
def test_typed_cells_to_text_are_the_en_us_value(source, cells, want):
    assert one(source, "text", cells) == want


def test_decimal_to_whole_number_ties_to_even():
    cells = ["2.5", "-2.5", "1.5", "0.5", "-0.5", "-0.4", "7.75", "2.5000000000000000000001", "1,000.50", ""]
    want = ["2", "-2", "2", "0", "0", "0", "8", "3", "1000", None]
    assert one("decimal_number", "whole_number", cells) == want


def test_boolean_to_numbers_and_date_time_to_date():
    for target in ("whole_number", "decimal_number"):
        assert one("boolean", target, ["true", "FALSE", "", "TRUE"]) == ["1", "0", None, "1"]
    assert one("datetime", "date", ["2024-01-05 13:45:30", "2024-12-31", ""]) == ["2024-01-05", "2024-12-31", None]


@pytest.mark.parametrize("source,target,cells", [
    ("boolean", "whole_number", ["true", "yes"]),
    ("datetime", "date", ["2024-01-05 13:45:30", "later"]),
    ("decimal_number", "whole_number", ["1.5", "1e3"]),
])
def test_a_cell_its_own_type_cannot_read_is_refused_in_words(source, target, cells):
    assert one(source, target, cells) == CONVERT_UNUSUAL_TEXT


@pytest.mark.parametrize("value,keep", [("true", [0, 2]), ("FALSE", [1]), ("yes", [])])
def test_equals_on_a_true_false_column_compares_the_value(value, keep):
    db = table(["id", "v"], [["0", "true"], ["1", "False"], ["2", "TRUE"], ["3", ""]])
    step = {"op": "filter_rows", "column": "v", "operator": "equals", "value": value}
    assert [int(r[0]) for r in run(db, ["id", "v"], step, {"v": "boolean"})] == keep


# ---- the app, 50,000 rows ------------------------------------------------------------------------------------------

def test_large_typed_columns_to_text(tmp_path):
    """OI-606 / OI-615, the large half."""
    values = [(date(2024, 1, 5), datetime(2024, 1, 5, 13, 45, 30), True, 1234.5),
              (date(2024, 12, 31), datetime(2024, 12, 31, 0, 0, 0), False, 0.1)]
    rows = [[d.isoformat(), t.strftime("%Y-%m-%d %H:%M:%S"), str(b).lower(), str(n)] for d, t, b, n in values]
    controller, sid = make_controller(tmp_path, ["d", "t", "b", "n"], rows * 25_000)
    try:
        assert model_types(controller) == {"d": "date", "t": "datetime", "b": "boolean", "n": "decimal_number"}
        for name in ("d", "t", "b", "n"):
            assert controller.convertStoreColumnType(sid, name, "text"), controller.statusMessage
            wait(controller)
            assert model_types(controller)[name] == "text", controller.statusMessage
        want = [(f"{d.month}/{d.day}/{d.year}",
                 f"{t.month}/{t.day}/{t.year} {t.hour % 12 or 12}:{t:%M:%S} {'AM' if t.hour < 12 else 'PM'}",
                 "true" if b else "false", str(n)) for d, t, b, n in values]
        with controller._project_store.read_lease() as store:
            got = store.execute(f'SELECT d, t, b, n FROM "{record(controller)["table"]}" ORDER BY "__rn"')
        assert len(got) == 50_000
        assert [tuple(r) for r in got] == want * 25_000
    finally:
        controller._close_project_store()


# The large cases plain Python cannot answer, each with its reason; every other large case must give the Python cells.
LEFT = {
    ("change_type", "text"): "text that is not a number: refused in words",
    ("change_type", "errors"): "a converted column is refused a second convert",
    ("remove_duplicates", "errors"): "each error cell is kept: no saved answer",
}


@pytest.mark.parametrize("command,kind", [(c, k) for c in LARGE_COMMANDS for k in LARGE_KINDS])
def test_large_cells_are_the_plain_python_cells(command, kind, tmp_path):
    try:
        check_large(command, kind, tmp_path)
    except CannotAsk as question:
        assert (command, kind) in LEFT, str(question)
    else:
        assert (command, kind) not in LEFT
