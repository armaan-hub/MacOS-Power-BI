"""UX26.A2 OI-674: a column changed to Text that holds nulls and empty texts lists both on a large table.

Expected values are plain Python: a blank cell of a typed column is null, a value replaced by nothing is empty text."""
from __future__ import annotations

import time

import pytest

from test_ux19_a3_large import pair

ROWS = [("" if i % 5 == 0 else ("true", "false", "true")[i % 3], "" if i % 7 == 0 else str(i % 4)) for i in range(2100)]
WANT = {"b": ["(Empty text)", "(Null)", "false"], "n": ["(Empty text)", "(Null)", "0", "2", "3"]}


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    both = pair(tmp_path_factory, ["b", "n", "Amount", "Qty"], [[*r, "1", "1"] for r in ROWS], convert=[("b", "boolean"), ("n", "whole_number")])
    app, store = both[0], both[2]

    def wait():
        deadline = time.monotonic() + 100
        while store._large_import_job is not None and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(0.01)

    for column, gone in (("b", "true"), ("n", "1")):
        assert store.setColumnType(column, "text"), store.statusMessage
        wait()
        assert store.replaceStoreValue(store._active_source_id, column, gone, ""), store.statusMessage
        wait()
    return both


@pytest.mark.parametrize("column", ["b", "n"])
def test_null_and_empty_text_are_two_entries(built, column):
    c = built[2]
    items = c.pageFilterValues(c._active_model_table_id(), column)
    assert sorted(i["label"] for i in items) == WANT[column], (items, c.statusMessage)
    found = c.searchPageFilterValues(c._active_model_table_id(), column, "empty")
    assert [i["label"] for i in found] == ["(Empty text)"], found


TYPED = ["w", "m", "d", "f"]  # the import types them: whole number, decimal, date, true/false
MODEL = ["whole_number", "decimal_number", "date", "boolean"]


@pytest.fixture(scope="module")
def plain(tmp_path_factory):
    """Typed columns with blanks, then changed to Text: no empty text exists anywhere."""
    rows = [[*("" if i % 9 == 0 else v for v in (str(i % 4), f"{i % 4}.5", f"2024-01-0{1 + i % 4}",
                                                   ("true", "false")[i % 2])), "1", "1"] for i in range(2100)]
    both = pair(tmp_path_factory, [*TYPED, "Amount", "Qty"], rows)
    app, store = both[0], both[2]
    assert [store._active_store_candidate.model_types.get(c) for c in TYPED] == MODEL
    for column in TYPED:
        assert store.setColumnType(column, "text"), store.statusMessage
        deadline = time.monotonic() + 100
        while store._large_import_job is not None and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(0.01)
        assert store._active_store_candidate.model_types.get(column) == "text", store.statusMessage
    return both


@pytest.mark.parametrize("column", TYPED)
def test_a_typed_column_changed_to_text_lists_no_empty_text(plain, column):
    c = plain[2]
    got = [i["label"] for i in c.pageFilterValues(c._active_model_table_id(), column)]
    assert "(Null)" in got and "(Empty text)" not in got and len(got) == (3 if column == "f" else 5), (got, c.statusMessage)


def test_a_long_list_finds_each_blank_by_its_own_label(tmp_path_factory):
    """More than 1,000 values: the list is cut in SQL, and the search still finds both blanks."""
    rows = [["" if i % 5 == 0 else str(i), "1", "1"] for i in range(2100)]
    both = pair(tmp_path_factory, ["n", "Amount", "Qty"], rows, convert=[("n", "whole_number")])
    app, c = both[0], both[2]
    for step in (lambda: c.setColumnType("n", "text"), lambda: c.replaceStoreValue(c._active_source_id, "n", "1", "")):
        assert step(), c.statusMessage
        deadline = time.monotonic() + 100
        while c._large_import_job is not None and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(0.01)
    table = c._active_model_table_id()
    for search, label in (("empty", "(Empty text)"), ("null", "(Null)")):
        assert [i["label"] for i in c.searchPageFilterValues(table, "n", search)] == [label], c.statusMessage
    listed = [i["label"] for i in c.pageFilterValues(table, "n")]
    assert "(Null)" in listed and "(Empty text)" in listed, listed[:5]
