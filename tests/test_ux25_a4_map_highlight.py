"""UX25.A4 OI-562: Highlight on the maps of a large table. Expected values are plain Python on the rows below (city d has no
highlighted row)."""
from __future__ import annotations

import json

import pytest

from test_ux19_a3_large import pair, sweep

CITIES = {"a": (10, 20), "b": (11, 21), "c": (12, 22), "d": (13, 23)}
ROWS = [(city, *CITIES[city], "hi" if city != "d" and i % 3 == 0 else "lo", i % 9 + 1)
        for i in range(1200) for city in ["abcd"[i % 4]]]
SIZES = ("memory", "large")


def total(picked: bool):
    out: dict[str, int] = {}
    for city, _lat, _lon, seg, amount in ROWS:
        if not picked or seg == "hi":
            out[city] = out.get(city, 0) + amount
    return out


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    both = pair(tmp_path_factory, ["City", "Lat", "Long", "Seg", "Amount", "Qty"],
                [[c, str(a), str(o), s, str(v), "1"] for c, a, o, s, v in ROWS],
                convert=[("Lat", "whole_number"), ("Long", "whole_number"), ("Amount", "whole_number")])
    assert both[2]._store_tables_loaded()
    shapes = tmp_path_factory.mktemp("shapes") / "cities.geojson"
    shapes.write_text(json.dumps({"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {"name": name}, "geometry": {"type": "Polygon", "coordinates": [
            [[i, 0], [i + 0.9, 0], [i + 0.9, 1], [i, 1], [i, 0]]]}} for i, name in enumerate(CITIES)]}), encoding="utf-8")
    return both, str(shapes)


@pytest.mark.parametrize("vtype", ["map", "filledMap", "shapeMap", "filledMap-measure"])
@pytest.mark.parametrize("size", SIZES)
def test_a_map_draws_the_highlighted_part(built, size, vtype):
    both, shapes = built
    app, c = both[0], both[1 + SIZES.index(size)]
    sweep.reset(c)
    c._active_page()["visual_interactions"] = []
    vtype, _, measured = vtype.partition("-")
    if measured and not any(m.get("name") == "Tot" for m in c._project["model"].get("measures", [])):
        assert c.create_measure("Tot", f"SUM('{c._active_model_table_name()}'[Amount])"), c.statusMessage
    sweep.add(c, "slicer", [("Fields", "Seg")], title="s")
    wells = [("Location", "City"), ("Latitude", "Lat"), ("Longitude", "Long"), ("Size", "Amount")] if vtype == "map" else [
        ("Location", "City"), ("Values", "__dax_measure__:Tot" if measured else "Amount")]
    sweep.add(c, vtype, wells, title="v")
    if vtype != "map":
        visual = c._active_page()["visuals"][-1]
        visual["shape_map_file"], visual["shape_map_key"] = shapes, "name"
        c._report_filter_context_cache.clear()
    c.set_visual_interaction("s", "v", "highlight")
    c.toggle_cross_filter("s", "hi")
    getter = "visualMapData" if vtype == "map" else "visualShapeMapData"
    read = lambda x: (getattr(x, getter)("v", False), getattr(x, getter)("v", True))
    for _ in range(3):  # a large table answers the highlight request after the rows
        base, part = sweep.settle(app, c, read)
    value = "size" if vtype == "map" else "value"
    seen = lambda points: {str(p["label"]): float(p[value]) for p in points
                           if vtype == "map" or p.get("value") not in (None, "", 0)}
    assert seen(base) == total(False), (base, c.statusMessage)
    assert seen(part) == total(True), (part, c.statusMessage)
