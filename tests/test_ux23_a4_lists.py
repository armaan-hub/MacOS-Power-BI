"""UX23.A4 OI-454: the two queries of one filter value list share one time budget."""
from __future__ import annotations

import time

from test_ux19_a3_large import pair, sweep

ROWS = [[f"R{i % 3}", str(i), "1", "1"] for i in range(30)]


def test_the_second_query_gets_what_the_first_left(tmp_path_factory, monkeypatch):
    app, _, c = pair(tmp_path_factory, ["Region", "N", "Amount", "Qty"], ROWS)
    route = c._dax_route()
    table = c._active_model_table_id()
    clock = [100.0]
    seen = {}

    def first(*args, **kwargs):
        clock[0] += 1.5  # the first query uses most of the budget
        return None

    real = route.route_distinct_values

    def second(*args, **kwargs):
        seen["left"] = kwargs["deadline"] - clock[0]
        return real(*args, **{**kwargs, "deadline": time.monotonic() + 30})

    c.__dict__.pop("_store_list_cache", None)
    with monkeypatch.context() as patch:
        patch.setattr(time, "monotonic", lambda: clock[0])
        patch.setattr(route, "route_first_values", first)
        patch.setattr(route, "route_distinct_values", second)
        c._store_filter_values(table, "Region", "", 1000)
    assert abs(seen["left"] - (route.GUI_LIST_BUDGET_S - 1.5)) < 1e-6


def test_a_used_up_budget_says_so_and_gives_no_short_list(tmp_path_factory, monkeypatch):
    app, _, c = pair(tmp_path_factory, ["Region", "N", "Amount", "Qty"], ROWS)
    route = c._dax_route()
    table = c._active_model_table_id()
    monkeypatch.setattr(route, "GUI_LIST_BUDGET_S", -1.0)
    monkeypatch.setattr(route, "route_first_values", lambda *a, **k: None)
    c.__dict__.pop("_store_list_cache", None)
    c._reset_silent_refusal_notice()
    assert c._store_filter_values(table, "Region", "", 1000) == []
    assert c.statusMessage
    print("SENTENCE", c.statusMessage)
