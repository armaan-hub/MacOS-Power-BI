from __future__ import annotations

import pytest

from analytics_studio.store import DuckStore, import_csv_to_store
from analytics_studio.store.pq_plan import plan_step, PlanSql, PlanRefusal
from analytics_studio.file_import import parse_file
from analytics_studio.transformations import apply_transformations


def _setup_store_and_cand(tmp_path, csv_content: str):
    p = tmp_path / "t.csv"
    p.write_text(csv_content, encoding="utf-8")
    cand = parse_file(p)
    db_p = tmp_path / "s.db"
    st = DuckStore(str(db_p))
    import_csv_to_store(st, "t", p, {})
    return cand, st


def _assert_store_matches_engine(cand, store, target_name: str, step: dict):
    plan_res = plan_step("t", [c for c, _ in store.columns("t")], step)
    assert isinstance(plan_res, PlanSql), f"Expected PlanSql, got {plan_res}"
    store.create_table_as_select(target_name, plan_res.select_sql, expected_headers=plan_res.out_headers)

    eng_cand = apply_transformations(cand, [step])
    eng_headers = list(eng_cand.headers)
    eng_rows = [[("" if x is None else str(x)) for x in (row[h] for h in eng_headers)] for row in eng_cand.rows]

    stored_headers = [c for c, _ in store.columns(target_name)]
    assert stored_headers == eng_headers

    q_cols = ", ".join(f'"{h}"' for h in stored_headers)
    sql = f'SELECT {q_cols}, "__rn" FROM "{target_name}" ORDER BY "__rn"' if q_cols else f'SELECT "__rn" FROM "{target_name}" ORDER BY "__rn"'
    raw_rows = store.execute(sql)
    stored_rows = [[("" if x is None else str(x)) for x in row[:-1]] for row in raw_rows] if q_cols else [[] for _ in raw_rows]
    rn_list = [row[-1] for row in raw_rows]

    assert rn_list == list(range(len(stored_rows)))
    assert stored_rows == eng_rows


def test_rename_column_end_to_end(tmp_path):
    csv_data = "colA,colB,colC\n1,x,y\n2,z,w\n3,q,r\n4,s,t\n5,u,v\n6,m,n\n"
    cand, store = _setup_store_and_cand(tmp_path, csv_data)
    step = {"op": "rename_column", "column": "colB", "new_name": "colB_renamed"}
    _assert_store_matches_engine(cand, store, "d_rename", step)


def test_remove_column_end_to_end(tmp_path):
    csv_data = "colA,colB,colC\n1,x,y\n2,z,w\n3,q,r\n4,s,t\n5,u,v\n6,m,n\n"
    cand, store = _setup_store_and_cand(tmp_path, csv_data)
    step = {"op": "remove_column", "column": "colB"}
    _assert_store_matches_engine(cand, store, "d_remove", step)


def test_duplicate_column_end_to_end(tmp_path):
    csv_data = "colA,colB,colC\n1,x,y\n2,z,w\n3,q,r\n4,s,t\n5,u,v\n6,m,n\n"
    cand, store = _setup_store_and_cand(tmp_path, csv_data)
    step = {"op": "duplicate_column", "column": "colA", "new_name": "colA_dup"}
    _assert_store_matches_engine(cand, store, "d_dup", step)


def test_keep_columns_source_order_end_to_end(tmp_path):
    csv_data = "colA,colB,colC,colD\n1,x,y,p\n2,z,w,q\n3,q,r,m\n4,s,t,n\n5,u,v,o\n6,m,n,k\n"
    cand, store = _setup_store_and_cand(tmp_path, csv_data)
    # Listed as ["colC", "colA"], engine keeps source order ["colA", "colC"]
    step = {"op": "keep_columns", "columns": ["colC", "colA"]}
    _assert_store_matches_engine(cand, store, "d_keep", step)


def test_reorder_columns_partial_end_to_end(tmp_path):
    csv_data = "colA,colB,colC,colD\n1,x,y,p\n2,z,w,q\n3,q,r,m\n4,s,t,n\n5,u,v,o\n6,m,n,k\n"
    cand, store = _setup_store_and_cand(tmp_path, csv_data)
    # Reorder ["colD", "colB"] -> slots 1 and 3 become colD, colB -> ["colA", "colD", "colC", "colB"]
    step = {"op": "reorder_columns", "columns": ["colD", "colB"]}
    _assert_store_matches_engine(cand, store, "d_reorder", step)


def test_keep_top_rows_end_to_end(tmp_path):
    csv_data = "colA,colB\n1,x\n2,y\n3,z\n4,w\n5,q\n6,r\n7,s\n"
    cand, store = _setup_store_and_cand(tmp_path, csv_data)
    step = {"op": "keep_top_rows", "count": 3}
    _assert_store_matches_engine(cand, store, "d_keep_top", step)


def test_remove_top_rows_end_to_end(tmp_path):
    csv_data = "colA,colB\n1,x\n2,y\n3,z\n4,w\n5,q\n6,r\n7,s\n"
    cand, store = _setup_store_and_cand(tmp_path, csv_data)
    step = {"op": "remove_top_rows", "count": 2}
    _assert_store_matches_engine(cand, store, "d_remove_top", step)


def test_padded_new_name_stripped_behaviour(tmp_path):
    csv_data = "colA,colB\n1,x\n2,y\n3,z\n4,w\n5,q\n6,r\n"
    cand, store = _setup_store_and_cand(tmp_path, csv_data)
    step = {"op": "rename_column", "column": "colA", "new_name": "  colA_stripped  "}
    _assert_store_matches_engine(cand, store, "d_strip", step)


# =========================================================================
# The four header traps (from probe hdr.py)
# =========================================================================

def test_trap_case_variant_rename_and_duplicate(tmp_path):
    csv_data = "a,b\n1,x\n2,y\n3,z\n4,w\n5,q\n6,r\n"
    cand, store = _setup_store_and_cand(tmp_path, csv_data)
    # Rename 'a' to 'B' (case variant of existing 'b'): engine allows ['B', 'b'], store refuses
    step_rename = {"op": "rename_column", "column": "a", "new_name": "B"}
    res_rename = plan_step("t", [c for c, _ in store.columns("t")], step_rename)
    assert isinstance(res_rename, PlanRefusal)
    assert "duplicate column names under ASCII case folding" in res_rename.reason

    # Duplicate 'a' to 'A' (case variant of self): engine allows ['a', 'b', 'A'], store refuses
    step_dup = {"op": "duplicate_column", "column": "a", "new_name": "A"}
    res_dup = plan_step("t", [c for c, _ in store.columns("t")], step_dup)
    assert isinstance(res_dup, PlanRefusal)
    assert "duplicate column names under ASCII case folding" in res_dup.reason


def test_trap_rename_to_existing_exact_name(tmp_path):
    csv_data = "colA,colB\n1,x\n2,y\n3,z\n4,w\n5,q\n6,r\n"
    cand, store = _setup_store_and_cand(tmp_path, csv_data)
    step = {"op": "rename_column", "column": "colA", "new_name": "colB"}
    with pytest.raises(Exception) as exc_info:
        apply_transformations(cand, [step])
    engine_err = str(exc_info.value)
    assert "already exists" in engine_err

    res = plan_step("t", [c for c, _ in store.columns("t")], step)
    assert isinstance(res, PlanRefusal)
    assert res.expected_error == engine_err


def test_trap_rename_or_duplicate_to_rn(tmp_path):
    csv_data = "colA,colB\n1,x\n2,y\n3,z\n4,w\n5,q\n6,r\n"
    cand, store = _setup_store_and_cand(tmp_path, csv_data)
    # Rename to __rn
    step_rn = {"op": "rename_column", "column": "colA", "new_name": "__rn"}
    res_rn = plan_step("t", [c for c, _ in store.columns("t")], step_rn)
    assert isinstance(res_rn, PlanRefusal)
    assert "starts with '__'" in res_rn.reason

    # Duplicate to __rn
    step_dup_rn = {"op": "duplicate_column", "column": "colA", "new_name": "__rn"}
    res_dup_rn = plan_step("t", [c for c, _ in store.columns("t")], step_dup_rn)
    assert isinstance(res_dup_rn, PlanRefusal)
    assert "starts with '__'" in res_dup_rn.reason


def test_trap_control_characters(tmp_path):
    csv_data = "colA,colB\n1,x\n2,y\n3,z\n4,w\n5,q\n6,r\n"
    cand, store = _setup_store_and_cand(tmp_path, csv_data)
    for bad_name in ["col\nname", "col\tname", "col\x01name", "col\x00name"]:
        step = {"op": "rename_column", "column": "colA", "new_name": bad_name}
        res = plan_step("t", [c for c, _ in store.columns("t")], step)
        assert isinstance(res, PlanRefusal)
        assert "control character" in res.reason


# =========================================================================
# Pre-check engine error shapes
# =========================================================================

def test_missing_column_error_shape(tmp_path):
    csv_data = "colA,colB\n1,x\n2,y\n3,z\n4,w\n5,q\n6,r\n"
    cand, store = _setup_store_and_cand(tmp_path, csv_data)
    for op, step in [
        ("rename_column", {"op": "rename_column", "column": "colZ", "new_name": "x"}),
        ("remove_column", {"op": "remove_column", "column": "colZ"}),
        ("duplicate_column", {"op": "duplicate_column", "column": "colZ", "new_name": "x"}),
        ("keep_columns", {"op": "keep_columns", "columns": ["colZ"]}),
        ("reorder_columns", {"op": "reorder_columns", "columns": ["colZ"]}),
    ]:
        with pytest.raises(Exception) as exc_info:
            apply_transformations(cand, [step])
        engine_err = str(exc_info.value)
        res = plan_step("t", [c for c, _ in store.columns("t")], step)
        assert isinstance(res, PlanRefusal)
        assert res.expected_error == engine_err


def test_remove_last_column_error_shape(tmp_path):
    csv_data = "colA\n1\n2\n3\n4\n5\n6\n"
    cand, store = _setup_store_and_cand(tmp_path, csv_data)
    step = {"op": "remove_column", "column": "colA"}
    with pytest.raises(Exception) as exc_info:
        apply_transformations(cand, [step])
    engine_err = str(exc_info.value)
    res = plan_step("t", [c for c, _ in store.columns("t")], step)
    assert isinstance(res, PlanRefusal)
    assert res.expected_error == engine_err


def test_empty_or_space_only_new_name_error_shape(tmp_path):
    csv_data = "colA,colB\n1,x\n2,y\n3,z\n4,w\n5,q\n6,r\n"
    cand, store = _setup_store_and_cand(tmp_path, csv_data)
    for bad_name in ["", "   "]:
        step = {"op": "rename_column", "column": "colA", "new_name": bad_name}
        with pytest.raises(Exception) as exc_info:
            apply_transformations(cand, [step])
        engine_err = str(exc_info.value)
        res = plan_step("t", [c for c, _ in store.columns("t")], step)
        assert isinstance(res, PlanRefusal)
        assert res.expected_error == engine_err


def test_512_column_limit_error_shape():
    headers_512 = [f"c{i}" for i in range(512)]
    step_dup = {"op": "duplicate_column", "column": "c0", "new_name": "c_extra"}
    res_dup = plan_step("t", headers_512, step_dup)
    assert isinstance(res_dup, PlanRefusal)
    assert "exceeds the 512-column import limit" in res_dup.expected_error

    headers_513 = [f"c{i}" for i in range(513)]
    step_rename = {"op": "rename_column", "column": "c0", "new_name": "x"}
    res_rename = plan_step("t", headers_513, step_rename)
    assert isinstance(res_rename, PlanRefusal)
    assert "exceeds the 512-column import limit" in res_rename.expected_error


def test_no_order_by_without_rn():
    headers = ["colA", "colB"]
    for step in [
        {"op": "rename_column", "column": "colA", "new_name": "colX"},
        {"op": "remove_column", "column": "colA"},
        {"op": "duplicate_column", "column": "colA", "new_name": "colX"},
        {"op": "keep_columns", "columns": ["colA"]},
        {"op": "reorder_columns", "columns": ["colB", "colA"]},
        {"op": "keep_top_rows", "count": 2},
        {"op": "remove_top_rows", "count": 2},
    ]:
        res = plan_step("t", headers, step)
        assert isinstance(res, PlanSql)
        sql = res.select_sql
        if "ORDER BY" in sql:
            order_clause = sql.split("ORDER BY", 1)[1]
            assert '"__rn"' in order_clause
