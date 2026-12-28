"""UX27.A3 OI-711 / OI-712: the Fields well of a large table's visual takes what memory takes."""
import pytest

from test_ux19_a3_large import pair, sweep

ROWS = [[f"R{i % 3}", f"C{i % 4}", str(i % 5), "1"] for i in range(1200)]


@pytest.fixture(scope="module")
def both(tmp_path_factory):
    app, mem, big = pair(tmp_path_factory, ["Region", "City", "Amount", "Qty"], ROWS,
                         convert=[("Amount", "whole_number"), ("Qty", "whole_number")])
    assert big._store_tables_loaded()
    return app, mem, big


def test_a_second_field_is_added_to_a_slicer(both):  # OI-711
    app, mem, big = both
    for c in (mem, big):
        sweep.reset(c)
        sweep.add(c, "slicer", [("Fields", "Region")], title="s")
        c.selectVisual("s")
        c.add_field_to_well("Fields", "City")
        assert c._active_page()["visuals"][-1]["fields"]["Fields"] == ["Region", "City"], c.statusMessage
        items = sweep.settle(app, c, lambda x: x.slicerItems("s", ""))
        assert [i["label"] for i in items] == ["R0", "R1", "R2"], c.statusMessage
