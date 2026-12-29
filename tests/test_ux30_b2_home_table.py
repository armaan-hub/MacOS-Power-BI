"""UX30.B2 OI-759: a home table only says where a measure is listed. Expected values are plain Python over the rows."""
from __future__ import annotations

import pytest

import test_ux11_store_relationship as star
from test_ux11_store_relationship import app  # noqa: F401
from test_ux29_a3_two_tables import amount, credit, make, number, value


@pytest.mark.parametrize("related", [False, True])
@pytest.mark.parametrize("home_is_large", [True, False])
def test_a_small_table_measure_answers_the_same_with_any_home_table(app, tmp_path, related, home_is_large):  # noqa: F811
    controller = make(app, tmp_path, "large", related)
    try:
        large, small = star.ids(controller)
        controller.selectTable(star.table_source(controller, "sales"))
        home = large if home_is_large else small
        assert controller.create_measure("M", "SUM(customers[Credit])", home_table_id=home), controller.statusMessage
        preview: list[str] = []
        controller._preview_measure_expression_async(
            "M", "SUM(customers[Credit])", preview.append, editing_name="M", home_table_id=home)
        assert [number(text) for text in preview] == [credit()]
        star.add(controller, "card", "M", [("Fields", "sales", "__dax_measure__:M")])
        assert number(value(app, controller, "M")) == credit()
        assert controller.update_measure("M", "M", "SUM(customers[Credit]) * 2"), controller.statusMessage
        assert number(value(app, controller, "M")) == credit() * 2
        assert controller.create_measure("Both", "[M] + SUM(sales[Amount])", home_table_id=large), controller.statusMessage
        star.add(controller, "card", "Both", [("Fields", "sales", "__dax_measure__:Both")])
        assert number(value(app, controller, "Both")) == credit() * 2 + amount()
        assert controller._save_to(tmp_path / "p.npa"), controller.statusMessage
    finally:
        controller._close_project_store()
    again = star.StudioController()
    again._effective_app_data_dir = lambda: str(tmp_path)
    try:
        assert again.open_project_path(tmp_path / "p.npa"), again.statusMessage
        assert number(value(app, again, "M")) == credit() * 2
        assert number(value(app, again, "Both")) == credit() * 2 + amount()
    finally:
        again._close_project_store()
