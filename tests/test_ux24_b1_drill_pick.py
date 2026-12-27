"""UX24.B1 OI-527: a pick lives only while the chart draws its label. Expected values: plain Python on the rows."""
from __future__ import annotations

import pytest
from PySide6.QtCore import QSettings

from analytics_studio import file_import
from analytics_studio.relationships import RELATIONSHIP_VERSION
from test_ux19_a3_large import pair, sweep
from test_ux22_a1_pick_family import _detail_page, _number

HEADERS = ["Region", "City", "Shop", "Amount", "Qty"]
ROWS = [[f"R{i % 3}", f"C{(i // 3) % 5}", f"S{(i // 15) % 4}", "1", "1"] for i in range(900)]
CLEARED = "The selection was cleared: the chart no longer shows it."
SIZES = ("memory", "large")
CHARTS = ("column", "bar", "line", "pie", "treemap")
# name: (fields of the axis, the drill steps before the pick)
STARTS = {
    "2-level0": (2, ()),
    "2-expanded1": (2, ("drillExpandAll",)),
    "2-next1": (2, ("drillToNextLevel",)),
    "3-level0": (3, ()),
    "3-expanded1": (3, ("drillExpandAll",)),
    "3-next1": (3, ("drillToNextLevel",)),
    "3-expanded2": (3, ("drillExpandAll", "drillExpandAll")),
    "3-next2": (3, ("drillToNextLevel", "drillToNextLevel")),
}
CASES = [
    (start, step)
    for start, (fields, before) in STARTS.items()
    for step in ("drillUp", "drillToNextLevel", "drillExpandAll", "click")
    if (before if step == "drillUp" else len(before) < fields - 1)
]


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    return pair(tmp_path_factory, HEADERS, ROWS)


def _count(label, columns):
    """The rows behind a label naming one member of each of ``columns``."""
    want = label.split(" ")
    return sum(1 for r in ROWS if all(r[HEADERS.index(c)] == w for c, w in zip(columns, want)))


def _columns(label):
    """The columns a label of this data names: the first letter says which."""
    return [{"R": "Region", "C": "City", "S": "Shop"}[part[0]] for part in label.split(" ")]


def _setup(built, size, chart, fields):
    app = built[0]
    c = built[1 + SIZES.index(size)]
    sweep.reset(c)
    axis = "Legend" if chart == "pie" else "X-axis"
    value = "Values" if chart == "treemap" else "Y-axis"
    wells = [(axis, name) for name in HEADERS[:fields]] + [(value, "Amount")]
    sweep.add(c, chart, wells, title="s")
    if chart == "pie":  # the Legend well takes one dropped field; a pie holding several is set as a project holds it
        c._active_page()["visuals"][0]["fields"]["Legend"] = HEADERS[:fields]
        c._refresh_report()
    sweep.add(c, "card", [("Fields", "Amount")], title="total")
    c.selectVisual("")
    return app, c


def _step(c, step, label=None):
    if step == "click":
        c.selectVisual("s")
        c.setDrillMode(True)
        c.selectVisual("")
        c.toggle_cross_filter("s", label)
        return
    c.selectVisual("s")
    getattr(c, step)()
    c.selectVisual("")


def _labels(app, c):
    return [p["label"] for p in sweep.settle(app, c, lambda x: x.visualSeries("s"))]


def _card(app, c):
    return _number(sweep.settle(app, c, lambda x: x.visualCardData("total"))["value"])


def _pick_first(app, c):
    label = sorted(_labels(app, c))[0]
    c.toggle_cross_filter("s", label)
    assert c._cross_filters.get("s") == [label], c.statusMessage
    assert _card(app, c) == _count(label, _columns(label))
    return label


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("chart", CHARTS)
@pytest.mark.parametrize("start,step", CASES, ids=[f"{s}-{t}" for s, t in CASES])
def test_a_drill_step_clears_a_pick_the_chart_no_longer_draws(built, start, step, chart, size):
    fields, before = STARTS[start]
    if chart == "pie" and size == "large":
        pytest.skip("a large pie with several Legend fields refuses a pick (before and after UX24.B1)")
    app, c = _setup(built, size, chart, fields)
    for earlier in before:
        _step(c, earlier)
    label = _pick_first(app, c)
    total = len(ROWS)
    _step(c, step, label)
    after = _labels(app, c)
    assert c._cross_filters.get("s") is None, (label, after)
    assert c.statusMessage == CLEARED
    assert _card(app, c) == total
    drawn = _labels(app, c)
    assert drawn == after and drawn
    if step != "click":  # not filtered by a member: the chart's bars hold every row
        assert sum(p["value"] for p in c.visualSeries("s")) == total
    else:
        c.selectVisual("s")
        c.setDrillMode(False)
        c.selectVisual("")
    if step != "click":
        _pick_first(app, c)  # a new pick works
        assert c.statusMessage != CLEARED


@pytest.mark.parametrize("size", SIZES)
def test_north_ajman_the_row(built, size):
    """The row itself: Expand all, pick a bar, drill up: the card shows every row, then R0 gives 300."""
    app, c = _setup(built, size, "column", 2)
    _step(c, "drillExpandAll")
    assert _pick_first(app, c) == "R0 C0"
    assert _card(app, c) == 60
    _step(c, "drillUp")
    assert (_card(app, c), c.statusMessage) == (900, CLEARED)
    c.toggle_cross_filter("s", "R0")
    assert _card(app, c) == 300


@pytest.mark.parametrize("size", SIZES)
def test_a_pick_the_chart_still_draws_is_kept(built, size):
    """A refused step, the Drill down toggle, a click at the last level and another chart's drill keep the pick."""
    app, c = _setup(built, size, "column", 2)
    sweep.add(c, "column", [("X-axis", "Region"), ("X-axis", "City"), ("Y-axis", "Amount")], title="other")
    c.selectVisual("")
    label = _pick_first(app, c)
    _step(c, "drillUp")  # refused at the first level
    c.selectVisual("s")
    c.setDrillMode(True)
    c.setDrillMode(False)
    c.selectVisual("other")
    c.drillExpandAll()
    c.selectVisual("")
    assert c._cross_filters.get("s") == [label], c.statusMessage
    assert _card(app, c) == 300


@pytest.mark.parametrize("size", SIZES)
def test_a_bookmark_and_a_drill_through_taken_before_the_step_keep_their_numbers(built, size):
    app, c = _setup(built, size, "column", 2)
    detail = _detail_page(c, "City", True)
    _step(c, "drillExpandAll")
    label = _pick_first(app, c)
    bookmark = c.addBookmark()
    assert bookmark, c.statusMessage
    assert c.drillThrough("s", label, detail), c.statusMessage
    assert _card(app, c) == 60
    assert c.drillThroughBack()
    assert _card(app, c) == 60
    _step(c, "drillUp")
    assert _card(app, c) == 900
    _step(c, "drillExpandAll")  # bookmarks hold no drill state: the chart is put back first
    assert c.applyBookmark(bookmark), c.statusMessage
    assert c._cross_filters.get("s") == [label], c.statusMessage
    assert _card(app, c) == 60


@pytest.mark.parametrize("size", SIZES)
def test_a_bookmark_applied_after_the_drill_up_still_gives_its_number(built, size):
    app, c = _setup(built, size, "column", 2)
    _step(c, "drillExpandAll")
    label = _pick_first(app, c)
    bookmark = c.addBookmark()
    _step(c, "drillUp")
    assert c.applyBookmark(bookmark), c.statusMessage
    assert c._cross_filters.get("s") == [label], c.statusMessage
    assert label in _labels(app, c)
    assert _card(app, c) == _count(label, _columns(label)) == 60
    c.toggle_cross_filter("s", label)  # a second click clears it: one pick, not two
    assert _card(app, c) == 900


@pytest.mark.parametrize("size", SIZES)
def test_a_bookmark_taken_before_a_drill_puts_the_first_level_back(built, size):
    app, c = _setup(built, size, "column", 2)
    label = _pick_first(app, c)
    bookmark = c.addBookmark()
    _step(c, "drillExpandAll")
    assert c.applyBookmark(bookmark), c.statusMessage
    assert c._cross_filters.get("s") == [label], c.statusMessage
    assert label in _labels(app, c)
    assert _card(app, c) == _count(label, _columns(label)) == 300


def _as_old(c, bookmark):
    """The bookmark as an app before OI-600 wrote it: no drill state."""
    picks = c._bookmark(bookmark)["cross_filters"]
    for key in [k for k in picks if k.startswith("drill:")]:
        del picks[key]


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("drilled", [False, True], ids=["undrilled", "expanded"])
def test_an_old_bookmark_drops_a_pick_whose_label_is_not_drawn(built, size, drilled):
    app, c = _setup(built, size, "column", 2)
    if drilled:
        _step(c, "drillExpandAll")
    label = _pick_first(app, c)
    bookmark = c.addBookmark()
    _as_old(c, bookmark)
    if drilled:
        _step(c, "drillUp")
    else:
        _step(c, "drillExpandAll")
    assert c.applyBookmark(bookmark), c.statusMessage
    assert c._cross_filters.get("s") is None, (label, _labels(app, c))
    assert c.statusMessage.endswith(CLEARED)
    assert _card(app, c) == 900


@pytest.mark.parametrize("size", SIZES)
def test_an_old_bookmark_keeps_a_pick_whose_label_is_drawn(built, size):
    app, c = _setup(built, size, "column", 2)
    _step(c, "drillExpandAll")
    label = _pick_first(app, c)
    bookmark = c.addBookmark()
    _as_old(c, bookmark)
    assert c.applyBookmark(bookmark), c.statusMessage
    assert c._cross_filters.get("s") == [label], c.statusMessage
    assert _card(app, c) == 60


def test_save_and_open_keep_the_drill_state_of_a_bookmark(built, tmp_path):
    app, c = _setup(built, "memory", "column", 2)
    _step(c, "drillExpandAll")
    label = _pick_first(app, c)
    bookmark = c.addBookmark()
    _step(c, "drillUp")
    out = tmp_path / "drill_bookmark.npa"
    assert c._save_to(out), c.statusMessage
    reopened = type(c)(app, QSettings(str(tmp_path / "u.ini"), QSettings.Format.IniFormat))
    assert reopened.open_project_path(out), reopened.statusMessage
    assert reopened.applyBookmark(bookmark), reopened.statusMessage
    assert reopened._cross_filters.get("s") == [label], reopened.statusMessage
    assert _card(app, reopened) == 60


@pytest.mark.parametrize("size", SIZES)
def test_undo_after_the_step_leaves_no_pick_on_a_label_that_is_not_drawn(built, size):
    app, c = _setup(built, size, "column", 2)
    _step(c, "drillExpandAll")
    _pick_first(app, c)
    _step(c, "drillUp")
    c.undo()
    picked = c._cross_filters.get("s") or []
    assert set(picked) <= set(_labels(app, c))
    assert _card(app, c) == (_count(picked[0], _columns(picked[0])) if picked else 900)


def _change_axis(c, removed, added):
    c.selectVisual("s")
    for name in removed:
        c.remove_field_from_well("X-axis", name)
    for name in added:
        c.add_field_to_well("X-axis", name)
    c.selectVisual("")


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("removed,added", [
    (("City",), ()),
    (("Region",), ("Region",)),
    (("Region", "City"), ("Shop",)),
], ids=["removed", "reordered", "replaced"])
def test_a_bookmark_applied_after_the_fields_changed_keeps_no_undrawn_pick(built, size, removed, added):
    app, c = _setup(built, size, "column", 2)
    _step(c, "drillExpandAll")
    assert _pick_first(app, c) == "R0 C0"
    bookmark = c.addBookmark()
    _step(c, "drillUp")
    _change_axis(c, removed, added)
    drawn = _labels(app, c)
    assert drawn and "R0 C0" not in drawn
    assert c.applyBookmark(bookmark), c.statusMessage
    assert c._cross_filters.get("s") is None, (_labels(app, c), _card(app, c))
    assert c.statusMessage.endswith(CLEARED)
    assert _card(app, c) == 900


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("column", ["Region", "Qty"])
def test_a_bookmark_keeps_a_drawn_pick_of_a_one_field_chart(built, size, column):
    app, c = _setup(built, size, "column", 1)
    if column != "Region":
        _change_axis(c, ("Region",), (column,))
    label = sorted(_labels(app, c))[0]
    c.toggle_cross_filter("s", label)
    assert c._cross_filters.get("s") == [label], c.statusMessage
    number = _card(app, c)
    bookmark = c.addBookmark()
    c.toggle_cross_filter("s", label)
    assert c.applyBookmark(bookmark), c.statusMessage
    assert c._cross_filters.get("s") == [label], c.statusMessage
    assert _card(app, c) == number


AREAS = [["Region", "Zone"], ["R0", "Z0"], ["R1", "Z0"], ["R2", "Z1"]]


@pytest.fixture(scope="module")
def related(tmp_path_factory):
    """The same pair with Areas(Region, Zone) one-to-many to the fact table on Region."""
    both = pair(tmp_path_factory, HEADERS, ROWS)
    path = tmp_path_factory.mktemp("areas") / "areas.csv"
    path.write_text("".join(",".join(row) + "\n" for row in AREAS), encoding="utf-8")
    for c in both[1:]:
        fact = c._active_model_table_id()
        fact_source = next(t["sourceId"] for t in c._table_catalog if t["name"] == "sales")
        assert c._commit_import(path, file_import.parse_file(path)), c.statusMessage
        areas = next(t["id"] for t in c._project["model"]["tables"] if t["name"] == "areas")
        c.selectTable(fact_source)
        link = {"id": "link-1", "from_table_id": fact, "from_column": "Region", "to_table_id": areas, "to_column": "Region",
                "from": "sales[Region]", "to": "areas[Region]", "relationship_version": RELATIONSHIP_VERSION,
                "cardinality": "many_to_one", "cross_filter_direction": "single", "is_active": True}
        assert c._save_validated_relationships(c._validate_relationship_candidate([link])), c.statusMessage
    return both


def _axis_from(c, table, column):
    """Swap the chart's axis for a column of another table of the model."""
    fact_source = next(t["sourceId"] for t in c._table_catalog if t["name"] == "sales")
    c.selectVisual("s")
    visual = c._active_page()["visuals"][0]
    for name in [str(b) if isinstance(b, str) else str(b.get("column")) for b in list(visual["fields"]["X-axis"])]:
        c.remove_field_from_well("X-axis", name)
    c.selectTable(next(t["sourceId"] for t in c._table_catalog if t["name"] == table))
    c.add_field_to_well("X-axis", column)
    c.selectTable(fact_source)
    c.selectVisual("")


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("fields", [1, 2], ids=["one-level", "two-level"])
def test_a_bookmark_applied_after_the_axis_moved_to_a_related_table_keeps_no_undrawn_pick(related, size, fields):
    app, c = _setup(related, size, "column", fields)
    if fields == 2:
        _step(c, "drillExpandAll")
    assert _pick_first(app, c) == ("R0" if fields == 1 else "R0 C0")
    bookmark = c.addBookmark()
    if fields == 2:
        _step(c, "drillUp")
    _axis_from(c, "areas", "Zone")
    assert sorted(_labels(app, c)) == ["Z0", "Z1"], c.statusMessage
    assert c.applyBookmark(bookmark), c.statusMessage
    assert c._cross_filters.get("s") is None, (_labels(app, c), _card(app, c))
    assert c.statusMessage.endswith(CLEARED)
    assert _card(app, c) == 900


@pytest.mark.parametrize("size", SIZES)
def test_a_bookmark_keeps_a_drawn_pick_of_a_related_axis(related, size):
    app, c = _setup(related, size, "column", 1)
    _axis_from(c, "areas", "Zone")
    assert sorted(_labels(app, c)) == ["Z0", "Z1"], c.statusMessage
    c.toggle_cross_filter("s", "Z0")
    assert c._cross_filters.get("s") == ["Z0"], c.statusMessage
    number = sum(1 for r in ROWS if dict(AREAS[1:])[r[0]] == "Z0")
    assert _card(app, c) == number
    bookmark = c.addBookmark()
    c.toggle_cross_filter("s", "Z0")
    assert _card(app, c) == 900
    assert c.applyBookmark(bookmark), c.statusMessage
    assert c._cross_filters.get("s") == ["Z0"], c.statusMessage
    assert _card(app, c) == number
