"""UX18.B5: open rows fixed by track B (synthetic data; expected values from saved Power BI answers or plain Python)."""
from __future__ import annotations

import time

import pytest

from test_ux16_dax import sweep

# ---- OI-390: COUNTA skips empty number cells (briefs/UX18_pbi_answers.md UX18.B5: 5 rows, 2 blanks -> 3) ------------
# Note is a text column: its 2 empty cells are empty text, which is a value (test_iteration88_fixtures.py chunk9)
HEADERS = ["Sales", "Qty", "Note", "Amount"]  # Power BI's Facts(Sales, Quantity, Note); Amount only feeds the sweep's measure
# Qty holds Quantity + 0.5: a large table refuses IN on a whole number column (older, not this row)
FACTS = [["1", "1.5", "Paid", "1"], ["", "2.5", "", "1"], ["2", "3.5", "Paid", "1"], ["", "4.5", "", "1"], ["3", "5.5", "Late", "1"]]
COUNTS = [
    ("COUNTA(sales[Sales])", 3), ("COUNT(sales[Sales])", 3), ("COUNTBLANK(sales[Sales])", 2), ("COUNTA(sales[Note])", 5),
    ("CALCULATE(COUNTA(sales[Sales]),sales[Qty] IN {1.5,2.5,3.5})", 2), ("CALCULATE(COUNTA(sales[Sales]),sales[Qty] IN {2.5,4.5})", None),
    ("CALCULATE(COUNTA(sales[Sales]),sales[Qty] < 4)", 2),  # plain Python: of rows 1 to 3 two have a Sales value
]


def controllers(tmp_path_factory, headers, rows):
    saved = sweep.HEADERS
    sweep.HEADERS = headers
    try:
        return sweep.build_controllers(tmp_path_factory.mktemp("ux18_b5"), rows)
    finally:
        sweep.HEADERS = saved


@pytest.fixture(scope="module")
def facts(tmp_path_factory):
    app, memory, store = controllers(tmp_path_factory, HEADERS, FACTS)
    yield app, memory, store
    store._close_project_store()


def card(app, controller, expression):
    sweep.reset(controller)
    name = f"P{len(controller._project['model'].get('measures', []))}"
    controller.create_measure(name, expression)
    assert name in {m["name"] for m in controller._project["model"].get("measures", [])}, controller.statusMessage
    sweep.add(controller, "card", [("Fields", f"__dax_measure__:{name}")])
    return sweep.settle(app, controller, sweep.getter("card"))


@pytest.mark.parametrize("expression,want", COUNTS)
def test_counta_skips_empty_cells_in_memory_and_on_a_large_table(facts, expression, want):
    app, memory, store = facts
    # IN on a number column is refused in words on a large table (dax_route.py, older than this row): memory only
    shown = [card(app, controller, expression) for controller in ((memory,) if " IN " in expression else (memory, store))]
    print(shown)
    for found in shown:
        assert found.get("value") == ("—" if want is None else str(want)), shown


def test_counta_of_a_calculated_number_column_skips_its_blanks(tmp_path_factory):
    # a large table refuses DAX calculated columns, and a calculated column cannot return text: memory only
    app, memory, store = controllers(tmp_path_factory, HEADERS, FACTS)
    try:
        assert memory.save_calculated_column("Low", "IF(sales[Qty] < 4, 1, BLANK())") == ""
        found = card(app, memory, "COUNTA(sales[Low])")
        assert found.get("value") == "3", found  # plain Python: Qty is below 4 in rows 1 to 3
    finally:
        store._close_project_store()


# ---- OI-330: Change Type to Date/Time reads month/day/year slash text (pq_change_type_answers.json c0420) ------------
def test_slash_dates_to_date_time_on_a_large_table_as_in_memory(tmp_path_factory):
    rows = [[f"{1 + i % 12:02d}/{1 + i % 28:02d}/2026" if i % 9 else "31/12/2026", str(i)] for i in range(700)]
    app, memory, store = controllers(tmp_path_factory, ["When", "Amount", "Qty"], [[when, "1", n] for when, n in rows])
    try:
        # 31/12 is month 31: an error cell in memory, blank on a large table (plan 13.11 option B)
        want = [f"2026-{w[:2]}-{w[3:5]}T00:00:00" if int(w[:2]) <= 12 else None for w, _ in rows]
        shown = []
        for controller in (memory, store):
            sweep.reset(controller)
            assert controller.setColumnType("When", "datetime"), controller.statusMessage
            deadline = time.monotonic() + 120
            while controller._large_import_job is not None and time.monotonic() < deadline:
                app.processEvents()
                time.sleep(0.01)
            shown.append(converted(app, controller))
        assert shown[0] == want, (shown[0][:12], memory.statusMessage)
        assert shown[1] == want, (shown[1][:12], store.statusMessage)
    finally:
        store._close_project_store()


def converted(app, controller):
    """The When cells as text, None for a blank or error cell."""
    app.processEvents()
    project_store = controller._project_store
    if project_store is None:
        found = [r["When"] for r in controller._query_candidates[controller._active_source_id].rows]
        return [v.isoformat() if hasattr(v, "isoformat") else None for v in found]
    table = sorted(project_store.store.table_names(), key=len)[-1]  # the newest derived table
    found = project_store.store.execute(f'SELECT "When" FROM "{table}" ORDER BY "__rn"')
    return [v.isoformat() if hasattr(v, "isoformat") else (v or None) for (v,) in found]


# ---- OI-375 (part): AM/PM and one-digit time parts (tests/pq_convert_answers.json) ------------
CLOCKS = [("2026-01-05 10:00:00 PM", "2026-01-05T22:00:00"), ("1/5/2026 1:02:03 pm", "2026-01-05T13:02:03"),
          ("2026-01-05 10 AM", "2026-01-05T10:00:00"), ("2026-01-05 10:0:0", "2026-01-05T10:00:00"),
          ("2026-01-05 0:30 AM", "2026-01-05T00:30:00"), ("1/5/2026 10:00 AM", "2026-01-05T10:00:00"),
          ("2026-01-05 13:00 PM", "2026-01-05T13:00:00"), ("2026-01-05 12:00:00 AM", "2026-01-05T00:00:00")]


def test_clock_text_to_date_time_on_a_large_table_as_in_memory(tmp_path_factory):
    rows = [[CLOCKS[i % len(CLOCKS)][0], "1", str(i)] for i in range(640)]
    app, memory, store = controllers(tmp_path_factory, ["When", "Amount", "Qty"], rows)
    try:
        want = [CLOCKS[i % len(CLOCKS)][1] for i in range(640)]
        for controller in (memory, store):
            sweep.reset(controller)
            assert controller.setColumnType("When", "datetime"), controller.statusMessage
            deadline = time.monotonic() + 120
            while controller._large_import_job is not None and time.monotonic() < deadline:
                app.processEvents()
                time.sleep(0.01)
            found = converted(app, controller)
            assert found == want, (found[:8], controller.statusMessage)
    finally:
        store._close_project_store()
