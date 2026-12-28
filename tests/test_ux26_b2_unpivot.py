"""UX26.B2 OI-673: Unpivot then Refresh of a column that lost all its values gives the rows the first load would."""
from __future__ import annotations

import pytest

from analytics_studio.file_import import parse_file

from tests.test_ux25_b2_writers import add, app, edit, studio  # noqa: F401
from tests.test_ux25_b3_combine import select


@pytest.mark.parametrize("new,want", [(True, [40]), (False, [40, ""])])  # an older table keeps its saved behaviour
def test_refresh_drops_the_blank_the_first_load_dropped(studio, tmp_path, new, want) -> None:
    controller = studio()
    path = tmp_path / "t.csv"
    path.write_text("Region,Q1,Q2\nNorth,10,\nSouth,5,15\n")
    options = {"power_bi_cells": True, "power_bi_dates": True, "power_bi_typed": True} if new else {}
    assert controller._commit_import(path, parse_file(path, options, import_rules=2 if new else 1))
    edit(controller, lambda dialog: (select(dialog, "t"), add(dialog, {
        "op": "unpivot_columns", "columns": ["Q1", "Q2"], "attribute_name": "F", "value_name": "A"})))
    source_id = next(iter(controller._loaded_candidates))
    assert [row["A"] for row in controller._loaded_candidates[source_id].rows] == [10, 5, 15]
    path.write_text("Region,Q1,Q2\nCentral,40,\n")
    controller.refresh_all_sources()
    assert [row["A"] for row in controller._loaded_candidates[source_id].rows] == want
