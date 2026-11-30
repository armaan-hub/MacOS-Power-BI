"""Slice F2-3: the proof tool follows the null cells of a convert (blank, spaces-only and null text give a real NULL).

The tool must tell a NULL from an empty string (the convert section compares None apart from ""), and the clean-chain
tables must hold no blank or null cell. Mutants are put in place through monkeypatch inside the tests, never by editing
the source.
"""

from __future__ import annotations

import dataclasses
import re

from analytics_studio.store import DuckStore, pq_plan
from tools import pq_plan_diff
from tools.pq_plan_diff import run_sweeps


def _sweep(**kwargs) -> int:
    return run_sweeps([30], {30: [1]}, iters=40, ops=["convert_type"], **kwargs)


def _store(tmp_path, cells):
    tmp_path.mkdir(parents=True, exist_ok=True)
    store = DuckStore(str(tmp_path / "s.db"))
    store.create_table("t", [("id", "text"), ("v", "text")])
    if cells:
        store.append_rows("t", [[f"r{i}", c] for i, c in enumerate(cells)])
    return store, ["id", "v"], [{"id": f"r{i}", "v": c} for i, c in enumerate(cells)]


def _step(type_name, column="v"):
    return {"op": "convert_type", "column": column, "type": type_name}


def _empty_string_mutant(monkeypatch) -> None:
    """The store writes an empty string where a real NULL belongs (the convert to a rewriting type only)."""
    real = pq_plan.plan_step

    def wrapped(table_name, headers, step, **kwargs):
        res = real(table_name, headers, step, **kwargs)
        if isinstance(step, dict) and step.get("op") == "convert_type" and step.get("type") in pq_plan_diff.CONVERT_NEW_TYPES:
            if isinstance(res, pq_plan.PlanSql):
                return dataclasses.replace(res, select_sql=res.select_sql.replace(" THEN NULL WHEN ", " THEN '' WHEN "))
        return res

    monkeypatch.setattr(pq_plan, "plan_step", wrapped)


def test_null_text_is_null_in_the_store_and_the_engine_for_every_rewriting_type(tmp_path):
    for type_name in pq_plan_diff.CONVERT_NEW_TYPES:
        cells = sorted(pq_plan_diff.CONV_POOLS[type_name]["null"])[:4] + ["", "null"]
        store, headers, rows = _store(tmp_path / type_name, cells)
        status, detail, _ = pq_plan_diff.check_step(headers, rows, store, "t", _step(type_name), "out", none_aware=True)
        assert (status, detail) == ("same", "match"), (type_name, status, detail)


def test_none_aware_compare_tells_a_null_from_an_empty_string(monkeypatch, tmp_path):
    # The default compare reads NULL and "" alike (both are ""); the convert section's compare must not.
    store, headers, rows = _store(tmp_path / "plain", ["", " ", "5"])
    _empty_string_mutant(monkeypatch)
    status, detail, _ = pq_plan_diff.check_step(headers, rows, store, "t", _step("whole_number"), "out")
    assert status == "same", (status, detail)
    status, detail, _ = pq_plan_diff.check_step(headers, rows, store, "t", _step("whole_number"), "out", none_aware=True)
    assert status == "differs" and "NULL flags differ" in detail, (status, detail)


def test_the_sweep_fails_when_null_cells_are_written_as_empty_strings(monkeypatch, capsys):
    _empty_string_mutant(monkeypatch)
    code = _sweep(min_floor=0)
    out = capsys.readouterr().out
    assert code != 0, "the tool exited 0 although the store writes '' for a NULL"
    assert re.search(r"^FAILED convert_type .*NULL flags differ", out, re.M), out[-700:]


def test_the_clean_chain_pools_hold_no_blank_or_null_cell():
    # The clean-chain tables are built from the "safe" pools only: the premise is that none of those cells is blank or
    # null for its type (the chains over NULL cells are a later slice).
    for type_name in pq_plan_diff.CONVERT_NEW_TYPES:
        for cell in pq_plan_diff.CONV_POOLS[type_name]["safe"]:
            assert cell.strip(" ") != "" and pq_plan_diff._tool_convert_class(cell, type_name) == "safe", (type_name, cell)
