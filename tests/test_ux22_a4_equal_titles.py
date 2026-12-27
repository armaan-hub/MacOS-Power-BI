"""UX22.A4 OI-466: a project saved with two visuals of one title on a page opens with the second renamed ("Oval 2")."""
from __future__ import annotations

import json

from test_ux7_drill_through import _build_report, _controller


def _old_project(tmp_path):
    """A file written by hand: the chart "by region" and two shapes both titled "Oval"; the chart filters none of the second."""
    controller = _controller(tmp_path)
    _build_report(controller)
    controller.setActivePage(0)
    controller.add_visual("shape", "Oval", 100, 100, 100, 100)
    controller.add_visual("shape", "Oval x", 300, 100, 100, 100)
    out = tmp_path / "old.npa"
    assert controller._save_to(out)
    document = json.loads(out.read_text(encoding="utf-8"))
    page = document["report"]["pages"][0]
    chart = next(v for v in page["visuals"] if v["title"] == "by region")
    second = next(v for v in page["visuals"] if v["title"] == "Oval x")
    second["title"] = "Oval"
    page["visual_interactions"] = [{"source_visual_id": chart["id"], "target_visual_id": second["id"], "mode": "none"}]
    out.write_text(json.dumps(document), encoding="utf-8")
    return out, second["id"]


def _visuals(controller):
    return {v["id"]: v for v in controller._project["report"]["pages"][0]["visuals"]}


def test_the_second_of_two_equal_titles_is_renamed_and_keeps_its_saved_mode(tmp_path):
    (tmp_path / "a").mkdir()
    out, second = _old_project(tmp_path / "a")
    (tmp_path / "b").mkdir()
    controller = _controller(tmp_path / "b")
    controller._confirm_replace_project = lambda: True  # no modal question offscreen
    assert controller.open_project_path(out), controller.statusMessage
    titles = [v["title"] for v in _visuals(controller).values() if v["type"].startswith("shape")]
    assert titles == ["Oval", "Oval 2"], titles
    assert _visuals(controller)[second]["title"] == "Oval 2"
    assert not controller._dirty
    saved = controller._project["report"]["pages"][0]["visual_interactions"]
    assert [(i["target_visual_id"], i["mode"]) for i in saved] == [(second, "none")], saved

    controller.set_visual_interaction("by region", "Oval 2", "highlight")
    saved = controller._project["report"]["pages"][0]["visual_interactions"]
    assert [(i["target_visual_id"], i["mode"]) for i in saved] == [(second, "highlight")], saved

    first = next(i for i, v in _visuals(controller).items() if v["title"] == "Oval")
    before = dict(_visuals(controller)[first])
    controller.selectVisual("Oval 2")
    controller.set_visual_property("width", 250)
    assert _visuals(controller)[second]["width"] == 250, controller.statusMessage
    assert _visuals(controller)[first] == before
    assert controller.setVisualHidden(second, True)
    assert not _visuals(controller)[first].get("hidden")
    controller.remove_visual(second)
    assert first in _visuals(controller) and second not in _visuals(controller)
