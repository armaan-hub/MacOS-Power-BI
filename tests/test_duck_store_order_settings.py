"""The DuckDB text-order settings are reset and checked where the store opens its connection (slice H2).

Text order, text equality and the order of rows without an explicit direction depend on three connection settings:
default_collation, default_order and default_null_order. A plain SET is per database instance (every connection and
cursor of the instance sees it); only SET SESSION is per connection.
"""

from __future__ import annotations

import pytest

from analytics_studio.store import DuckStore, StoreError, duck_store, pq_plan

SETTINGS = ["default_collation", "default_order", "default_null_order"]
DEFAULTS = {"default_collation": "", "default_order": "ascending", "default_null_order": "nulls_last"}
# a changed value for each setting, and what DuckDB reports back for it
CHANGED = {
    "default_collation": "nocase",
    "default_order": "desc",
    "default_null_order": "nulls_first",
}
CELLS = ["b", "A", "a", "B", "a"]
EQUALS_A = [("r2", "a", 0), ("r4", "a", 1)]  # the engine's answer for an equals filter on "a" (with the new __rn)


def _setting(conn, name):
    return str(conn.execute(f"SELECT current_setting('{name}')").fetchall()[0][0])


def _all_defaults(conn) -> bool:
    return all(_setting(conn, n).lower() == DEFAULTS[n] or (n == "default_order" and _setting(conn, n).lower() == "asc")
               for n in SETTINGS)


def _open(tmp_path, name="s.db"):
    store = DuckStore(str(tmp_path / name))
    store.create_table("t", [("id", "text"), ("v", "text")])
    store.append_rows("t", [[f"r{i}", c] for i, c in enumerate(CELLS)])
    return store


def _equals_rows(store, value="a"):
    headers = [c for c, _ in store.columns("t")]
    plan = pq_plan.plan_step("t", headers, {"op": "filter_rows", "column": "v", "operator": "equals", "value": value})
    assert isinstance(plan, pq_plan.PlanSql)
    return store.execute(plan.select_sql)


class _IgnoresReset:
    """A connection that passes everything through but silently ignores RESET of one setting."""

    def __init__(self, conn, ignored):
        self._conn = conn
        self._ignored = ignored

    def execute(self, sql, *args):
        if sql.strip().upper() == f"RESET {self._ignored}".upper():
            return self._conn.execute("SELECT 1")
        return self._conn.execute(sql, *args)

    def __getattr__(self, name):
        return getattr(self._conn, name)


# ----------------------------------------------------------------------------- a fresh store

def test_a_fresh_store_reports_the_default_settings(tmp_path):
    store = _open(tmp_path)
    try:
        assert _setting(store._conn, "default_collation") == ""
        assert _setting(store._conn, "default_order") == "ASCENDING"
        assert _setting(store._conn, "default_null_order") == "NULLS_LAST"
    finally:
        store.close()


def test_a_reader_of_a_fresh_store_reports_the_default_settings(tmp_path):
    store = _open(tmp_path)
    try:
        with store.reader() as reader:
            rows = reader.execute(
                "SELECT current_setting('default_collation'), current_setting('default_order'), "
                "current_setting('default_null_order')")
        assert rows == [("", "ASCENDING", "NULLS_LAST")]
    finally:
        store.close()


# ----------------------------------------------------------------------------- the check function

@pytest.mark.parametrize("setting", SETTINGS)
def test_a_changed_setting_is_reset_by_the_function(tmp_path, setting):
    store = _open(tmp_path)
    try:
        conn = store._conn
        conn.execute(f"SET {setting}='{CHANGED[setting]}'")
        assert _setting(conn, setting).lower() != DEFAULTS[setting]
        duck_store._reset_and_require_default_order(conn)
        assert _setting(conn, setting).lower() in (DEFAULTS[setting], "asc")
        assert _all_defaults(conn)
    finally:
        store.close()


@pytest.mark.parametrize("setting", SETTINGS)
def test_the_function_refuses_when_the_reset_does_not_take_effect(tmp_path, setting):
    store = _open(tmp_path)
    try:
        conn = store._conn
        conn.execute(f"SET {setting}='{CHANGED[setting]}'")
        with pytest.raises(StoreError) as caught:
            duck_store._reset_and_require_default_order(_IgnoresReset(conn, setting))
        text = str(caught.value)
        assert setting in text
        assert repr(_setting(conn, setting)) in text
    finally:
        store.close()


@pytest.mark.parametrize("setting", SETTINGS)
def test_the_function_passes_on_a_default_connection_even_when_the_reset_does_nothing(tmp_path, setting):
    store = _open(tmp_path)
    try:
        conn = store._conn
        duck_store._reset_and_require_default_order(_IgnoresReset(conn, setting))  # already the default: passes
        assert _all_defaults(conn)
    finally:
        store.close()


class _RaisesOn:
    """A connection that passes everything through but raises when the SQL text matches ``trigger`` (upper case)."""

    def __init__(self, conn, trigger):
        self._conn = conn
        self._trigger = trigger

    def execute(self, sql, *args):
        if sql.strip().upper() == self._trigger:
            raise RuntimeError("boom")
        return self._conn.execute(sql, *args)

    def __getattr__(self, name):
        return getattr(self._conn, name)


@pytest.mark.parametrize("setting", SETTINGS)
def test_the_function_names_the_setting_when_its_read_fails(tmp_path, setting):
    store = _open(tmp_path)
    try:
        wrapper = _RaisesOn(store._conn, f"SELECT CURRENT_SETTING('{setting}')".upper())
        with pytest.raises(StoreError) as caught:
            duck_store._reset_and_require_default_order(wrapper)
        assert f"Could not read the DuckDB setting {setting}" in str(caught.value)
    finally:
        store.close()


@pytest.mark.parametrize("setting", SETTINGS)
def test_the_function_names_the_setting_when_its_reset_fails(tmp_path, setting):
    store = _open(tmp_path)
    try:
        wrapper = _RaisesOn(store._conn, f"RESET {setting}".upper())
        with pytest.raises(StoreError) as caught:
            duck_store._reset_and_require_default_order(wrapper)
        assert f"Could not reset the DuckDB setting {setting}" in str(caught.value)
    finally:
        store.close()


# ----------------------------------------------------------------------------- the open of the store

@pytest.mark.parametrize("setting", SETTINGS)
def test_opening_a_store_repairs_a_setting_changed_before_the_check(tmp_path, monkeypatch, setting):
    real_connect = duck_store.duckdb.connect

    def connect(*args, **kwargs):
        conn = real_connect(*args, **kwargs)
        conn.execute(f"SET {setting}='{CHANGED[setting]}'")
        return conn

    monkeypatch.setattr(duck_store.duckdb, "connect", connect)
    store = _open(tmp_path)
    try:
        assert _all_defaults(store._conn)
        assert _equals_rows(store) == EQUALS_A
        assert store.columns("t") == [("id", "text"), ("v", "text")]
        assert store.read_page("t", 0, 10) == [(f"r{i}", c) for i, c in enumerate(CELLS)]
    finally:
        store.close()


@pytest.mark.parametrize("setting", SETTINGS)
def test_opening_a_store_refuses_by_name_when_the_reset_fails_and_frees_the_lock(tmp_path, monkeypatch, setting):
    real_connect = duck_store.duckdb.connect

    def connect(*args, **kwargs):
        conn = real_connect(*args, **kwargs)
        conn.execute(f"SET {setting}='{CHANGED[setting]}'")
        return _IgnoresReset(conn, setting)

    monkeypatch.setattr(duck_store.duckdb, "connect", connect)
    with pytest.raises(StoreError) as caught:
        DuckStore(str(tmp_path / "s.db"))
    assert setting in str(caught.value)
    monkeypatch.undo()
    again = DuckStore(str(tmp_path / "s.db"))  # the lock was given back
    try:
        assert _all_defaults(again._conn)
    finally:
        again.close()


# ----------------------------------------------------------------------------- two stores are independent instances

@pytest.mark.parametrize("setting", SETTINGS)
def test_a_setting_changed_on_one_store_does_not_reach_a_store_opened_later(tmp_path, setting):
    """Two stores in one process are independent database instances (two .db files), so a SET on one does not reach
    the other. This shows instance independence, not per-connection isolation."""
    first = _open(tmp_path, "first.db")
    try:
        first._conn.execute(f"SET {setting}='{CHANGED[setting]}'")
        assert not _all_defaults(first._conn)  # the change took hold on the first store's connection
        second = _open(tmp_path, "second.db")
        try:
            assert _all_defaults(second._conn)
            assert _equals_rows(second) == EQUALS_A
            assert second.columns("t") == [("id", "text"), ("v", "text")]
            assert second.read_page("t", 0, 10) == [(f"r{i}", c) for i, c in enumerate(CELLS)]
            assert second.read_page("t", 1, 2) == [("r1", "A"), ("r2", "a")]
        finally:
            second.close()
        assert not _all_defaults(first._conn)  # and the second store did not repair the first
    finally:
        first.close()


def test_the_changed_settings_really_change_the_answers_of_an_unguarded_connection(tmp_path):
    """Why the guard exists: on a connection that was changed after the open the answers differ."""
    store = _open(tmp_path)
    try:
        store._conn.execute("SET default_collation='nocase'")
        assert _equals_rows(store) != EQUALS_A
        store._conn.execute("RESET default_collation")
        store._conn.execute("SET default_order='desc'")
        assert store.columns("t") != [("id", "text"), ("v", "text")]
    finally:
        store.close()
