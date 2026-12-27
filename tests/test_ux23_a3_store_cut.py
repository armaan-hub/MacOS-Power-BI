"""UX23.A3 OI-266: a large table's Top N groups are cut in the store, not in Python.

Expected values are plain Python over the same synthetic rows; the "full" path is the same code with the store-side cut
switched off (the path before this task).
"""

from __future__ import annotations

import csv
import random
import re
from decimal import Decimal
from pathlib import Path

import pytest

from analytics_studio.store import ProjectStore, dax_route, import_csv_to_store
from analytics_studio.store.duck_store import StoreReader
from tests.test_dax_route import make_project

TYPES = {"name": "text", "shop": "text", "qty": "whole_number", "other": "whole_number"}
SEEDS = range(40)
NAMES = ["ant", "Ant", "ANT", "bee", "Cat", "cat", "dog", "eel", "fox", "gnu", "", "Unknown", "unknown", "o'hare", 'a"b', "é"]
SPACED = [" ant", "bee ", "\u00a0cat", "   ", "dog\u3000"]


def make_rows(seed: int) -> list[list[str]]:
    rnd = random.Random(seed)
    pool = rnd.sample(NAMES, rnd.randrange(1, len(NAMES) + 1))
    pool += [f"item{i}" for i in range(rnd.choice([0, 0, 20, 90]))]
    if seed % 5 == 4:
        pool += rnd.sample(SPACED, 2)  # outer white space: the full path stays
    flat = seed % 10 == 3  # every total equal
    rows = []
    if flat:
        rows = [[name, "s1", "5", "1"] for name in pool]
    else:
        for _ in range(rnd.randrange(3, 250)):
            qty = "" if rnd.random() < 0.15 else str(rnd.randrange(-4, 5))
            rows.append([rnd.choice(pool), rnd.choice(["s1", "s2", "S2", ""]), qty, str(rnd.randrange(0, 3))])
    rows.append(["ant", "s1", "1", "1"])
    return rows


@pytest.fixture(scope="module")
def stores(tmp_path_factory):
    base = tmp_path_factory.mktemp("ux23a3")
    opened: dict[int, tuple] = {}

    def get(seed: int):
        if seed not in opened:
            path = base / f"{seed}.csv"
            rows = make_rows(seed)
            with open(path, "w", newline="", encoding="utf-8") as handle:
                writer = csv.writer(handle)
                writer.writerow(list(TYPES))
                writer.writerows(rows)
            store = ProjectStore.open(str(base / f"{seed}.npa.data"))
            import_csv_to_store(store.store, "t_csv", Path(path), {})
            opened[seed] = (store, make_project(types=TYPES), rows)
        return opened[seed]

    yield get
    for store, _project, _rows in opened.values():
        store.close()


@pytest.fixture
def handed(monkeypatch):
    """The number of rows each query handed to Python."""
    seen: list[int] = []
    real = StoreReader.execute

    def execute(self, sql, params=()):
        out = real(self, sql, params)
        seen.append(len(out))
        return out

    monkeypatch.setattr(StoreReader, "execute", execute)
    return seen


def full_path(monkeypatch):
    monkeypatch.setattr(dax_route, "_top_n_cut", lambda *a, **k: None, raising=False)


def top_n(store, project, column, bottom, count, context=()):
    return dax_route.route_top_n(project, column, "qty", bottom, count, project_store=store, filter_context=context)


def expected_top_n(rows, bottom, count, keep=lambda row: True):
    """The labels the in-memory rule keeps (blank is Unknown, outer spaces do not count, ties go by name)."""
    totals: dict[str, int] = {}
    for row in rows:
        if keep(row) and row[2] != "":
            label = row[0].strip() or "Unknown"
            totals[label] = totals.get(label, 0) + int(row[2])
    ranked = sorted(totals, key=lambda n: (totals[n] if bottom else -totals[n], n.casefold(), n))
    return set(ranked[:count])


def kept_labels(condition):
    """The labels a RowCondition names, read back from its literals by asking which raw cells it holds."""
    listed = condition.sql.partition(" IN (")[2]  # nothing for FALSE
    cells = [found.replace("''", "'") for found in re.findall(r"'((?:[^']|'')*)'", listed)]
    return {cell.strip() or "Unknown" for cell in cells}


@pytest.mark.parametrize("seed", SEEDS)
def test_top_n_same_as_full_path_and_python(stores, monkeypatch, seed):
    store, project, rows = stores(seed)
    wanted = [(bottom, count, context) for bottom in (False, True) for count in (1, 3, 10, 500)
              for context in ((), ("t[shop] = \"s2\"",))]
    cut = [top_n(store, project, "name", b, n, c) for b, n, c in wanted]
    with monkeypatch.context() as patch:
        full_path(patch)
        full = [top_n(store, project, "name", b, n, c) for b, n, c in wanted]
    for (bottom, count, context), a, b in zip(wanted, cut, full):
        if isinstance(b, dax_route.RouteRefusal):  # a special space: refused as before this task
            assert a == b
            continue
        assert not isinstance(a, dax_route.RouteRefusal), a.message
        assert a.sql == b.sql, (seed, bottom, count, context)
        keep = (lambda row: row[1].lower() == "s2") if context else (lambda row: True)
        assert kept_labels(a) == expected_top_n(rows, bottom, count, keep), (seed, bottom, count, context)


@pytest.fixture(scope="module")
def big(tmp_path_factory):
    base = tmp_path_factory.mktemp("ux23a3big")
    path = base / "big.csv"
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(list(TYPES))
        for i in range(20_000):
            writer.writerow([f"item-{i:05d}", "s1" if i % 2 else "s2", (i * 7919) % 100_003, 1])
    store = ProjectStore.open(str(base / "big.npa.data"))
    import_csv_to_store(store.store, "t_csv", path, {})
    yield store, make_project(types=TYPES)
    store.close()


def test_oi266_top_n_hands_python_few_rows(big, handed):
    store, project = big
    pending = dax_route.TopNPending("name", "qty", False, 10, ())
    answer = dax_route.route_rows(
        project, (("t", "name", None),), (("qty", "SUM(t[qty])"),), project_store=store, filter_context=(pending,),
        limit=1 << 40)
    assert not isinstance(answer, dax_route.RouteRefusal), answer.message
    totals = sorted(((i * 7919) % 100_003 for i in range(20_000)), reverse=True)
    assert sorted((int(c["qty"]) for _l, c in answer.rows), reverse=True) == totals[:10]
    assert sum(handed) <= 1_000, sum(handed)
