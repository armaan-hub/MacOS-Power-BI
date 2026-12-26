"""UX20.A4 OI-360: a large table lists the first 1,000 values of a long Page filters list, as the small table does.

Expected values: plain Python on the synthetic rows (casefold order, then code point order), and the in-memory path.
"""

from __future__ import annotations

import datetime as dt
import os
import random
import sys
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import store_sweep as sweep  # noqa: E402

HEADERS = ["Name", "Num", "Day", "Stamp", "Amount", "Qty"]
PARTS = ["a", "B", "c", "D", "é", "É", "ñ", "ß", "ﬁ", "σ", "ς", "Σ", "İ", "ü", "ع", "م", "ب", "0", "7", "_", "-", "z", "Z", "ǅ", "Ꭰ", "😀"]


def _names(count: int) -> list[str]:
    random.seed(7)
    seen: dict[str, str] = {}
    while len(seen) < count:
        name = "".join(random.choice(PARTS) for _ in range(random.randint(1, 6)))
        seen.setdefault(name.casefold(), name)
    return list(seen.values())


def _rows() -> list[list[str]]:
    names = _names(5_000)
    day = dt.date(1990, 1, 1)
    return [
        [name, "" if i % 97 == 0 else str(i % 2_600 - 300), "" if i % 89 == 0 else str(day + dt.timedelta(days=i % 2_400)),
         f"{day + dt.timedelta(days=i % 1_500)} 10:30:00", "1", "1"]
        for i, name in enumerate(names)
    ]


@pytest.fixture(scope="module")
def both(tmp_path_factory):
    saved = sweep.HEADERS
    sweep.HEADERS = HEADERS
    try:
        app, memory, store = sweep.build_controllers(tmp_path_factory.mktemp("lists"), _rows())
    finally:
        sweep.HEADERS = saved
    yield memory, store
    store._close_project_store()


def _listed(controller, column: str, search: str = "") -> list[str]:
    table = next(t for t in controller.tableCatalog if column in t.get("headers", []))
    found = (controller.searchPageFilterValues(table["id"], column, search) if search
             else controller.pageFilterValues(table["id"], column))
    return [item["label"] for item in found]


@pytest.mark.parametrize("search", ["", "É", "ss", "FI", "ع", "σ", "empty"])
def test_names_are_the_first_values_in_python_order(both, search):
    memory, store = both
    labels = [row[0] for row in _rows()]
    needle = search.strip().casefold()
    want = sorted((v for v in labels if needle in v.casefold()), key=lambda v: (v.casefold(), v))[:200 if search else 1000]
    assert _listed(memory, "Name", search) == want
    assert _listed(store, "Name", search) == want, store.statusMessage


@pytest.mark.parametrize("column", ["Num", "Day", "Stamp"])
@pytest.mark.parametrize("search", ["", "1", "-0"])
def test_other_types_list_what_memory_lists(both, column, search):
    memory, store = both
    want = _listed(memory, column, search)
    got = _listed(store, column, search)
    if column == "Stamp":  # OI-422: the date/time text of a label is a row of its own
        want, got = [v.replace("T", " ") for v in want], [v.replace("T", " ") for v in got]
    assert got == want, (store.statusMessage, got[:5], want[:5])
