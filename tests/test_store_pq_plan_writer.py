"""Tests for DuckStore.create_table_as_select and the ProjectStore commit-pending helpers.

A broken rule must show as an AssertionError (a wrong observable result), so exceptions the code is
supposed to raise are caught with expect_raises, which fails by assertion when nothing is raised.
"""

from __future__ import annotations

import threading
from typing import Any, Callable

from analytics_studio.file_import import ImportCancelledError
from analytics_studio.store import DuckStore, ProjectStore
from analytics_studio.store.base import StoreBusyError, StoreError


def expect_raises(exc_type: type, fn: Callable[[], Any]) -> BaseException:
    try:
        fn()
    except exc_type as exc:
        return exc
    except BaseException as exc:
        raise AssertionError(f"expected {exc_type.__name__}, got {type(exc).__name__}: {exc}")
    raise AssertionError(f"expected {exc_type.__name__}, nothing was raised")


def tables(st: DuckStore) -> list[str]:
    rows = st.execute(
        "SELECT table_name FROM information_schema.tables WHERE table_schema = current_schema() ORDER BY 1"
    )
    return [r[0] for r in rows]


def small_store(tmp_path) -> DuckStore:
    st = DuckStore(str(tmp_path / "s.db"))
    st.create_table("t", [("a", "text"), ("b", "text")])
    st.append_rows("t", [["1", "2"], ["3", "4"], ["5", "6"]])
    return st


def test_success_builds_table_and_bumps_version(tmp_path):
    # Killer for D02 (version token not bumped): readers rely on the token to drop stale caches.
    st = small_store(tmp_path)
    assert st.table_version("d") == 0
    st.create_table_as_select("d", 'SELECT "a", "b", "__rn" FROM "t" ORDER BY "__rn"', expected_headers=["a", "b"])
    assert [c for c, _ in st.columns("d")] == ["a", "b"]
    assert st.execute('SELECT "a", "b", "__rn" FROM "d" ORDER BY "__rn"') == [("1", "2", 0), ("3", "4", 1), ("5", "6", 2)]
    assert st.table_version("d") == 1, f"version token is {st.table_version('d')}, expected 1 after the create"


def test_header_mismatch_detected_and_table_dropped(tmp_path):
    # Killers for D12 and D13 (stray table kept after a failure) and for the header comparison itself.
    st = small_store(tmp_path)
    exc = expect_raises(StoreError, lambda: st.create_table_as_select(
        "d_bad", 'SELECT "a", "b", "__rn" FROM "t" ORDER BY "__rn"', expected_headers=["a", "wrong"]))
    assert "Header mismatch at position 1" in str(exc), str(exc)
    assert tables(st) == ["t"], f"stray table left behind: {tables(st)}"


def test_extra_stored_columns_fail_the_header_check(tmp_path):
    # Killer for D11 (comparing only the first len(expected) stored headers): stored a, b but expected only a.
    st = small_store(tmp_path)
    exc = expect_raises(StoreError, lambda: st.create_table_as_select(
        "d_extra", 'SELECT "a", "b", "__rn" FROM "t"', expected_headers=["a"]))
    assert "Header count mismatch" in str(exc) or "do not match" in str(exc), str(exc)
    assert tables(st) == ["t"], f"stray table left behind: {tables(st)}"


def test_header_difference_in_case_and_spaces_is_detected(tmp_path):
    st = small_store(tmp_path)
    expect_raises(StoreError, lambda: st.create_table_as_select(
        "d_case", 'SELECT "a" AS "A", "__rn" FROM "t"', expected_headers=["a"]))
    expect_raises(StoreError, lambda: st.create_table_as_select(
        "d_space", 'SELECT "a" AS "a ", "__rn" FROM "t"', expected_headers=["a"]))
    assert tables(st) == ["t"]


def test_failing_select_leaves_no_stray_table(tmp_path):
    st = small_store(tmp_path)
    expect_raises(StoreError, lambda: st.create_table_as_select(
        "d_fail", 'SELECT 1 // 0 AS "a", "__rn" FROM "t"', expected_headers=["a"]))
    assert tables(st) == ["t"]


def test_rn_must_be_dense_from_zero(tmp_path):
    st = small_store(tmp_path)
    exc = expect_raises(StoreError, lambda: st.create_table_as_select(
        "d_rn", 'SELECT "a", "__rn" * 2 AS "__rn" FROM "t"', expected_headers=["a"]))
    assert "not dense" in str(exc), str(exc)
    assert tables(st) == ["t"]


def test_rn_distinctness_is_checked(tmp_path):
    # Killer for D09: __rn values 0, 0, 2 have count 3, min 0, max 2 but only 2 distinct values.
    st = DuckStore(str(tmp_path / "s.db"))
    sql = 'SELECT \'x\' AS "a", CASE WHEN v = 1 THEN 0 ELSE v END AS "__rn" FROM (VALUES (0), (1), (2)) AS q(v)'
    exc = expect_raises(StoreError, lambda: st.create_table_as_select("d_dist", sql, expected_headers=["a"]))
    assert "not dense" in str(exc), str(exc)
    assert tables(st) == []


def test_rn_minimum_is_checked(tmp_path):
    # Killer for D08: __rn values -1, 0, 2 are distinct, count 3, max 2 = count - 1, but start below 0.
    st = DuckStore(str(tmp_path / "s.db"))
    sql = 'SELECT \'x\' AS "a", v AS "__rn" FROM (VALUES (-1), (0), (2)) AS q(v)'
    exc = expect_raises(StoreError, lambda: st.create_table_as_select("d_min", sql, expected_headers=["a"]))
    assert "not dense" in str(exc), str(exc)
    assert tables(st) == []


def test_rn_column_must_exist(tmp_path):
    st = small_store(tmp_path)
    expect_raises(StoreError, lambda: st.create_table_as_select("d_norn", 'SELECT "a" FROM "t"', expected_headers=["a"]))
    assert tables(st) == ["t"]


def test_row_count_must_match_the_select(tmp_path):
    # Killer for D07: the select is not repeatable (a sequence), so the created table and the recount differ.
    st = DuckStore(str(tmp_path / "s.db"))
    st._conn.execute("CREATE SEQUENCE seq_d07")
    sql = (
        'SELECT \'x\' AS "a", CAST(row_number() OVER () - 1 AS BIGINT) AS "__rn" '
        "FROM (SELECT nextval('seq_d07') AS n FROM range(3)) AS q WHERE n % 2 = 0"
    )
    exc = expect_raises(StoreError, lambda: st.create_table_as_select("d_cnt", sql, expected_headers=["a"]))
    assert "Row count mismatch" in str(exc), str(exc)
    assert "d_cnt" not in tables(st)


def test_multi_statement_select_is_refused_and_nothing_runs(tmp_path):
    # Killer for D03: a second statement must never run.
    st = small_store(tmp_path)
    exc = expect_raises(StoreError, lambda: st.create_table_as_select(
        "d_inj", 'SELECT 1 AS "a", 0 AS "__rn"; DROP TABLE "t"', expected_headers=["a"]))
    assert "Only a single statement" in str(exc), str(exc)
    assert tables(st) == ["t"], f"tables after the refused call: {tables(st)}"
    assert st.execute('SELECT count(*) FROM "t"')[0][0] == 3


def test_non_select_statement_is_refused(tmp_path):
    st = small_store(tmp_path)
    expect_raises(StoreError, lambda: st.create_table_as_select("d_del", 'DELETE FROM "t"', expected_headers=["a"]))
    assert st.execute('SELECT count(*) FROM "t"')[0][0] == 3


def test_reserved_table_name_is_refused(tmp_path):
    # Killer for D04: names starting with __ are internal.
    st = small_store(tmp_path)
    expect_raises(StoreError, lambda: st.create_table_as_select(
        "__hidden", 'SELECT "a", "__rn" FROM "t"', expected_headers=["a"]))
    assert tables(st) == ["t"]


def test_create_table_refuses_reserved_prefix(tmp_path):
    # Killer for D04 (the same rule in create_table, which the derived-table writer is modelled on).
    st = small_store(tmp_path)
    expect_raises(StoreError, lambda: st.create_table("__hidden", [("a", "text")]))
    assert tables(st) == ["t"]


def test_existing_table_is_refused_and_untouched(tmp_path):
    # Killer for D05 (existing-name check; the refusal text names the existing table).
    st = small_store(tmp_path)
    exc = expect_raises(StoreError, lambda: st.create_table_as_select(
        "T", 'SELECT "b" AS "a", "__rn" FROM "t"', expected_headers=["a"]))
    assert str(exc).startswith("Table 'T' already exists"), str(exc)
    assert [c for c, _ in st.columns("t")] == ["a", "b"]
    assert st.execute('SELECT "a" FROM "t" ORDER BY "__rn"') == [("1",), ("3",), ("5",)]


class _CancelAfterPrecheck:
    """is_set() is False on the first call from the calling thread and True from the second call on;
    the watcher thread always sees False, so only the code's own checks decide."""

    def __init__(self) -> None:
        self.main = threading.get_ident()
        self.calls = 0

    def is_set(self) -> bool:
        if threading.get_ident() != self.main:
            return False
        self.calls += 1
        return self.calls >= 2


def test_cancel_set_during_the_build_is_honoured_after_it(tmp_path):
    # Killer for D06 (no check after the CREATE): the first check passes, the second must raise and drop.
    st = small_store(tmp_path)
    ev = _CancelAfterPrecheck()
    expect_raises(ImportCancelledError, lambda: st.create_table_as_select(
        "d_late", 'SELECT "a", "__rn" FROM "t"', expected_headers=["a"], cancel_event=ev))
    assert tables(st) == ["t"], f"stray table after a cancel: {tables(st)}"


def test_pre_cancelled_event_raises_and_leaves_no_table(tmp_path):
    # D01 (the early check) cannot be told apart by result: the later checks give the same raise and the
    # same empty end state. This test pins that end state.
    st = small_store(tmp_path)
    ev = threading.Event()
    ev.set()
    expect_raises(ImportCancelledError, lambda: st.create_table_as_select(
        "d_pre", 'SELECT "a", "__rn" FROM "t"', expected_headers=["a"], cancel_event=ev))
    assert tables(st) == ["t"]


class _ReportsCreate:
    """Forwards every call to the real DuckDB connection; sets `created` when the CREATE is handed to DuckDB."""

    def __init__(self, conn: Any, created: threading.Event) -> None:
        self._conn = conn
        self._created = created

    def execute(self, sql: str, *args: Any, **kwargs: Any) -> Any:
        if sql.startswith("CREATE TABLE"):
            self._created.set()
        return self._conn.execute(sql, *args, **kwargs)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._conn, name)


def test_cancel_mid_flight_interrupts_and_store_stays_usable(tmp_path):
    st = small_store(tmp_path)
    st.create_table("big_source", [("a", "text")])
    st._conn.execute('INSERT INTO "big_source" SELECT CAST(i AS VARCHAR), i AS "__rn" FROM range(30000000) r(i)')
    cancel = threading.Event()
    created = threading.Event()
    real_conn = st._conn
    st._conn = _ReportsCreate(real_conn, created)  # sync point: the CREATE is about to run on DuckDB

    def trigger() -> None:
        # Cancel only once the CREATE has been handed to DuckDB, so the watcher interrupts the statement itself.
        # The wait is a hang guard, not a timing assumption: no sleep, and no cancel before the CREATE starts.
        created.wait(30)
        cancel.set()

    th = threading.Thread(target=trigger)
    th.start()
    long_sql = 'SELECT a, row_number() OVER (ORDER BY a) - 1 AS "__rn" FROM "big_source"'
    exc = expect_raises(ImportCancelledError, lambda: st.create_table_as_select(
        "d_mid", long_sql, expected_headers=["a"], cancel_event=cancel))
    th.join()
    st._conn = real_conn
    # The raise came from a real interrupt of the running statement: somewhere in the cause chain is
    # DuckDB's own interrupt error. If the watcher did not interrupt, the CREATE would run to the end and
    # the late cancel check would raise a cancel error with no DuckDB error behind it.
    chain = []
    link = exc.__cause__
    while link is not None:
        chain.append(link)
        link = link.__cause__
    duck = [c for c in chain if "duckdb" in type(c).__module__]
    assert duck, f"the CREATE was not interrupted while running; cause chain: {[repr(c) for c in chain]}"
    assert "INTERRUPT" in str(duck[0]).upper(), f"DuckDB error in the chain is not an interrupt: {duck[0]}"
    assert "d_mid" not in tables(st)
    assert st.execute('SELECT count(*) FROM "t"')[0][0] == 3


# ---------------------------------------------------------------------------------------------
# ProjectStore: commit-pending flag and bounded wait for readers
# ---------------------------------------------------------------------------------------------

def _project_store(tmp_path) -> ProjectStore:
    ps = ProjectStore.open_unsaved(str(tmp_path))
    ps.store.create_table("t", [("a", "text")])
    ps.store.append_rows("t", [["1"], ["2"]])
    return ps


def test_commit_pending_blocks_new_read_leases(tmp_path):
    # Killer for S01.
    ps = _project_store(tmp_path)
    try:
        with ps.read_lease() as r:
            assert r.execute("SELECT count(*) FROM t")[0][0] == 2
        assert ps.is_commit_pending is False
        ps.set_commit_pending(True)
        assert ps.is_commit_pending is True

        def lease() -> None:
            with ps.read_lease():
                pass

        expect_raises(StoreBusyError, lease)
        ps.set_commit_pending(False)
        with ps.read_lease() as r:
            assert r.execute("SELECT count(*) FROM t")[0][0] == 2
    finally:
        ps.shutdown()


def test_commit_pending_context_clears_flag_when_body_raises(tmp_path):
    ps = _project_store(tmp_path)
    try:
        with ps.commit_pending():
            assert ps.is_commit_pending is True
        assert ps.is_commit_pending is False

        def body() -> None:
            with ps.commit_pending():
                assert ps.is_commit_pending is True
                raise RuntimeError("deliberate")

        expect_raises(RuntimeError, body)
        assert ps.is_commit_pending is False, "the flag stayed set after the body raised"
        with ps.read_lease() as r:  # a stuck flag would refuse this lease
            assert r.execute("SELECT count(*) FROM t")[0][0] == 2
    finally:
        ps.shutdown()


def test_wait_for_readers_is_bounded_and_wakes_when_the_lease_ends(tmp_path):
    # Killers for S02 (always True after the timeout) and S04 (does not wait). Events only, no sleeps.
    ps = _project_store(tmp_path)
    try:
        started = threading.Event()
        release = threading.Event()

        def reader() -> None:
            with ps.read_lease() as r:
                r.execute("SELECT count(*) FROM t")
                started.set()
                release.wait()

        th = threading.Thread(target=reader)
        th.start()
        assert started.wait(timeout=5.0)
        assert ps.wait_for_readers(timeout=0.05) is False, "returned True while a read lease was open"
        release.set()
        assert ps.wait_for_readers(timeout=5.0) is True
        th.join()
        assert ps.wait_for_readers(timeout=0.0) is True
    finally:
        ps.shutdown()


def test_clearing_commit_pending_wakes_a_waiting_thread(tmp_path):
    # Killer for S03 (no notify when the flag changes): a thread waiting on the store's condition for the
    # flag to clear must wake up when it is cleared.
    ps = _project_store(tmp_path)
    try:
        ps.set_commit_pending(True)
        waiting = threading.Event()
        woke = threading.Event()

        def waiter() -> None:
            with ps._lock:
                waiting.set()
                while ps._commit_pending:
                    ps._lock.wait()
            woke.set()

        th = threading.Thread(target=waiter, daemon=True)
        th.start()
        assert waiting.wait(timeout=5.0)
        ps.set_commit_pending(False)
        assert woke.wait(timeout=5.0), "the waiting thread did not wake when the flag was cleared"
        th.join(timeout=5.0)
    finally:
        ps.shutdown()
