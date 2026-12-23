"""UX13.2 (OI-217): whole-table answers kept by the store (decimal places, non-ASCII text, dates, spellings).

Each test changes the data so that an old answer would be visibly wrong."""

from __future__ import annotations

from pathlib import Path

import pytest

from analytics_studio.store import dax_sql
from analytics_studio.store.duck_store import DuckStore
from tests.store_column_step_support import (  # noqa: F401 (fixtures)
    make_controller, no_blocking_dialogs, qapp, run,
)


def fill(store: DuckStore, values: list[str], name: str = "t") -> None:
    store.create_table(name, [("a", "text")])
    store.append_rows(name, [[value] for value in values])


def scale(store, name: str = "t") -> int:
    return dax_sql.column_decimal_meta(store, name, ["a"])["a"].scale


def spellings(store) -> dict:
    return dict(dax_sql.table_fact(store, "t", dax_sql.group_dictionary_sql("t", "a")))


@pytest.fixture
def store(tmp_path: Path):
    with DuckStore(str(tmp_path / "a.duckdb")) as opened:
        yield opened


def test_an_unchanged_table_is_asked_once(store, monkeypatch):
    fill(store, ["1.5"])
    asked: list[str] = []
    real = store.execute
    monkeypatch.setattr(store, "execute", lambda sql, params=(): asked.append(sql) or real(sql, params))
    assert [scale(store), scale(store)] == [4, 4] and len(asked) == 1


def test_append(store):
    fill(store, ["1.5"])
    assert scale(store) == 4
    assert not dax_sql.in_column_has_non_ascii(store, ("t", "a"))
    before = spellings(store)
    store.append_rows("t", [["1.1234567"], ["é"]])
    assert scale(store) == 7
    assert dax_sql.in_column_has_non_ascii(store, ("t", "a"))
    assert spellings(store) != before


# The same table name holding other cells: each case changes something an old answer would get visibly wrong
def reloaded(store):
    fill(store, ["north", "NORTH"])
    before = spellings(store)
    store.drop_table("t")
    fill(store, ["NORTH", "north"])  # the same rows the other way round: another first spelling
    assert spellings(store) != before


def retyped(store):
    fill(store, ["1.5", "2"])  # a number column
    assert scale(store) == 4 and not dax_sql.in_column_has_non_ascii(store, ("t", "a"))
    store.drop_table("t")
    fill(store, ["2.123456789", "é"])  # the same name now holds text
    assert scale(store) == 9 and dax_sql.in_column_has_non_ascii(store, ("t", "a"))


def column_removed(store):
    store.create_table("t", [("a", "text"), ("b", "text")])
    store.append_rows("t", [["1.5", "0.1234567"]])
    assert scale(store) == 4
    store.drop_table("t")
    fill(store, ["0.1234567"])  # "a" is gone and the other column took its name
    assert scale(store) == 7


@pytest.mark.parametrize("change", [reloaded, retyped, column_removed])
def test_the_same_table_name_with_other_cells(store, change):
    change(store)


def test_a_write_during_the_query_is_not_kept(store, monkeypatch):
    fill(store, ["1.5"])
    real = store.execute

    def writes_meanwhile(sql, params=()):
        rows = real(sql, params)
        monkeypatch.setattr(store, "execute", real)
        store.append_rows("t", [["1.123456"]])
        return rows

    monkeypatch.setattr(store, "execute", writes_meanwhile)
    assert scale(store) == 4  # what the query saw
    assert scale(store) == 6


def test_a_committing_write_is_asked_again(store):
    fill(store, ["1.5"])
    assert scale(store) == 4
    with store._flagged("t"):
        store._conn.execute("INSERT INTO t (a) VALUES ('1.123456')")  # visible before the token moves
        assert scale(store) == 6


def test_a_second_project_with_the_same_table_name(tmp_path: Path):
    for index, (value, want) in enumerate([("1.5", 4), ("1.12345678", 8)]):  # New, then Open of another project
        with DuckStore(str(tmp_path / f"{index}.duckdb")) as store:
            fill(store, [value])
            assert scale(store) == want


def test_at_most_256_answers(store):
    fill(store, ["1.5"])
    for index in range(300):
        dax_sql.table_fact(store, "t", f"SELECT {index} FROM t")
    assert len(store._facts) == 256
    store.append_rows("t", [["2"]])
    scale(store)
    assert len(store._facts) == 1


# sort step, rename and removed column through the app: each changes what the chart has to show
def test_the_table_steps_show_the_new_cells(tmp_path: Path):
    headers = ["id", "region", "amount", "qty"]
    rows = [[1, "north", 10, "1.1234567"], [2, "North", 20, "2.0000001"], [3, "south", 30, "3.5"]]
    controller, source_id = make_controller(tmp_path, headers, rows)
    try:
        def chart():
            controller.add_visual("column", "v", 20, 20, 600, 400)
            controller.selectVisual("v")
            controller.add_field_to_well("X-axis", "region")
            controller.add_field_to_well("Y-axis", "amount")

        def shown():
            return {point["label"]: point["value"] for point in controller.visualSeries("v")}

        chart()
        assert shown() == {"north": 30.0, "south": 30.0}, controller.statusMessage
        # sorted, the other spelling comes first
        assert run(controller, "sortStoreRows", source_id, "amount", "desc"), controller.statusMessage
        assert shown() == {"North": 30.0, "south": 30.0}
        # "amount" goes and "qty" (7 decimal places) takes its name (a used column cannot be removed: the chart goes first)
        controller.remove_visual(controller._active_page()["visuals"][0]["id"])
        assert run(controller, "removeStoreColumn", source_id, "amount"), controller.statusMessage
        assert run(controller, "renameStoreColumn", source_id, "qty", "amount"), controller.statusMessage
        chart()
        assert shown() == pytest.approx({"North": 3.1234568, "south": 3.5}, abs=1e-9), controller.statusMessage
    finally:
        controller._close_project_store()


def test_a_relationship_change_shows_the_other_key(tmp_path: Path, monkeypatch):
    import tests.test_ux11_store_relationship as rel

    # "Channel" holds a second customer key: the same sales related the other way
    keys = [row[0] for row in rel.CUSTOMERS[1:]]
    sales = [[keys[i % 6], keys[(i + 2) % 6], str(100 * (i % 6) + 1)] for i in range(900)]
    monkeypatch.setattr(rel, "SALES", sales)
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication(["ux13 facts"])
    controller = rel.build(app, tmp_path)
    try:
        controller.selectTable(rel.table_source(controller, "sales"))
        rel.relate(controller)
        rel.chart(controller)
        first = rel.total_by(rel.by_segment)
        assert rel.series(app, controller, "c") == first, controller.statusMessage
        rel.relate(controller, from_column="Channel", **{"from": "sales[Channel]"})
        second = rel.total_by(lambda r: rel.SEGMENT[r[1].casefold()])
        assert second != first
        assert rel.series(app, controller, "c") == second, controller.statusMessage
    finally:
        controller._close_project_store()
