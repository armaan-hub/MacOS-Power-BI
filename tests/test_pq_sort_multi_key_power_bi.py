"""Multi-key Sort Rows against Power BI's saved answers: one 7-row table, a text key ``a`` and a number key ``b``, in the
four direction combinations (Table.Sort with two criteria).

The 7 rows and Power BI's four id orders are written out below (they were measured with a Table.Sort of this table,
where the empty text in ``a`` is an empty text cell and the empty cell in ``b`` is null). Each order is checked
through three routes: the engine (``apply_transformations`` with one ``sort_rows_by_columns`` step), the M route
(``parse_m_script`` of the Table.Sort expression, then ``apply_transformations``) and the store (a real DuckDB store
table; the store has no multi-key step, so the controller's two single ``sort_rows`` steps are applied lowest key
first, as the controller does).
"""

from __future__ import annotations

from pathlib import Path

import pytest

from analytics_studio.file_import import ImportCandidate
from analytics_studio.power_query_m import parse_m_script
from analytics_studio.transformations import apply_transformations
from tests.store_sort_step_support import make_controller, no_blocking_dialogs, qapp, run, store_cells

USED_FIXTURES = (qapp, no_blocking_dialogs)  # the Qt fixtures the store route needs
pytestmark = pytest.mark.usefixtures("qapp", "no_blocking_dialogs")

HEADERS = ["id", "a", "b"]
# id, a (text: "" is an empty text cell), b (whole number; None is null)
ROWS: list[tuple[str, str, int | None]] = [
    ("r0", "x", 2),
    ("r1", "", None),
    ("r2", "y", None),
    ("r3", "", 1),
    ("r4", "x", 3),
    ("r5", "y", 5),
    ("r6", "", None),
]
INITIAL_TYPES = {"id": "text", "a": "text", "b": "whole_number"}

# (a direction, b direction) -> Power BI's id order
POWER_BI: dict[tuple[str, str], list[str]] = {
    ("asc", "desc"): ["r3", "r1", "r6", "r4", "r0", "r5", "r2"],
    ("asc", "asc"): ["r1", "r6", "r3", "r0", "r4", "r2", "r5"],
    ("desc", "asc"): ["r2", "r5", "r0", "r4", "r1", "r6", "r3"],
    ("desc", "desc"): ["r5", "r2", "r4", "r0", "r3", "r1", "r6"],
}
ORDER_WORDS = {"asc": "Ascending", "desc": "Descending"}


def candidate() -> ImportCandidate:
    rows = [{"id": i, "a": a, "b": b} for i, a, b in ROWS]
    return ImportCandidate("csv", list(HEADERS), rows, {"encoding": "utf-8"}, [])


def ids_of(rows: list[dict[str, object]]) -> list[str]:
    return [str(row["id"]) for row in rows]


def multi_key_step(a: str, b: str) -> dict[str, object]:
    return {"op": "sort_rows_by_columns", "sorts": [{"column": "a", "direction": a},
                                                    {"column": "b", "direction": b}]}


def m_script(a: str, b: str) -> str:
    return (
        "let\n"
        '    Source = #"Sales Data",\n'
        f'    Sorted = Table.Sort(Source, {{{{"a", Order.{ORDER_WORDS[a]}}}, {{"b", Order.{ORDER_WORDS[b]}}}}})\n'
        "in\n"
        "    Sorted"
    )


CASES = sorted(POWER_BI)


@pytest.mark.parametrize("a,b", CASES, ids=[f"a-{a}-b-{b}" for a, b in CASES])
def test_the_engine_sort_rows_by_columns_matches_power_bi(a: str, b: str) -> None:
    result = apply_transformations(candidate(), [multi_key_step(a, b)], initial_types=INITIAL_TYPES)
    assert ids_of(result.rows) == POWER_BI[(a, b)]


@pytest.mark.parametrize("a,b", CASES, ids=[f"a-{a}-b-{b}" for a, b in CASES])
def test_the_m_table_sort_matches_power_bi(a: str, b: str) -> None:
    steps = parse_m_script(m_script(a, b), "Sales Data", initial_column_types=INITIAL_TYPES)
    assert len(steps) == 1, steps
    sorts = steps[0].get("sorts")
    assert sorts == [{"column": "a", "direction": a}, {"column": "b", "direction": b}], steps
    result = apply_transformations(candidate(), steps, initial_types=INITIAL_TYPES)
    assert ids_of(result.rows) == POWER_BI[(a, b)]


@pytest.mark.parametrize("a,b", CASES, ids=[f"a-{a}-b-{b}" for a, b in CASES])
def test_the_store_applies_the_sorts_lowest_key_first_and_matches_power_bi(tmp_path: Path, a: str, b: str) -> None:
    csv_rows = [[i, a_cell, "" if b_cell is None else str(b_cell)] for i, a_cell, b_cell in ROWS]
    controller, sid = make_controller(tmp_path, HEADERS, csv_rows)
    try:
        assert run(controller, "sortStoreRows", sid, "b", b) is True, controller.statusMessage
        assert run(controller, "sortStoreRows", sid, "a", a) is True, controller.statusMessage
        assert [row[0] for row in store_cells(controller)] == POWER_BI[(a, b)]
    finally:
        controller._close_project_store()
