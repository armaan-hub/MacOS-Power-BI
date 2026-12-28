"""UX28.A2: small multiples in the real app (offscreen), light and dark."""
import pytest

from test_ux19_b3_charts import BASIC, _labels_on, _nodes, _visual, app  # noqa: F401  (app is the fixture)


def _boxes(nodes, prefix):
    return [n["geometry"] for n in nodes if (n.get("objectName") or "").startswith(prefix) and n.get("visible", True)]


def _overlaps(boxes):
    return [(a, b) for i, a in enumerate(boxes) for b in boxes[i + 1:]
            if a[0] < b[0] + b[2] and b[0] < a[0] + a[2] and a[1] < b[1] + b[3] and b[1] < a[1] + a[3]]


@pytest.mark.parametrize("type_id", ["stackedBar", "bar100", "bar"])
def test_panel_numbers_are_not_drawn_over_each_other(app, type_id: str) -> None:  # noqa: F811
    """OI-438: 7 categories in a low panel: the numbers that would collide are left out, the key names all 7."""
    session, out = app
    _visual(session, type_id, *BASIC, ("Region", "Small_multiples"))
    session.driver.shot(out / f"oi438_{type_id}.png")
    marks = _boxes(_nodes(session), "smallMultipleMark_")
    assert marks and not _overlaps(marks), _overlaps(marks)[:3]


@pytest.mark.parametrize("type_id", ["bar", "stackedBar", "bar100"])
def test_low_panel_value_labels_are_thinned(app, type_id: str) -> None:  # noqa: F811
    """OI-280: 7 bars about 5 px apart cannot each carry a 10 px label; some stay (at most every other one: 4 of 7)."""
    session, out = app
    _visual(session, type_id, *BASIC, ("Region", "Small_multiples"))
    _labels_on(session)
    session.driver.shot(out / f"oi280_{type_id}.png")
    drawn = [r.get("value_labels") or [] for r in (n["chart_readout"] for n in _nodes(session) if n.get("chart_readout"))]
    drawn = [labels for labels in drawn if labels]
    assert len(drawn) == 3 and all(1 <= len(labels) <= 4 for labels in drawn), drawn
