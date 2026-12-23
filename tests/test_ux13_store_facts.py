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


@pytest.mark.parametrize("change", ["reload with other data", "type change", "removed column"])
def test_the_same_table_name_with_other_cells(store, change):
    fill(store, ["1.5"])
    assert scale(store) == 4 and not dax_sql.in_column_has_non_ascii(store, ("t", "a"))
    store.drop_table("t")
    fill(store, ["2.123456789", "é"])
    assert scale(store) == 9 and dax_sql.in_column_has_non_ascii(store, ("t", "a"))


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


# sort step, rename and removed column through the app: each writes a new physical table
def test_the_table_steps_show_the_new_cells(tmp_path: Path):
    from tests.test_controller_store_remove_column import HEADERS, ROWS

    controller, source_id = make_controller(tmp_path, HEADERS, ROWS)
    try:
        controller.add_visual("column", "v", 20, 20, 600, 400)
        controller.selectVisual("v")
        controller.add_field_to_well("X-axis", "region")
        controller.add_field_to_well("Y-axis", "amount")
        want = {f"R{r}": float(sum(row[2] for row in ROWS if row[1] == f"R{r}")) for r in range(3)}

        def shown():
            return {point["label"]: point["value"] for point in controller.visualSeries("v")}

        assert shown() == want
        assert run(controller, "sortStoreRows", source_id, "amount", "desc"), controller.statusMessage
        assert shown() == want
        assert run(controller, "removeStoreColumn", source_id, "qty"), controller.statusMessage
        assert shown() == want
        assert run(controller, "renameStoreColumn", source_id, "id", "key"), controller.statusMessage
        assert shown() == want
        assert run(controller, "keepTopStoreRows", source_id, 3), controller.statusMessage
        top = sorted(ROWS, key=lambda row: -row[2])[:3]
        assert shown() == {row[1]: float(row[2]) for row in top}
    finally:
        controller._close_project_store()
