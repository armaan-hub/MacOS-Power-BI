from __future__ import annotations

from tools.pq_plan_diff import run_sweeps
import analytics_studio.store.pq_plan as pq_plan


def test_tool_exits_zero_on_sweep():
    # Sweep at rows 30 seed 1
    code = run_sweeps([30], {30: [1]})
    assert code == 0


def test_tool_exits_nonzero_on_mutant(monkeypatch):
    # Monkeypatch plan_step to introduce a mutant: keep_columns returns listed order instead of source order
    orig_plan_step = pq_plan.plan_step

    def mutant_plan_step(table_name, headers, step):
        res = orig_plan_step(table_name, headers, step)
        if isinstance(res, pq_plan.PlanSql) and step.get("op") == "keep_columns":
            # Break source order: return listed order
            cols = step["columns"]
            select_items = [f'"{c}"' for c in cols]
            broken_sql = f'SELECT {", ".join(select_items)}, "__rn" FROM "{table_name}" ORDER BY "__rn"'
            return pq_plan.PlanSql(select_sql=broken_sql, out_headers=list(cols))
        return res

    monkeypatch.setattr(pq_plan, "plan_step", mutant_plan_step)

    # Sweep should fail (non-zero)
    code = run_sweeps([30], {30: [1]})
    assert code != 0
