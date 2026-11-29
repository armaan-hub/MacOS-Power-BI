"""E1a-4 fix 1: the store row limit is read from the default the real import path uses (``run_large_import``)."""

from __future__ import annotations

import inspect
from pathlib import Path

import pytest

from analytics_studio.file_import import FileImportError
from analytics_studio.store import import_csv_to_store, pq_plan
from analytics_studio.store.session import ProjectStore
from analytics_studio.store.large_import import run_large_import


def _default() -> int:
    return inspect.signature(run_large_import).parameters["max_rows"].default


def test_the_module_constant_itself_equals_the_default_of_the_real_import_path() -> None:
    assert pq_plan.STORE_MAX_ROWS == _default()
    assert pq_plan.STORE_MAX_ROWS == pq_plan._store_row_limit()
    assert pq_plan.STORE_MAX_ROWS == 1_000_000


def test_the_importer_and_the_real_import_path_agree_on_the_limit() -> None:
    assert inspect.signature(import_csv_to_store).parameters["max_rows"].default == _default()


def test_the_effective_limit_follows_a_patched_source_default(monkeypatch: pytest.MonkeyPatch) -> None:
    patched = dict(run_large_import.__kwdefaults__, max_rows=2_345_678)
    monkeypatch.setattr(run_large_import, "__kwdefaults__", patched)
    assert pq_plan._store_row_limit() == 2_345_678, "the limit is read from the import path, not copied"


def test_patching_the_csv_importer_default_alone_does_not_move_the_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    patched = dict(import_csv_to_store.__kwdefaults__, max_rows=7)
    monkeypatch.setattr(import_csv_to_store, "__kwdefaults__", patched)
    assert pq_plan._store_row_limit() == _default() == 1_000_000


@pytest.mark.parametrize("bad", [None, True, 0, -3, 2.5, "9"])
def test_a_source_default_that_is_not_a_whole_number_raises_a_clear_error(monkeypatch: pytest.MonkeyPatch, bad: object) -> None:
    monkeypatch.setattr(run_large_import, "__kwdefaults__", dict(run_large_import.__kwdefaults__, max_rows=bad))
    with pytest.raises(RuntimeError, match="run_large_import must have a 'max_rows' parameter"):
        pq_plan._store_row_limit()


def test_a_source_without_the_parameter_raises_a_clear_error(monkeypatch: pytest.MonkeyPatch) -> None:
    import analytics_studio.store.large_import as module

    def renamed(store, path, kind, options=None, *, source_id, row_limit: int = 5):  # no 'max_rows'
        return None

    monkeypatch.setattr(module, "run_large_import", renamed)
    with pytest.raises(RuntimeError, match="cannot find the large-data row limit"):
        pq_plan._store_row_limit()


def test_a_positional_default_is_read_too(monkeypatch: pytest.MonkeyPatch) -> None:
    import analytics_studio.store.large_import as module

    def positional(store, path, kind, options=None, source_id="x", max_rows=123):
        return None

    monkeypatch.setattr(module, "run_large_import", positional)
    assert pq_plan._store_row_limit() == 123


def test_a_real_over_limit_import_and_the_plan_refusal_use_the_same_number(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    limit = 5
    monkeypatch.setattr(run_large_import, "__kwdefaults__", dict(run_large_import.__kwdefaults__, max_rows=limit))
    monkeypatch.setattr(pq_plan, "STORE_MAX_ROWS", pq_plan._store_row_limit())
    assert pq_plan.STORE_MAX_ROWS == limit

    path = tmp_path / "rows.csv"
    path.write_text("a\n" + "".join(f"{i}\n" for i in range(limit + 1)), encoding="utf-8")
    ps = ProjectStore.open_unsaved(str(tmp_path / "appdata"))
    try:
        with ps.job():
            with pytest.raises(FileImportError) as excinfo:
                run_large_import(ps.store, path, "csv", None, source_id="s1")
            assert f"{limit:,}-row import limit" in str(excinfo.value)
            exact = tmp_path / "exact.csv"
            exact.write_text("a\n" + "".join(f"{i}\n" for i in range(limit)), encoding="utf-8")
            assert run_large_import(ps.store, exact, "csv", None, source_id="s2").row_count == limit
    finally:
        ps.close()

    refused = pq_plan.plan_step("t", ["a"], {"op": "keep_top_rows", "count": limit + 1},
                                max_count=pq_plan.STORE_MAX_ROWS, row_count=limit)
    assert isinstance(refused, pq_plan.PlanRefusal)
    assert f"from 0 to {limit:,}" in refused.reason
    assert isinstance(pq_plan.plan_step("t", ["a"], {"op": "keep_top_rows", "count": limit},
                                        max_count=pq_plan.STORE_MAX_ROWS, row_count=limit), pq_plan.PlanSql)



def test_the_module_constant_is_computed_at_import_from_the_source_default(monkeypatch: pytest.MonkeyPatch) -> None:
    """A fresh import of the module under another name, with the source default patched, shows the constant follows it
    (a literal in the module would still read 1,000,000). The real module in sys.modules is not touched."""
    import importlib.util
    import sys

    monkeypatch.setattr(run_large_import, "__kwdefaults__", dict(run_large_import.__kwdefaults__, max_rows=4_321_000))
    name = "pq_plan_fresh_import_probe"
    spec = importlib.util.spec_from_file_location(name, pq_plan.__file__)
    assert spec is not None and spec.loader is not None
    fresh = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, name, fresh)
    spec.loader.exec_module(fresh)
    assert fresh.STORE_MAX_ROWS == 4_321_000, "the module constant must be read from the source default at import"
    assert pq_plan.STORE_MAX_ROWS == 1_000_000, "the real module was not changed by the probe"
