"""Slice E2b-1: convert_type to text in the store plan and in the proof tool (tools/pq_plan_diff.py).

The in-memory engine is the reference everywhere: its rows (compared as text, with the engine's own cell_to_text) or its own
error. The plan never changes a cell: a convert to text only changes the model type, so the SQL is a plain row select.
Mutants are injected through monkeypatch inside the test, never by editing the source.
"""

from __future__ import annotations

import copy
import dataclasses
import re
from typing import Any

import pytest

from analytics_studio import transformations
from analytics_studio.file_import import ImportCandidate
from analytics_studio.store import DuckStore, pq_plan
from analytics_studio.transformations import apply_transformations
from tools import pq_plan_diff
from tools.pq_plan_diff import check_step, run_sweeps

HEADERS = ["id", "v", "w"]
# date, datetime, whole_number, decimal_number and boolean are planned from column facts (slice E2b-2a).
OTHER_TYPES = ["number", "time", "any"]
TRICKY = [" false ", "+5", "007", "", "  ", "1e3", "2026-01-05", "2026-01-05T10:00:00Z", "TRUE", "0.50", "-0", "x y", "é"]


def convert(column: Any = "v", type_name: Any = "text") -> dict[str, Any]:
    return {"op": "convert_type", "column": column, "type": type_name}


def engine_error(headers: list[str], step: dict[str, Any]) -> str | None:
    candidate = ImportCandidate("csv", list(headers), [], {}, [])
    try:
        apply_transformations(candidate, [copy.deepcopy(step)])
    except Exception as exc:
        return str(exc)
    return None


def _store(tmp_path, cells):
    tmp_path.mkdir(parents=True, exist_ok=True)
    store = DuckStore(str(tmp_path / "s.db"))
    store.create_table("t", [("id", "text"), ("v", "text"), ("w", "text")])
    if cells:
        store.append_rows("t", [[f"r{i}", c, c.strip()] for i, c in enumerate(cells)])
    return store, [{"id": f"r{i}", "v": c, "w": c.strip()} for i, c in enumerate(cells)]


# ---------------------------------------------------------------------------------------------
# the plan
# ---------------------------------------------------------------------------------------------

def test_a_convert_to_text_is_a_plain_row_select_in_the_same_column_order():
    res = pq_plan.plan_step("t", HEADERS, convert("v"))
    assert isinstance(res, pq_plan.PlanSql)
    assert res.out_headers == HEADERS
    assert res.select_sql == 'SELECT "id", "v", "w", "__rn" FROM "t" ORDER BY "__rn"'


@pytest.mark.parametrize("type_name", OTHER_TYPES)
def test_every_other_type_is_a_named_refusal_with_one_sentence_and_no_engine_text(type_name):
    res = pq_plan.plan_step("t", HEADERS, convert("v", type_name))
    assert isinstance(res, pq_plan.PlanRefusal) and not isinstance(res, pq_plan.PlanNeedsFacts)
    target = transformations.canonical_column_type(type_name)
    assert res.reason == pq_plan.convert_type_refusal_text(target)
    assert res.reason == f"Convert to {pq_plan.convert_type_label(target)} is not available for store tables yet."
    assert res.expected_error is None
    assert engine_error(HEADERS, convert("v", type_name)) is None, "the engine succeeds, so a named refusal is allowed"


@pytest.mark.parametrize("step", [
    convert("nope"), convert(""), convert("   "), convert(" v"), convert("v", "Text"), convert("v", "TEXT"),
    convert("v", " text"), convert("v", "string"), convert("v", ""), convert(5), convert("v", 5), convert("v", None),
    {"op": "convert_type", "column": "v"}, {"op": "convert_type", "type": "text"},
    {"op": "convert_type", "column": "v", "type": "text", "extra": 1}, {"op": "convert_type"},
])
def test_a_step_the_engine_refuses_gives_the_engines_own_text(step):
    expected = engine_error(HEADERS, step)
    assert expected is not None
    res = pq_plan.plan_step("t", HEADERS, step)
    assert isinstance(res, pq_plan.PlanRefusal)
    assert res.expected_error == expected == res.reason


def test_the_engines_step_validation_comes_before_the_column_and_header_checks():
    # an unknown type on a missing column: the engine's type text, not "does not exist"
    step = convert("nope", "string")
    assert engine_error(HEADERS, step) == "Transformation step 1 has an unsupported column type."
    assert pq_plan.plan_step("t", HEADERS, step).reason == "Transformation step 1 has an unsupported column type."


def test_a_missing_column_is_the_engines_text_even_for_a_type_the_store_refuses():
    for type_name in ("text", "date"):
        res = pq_plan.plan_step("t", HEADERS, convert("nope", type_name))
        assert res.expected_error == "Column 'nope' does not exist." == res.reason


def test_a_header_the_store_cannot_hold_is_refused_by_name_before_the_type_decision():
    headers = ["__x", "v"]
    for type_name in ("text", "date"):
        res = pq_plan.plan_step("t", headers, convert("v", type_name))
        assert isinstance(res, pq_plan.PlanRefusal) and res.expected_error is None
        assert "__x" in res.reason and "Convert to" not in res.reason


def test_more_than_512_columns_keeps_the_engines_limit_text():
    headers = [f"c{i}" for i in range(513)]
    step = convert("c0")
    expected = engine_error(headers, step)
    assert expected == "The table exceeds the 512-column import limit."
    assert pq_plan.plan_step("t", headers, step).expected_error == expected


def test_convert_type_is_planned_by_the_plan_and_known_to_the_project_list():
    assert "convert_type" in pq_plan._SUPPORTED_OPS and "convert_type" not in pq_plan._PLAN_ONLY_OPS


# ---------------------------------------------------------------------------------------------
# the store against the engine
# ---------------------------------------------------------------------------------------------

def test_the_cell_text_never_changes_and_matches_the_engine_cell_for_cell(tmp_path):
    store, rows = _store(tmp_path, TRICKY)
    status, detail, derived = check_step(HEADERS, rows, store, "t", convert("v"), "out", keep=True)
    assert (status, detail) == ("same", "match")
    out = [r[0] for r in store.execute('SELECT "v" FROM "out" ORDER BY "__rn"')]
    assert out == TRICKY
    assert [r["v"] for r in derived[1]] == TRICKY


@pytest.mark.parametrize("type_name", OTHER_TYPES)
def test_the_tool_believes_a_refusal_only_because_the_engine_call_succeeds(tmp_path, type_name):
    store, rows = _store(tmp_path, TRICKY)
    status, detail, _ = check_step(HEADERS, rows, store, "t", convert("v", type_name), "out")
    assert status == "refused"
    assert detail == pq_plan.convert_type_refusal_text(transformations.canonical_column_type(type_name))


def test_an_empty_table_converts_and_keeps_its_headers(tmp_path):
    store, rows = _store(tmp_path, [])
    assert check_step(HEADERS, rows, store, "t", convert("w"), "out")[0] == "same"


# ---------------------------------------------------------------------------------------------
# the proof tool
# ---------------------------------------------------------------------------------------------

def sweep(**kwargs) -> int:
    return run_sweeps([30], {30: [1]}, iters=8, ops=["convert_type"], **kwargs)


def test_the_tool_exits_zero_on_the_convert_sweep_and_meets_every_floor(capsys):
    assert sweep() == 0
    out = capsys.readouterr().out
    assert not re.search(r"^FAILED", out, re.M), out[-1500:]
    same = int(re.search(r"convert_type to text: same (\d+)", out).group(1))
    assert same >= 3
    for type_name in pq_plan_diff.CONVERT_OTHER_TYPES:
        assert f"'{type_name}': " in out, f"no named refusal for {type_name}"
    for kind in pq_plan_diff.CONVERT_LATER_KINDS:
        match = re.search(rf"^  {re.escape(kind)}\s+same=(\d+) rule=(\d+)", out, re.M)
        assert match and int(match.group(1)) + int(match.group(2)) >= 3, f"too few chains for {kind}:\n{out[-2500:]}"
    assert "512-column table convert_type: same" in out and "513-column table convert_type: engine-error-same" in out


def test_the_default_sweep_runs_the_convert_section_and_the_value_ops_option_does_not(capsys):
    assert run_sweeps([30], {30: [1]}, iters=8, min_floor=0) == 0
    assert "convert_type to text: same" in capsys.readouterr().out
    assert run_sweeps([30], {30: [1]}, iters=8, min_floor=0, ops=pq_plan_diff.VALUE_OPS) == 0
    assert "convert_type to text: same" not in capsys.readouterr().out


def _wrap(monkeypatch, rewrite):
    real = pq_plan.plan_step

    def wrapped(table_name, headers, step, **kwargs):
        return rewrite(real(table_name, headers, step, **kwargs), table_name, headers, step)

    monkeypatch.setattr(pq_plan, "plan_step", wrapped)


def _is_convert(step) -> bool:
    return isinstance(step, dict) and step.get("op") == "convert_type"


def failed_lines(capsys) -> str:
    out = capsys.readouterr().out
    assert re.search(r"^FAILED", out, re.M), f"the tool reported no failure:\n{out[-800:]}"
    return out


def test_the_tool_catches_a_plan_that_trims_the_cells_of_a_convert(monkeypatch, capsys):
    def rewrite(res, table, headers, step):
        if isinstance(res, pq_plan.PlanSql) and _is_convert(step):
            column = pq_plan.quote_identifier(step["column"])
            items = ", ".join(f"trim({column}) AS {column}" if h == step["column"] else pq_plan.quote_identifier(h)
                              for h in headers)
            return dataclasses.replace(res, select_sql=f'SELECT {items}, "__rn" FROM "{table}" ORDER BY "__rn"')
        return res

    _wrap(monkeypatch, rewrite)
    assert sweep(min_floor=0) != 0
    assert "convert_type" in failed_lines(capsys)


def test_the_tool_catches_a_plan_that_accepts_another_type_than_text(monkeypatch, capsys):
    def rewrite(res, table, headers, step):
        if _is_convert(step) and step.get("type") == "date" and isinstance(res, pq_plan.PlanRefusal):
            items = ", ".join(pq_plan.quote_identifier(h) for h in headers)
            return pq_plan.PlanSql(f'SELECT {items}, "__rn" FROM "{table}" ORDER BY "__rn"', list(headers))
        return res

    _wrap(monkeypatch, rewrite)
    assert sweep(min_floor=0) != 0
    assert "convert_type" in failed_lines(capsys)


def test_the_tool_catches_a_refusal_with_another_sentence(monkeypatch, capsys):
    def rewrite(res, table, headers, step):
        if _is_convert(step) and isinstance(res, pq_plan.PlanRefusal) and res.expected_error is None \
                and "Convert to" in res.reason:
            return pq_plan.PlanRefusal("Not now.")
        return res

    _wrap(monkeypatch, rewrite)
    assert sweep(min_floor=0) != 0
    assert "unexpected reason" in failed_lines(capsys)


def test_the_tool_catches_an_engine_text_that_is_not_the_engines(monkeypatch, capsys):
    def rewrite(res, table, headers, step):
        if _is_convert(step) and isinstance(res, pq_plan.PlanRefusal) and res.expected_error is not None:
            return dataclasses.replace(res, expected_error=res.expected_error + " ", reason=res.reason + " ")
        return res

    _wrap(monkeypatch, rewrite)
    assert sweep(min_floor=0) != 0
    assert "convert_type" in failed_lines(capsys)


def test_the_floors_fail_when_every_convert_is_refused_by_name(monkeypatch, capsys):
    def rewrite(res, table, headers, step):
        if _is_convert(step) and isinstance(res, pq_plan.PlanSql):
            return pq_plan.PlanRefusal(pq_plan.convert_type_refusal_text("text"))
        return res

    _wrap(monkeypatch, rewrite)
    assert sweep() != 0
    failed_lines(capsys)
