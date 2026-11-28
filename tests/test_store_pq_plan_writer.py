from __future__ import annotations

import threading
import time
import pytest

from analytics_studio.store import DuckStore, ProjectStore
from analytics_studio.store.base import StoreBusyError, StoreError
from analytics_studio.file_import import ImportCancelledError


def test_ctas_header_mismatch_detected_and_dropped(tmp_path):
    st = DuckStore(str(tmp_path / "s.db"))
    st.create_table("t", [("a", "text"), ("b", "text")])
    st.append_rows("t", [["1", "2"]])

    select_sql = 'SELECT "a", "b", "__rn" FROM "t" ORDER BY "__rn"'
    # Wrong expected headers: ["a", "wrong_col"]
    with pytest.raises(StoreError) as exc_info:
        st.create_table_as_select("d_bad_h", select_sql, expected_headers=["a", "wrong_col"])

    err_msg = str(exc_info.value)
    assert "Header mismatch at position 1" in err_msg or "do not match expected headers" in err_msg

    # Verify table was dropped (no stray table)
    raw_tables = [r[0] for r in st.execute("SELECT table_name FROM information_schema.tables WHERE table_schema = current_schema()")]
    assert "d_bad_h" not in raw_tables


def test_ctas_failure_leaves_no_stray_table(tmp_path):
    st = DuckStore(str(tmp_path / "s.db"))
    st.create_table("t", [("a", "text")])
    st.append_rows("t", [["1"]])

    # Query that fails during execution (e.g. division by zero or invalid cast)
    bad_sql = 'SELECT 1 // 0 AS "a", "__rn" FROM "t"'
    with pytest.raises(StoreError):
        st.create_table_as_select("d_fail", bad_sql, expected_headers=["a"])

    raw_tables = [r[0] for r in st.execute("SELECT table_name FROM information_schema.tables WHERE table_schema = current_schema()")]
    assert "d_fail" not in raw_tables


def test_ctas_rn_density_verified(tmp_path):
    st = DuckStore(str(tmp_path / "s.db"))
    st.create_table("t", [("a", "text")])
    st.append_rows("t", [["1"], ["2"]])

    # Non-dense __rn (e.g. __rn * 2)
    non_dense_sql = 'SELECT "a", "__rn" * 2 AS "__rn" FROM "t" ORDER BY "__rn"'
    with pytest.raises(StoreError) as exc_info:
        st.create_table_as_select("d_rn", non_dense_sql, expected_headers=["a"])

    assert "not dense" in str(exc_info.value)

    raw_tables = [r[0] for r in st.execute("SELECT table_name FROM information_schema.tables WHERE table_schema = current_schema()")]
    assert "d_rn" not in raw_tables


def test_ctas_cancel_and_interrupt_leaves_no_stray_and_store_usable(tmp_path):
    st = DuckStore(str(tmp_path / "s.db"))
    # Create large table so query runs long enough to test mid-flight interrupt
    st.create_table("t", [("a", "text")])
    st.append_rows("t", [[str(i)] for i in range(100)])

    cancel_event = threading.Event()

    # Case 1: Pre-cancelled
    cancel_event.set()
    select_sql = 'SELECT "a", "__rn" FROM "t" ORDER BY "__rn"'
    with pytest.raises(ImportCancelledError):
        st.create_table_as_select("d_cancel", select_sql, expected_headers=["a"], cancel_event=cancel_event)

    raw_tables = [r[0] for r in st.execute("SELECT table_name FROM information_schema.tables WHERE table_schema = current_schema()")]
    assert "d_cancel" not in raw_tables

    # Case 2: Mid-flight cancel triggers watcher thread interrupt()
    st.create_table("big_source", [("a", "text")])
    st._conn.execute('INSERT INTO "big_source" SELECT CAST(i AS VARCHAR), i AS "__rn" FROM range(30000000) r(i)')

    mid_cancel_event = threading.Event()
    cancel_started = threading.Event()

    def trigger_mid_cancel():
        cancel_started.wait()
        time.sleep(0.01)
        mid_cancel_event.set()

    th_cancel = threading.Thread(target=trigger_mid_cancel)
    th_cancel.start()

    long_sql = 'SELECT a, row_number() OVER (ORDER BY a) - 1 AS "__rn" FROM "big_source"'
    cancel_started.set()
    with pytest.raises(ImportCancelledError) as exc_info:
        st.create_table_as_select(
            "d_mid_cancel",
            long_sql,
            expected_headers=["a"],
            cancel_event=mid_cancel_event,
        )
    th_cancel.join()

    # Verify that the query was interrupted in flight (conn.execute raised an interrupt),
    # meaning the exception has a cause from the DuckDB interrupt
    assert exc_info.value.__cause__ is not None

    raw_tables2 = [r[0] for r in st.execute("SELECT table_name FROM information_schema.tables WHERE table_schema = current_schema()")]
    assert "d_mid_cancel" not in raw_tables2

    raw_tables2 = [r[0] for r in st.execute("SELECT table_name FROM information_schema.tables WHERE table_schema = current_schema()")]
    assert "d_mid_cancel" not in raw_tables2

    # Verify store is usable afterwards
    assert st.execute("SELECT count(*) FROM t")[0][0] == 100


def test_project_store_commit_pending_and_wait_for_readers(tmp_path):
    ps = ProjectStore.open_unsaved(str(tmp_path))
    ps.store.create_table("t", [("a", "text")])
    ps.store.append_rows("t", [["1"], ["2"]])

    # 1. Normal read lease works
    with ps.read_lease() as r:
        assert r.execute("SELECT count(*) FROM t")[0][0] == 2

    # 2. Set commit pending flag
    assert not ps.commit_pending
    ps.set_commit_pending(True)
    assert ps.commit_pending

    # New read lease must refuse with StoreBusyError
    with pytest.raises(StoreBusyError):
        with ps.read_lease():
            pass

    # Clear commit pending
    ps.set_commit_pending(False)
    assert not ps.commit_pending
    with ps.read_lease() as r:
        assert r.execute("SELECT count(*) FROM t")[0][0] == 2

    # 3. wait_for_readers with events (bounded wait, no polling sleep)
    lease_started = threading.Event()
    lease_can_finish = threading.Event()
    reader_finished = threading.Event()

    def background_reader():
        with ps.read_lease() as r:
            lease_started.set()
            r.execute("SELECT count(*) FROM t")
            lease_can_finish.wait()
        reader_finished.set()

    th = threading.Thread(target=background_reader)
    th.start()
    lease_started.wait()

    # While reader is active, wait_for_readers with small timeout returns False
    assert not ps.wait_for_readers(timeout=0.05)

    # Release reader and wait_for_readers returns True
    lease_can_finish.set()
    assert ps.wait_for_readers(timeout=5.0)
    th.join()
    assert reader_finished.is_set()

    ps.shutdown()
