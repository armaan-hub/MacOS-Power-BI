"""UX24.A4 OI-547: a sorted Table's groups are cut in the store. Expected: plain Python on the same rows, and the path
without the cut (keep = sys.maxsize, the one before this task)."""
from __future__ import annotations

import csv
import random
import sys
from pathlib import Path

import pytest

from analytics_studio.store import ProjectStore, dax_route, import_csv_to_store
from analytics_studio.store.duck_store import StoreReader
from tests.test_dax_route import make_project

TYPES = {"name": "text", "qty": "whole_number", "other": "whole_number"}
NAMES = ["ant", "Ant", "ANT", "bee", "Cat", "cat", "dog", "", " ant", "bee ", "é", "o'hare"]
VALUES = (("qty", "SUM(t[qty])"), ("other", "SUM(t[other])"))


def make_rows(seed):
    rnd = random.Random(seed)
    pool = list(NAMES) + [f"item{i}" for i in range(rnd.choice([0, 30, 60, 200]))]
    if seed % 10 == 3:  # every total equal
        return [[name, "5", "1"] for name in pool]
    rows = []
    for _ in range(rnd.randrange(3, 500)):
        qty = "" if rnd.random() < 0.25 else str(rnd.randrange(-4, 5))
        rows.append([rnd.choice(pool), qty, "" if rnd.random() < 0.1 else str(rnd.randrange(-3, 4))])
    rows.append(["ant", "1", "1"])
    return rows


def shown(answer, descending):
    """The first 50 rows as the Table sorts them: by the number, blank last, equal values as they came."""
    filled = [row for row in answer.rows if row[1]["qty"] is not None]
    filled.sort(key=lambda row: float(row[1]["qty"]), reverse=descending)
    return (filled + [row for row in answer.rows if row[1]["qty"] is None])[:50]


def python_answer(rows, descending, values):
    """[(name, qty total or None)] of the first 50: one group per name, case and trailing spaces ignored, in row order."""
    groups = {}
    for name, qty, _other in rows:
        entry = groups.setdefault(name.rstrip(" ").casefold(), [name, None])
        if qty:
            entry[1] = (entry[1] or 0) + int(qty)
    found = list(groups.values())
    filled = sorted((g for g in found if g[1] is not None), key=lambda g: g[1], reverse=descending)
    return (filled + [g for g in found if g[1] is None])[:50], len(found)


def ask(store, project, values, keep):
    return dax_route.route_rows(project, (("t", "name", None),), values, keep=keep, project_store=store,
                                filter_context=())


def open_store(base, name, rows):
    path = base / f"{name}.csv"
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(list(TYPES))
        writer.writerows(rows)
    store = ProjectStore.open(str(base / f"{name}.npa.data"))
    import_csv_to_store(store.store, "t_csv", Path(path), {})
    return store


@pytest.mark.parametrize("seed", range(40))
def test_sorted_cut_is_the_full_path_and_python(tmp_path, seed):
    rows = make_rows(seed)
    store = open_store(tmp_path, "t", rows)
    project = make_project(types=TYPES)
    try:
        for values in (VALUES[:1], VALUES):
            full = ask(store, project, values, sys.maxsize)
            for descending in (False, True):
                cut = ask(store, project, values, dax_route.SortedKeep(51, descending))
                if isinstance(full, dax_route.RouteRefusal):
                    assert cut == full
                    continue
                assert not isinstance(cut, dax_route.RouteRefusal), cut.message
                assert shown(cut, descending) == shown(full, descending), (seed, descending)
                assert cut.total == full.total == len(full.rows)
                want, total = python_answer(rows, descending, values)
                got = [[row[0][0], None if row[1]["qty"] is None else int(row[1]["qty"])] for row in shown(cut, descending)]
                assert [[n.rstrip(" ").casefold(), v] for n, v in got] == [[n.rstrip(" ").casefold(), v] for n, v in want], (seed, descending)
                assert cut.total == total
    finally:
        store.close()


def test_a_sorted_table_hands_python_few_rows(tmp_path, monkeypatch):
    rows = [[f"item-{i:05d}", str((i * 7919) % 100_003), "1"] for i in range(20_000)]
    store = open_store(tmp_path, "big", rows)
    handed = []
    real = StoreReader.execute

    def execute(self, sql, params=()):
        out = real(self, sql, params)
        handed.append(len(out))
        return out

    monkeypatch.setattr(StoreReader, "execute", execute)
    try:
        answer = ask(store, make_project(types=TYPES), VALUES[:1], dax_route.SortedKeep(51, True))
    finally:
        store.close()
    assert answer.total == 20_000 and len(answer.rows) == 51 and sum(handed) <= 1_000, (answer.total, sum(handed))


def test_the_keep_of_another_sort_is_another_request():
    a, b = dax_route.SortedKeep(51, True), dax_route.SortedKeep(51, False)
    assert a != b and a != sys.maxsize and a == dax_route.SortedKeep(51, True) and len({a, b}) == 2


@pytest.fixture(scope="module")
def table(tmp_path_factory):
    from test_ux19_a3_large import pair

    rows = [["R", f"c{(i * 13) % 200:03d}", str((i * 7) % 11), "1"] for i in range(900)]
    return pair(tmp_path_factory, ["Region", "City", "Amount", "Qty"], rows)


@pytest.mark.parametrize("column,clicks", [("Amount", 1), ("Amount", 2), ("City", 2)])
def test_a_sorted_table_in_the_app_reads_as_in_memory(table, column, clicks):
    from test_ux19_a3_large import drawn, sweep

    def setup(c):
        sweep.add(c, "table", [("Fields", "City"), ("Fields", "Amount")], title="t")
        for _ in range(clicks):
            c.toggleVisualTableSort("t", column)

    memory, store = drawn(table, setup, lambda c: c.visualTableData("t"))
    assert len(memory["rows"]) == 50 and memory["total_rows"] == 200
    assert [r["values"] for r in store["rows"]] == [r["values"] for r in memory["rows"]]
    assert store["total_rows"] == 200
