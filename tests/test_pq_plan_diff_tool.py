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
