"""UX26.A4 OI-547: a Table sorted by a text column is cut in the store where the store orders text as Python does.

Expected: the path without the cut, ordered as the Table orders text (casefold, then the text; blank last; equal keys as
they came), and plain Python on the rows."""
from __future__ import annotations

import random
import sys

import pytest

from analytics_studio.store import dax_route
from analytics_studio.store.duck_store import StoreReader
from tests.test_dax_route import make_project
from test_ux24_a4_sorted_cut import TYPES, VALUES, ask, open_store

PLAIN = ["ant", "Ant", "ANT", "bee", "bee ", " bee", "Cat", "cat1", "c 12", "c 2", "a_b", "aZb", "a b", "x~", "inf", "Nan",
         "", "  "]
# one of each kind the store and Python do not order alike: these columns are not cut
OTHER = ["é", "straße", "STRASSE", "\U0001d400", "1", "10", "9", "\tbee", "(5)", "AED 5", "[x]", "_a", "ı"]


# UX27.A4: letters of any script are cut too, where casefold is not lower() (sharp s, ligature, final sigma)
LETTERS = ["Éclair", "éclair", "eclair", "straße", "Straße", "STRASSE", "strasse", "straz", "ﬁg", "fig", "ΟΔΟΣ", "οδος",
           "οδός", "Żubr", "İstanbul", "ı", "\U0001d400", "e\u0301t", "ß", "ss"]


def shown(answer, descending):
    """controller._apply_table_sort on the answer's text column."""
    text = lambda row: "" if row[0][0] is None else str(row[0][0])  # noqa: E731
    filled = [row for row in answer.rows if text(row).strip()]
    filled.sort(key=lambda row: (text(row).casefold(), text(row)), reverse=descending)
    return (filled + [row for row in answer.rows if not text(row).strip()])[:50]


@pytest.mark.parametrize("seed", range(30))
def test_text_sorted_cut_is_the_full_path(tmp_path, seed):
    rnd = random.Random(seed)
    pool = PLAIN + [f"Item {rnd.randrange(400):03d}{rnd.choice('aA ')}" for _ in range(rnd.choice([0, 40, 150]))]
    if seed % 3 == 0:
        pool.append(OTHER[seed // 3 % len(OTHER)])
    rows = [[rnd.choice(pool), "" if rnd.random() < 0.2 else str(rnd.randrange(-4, 5)), str(rnd.randrange(3))]
            for _ in range(rnd.randrange(3, 500))]
    store = open_store(tmp_path, "t", rows)
    try:
        for values in (VALUES[:1], VALUES):
            full = ask(store, make_project(types=TYPES), values, sys.maxsize)
            for descending in (False, True):
                cut = ask(store, make_project(types=TYPES), values, dax_route.SortedKeep(51, descending, 0))
                assert not isinstance(cut, dax_route.RouteRefusal), cut.message
                assert shown(cut, descending) == shown(full, descending), (seed, descending)
                assert cut.total == full.total == len(full.rows)
    finally:
        store.close()


@pytest.mark.parametrize("extra,most", [(None, 400), ("é", 400), ("10", None)])
def test_a_text_sorted_table_hands_python_few_rows(tmp_path, monkeypatch, extra, most):
    rows = [[f"item-{(i * 7919) % 20_000:05d}", "1", "1"] for i in range(20_000)] + ([[extra, "1", "1"]] if extra else [])
    store = open_store(tmp_path, "big", rows)
    handed = []
    real = StoreReader.execute

    def execute(self, sql, params=()):
        out = real(self, sql, params)
        handed.append(len(out))
        return out

    monkeypatch.setattr(StoreReader, "execute", execute)
    try:
        answer = ask(store, make_project(types=TYPES), VALUES[:1], dax_route.SortedKeep(51, False, 0))
    finally:
        store.close()
    if most:
        assert answer.total == 20_000 + bool(extra) and len(answer.rows) == 51 and sum(handed) <= most, (answer.total, sum(handed))
    else:  # the old way: every group
        assert answer.total == 20_001 and len(answer.rows) == 20_001, (answer.total, len(answer.rows))


@pytest.fixture(scope="module")
def table(tmp_path_factory):
    from test_ux19_a3_large import pair

    rows = [["R", f"c{(i * 13) % 200:03d}", str((i * 7) % 11), "1"] for i in range(900)]
    return pair(tmp_path_factory, ["Region", "City", "Amount", "Qty"], rows)


@pytest.mark.parametrize("fields,clicks", [(("City", "Amount"), 1), (("City", "Amount"), 2), (("Region", "City", "Amount"), 2),
                                           (("City",), 2)])
def test_a_text_sorted_table_in_the_app_reads_as_in_memory(table, monkeypatch, fields, clicks):
    from test_ux19_a3_large import drawn, sweep

    cuts = []
    real = dax_route._SortedGroups.shape

    def shape(self, plan, reader):
        out = real(self, plan, reader)
        cuts.append((self.text_key, self.gave_up))
        return out

    monkeypatch.setattr(dax_route._SortedGroups, "shape", shape)

    def setup(c):
        sweep.add(c, "table", [("Fields", f) for f in fields], title="t")
        for _ in range(clicks):
            c.toggleVisualTableSort("t", "City")

    memory, store = drawn(table, setup, lambda c: c.visualTableData("t"))
    assert len(memory["rows"]) == 50 and memory["total_rows"] == 200
    assert [r["values"] for r in store["rows"]] == [r["values"] for r in memory["rows"]]
    assert store["total_rows"] == 200
    assert ([f for f in fields if f != "Amount"].index("City"), False) in cuts, cuts


@pytest.mark.parametrize("seed", range(20))
def test_text_sorted_cut_of_non_ascii_letters_is_the_full_path(tmp_path, seed):
    rnd = random.Random(seed)
    pool = PLAIN + LETTERS + [f"{rnd.choice(LETTERS)} {rnd.randrange(60):02d}" for _ in range(rnd.choice([0, 40, 150]))]
    rows = [[rnd.choice(pool), str(rnd.randrange(-4, 5)), "1"] for _ in range(rnd.randrange(60, 600))]
    store = open_store(tmp_path, "t", rows)
    try:
        full = ask(store, make_project(types=TYPES), VALUES[:1], sys.maxsize)
        for descending in (False, True):
            cut = ask(store, make_project(types=TYPES), VALUES[:1], dax_route.SortedKeep(51, descending, 0))
            assert shown(cut, descending) == shown(full, descending), (seed, descending)
            assert cut.total == full.total and len(cut.rows) <= 51
    finally:
        store.close()
