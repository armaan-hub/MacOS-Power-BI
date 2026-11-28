from __future__ import annotations

from tools.pq_plan_diff import run_sweeps
import analytics_studio.store.pq_plan as pq_plan

ITERS = 60  # per op per table size; enough for every op to reach the floor of 3 'same' at rows 30


def test_tool_exits_zero_on_sweep():
    # Sweep at rows 30 seed 1
    code = run_sweeps([30], {30: [1]}, iters=ITERS)
    assert code == 0


def test_tool_exits_nonzero_on_all_refused_plan(monkeypatch):
    # Probe hole.py: a plan that refuses everything by name must exit non-zero
    def refuse_all(table_name, headers, step):
        return pq_plan.PlanRefusal("refuse all")

    monkeypatch.setattr(pq_plan, "plan_step", refuse_all)
    code = run_sweeps([30], {30: [1]}, iters=ITERS)
    assert code != 0


def test_tool_exits_nonzero_on_mutant_1_keep_columns_order(monkeypatch):
    # Monkeypatch plan_step: keep_columns returns listed order instead of source order
    orig_plan_step = pq_plan.plan_step

    def mutant_plan_step(table_name, headers, step):
        res = orig_plan_step(table_name, headers, step)
        if isinstance(res, pq_plan.PlanSql) and step.get("op") == "keep_columns":
            cols = step["columns"]
            select_items = [f'"{c}"' for c in cols]
            broken_sql = f'SELECT {", ".join(select_items)}, "__rn" FROM "{table_name}" ORDER BY "__rn"'
            return pq_plan.PlanSql(select_sql=broken_sql, out_headers=list(cols))
        return res

    monkeypatch.setattr(pq_plan, "plan_step", mutant_plan_step)
    code = run_sweeps([30], {30: [1]}, iters=ITERS)
    assert code != 0


def test_tool_exits_nonzero_on_mutant_2_remove_top_off_by_one(monkeypatch):
    # Monkeypatch plan_step: remove_top_rows produces non-dense rn (k+1 instead of k)
    orig_plan_step = pq_plan.plan_step

    def mutant_plan_step(table_name, headers, step):
        res = orig_plan_step(table_name, headers, step)
        if isinstance(res, pq_plan.PlanSql) and step.get("op") == "remove_top_rows":
            k = step["count"]
            cols_clause = ", ".join(f'"{h}"' for h in headers)
            q_src = f'"{table_name}"'
            broken_sql = (
                f'SELECT {cols_clause}, "__rn" - {k} AS "__rn" FROM {q_src} '
                f'WHERE "__rn" > {k} ORDER BY "__rn"'
            )
            return pq_plan.PlanSql(select_sql=broken_sql, out_headers=list(headers))
        return res

    monkeypatch.setattr(pq_plan, "plan_step", mutant_plan_step)
    code = run_sweeps([30], {30: [1]}, iters=ITERS)
    assert code != 0


def test_tool_exits_nonzero_on_mutant_3_rename_broken_sql(monkeypatch):
    # Monkeypatch plan_step: rename_column generates invalid SQL (undoubled quote)
    orig_plan_step = pq_plan.plan_step

    def mutant_plan_step(table_name, headers, step):
        res = orig_plan_step(table_name, headers, step)
        if isinstance(res, pq_plan.PlanSql) and step.get("op") == "rename_column":
            broken_sql = res.select_sql.replace(' AS "', ' AS "', 1) + " SYNTAX ERROR"
            return pq_plan.PlanSql(select_sql=broken_sql, out_headers=res.out_headers)
        return res

    monkeypatch.setattr(pq_plan, "plan_step", mutant_plan_step)
    code = run_sweeps([30], {30: [1]}, iters=ITERS)
    assert code != 0


def test_tool_exits_nonzero_when_engine_error_text_is_dropped(monkeypatch):
    # A named refusal (no engine text) where the engine raised is a `differs`: the plan must carry the text.
    orig_plan_step = pq_plan.plan_step

    def drop_text(table_name, headers, step):
        res = orig_plan_step(table_name, headers, step)
        if isinstance(res, pq_plan.PlanRefusal) and res.expected_error is not None:
            return pq_plan.PlanRefusal(res.reason)
        return res

    monkeypatch.setattr(pq_plan, "plan_step", drop_text)
    assert run_sweeps([30], {30: [1]}, iters=ITERS) != 0


def test_tool_exits_nonzero_when_engine_error_text_is_wrong(monkeypatch):
    orig_plan_step = pq_plan.plan_step

    def wrong_text(table_name, headers, step):
        res = orig_plan_step(table_name, headers, step)
        if isinstance(res, pq_plan.PlanRefusal) and res.expected_error is not None:
            return pq_plan.PlanRefusal(res.reason, expected_error=res.expected_error + " ")
        return res

    monkeypatch.setattr(pq_plan, "plan_step", wrong_text)
    assert run_sweeps([30], {30: [1]}, iters=ITERS) != 0


def test_tool_exits_nonzero_when_one_op_never_reaches_the_floor(monkeypatch):
    # The plan refuses every rename by name where the engine succeeds (allowed per variant), so the run
    # has no 'same' for that op and must still fail on the floor.
    orig_plan_step = pq_plan.plan_step

    def refuse_renames(table_name, headers, step):
        if isinstance(step, dict) and step.get("op") == "rename_column":
            res = orig_plan_step(table_name, headers, step)
            if isinstance(res, pq_plan.PlanSql):
                return pq_plan.PlanRefusal("refused by name")
            return res
        return orig_plan_step(table_name, headers, step)

    monkeypatch.setattr(pq_plan, "plan_step", refuse_renames)
    assert run_sweeps([30], {30: [1]}, iters=ITERS) != 0


# ---------------------------------------------------------------------------------------------
# One direct test per detection path of the tool. A fake plan feeds check_step (or the sweep) a wrong
# answer; the tool must report it. Each test also has a control with the real plan.
# ---------------------------------------------------------------------------------------------

import random  # noqa: E402

from analytics_studio.file_import import ImportCandidate  # noqa: E402
from analytics_studio.store import DuckStore  # noqa: E402
from tools import pq_plan_diff as tool  # noqa: E402

SMALL_ITERS = 20


def _small_store(tmp_path):
    tmp_path.mkdir(parents=True, exist_ok=True)
    store = DuckStore(str(tmp_path / "s.db"))
    store.create_table("t", [("a", "text"), ("b", "text")])
    store.append_rows("t", [["1", "x"], ["2", "y"], ["3", "z"]])
    rows = [{"a": "1", "b": "x"}, {"a": "2", "b": "y"}, {"a": "3", "b": "z"}]
    return store, ["a", "b"], rows


def _check(tmp_path, monkeypatch, step, fake_plan):
    store, headers, rows = _small_store(tmp_path)
    if fake_plan is not None:
        monkeypatch.setattr(pq_plan, "plan_step", lambda table, hdrs, st: fake_plan)
    status, detail, _ = tool.check_step(headers, rows, store, "t", step, "out")
    return status, detail, store


MISSING = {"op": "remove_column", "column": "zz"}
MISSING_TEXT = "Column 'zz' does not exist."
KEEP3 = {"op": "keep_top_rows", "count": 3}
SELECT_ALL = 'SELECT "a", "b", "__rn" FROM "t" ORDER BY "__rn"'


def test_check_step_control_real_plan_is_same_and_engine_error_same(tmp_path):
    store, headers, rows = _small_store(tmp_path)
    assert tool.check_step(headers, rows, store, "t", KEEP3, "o1")[0] == "same"
    assert tool.check_step(headers, rows, store, "t", MISSING, "o2")[0] == "engine-error-same"


def test_t02_named_refusal_when_the_engine_raised_is_differs(tmp_path, monkeypatch):
    status, detail, _ = _check(tmp_path, monkeypatch, MISSING, pq_plan.PlanRefusal("named only"))
    assert status == "differs", (status, detail)
    assert "named refusal" in detail


def test_t03_engine_text_must_match_exactly(tmp_path, monkeypatch):
    status, detail, _ = _check(tmp_path, monkeypatch, MISSING,
                               pq_plan.PlanRefusal("x", expected_error=MISSING_TEXT + " "))
    assert status == "differs", (status, detail)
    assert "text differs" in detail


def test_t04_claiming_an_engine_error_when_the_engine_succeeded_is_differs(tmp_path, monkeypatch):
    status, detail, _ = _check(tmp_path, monkeypatch, KEEP3, pq_plan.PlanRefusal("x", expected_error=MISSING_TEXT))
    assert status == "differs", (status, detail)
    assert "plan claims" in detail
    # control: a named refusal when the engine succeeded is allowed
    monkeypatch.setattr(pq_plan, "plan_step", lambda t, h, st: pq_plan.PlanRefusal("named only"))
    store, headers, rows = _small_store(tmp_path / "again")
    status, detail, _ = tool.check_step(headers, rows, store, "t", KEEP3, "out")
    assert status == "refused", (status, detail)


def test_t05_rn_density_is_checked_by_the_tool(tmp_path, monkeypatch):
    # The writer refuses a non-dense __rn itself, so the writer is replaced by one that only runs the
    # CREATE: the tool's own check is then the only thing between a non-dense table and "same".
    def unchecked(self, name, select_sql, *, expected_headers, cancel_event=None):
        self._conn.execute(f'CREATE TABLE "{name}" AS {select_sql}')

    monkeypatch.setattr(DuckStore, "create_table_as_select", unchecked)
    sql = 'SELECT "a", "b", "__rn" * 2 AS "__rn" FROM "t" WHERE "__rn" < 2 ORDER BY "__rn"'
    status, detail, _ = _check(tmp_path, monkeypatch, {"op": "keep_top_rows", "count": 2},
                               pq_plan.PlanSql(sql, ["a", "b"]))
    assert status == "differs", (status, detail)
    assert "not dense" in detail


def test_t06_cell_values_are_compared(tmp_path, monkeypatch):
    sql = 'SELECT "a", \'WRONG\' AS "b", "__rn" FROM "t" ORDER BY "__rn"'
    status, detail, _ = _check(tmp_path, monkeypatch, KEEP3, pq_plan.PlanSql(sql, ["a", "b"]))
    assert status == "differs", (status, detail)
    assert "row 0 differs" in detail


def test_t07_headers_are_compared(tmp_path, monkeypatch):
    sql = 'SELECT "a", "b" AS "zzz", "__rn" FROM "t" ORDER BY "__rn"'
    status, detail, _ = _check(tmp_path, monkeypatch, KEEP3, pq_plan.PlanSql(sql, ["a", "zzz"]))
    assert status == "differs", (status, detail)
    assert "headers differ" in detail


def test_t13_row_count_is_compared(tmp_path, monkeypatch):
    sql = 'SELECT "a", "b", "__rn" FROM "t" WHERE "__rn" < 2 ORDER BY "__rn"'
    status, detail, _ = _check(tmp_path, monkeypatch, KEEP3, pq_plan.PlanSql(sql, ["a", "b"]))
    assert status == "differs", (status, detail)
    assert "row count differs" in detail


def test_derived_table_is_kept_only_when_asked(tmp_path):
    store, headers, rows = _small_store(tmp_path)
    status, _, derived = tool.check_step(headers, rows, store, "t", KEEP3, "kept", keep=True)
    assert status == "same" and derived is not None and store.has_table("kept")
    status, _, derived = tool.check_step(headers, rows, store, "t", KEEP3, "dropped")
    assert status == "same" and derived is None and not store.has_table("dropped")


def _wrap(monkeypatch, decide):
    """Replace plan_step by decide(orig, table, headers, step); decide returns a plan or None for 'use the real one'."""
    orig = pq_plan.plan_step

    def wrapper(table, headers, step):
        res = decide(orig, table, headers, step)
        return orig(table, headers, step) if res is None else res

    monkeypatch.setattr(pq_plan, "plan_step", wrapper)


def _is_int_count(step, value=None):
    return (isinstance(step, dict) and step.get("op") in ("keep_top_rows", "remove_top_rows")
            and type(step.get("count")) is int and (value is None or step["count"] == value))


def test_t08_chain_floor(monkeypatch, capsys):
    # Chains never reach `same` (every derived-table plan is a named refusal; the engine succeeded, so
    # each refusal is allowed). The single ops are fine, so only the chain floor can fail the run.
    def decide(orig, table, headers, step):
        if table.startswith("tgt_"):
            res = orig(table, headers, step)
            if isinstance(res, pq_plan.PlanSql):
                return pq_plan.PlanRefusal("refused by name")
        return None

    _wrap(monkeypatch, decide)
    code = run_sweeps([30], {30: [1]}, iters=SMALL_ITERS)
    out = capsys.readouterr().out
    assert code != 0, out
    assert "FLOOR: chains" in out and "FLOOR: op" not in out and "FAILED variant" not in out, out


def test_t09_a_wrong_variant_fails_the_run(monkeypatch, capsys):
    def decide(orig, table, headers, step):
        if _is_int_count(step, 1) and step["op"] == "keep_top_rows":
            return orig(table, headers, {"op": "keep_top_rows", "count": 2})
        return None

    _wrap(monkeypatch, decide)
    code = run_sweeps([30], {30: [1]}, iters=SMALL_ITERS)
    out = capsys.readouterr().out
    assert "FAILED variant keep_top_rows" in out, out
    assert code != 0


def test_t10_wide_table_failure_is_reported_by_the_wide_check(tmp_path, monkeypatch, capsys):
    def decide(orig, table, headers, step):
        if table == "wide512" and step.get("op") == "remove_column":
            return orig(table, headers, {"op": "keep_top_rows", "count": 1000})  # keeps the column the engine removes
        return None

    _wrap(monkeypatch, decide)
    tally = tool.Tally()
    tool._wide_tables(DuckStore(str(tmp_path / "w.db")), tally)
    assert tally.failed, "a wrong 512-column result was not reported"
    assert "FAILED 512-column remove_column" in capsys.readouterr().out


def test_t11_wide_table_failure_fails_the_run(monkeypatch, capsys):
    def decide(orig, table, headers, step):
        if table == "wide512" and step.get("op") == "remove_column":
            return orig(table, headers, {"op": "keep_top_rows", "count": 1000})
        return None

    _wrap(monkeypatch, decide)
    code = run_sweeps([30], {30: [1]}, iters=SMALL_ITERS)
    out = capsys.readouterr().out
    assert "FAILED 512-column remove_column" in out, out
    assert code != 0


def test_t12_a_wrong_chain_step_fails_the_run(monkeypatch, capsys):
    def decide(orig, table, headers, step):
        if table.startswith("tgt_") and _is_int_count(step) and step["op"] == "keep_top_rows":
            return orig(table, headers, {"op": "keep_top_rows", "count": step["count"] + 1})
        return None

    _wrap(monkeypatch, decide)
    code = run_sweeps([30], {30: [1]}, iters=SMALL_ITERS)
    out = capsys.readouterr().out
    assert "FAILED chain keep_top_rows" in out, out
    assert code != 0


def test_t14_plan_only_path_compares_the_engine_text(monkeypatch, capsys):
    cand = ImportCandidate("csv", ["a", "b"], [{"a": "1", "b": "2"}], {}, [])
    monkeypatch.setattr(tool, "gen_step", lambda rnd, h, n, op: {"op": "remove_column", "column": "zz"})
    # control: the real plan carries the engine's text on all four steps
    ok = tool.Tally()
    tool._plan_only(cand, "t", random.Random(1), ok)
    assert not ok.failed and ok.plan_only["engine-error-same"] == 4, (ok.failed, dict(ok.plan_only))
    # a plan with a wrong text must be reported
    monkeypatch.setattr(pq_plan, "plan_step",
                        lambda t, h, s: pq_plan.PlanRefusal("x", expected_error="some other text"))
    bad = tool.Tally()
    tool._plan_only(cand, "t", random.Random(1), bad)
    assert bad.failed, "a wrong engine text on the plan-only path was not reported"
    assert "plan-only text differs" in capsys.readouterr().out
