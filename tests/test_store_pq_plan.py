"""End-to-end tests for analytics_studio/store/pq_plan.py.

Every test compares the engine (apply_transformations, the reference) with the table the store really
builds (plan_step, then create_table_as_select, then the stored table read back). A failing rule shows up
as an AssertionError that names what differs. Expected tables are written by hand in the tests.
"""

from __future__ import annotations

import copy
import re
from typing import Any

from analytics_studio.file_import import ImportCandidate, parse_file
from analytics_studio.store import DuckStore, import_csv_to_store
from analytics_studio.store.pq_plan import PlanRefusal, PlanSql, plan_step
from analytics_studio.transformations import apply_transformations

# Hand-checked base table: colA is NOT sorted, so any sort by a data column would change the row order.
BASE_CSV = "colA,colB,colC\n5,x,p\n3,y,q\n6,z,r\n1,w,s\n4,v,t\n2,u,u\n"
BASE_HEADERS = ["colA", "colB", "colC"]
BASE_ROWS = [
    ["5", "x", "p"],
    ["3", "y", "q"],
    ["6", "z", "r"],
    ["1", "w", "s"],
    ["4", "v", "t"],
    ["2", "u", "u"],
]

TEXT_COUNT = "Transformation step 1 needs a whole number from 0 to 100,000."
TEXT_FIELDS = "Transformation step 1 has missing or unsupported fields."
TEXT_OP = "Transformation step 1 has an unsupported operation."
TEXT_OBJECT = "Transformation step 1 must be an object with string keys."
TEXT_COL_NAME = "Transformation step 1 needs a column name."
TEXT_NEW_NAME = "Transformation step 1 needs a new column name."
TEXT_STRINGS = "Transformation step 1 values must be strings."
TEXT_LIST = "Transformation step 1 needs one or more column names."
TEXT_DUP_IN_LIST = "Transformation step 1 contains a duplicate column name."
TEXT_512 = "The table exceeds the 512-column import limit."


class Table:
    """A store table plus the engine candidate for the same data."""

    def __init__(self, store: DuckStore, name: str, headers: list[str], rows: list[dict[str, Any]]):
        self.store = store
        self.name = name
        self.headers = headers
        self.rows = rows
        self._n = 0

    def target(self) -> str:
        self._n += 1
        return f"derived_{self._n}"


def csv_table(tmp_path, csv_text: str, name: str = "t") -> Table:
    path = tmp_path / "t.csv"
    path.write_text(csv_text, encoding="utf-8")
    cand = parse_file(path)
    store = DuckStore(str(tmp_path / "s.db"))
    import_csv_to_store(store, name, path, {})
    stored = [c for c, _ in store.columns(name)]
    assert stored == list(cand.headers), "import and engine disagree on the headers of the test table"
    return Table(store, name, list(cand.headers), [dict(r) for r in cand.rows])


def direct_table(tmp_path, headers: list[str], rows: list[list[str]], name: str = "t") -> Table:
    store = DuckStore(str(tmp_path / "s.db"))
    store.create_table(name, [(h, "text") for h in headers])
    if rows:
        store.append_rows(name, rows)
    return Table(store, name, list(headers), [dict(zip(headers, r)) for r in rows])


def _text_rows(headers: list[str], rows: list[dict[str, Any]]) -> list[list[str]]:
    return [[("" if r.get(h) is None else str(r.get(h))) for h in headers] for r in rows]


def run_step(table: Table, step: Any) -> dict[str, Any]:
    """Run the engine and the plan (and, for SQL, the real create_table_as_select) for one step."""
    out: dict[str, Any] = {}
    cand = ImportCandidate("csv", list(table.headers), [dict(r) for r in table.rows], {}, [])
    try:
        res = apply_transformations(cand, [copy.deepcopy(step)])
        out["engine"] = ("ok", list(res.headers), _text_rows(list(res.headers), res.rows))
    except Exception as exc:
        out["engine"] = ("err", str(exc))
    headers_now = [c for c, _ in table.store.columns(table.name)]
    try:
        plan = plan_step(table.name, headers_now, copy.deepcopy(step))
    except Exception as exc:
        out["plan"] = ("crash", repr(exc))
        return out
    if isinstance(plan, PlanRefusal):
        out["plan"] = ("refusal", plan.reason, plan.expected_error)
        return out
    out["plan"] = ("sql", plan.select_sql, plan.out_headers)
    target = table.target()
    try:
        table.store.create_table_as_select(target, plan.select_sql, expected_headers=plan.out_headers)
    except Exception as exc:
        out["stored"] = ("ctas-error", str(exc))
        return out
    cols = [c for c, _ in table.store.columns(target)]
    q = ", ".join('"' + c.replace('"', '""') + '"' for c in cols)
    raw = table.store.execute(f'SELECT {q}, "__rn" FROM "{target}" ORDER BY "__rn"')
    out["stored"] = (
        "ok",
        cols,
        [[("" if v is None else str(v)) for v in r[:-1]] for r in raw],
        [r[-1] for r in raw],
    )
    return out


def assert_same(table: Table, step: Any, want_headers: list[str], want_rows: list[list[str]]) -> None:
    """Engine and stored table both equal the hand-written expected table; __rn dense."""
    r = run_step(table, step)
    assert r["engine"][0] == "ok", f"engine raised for {step!r}: {r['engine']}"
    assert r["engine"][1] == want_headers, f"engine headers {r['engine'][1]} != hand-checked {want_headers}"
    assert r["engine"][2] == want_rows, f"engine rows {r['engine'][2]} != hand-checked {want_rows}"
    assert r["plan"][0] == "sql", f"plan did not produce SQL for {step!r}: {r['plan']}"
    st = r["stored"]
    assert st[0] == "ok", f"store could not build the table for {step!r}: {st}"
    assert st[1] == r["engine"][1], f"stored headers {st[1]} != engine headers {r['engine'][1]}"
    assert st[2] == r["engine"][2], f"stored rows {st[2]} != engine rows {r['engine'][2]}"
    assert st[3] == list(range(len(st[2]))), f"__rn is not dense: {st[3]}"


def assert_engine_error(table: Table, step: Any, want_text: str) -> None:
    """The engine raised exactly want_text and the plan refused carrying exactly that text."""
    r = run_step(table, step)
    assert r["engine"] == ("err", want_text), f"engine answered {r['engine']} for {step!r}"
    assert r["plan"][0] == "refusal", f"plan answered {r['plan']} but the engine raised {want_text!r}"
    assert r["plan"][2] == want_text, f"plan carried {r['plan'][2]!r}, the engine's text is {want_text!r}"


def assert_named_refusal(table: Table, step: Any, engine_headers: list[str]) -> None:
    """The engine succeeds with engine_headers; the store must refuse by name (no engine text)."""
    r = run_step(table, step)
    assert r["engine"][0] == "ok", f"engine raised for {step!r}: {r['engine']}"
    assert r["engine"][1] == engine_headers, f"engine headers {r['engine'][1]} != hand-checked {engine_headers}"
    plan = r["plan"]
    assert plan[0] == "refusal", (
        f"plan answered {plan[0]} for {step!r}; the store would hold {r.get('stored')} while the engine "
        f"has {engine_headers}: the store must refuse by name"
    )
    assert plan[2] is None, f"named refusal must not carry an engine text, got {plan[2]!r}"


# ---------------------------------------------------------------------------------------------
# Each op, end to end (hand-checked tables)
# ---------------------------------------------------------------------------------------------

def test_rename_column(tmp_path):
    t = csv_table(tmp_path, BASE_CSV)
    assert_same(t, {"op": "rename_column", "column": "colB", "new_name": "colX"},
                ["colA", "colX", "colC"], BASE_ROWS)


def test_rename_column_to_itself_is_allowed(tmp_path):
    # Killer for M08 (rename to its own name wrongly treated as 'already exists').
    t = csv_table(tmp_path, BASE_CSV)
    assert_same(t, {"op": "rename_column", "column": "colB", "new_name": "colB"}, BASE_HEADERS, BASE_ROWS)


def test_rename_strips_padded_new_name(tmp_path):
    t = csv_table(tmp_path, BASE_CSV)
    assert_same(t, {"op": "rename_column", "column": "colA", "new_name": "  padded  "},
                ["padded", "colB", "colC"], BASE_ROWS)


def test_remove_column(tmp_path):
    t = csv_table(tmp_path, BASE_CSV)
    assert_same(t, {"op": "remove_column", "column": "colB"}, ["colA", "colC"],
                [["5", "p"], ["3", "q"], ["6", "r"], ["1", "s"], ["4", "t"], ["2", "u"]])


def test_duplicate_column_appends_copy(tmp_path):
    t = csv_table(tmp_path, BASE_CSV)
    assert_same(t, {"op": "duplicate_column", "column": "colA", "new_name": "colA2"},
                ["colA", "colB", "colC", "colA2"],
                [["5", "x", "p", "5"], ["3", "y", "q", "3"], ["6", "z", "r", "6"],
                 ["1", "w", "s", "1"], ["4", "v", "t", "4"], ["2", "u", "u", "2"]])


def test_duplicate_strips_padded_source_and_new_name(tmp_path):
    # Killer for M07 (the padded source name must be stripped, as the engine does).
    t = csv_table(tmp_path, BASE_CSV)
    assert_same(t, {"op": "duplicate_column", "column": " colA ", "new_name": " cp "},
                ["colA", "colB", "colC", "cp"],
                [["5", "x", "p", "5"], ["3", "y", "q", "3"], ["6", "z", "r", "6"],
                 ["1", "w", "s", "1"], ["4", "v", "t", "4"], ["2", "u", "u", "2"]])


def test_keep_columns_keeps_source_order(tmp_path):
    t = csv_table(tmp_path, BASE_CSV)
    assert_same(t, {"op": "keep_columns", "columns": ["colC", "colA"]}, ["colA", "colC"],
                [["5", "p"], ["3", "q"], ["6", "r"], ["1", "s"], ["4", "t"], ["2", "u"]])


def test_reorder_columns_fills_the_selected_slots(tmp_path):
    # Slots of colA (0) and colC (2) are refilled in the listed order: [colC, colB, colA].
    # Killer for M12 (listed names first, then the rest: would give [colC, colA, colB]).
    t = csv_table(tmp_path, BASE_CSV)
    assert_same(t, {"op": "reorder_columns", "columns": ["colC", "colA"]}, ["colC", "colB", "colA"],
                [["p", "x", "5"], ["q", "y", "3"], ["r", "z", "6"], ["s", "w", "1"], ["t", "v", "4"], ["u", "u", "2"]])


def test_reorder_strips_padded_names(tmp_path):
    # Killer for M06 (padded names in the list must be stripped).
    t = csv_table(tmp_path, BASE_CSV)
    assert_same(t, {"op": "reorder_columns", "columns": [" colC ", " colA "]}, ["colC", "colB", "colA"],
                [["p", "x", "5"], ["q", "y", "3"], ["r", "z", "6"], ["s", "w", "1"], ["t", "v", "4"], ["u", "u", "2"]])


def test_keep_top_rows_exact_boundary(tmp_path):
    # Killer for M17 (<= instead of <): exactly 2 rows, the first two in table order (5 and 3).
    t = csv_table(tmp_path, BASE_CSV)
    assert_same(t, {"op": "keep_top_rows", "count": 2}, BASE_HEADERS, BASE_ROWS[:2])


def test_keep_top_rows_zero_and_above_row_count(tmp_path):
    t = csv_table(tmp_path, BASE_CSV)
    assert_same(t, {"op": "keep_top_rows", "count": 0}, BASE_HEADERS, [])
    assert_same(t, {"op": "keep_top_rows", "count": 100000}, BASE_HEADERS, BASE_ROWS)


def test_remove_top_rows_renumbers_rn(tmp_path):
    # Killer for M18 (> instead of >=) and for a missing "__rn - k": rows 3..6 with __rn 0..3.
    t = csv_table(tmp_path, BASE_CSV)
    assert_same(t, {"op": "remove_top_rows", "count": 2}, BASE_HEADERS, BASE_ROWS[2:])


def test_remove_top_rows_zero_equal_and_above_row_count(tmp_path):
    t = csv_table(tmp_path, BASE_CSV)
    assert_same(t, {"op": "remove_top_rows", "count": 0}, BASE_HEADERS, BASE_ROWS)
    assert_same(t, {"op": "remove_top_rows", "count": 6}, BASE_HEADERS, [])
    assert_same(t, {"op": "remove_top_rows", "count": 7}, BASE_HEADERS, [])


def test_chain_second_step_on_derived_table(tmp_path):
    t = csv_table(tmp_path, BASE_CSV)
    r = run_step(t, {"op": "remove_top_rows", "count": 1})
    assert r["stored"][0] == "ok"
    derived_rows = [dict(zip(r["stored"][1], row)) for row in r["stored"][2]]
    t2 = Table(t.store, "derived_1", r["stored"][1], derived_rows)
    t2._n = 10
    assert_same(t2, {"op": "keep_top_rows", "count": 2}, BASE_HEADERS, BASE_ROWS[1:3])


def test_quote_in_header_is_doubled(tmp_path):
    # Killer for M19 (identifier quotes not doubled): a header with a double quote next to a rename.
    t = direct_table(tmp_path, ['q"q', "b"], [["1", "2"], ["3", "4"]])
    assert_same(t, {"op": "rename_column", "column": "b", "new_name": "c"}, ['q"q', "c"], [["1", "2"], ["3", "4"]])


# ---------------------------------------------------------------------------------------------
# Engine error shapes: the plan must refuse carrying the engine's exact text
# ---------------------------------------------------------------------------------------------

def test_missing_column_each_op(tmp_path):
    # Killer for M23 and the missing-column checks of the other ops.
    t = csv_table(tmp_path, BASE_CSV)
    text = "Column 'colZ' does not exist."
    assert_engine_error(t, {"op": "rename_column", "column": "colZ", "new_name": "x"}, text)
    assert_engine_error(t, {"op": "remove_column", "column": "colZ"}, text)
    assert_engine_error(t, {"op": "duplicate_column", "column": "colZ", "new_name": "x"}, text)
    assert_engine_error(t, {"op": "keep_columns", "columns": ["colZ"]}, text)
    assert_engine_error(t, {"op": "reorder_columns", "columns": ["colZ"]}, text)


def test_remove_last_column(tmp_path):
    # Killer for M09.
    t = csv_table(tmp_path, "only\n1\n2\n3\n4\n5\n6\n")
    assert_engine_error(t, {"op": "remove_column", "column": "only"}, "Cannot remove the last column from a table.")


def test_rename_to_existing_exact_name(tmp_path):
    t = csv_table(tmp_path, BASE_CSV)
    assert_engine_error(t, {"op": "rename_column", "column": "colA", "new_name": "colB"}, "Column 'colB' already exists.")


def test_duplicate_to_existing_exact_name(tmp_path):
    # Killer for M22: without the check the plan would fall through to the ASCII-fold refusal, a named
    # refusal that carries no engine text; the engine raised, so a named refusal is wrong.
    t = csv_table(tmp_path, BASE_CSV)
    assert_engine_error(t, {"op": "duplicate_column", "column": "colA", "new_name": "colB"},
                        "Cannot duplicate 'colA': output column 'colB' already exists.")


def test_empty_and_space_only_names(tmp_path):
    # Killers for M24 (remove with empty or space-only column) and the rename/duplicate name checks.
    t = csv_table(tmp_path, BASE_CSV)
    for bad in ["", "   "]:
        assert_engine_error(t, {"op": "remove_column", "column": bad}, TEXT_COL_NAME)
        assert_engine_error(t, {"op": "rename_column", "column": bad, "new_name": "x"}, TEXT_COL_NAME)
        assert_engine_error(t, {"op": "rename_column", "column": "colA", "new_name": bad}, TEXT_NEW_NAME)
        assert_engine_error(t, {"op": "duplicate_column", "column": bad, "new_name": "x"}, TEXT_COL_NAME)
        assert_engine_error(t, {"op": "duplicate_column", "column": "colA", "new_name": bad}, TEXT_NEW_NAME)


def test_non_string_values_in_rename_and_remove(tmp_path):
    # Killer for M25 (and the string checks of remove_column).
    t = csv_table(tmp_path, BASE_CSV)
    for step in [
        {"op": "rename_column", "column": 123, "new_name": "x"},
        {"op": "rename_column", "column": "colA", "new_name": None},
        {"op": "rename_column", "column": None, "new_name": "x"},
        {"op": "rename_column", "column": "colA", "new_name": 7},
        {"op": "remove_column", "column": 5},
    ]:
        assert_engine_error(t, step, TEXT_STRINGS)


def test_keep_and_reorder_list_shapes(tmp_path):
    # Killers for M04 (duplicate names in the list) and M05 (empty list), plus non-list and blank entries.
    t = csv_table(tmp_path, BASE_CSV)
    for op in ["keep_columns", "reorder_columns"]:
        assert_engine_error(t, {"op": op, "columns": []}, TEXT_LIST)
        assert_engine_error(t, {"op": op, "columns": "colA"}, TEXT_LIST)
        assert_engine_error(t, {"op": op, "columns": None}, TEXT_LIST)
        assert_engine_error(t, {"op": op, "columns": ["colA", ""]}, TEXT_LIST)
        assert_engine_error(t, {"op": op, "columns": ["colA", 5]}, TEXT_LIST)
        assert_engine_error(t, {"op": op, "columns": ["colA", "colA"]}, TEXT_DUP_IN_LIST)


def test_count_shapes(tmp_path):
    # Killers for M01 (upper bound), M02 (bool), M03 (negative).
    t = csv_table(tmp_path, BASE_CSV)
    for op in ["keep_top_rows", "remove_top_rows"]:
        for bad in [100001, 1000000, 10**30, -1, True, False, 1.0, 0.5, "2", None, [], ""]:
            assert_engine_error(t, {"op": op, "count": bad}, TEXT_COUNT)


def test_bool_count_is_refused_not_taken_as_integer(tmp_path):
    # Isolated killer for M02: True would otherwise be read as 1 (one row kept).
    t = csv_table(tmp_path, BASE_CSV)
    assert_engine_error(t, {"op": "keep_top_rows", "count": True}, TEXT_COUNT)
    assert_engine_error(t, {"op": "remove_top_rows", "count": False}, TEXT_COUNT)


def test_field_set_extra_and_missing_fields(tmp_path):
    # Killer for M10: an extra or a missing field, for every op.
    t = csv_table(tmp_path, BASE_CSV)
    good = {
        "rename_column": {"column": "colA", "new_name": "n"},
        "remove_column": {"column": "colA"},
        "duplicate_column": {"column": "colA", "new_name": "n"},
        "keep_columns": {"columns": ["colA"]},
        "reorder_columns": {"columns": ["colA"]},
        "keep_top_rows": {"count": 1},
        "remove_top_rows": {"count": 1},
    }
    for op, fields in good.items():
        assert_engine_error(t, {"op": op, **fields, "unexpected": 1}, TEXT_FIELDS)
        for missing in fields:
            short = {k: v for k, v in fields.items() if k != missing}
            assert_engine_error(t, {"op": op, **short}, TEXT_FIELDS)


def test_non_dict_step_and_non_string_keys(tmp_path):
    # Killer for M11.
    t = csv_table(tmp_path, BASE_CSV)
    for step in [None, [], "rename_column", 5, [{"op": "remove_column", "column": "colA"}]]:
        assert_engine_error(t, step, TEXT_OBJECT)
    assert_engine_error(t, {"op": "remove_column", 123: "colA"}, TEXT_OBJECT)


def test_unsupported_operation(tmp_path):
    t = csv_table(tmp_path, BASE_CSV)
    for step in [{"op": "bogus"}, {"op": 5}, {"op": None}, {"op": ["rename_column"]}, {}]:
        assert_engine_error(t, step, TEXT_OP)


def test_512_column_limit_matches_engine(tmp_path):
    # Killers for M15 (>= to >) and M16 (input limit off), on the real engine and the real store table.
    h512 = [f"c{i}" for i in range(512)]
    t512 = direct_table(tmp_path, h512, [[str(i) for i in range(512)]])
    assert_engine_error(t512, {"op": "duplicate_column", "column": "c0", "new_name": "extra"}, TEXT_512)
    assert_same(t512, {"op": "rename_column", "column": "c0", "new_name": "x0"},
                ["x0"] + h512[1:], [["0"] + [str(i) for i in range(1, 512)]])
    sub = tmp_path / "wide513"
    sub.mkdir()
    h513 = [f"c{i}" for i in range(513)]
    t513 = direct_table(sub, h513, [[str(i) for i in range(513)]])
    for step in [
        {"op": "rename_column", "column": "c0", "new_name": "x"},
        {"op": "remove_column", "column": "c0"},
        {"op": "keep_top_rows", "count": 1},
    ]:
        assert_engine_error(t513, step, TEXT_512)


def test_duplicate_on_511_columns_reaches_exactly_512(tmp_path):
    # Boundary for M15: 511 columns plus one copy is allowed (512 out).
    h511 = [f"c{i}" for i in range(511)]
    t = direct_table(tmp_path, h511, [[str(i) for i in range(511)]])
    assert_same(t, {"op": "duplicate_column", "column": "c0", "new_name": "extra"},
                h511 + ["extra"], [[str(i) for i in range(511)] + ["0"]])


# ---------------------------------------------------------------------------------------------
# The header traps: the engine accepts, the store cannot hold the result, so the plan refuses by name
# ---------------------------------------------------------------------------------------------

def test_trap_case_variant_rename_and_duplicate(tmp_path):
    t = csv_table(tmp_path, BASE_CSV)
    assert_named_refusal(t, {"op": "rename_column", "column": "colA", "new_name": "COLB"}, ["COLB", "colB", "colC"])
    assert_named_refusal(t, {"op": "duplicate_column", "column": "colA", "new_name": "COLA"},
                         ["colA", "colB", "colC", "COLA"])


def test_trap_double_underscore_names(tmp_path):
    # Killer for M20, including the hidden-column name __rn.
    t = csv_table(tmp_path, BASE_CSV)
    assert_named_refusal(t, {"op": "rename_column", "column": "colA", "new_name": "__rn"}, ["__rn", "colB", "colC"])
    assert_named_refusal(t, {"op": "duplicate_column", "column": "colA", "new_name": "__rn"},
                         ["colA", "colB", "colC", "__rn"])
    assert_named_refusal(t, {"op": "rename_column", "column": "colA", "new_name": "__x"}, ["__x", "colB", "colC"])


def test_trap_control_characters(tmp_path):
    t = csv_table(tmp_path, BASE_CSV)
    for bad in ["a\nb", "a\tb", "a\x01b", "a\x00b", "a\x7fb"]:
        assert_named_refusal(t, {"op": "rename_column", "column": "colA", "new_name": bad}, [bad, "colB", "colC"])
        assert_named_refusal(t, {"op": "duplicate_column", "column": "colA", "new_name": bad},
                             ["colA", "colB", "colC", bad])


def test_del_character_127_is_refused(tmp_path):
    # Isolated killer for M14 (code 127 not treated as a control character).
    t = csv_table(tmp_path, BASE_CSV)
    assert_named_refusal(t, {"op": "rename_column", "column": "colA", "new_name": "col\x7fname"},
                         ["col\x7fname", "colB", "colC"])


def test_control_character_boundary_1f_refused_and_20_allowed(tmp_path):
    # Killer for N05 (threshold 31 instead of 32): code 31 is the last control character, code 32 (space)
    # is an ordinary name character. The store's own create_table draws the same line.
    from analytics_studio.store.base import StoreError

    probe = DuckStore(str(tmp_path / "probe.db"))
    try:
        probe.create_table("p31", [("a", "text"), ("x\x1fy", "text")])
        raise AssertionError("the store accepted a column name with code 31")
    except StoreError:
        pass
    probe.create_table("p32", [("a", "text"), ("x y", "text")])  # code 32 is accepted by the store
    t = csv_table(tmp_path, BASE_CSV)
    assert_named_refusal(t, {"op": "rename_column", "column": "colA", "new_name": "x\x1fy"}, ["x\x1fy", "colB", "colC"])
    assert_named_refusal(t, {"op": "duplicate_column", "column": "colA", "new_name": "x\x1fy"},
                         ["colA", "colB", "colC", "x\x1fy"])
    assert_same(t, {"op": "rename_column", "column": "colA", "new_name": "x y"}, ["x y", "colB", "colC"], BASE_ROWS)
    assert_same(t, {"op": "duplicate_column", "column": "colA", "new_name": "x y"},
                ["colA", "colB", "colC", "x y"],
                [r + [r[0]] for r in BASE_ROWS])


def test_ascii_fold_covers_every_letter_from_a_to_z(tmp_path):
    # Killers for N07 (Z not folded) and N08 (A not folded): headers differing only by ASCII case are
    # duplicates for the store (it refuses to hold them), so the plan must refuse by name where the engine
    # allows the result. A and Z are the ends of the range.
    from analytics_studio.store.base import StoreError

    probe = DuckStore(str(tmp_path / "probe.db"))
    for pair in (("a", "A"), ("z", "Z"), ("m", "M")):
        try:
            probe.create_table("p_" + pair[0], [(pair[0], "text"), (pair[1], "text")])
            raise AssertionError(f"the store accepted the headers {pair}")
        except StoreError:
            pass
    for sub, (low, up) in enumerate((("a", "A"), ("z", "Z"), ("m", "M"))):
        d = tmp_path / f"d{sub}"
        d.mkdir()
        t = direct_table(d, [low, "b"], [["1", "2"], ["3", "4"]])
        assert_named_refusal(t, {"op": "rename_column", "column": "b", "new_name": up}, [low, up])
        assert_named_refusal(t, {"op": "duplicate_column", "column": "b", "new_name": up}, [low, "b", up])
        d2 = tmp_path / f"e{sub}"
        d2.mkdir()
        t2 = direct_table(d2, [up, "b"], [["1", "2"], ["3", "4"]])
        assert_named_refusal(t2, {"op": "rename_column", "column": "b", "new_name": low}, [up, low])


def test_unicode_case_variants_are_not_refused(tmp_path):
    # Killer for M13: the store folds ASCII only, so E-acute and e-acute are different names and the
    # engine's result must be built, not refused.
    t = direct_table(tmp_path, ["é", "b"], [["1", "2"], ["3", "4"]])
    assert_same(t, {"op": "rename_column", "column": "b", "new_name": "É"}, ["é", "É"],
                [["1", "2"], ["3", "4"]])
    assert_same(t, {"op": "duplicate_column", "column": "b", "new_name": "É"}, ["é", "b", "É"],
                [["1", "2", "2"], ["3", "4", "4"]])


def test_blank_header_in_the_stored_table_is_never_planned(tmp_path):
    # Killer for M21 (empty or space-only output header). Import never produces a blank header (it names
    # it "Column N"), but a table made directly can hold one. The engine rejects such a table, so the
    # store must not build a derived table from it either: the plan must refuse (it gives no engine text).
    t = direct_table(tmp_path, [" ", "b"], [["1", "2"]])
    r = run_step(t, {"op": "keep_top_rows", "count": 1})
    assert r["engine"] == ("err", "The import candidate must have non-empty column names."), r["engine"]
    assert r["plan"][0] == "refusal", f"plan answered {r['plan'][0]} for a blank header; stored: {r.get('stored')}"


# ---------------------------------------------------------------------------------------------
# SQL shape
# ---------------------------------------------------------------------------------------------

def _random_valid_step(rnd, op: str, headers: list[str]) -> dict[str, Any]:
    if op == "rename_column":
        return {"op": op, "column": rnd.choice(headers), "new_name": f"renamed_{rnd.randint(1, 10**6)}"}
    if op == "remove_column":
        return {"op": op, "column": rnd.choice(headers)}
    if op == "duplicate_column":
        return {"op": op, "column": rnd.choice(headers), "new_name": f"dup_{rnd.randint(1, 10**6)}"}
    if op in ("keep_columns", "reorder_columns"):
        return {"op": op, "columns": rnd.sample(headers, rnd.randint(1, len(headers)))}
    return {"op": op, "count": rnd.randint(0, 1000)}


def test_every_generated_order_by_ends_with_the_rn_tie_break():
    import random

    rnd = random.Random(7)
    headers = ["id", "name", "category", "notes", "amount", "code"]
    ops = ["rename_column", "remove_column", "duplicate_column", "keep_columns", "reorder_columns",
           "keep_top_rows", "remove_top_rows"]
    seen_ops = set()
    for _ in range(60):
        for op in ops:
            step = _random_valid_step(rnd, op, headers)
            try:
                res = plan_step("t", headers, step)
            except Exception as exc:  # a crash here is a failed rule, reported as an assertion
                raise AssertionError(f"plan_step crashed for {step!r}: {exc!r}")
            assert isinstance(res, PlanSql), f"valid step {step!r} was not planned: {res}"
            seen_ops.add(op)
            clauses = re.findall(r"ORDER BY (.*?)(?:\)|$)", res.select_sql)
            assert clauses, f"{op}: no ORDER BY in {res.select_sql}"
            for clause in clauses:
                assert clause.strip().endswith('"__rn"'), f"{op}: ORDER BY without __rn tie-break: {res.select_sql}"
    assert seen_ops == set(ops)


def test_row_order_follows_rn_not_data_values(tmp_path):
    # The base table's colA is unsorted (5,3,6,1,4,2): the stored order must stay the table order.
    t = csv_table(tmp_path, BASE_CSV)
    assert_same(t, {"op": "keep_columns", "columns": ["colA"]}, ["colA"], [["5"], ["3"], ["6"], ["1"], ["4"], ["2"]])
