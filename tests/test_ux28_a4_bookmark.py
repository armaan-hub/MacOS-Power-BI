"""UX28.A4 OI-741: applying a bookmark keeps every pick it holds, also one that another visual's pick or a filter hides."""
import pytest

from test_ux19_a3_large import pair, sweep

# 900 rows, plain Python: even rows are 2024, odd rows 2025; the month steps every second row
ROWS = [[f"202{4 + i % 2}-{1 + (i // 2) % 12:02d}-{1 + i % 27:02d}", f"R{i % 3}", "1", "1"] for i in range(900)]


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    return pair(tmp_path_factory, ["D", "Region", "Amount", "Qty"], ROWS)


@pytest.mark.parametrize("size", [1, 2], ids=["memory", "large"])
@pytest.mark.parametrize("expand", [0, 1])
@pytest.mark.parametrize("kind", ["column", "bar"])
def test_bookmark_keeps_both_date_picks(built, kind, expand, size):
    app, c = built[0], built[size]
    sweep.reset(c)
    sweep.add(c, kind, [("X-axis", "D"), ("Y-axis", "Amount")], title="s")
    sweep.add(c, kind, [("X-axis", "D"), ("Y-axis", "Qty")], title="t")
    for _ in range(expand):
        c.selectVisual("s")
        c.drillExpandAll()
    c.selectVisual("")
    labels = [p["label"] for p in sweep.settle(app, c, lambda x: x.visualSeries("s"))]
    picks = [labels[0], labels[-1]]  # the first is in 2024, the last in 2025
    for label in picks:
        c.toggle_cross_filter("s", label)
    c.toggle_cross_filter("t", "2024")  # hides the 2025 pick of "s" from its own rows
    held = {"s": picks, "t": ["2024"]}
    assert c._cross_filters == held
    bookmark = c.addBookmark()
    for title, chosen in held.items():
        for label in chosen:
            c.toggle_cross_filter(title, label)
    assert c.applyBookmark(bookmark)
    assert c._cross_filters == held, c.statusMessage
    c.deleteBookmark(bookmark)


@pytest.mark.parametrize("size", [1, 2], ids=["memory", "large"])
def test_bookmark_keeps_a_month_pick_made_under_a_drilled_pick(built, size):
    app, c = built[0], built[size]
    sweep.reset(c)
    sweep.add(c, "column", [("X-axis", "D"), ("Y-axis", "Amount")], title="s")
    sweep.add(c, "column", [("X-axis", "D"), ("Y-axis", "Qty")], title="t")
    c.selectVisual("s")
    c.setDrillMode(True)
    c.selectVisual("")
    c.toggle_cross_filter("s", "2024")  # a drill click: "s" shows the quarters of 2024
    c.selectVisual("s")
    c.setDrillMode(False)
    c.selectVisual("")
    c.toggle_cross_filter("s", "Qtr 1")
    months = [p["label"] for p in sweep.settle(app, c, lambda x: x.visualSeries("t"))]
    assert months[0] == "Jan"  # "t" holds 2024 alone, so its axis starts at months
    c.toggle_cross_filter("t", "Jan")
    held = {"s": ["Qtr 1"], "t": ["Jan"]}
    assert c._cross_filters == held
    bookmark = c.addBookmark()
    assert c.applyBookmark(bookmark)
    assert c._cross_filters == held, c.statusMessage
    c.deleteBookmark(bookmark)
