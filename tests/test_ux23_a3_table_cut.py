"""UX23.A3 OI-182: a Table of a large table computes only the groups it shows, and counts all of them in the store.

Expected values are plain Python over the same synthetic rows; the "full" path is the same code with the cut off.
"""

from __future__ import annotations

import csv
import random
from decimal import Decimal

import pytest

from analytics_studio.store import ProjectStore, dax_route, import_csv_to_store
from tests.test_dax_route import make_project
from tests.test_ux23_a3_store_cut import SEEDS, TYPES, big, handed, stores  # noqa: F401  (fixtures)


def full_path(monkeypatch):
    monkeypatch.setattr(dax_route, "_first_groups", lambda *a, **k: None)


@pytest.mark.parametrize("values", [1, 3])
@pytest.mark.parametrize("seed", SEEDS)
def test_table_first_rows_same_as_full_path_and_python(stores, monkeypatch, seed, values):
    store, project, rows = stores(seed)
    asked = (("qty", "SUM(t[qty])"), ("other", "SUM(t[other])"), ("n", "COUNTROWS(t)"))[:values]
    for columns in (("name",), ("name", "shop")):
        for context in ((), ("t[shop] = \"s2\"",)):
            for keep in (1, 4, 51):
                groups = tuple(("t", column, None) for column in columns)

                def ask():
                    return dax_route.route_rows(
                        project, groups, asked, project_store=store, filter_context=context, keep=keep,
                        plain_sums=("qty",))

                cut = ask()
                with monkeypatch.context() as patch:
                    full_path(patch)
                    full = ask()
                if isinstance(full, dax_route.RouteRefusal):  # a special space: refused as before this task
                    assert cut == full
                    continue
                assert not isinstance(cut, dax_route.RouteRefusal), cut.message
                assert (cut.rows, cut.total) == (full.rows, full.total), (seed, columns, context, keep)
                # plain Python: groups fold ASCII case and trailing spaces, in the order of first appearance
                def fold(text):
                    return text.rstrip(" ").lower()

                order: dict[tuple, list] = {}
                for row in rows:
                    order.setdefault(tuple(fold(row[list(TYPES).index(c)]) for c in columns), [])
                for row in rows:
                    if not context or row[1].lower() == "s2":
                        order[tuple(fold(row[list(TYPES).index(c)]) for c in columns)].append(row)
                present = [(key, found) for key, found in order.items() if found]
                assert cut.total == len(present)
                assert [tuple(fold(label) for label in labels) for labels, _ in cut.rows] == [k for k, _ in present[:keep]]
                for (_labels, cells), (_key, found) in zip(cut.rows, present):
                    numbers = [int(r[2]) for r in found if r[2] != ""]
                    assert cells["qty"] == (Decimal(sum(numbers)) if numbers else None)


def test_oi182_table_hands_python_few_rows(big, handed):
    store, project = big
    answer = dax_route.route_rows(
        project, (("t", "name", None),), (("qty", "SUM(t[qty])"),), project_store=store, keep=51, plain_sums=("qty",))
    assert not isinstance(answer, dax_route.RouteRefusal), answer.message
    assert answer.total == 20_000
    assert [labels[0] for labels, _ in answer.rows] == [f"item-{i:05d}" for i in range(51)]
    assert sum(handed) <= 1_000, sum(handed)


SHAPES = {
    "own filter narrows the first value": ("CALCULATE(SUM(t[qty]), t[shop] = \"s2\")", "SUM(t[other])"),
    "own filter narrows a later value": ("SUM(t[other])", "CALCULATE(SUM(t[qty]), t[shop] = \"s2\")"),
    "arithmetic measure": ("SUM(t[qty]) + SUM(t[other])", "SUM(t[qty])"),
    "arithmetic measure later": ("SUM(t[qty])", "DIVIDE(SUM(t[qty]), SUM(t[other]))"),
    "iterator": ("SUMX(t, t[qty] * t[other])",),
    "average and counts": ("AVERAGE(t[qty])", "COUNTA(t[shop])", "DISTINCTCOUNT(t[shop])"),
}


@pytest.mark.parametrize("shape", SHAPES)
def test_table_other_value_shapes_same_as_full_path(stores, monkeypatch, shape):
    values = tuple((f"v{i}", text) for i, text in enumerate(SHAPES[shape]))
    for seed in (0, 1, 2, 5, 6, 7, 8, 11):
        store, project, _rows = stores(seed)
        for context in ((), ("t[shop] = \"s1\"",)):
            for keep in (1, 4, 51):
                def ask():
                    return dax_route.route_rows(
                        project, (("t", "name", None),), values, project_store=store, filter_context=context, keep=keep,
                        nonblank=("v1", "v2") if shape == "average and counts" else ())

                cut = ask()
                with monkeypatch.context() as patch:
                    full_path(patch)
                    full = ask()
                assert cut == full, (seed, context, keep)


def test_table_date_and_boolean_axes_same_as_full_path(tmp_path, monkeypatch):
    types = {"day": "date", "paid": "boolean", "qty": "whole_number", "amt": "decimal_number"}
    rnd = random.Random(1)
    path = tmp_path / "d.csv"
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(list(types))
        for i in range(400):
            day = "" if i % 41 == 7 else f"202{rnd.randrange(3)}-{rnd.randrange(1, 13):02d}-{rnd.randrange(1, 28):02d}"
            writer.writerow([day, rnd.choice(["TRUE", "true", "FALSE", ""]), i % 7, f"{rnd.randrange(999) / 100:.2f}"])
    store = ProjectStore.open(str(tmp_path / "d.npa.data"))
    try:
        import_csv_to_store(store.store, "t_csv", path, {})
        project = make_project(types=types)
        values = (("qty", "SUM(t[qty])"), ("amt", "SUM(t[amt])"))
        for groups in ((("t", "day", "day"),), (("t", "day", "auto"),), (("t", "paid", None), ("t", "day", "month")),
                       (("t", "qty", "raw"),)):
            wanted = values if groups[0][1] != "qty" else values[1:]
            for keep in (1, 3, 51):
                def ask():
                    return dax_route.route_rows(
                        project, groups, wanted, project_store=store, keep=keep, plain_sums=("qty", "amt"))

                cut = ask()
                with monkeypatch.context() as patch:
                    full_path(patch)
                    full = ask()
                assert not isinstance(full, dax_route.RouteRefusal), full.message
                assert cut == full, (groups, keep)
    finally:
        store.close()
