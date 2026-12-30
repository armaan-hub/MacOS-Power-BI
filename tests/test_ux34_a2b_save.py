"""UX34.A2b OI-828: a matrix saved with Min, Max or Distinct count writes its file and reopens with the same numbers."""
import pytest
from PySide6.QtWidgets import QMessageBox

import test_ux11_store_relationship as star
from analytics_studio.project import ProjectFileError, load_project, validate_project
from ux28_b4_large_pair import pair

# In every cell min, max, distinct count, count and sum all differ.
ROWS = [("a", 2, "x"), ("a", 2, "x"), ("a", 5, "y"), ("a", 10, "z"),
        ("b", 4, "m"), ("b", 7, "m"), ("b", 7, "n"), ("b", 7, "n"), ("b", 8, "n")]
CSV = "q,n,t\n" + "".join(f"{q},{n},{t}\n" for q, n, t in ROWS)
PICKS = {"Min": ("min", min), "Max": ("max", max), "Distinct count": ("distinctcount", lambda v: len(set(v)))}
SIZES = ("small", "large")


def expected(how, column=1, keep=("a", "b")) -> dict:
    return {q: str(how([row[column] for row in ROWS if row[0] == q])) for q in keep}


@pytest.fixture
def boxes(monkeypatch):
    """No message box waits; what each one said is kept."""
    said = []
    for name in ("critical", "warning", "information", "question"):
        monkeypatch.setattr(QMessageBox, name, staticmethod(
            lambda *a, **k: (said.append(a[1:3]), QMessageBox.StandardButton.Yes)[1]))
    return said


def made(size, tmp_path, pick, field="n"):
    app, small, large = pair(CSV)
    c = small if size == "small" else large
    star.add(c, "matrix", "m", [("Rows", "sales", "q"), ("Values", "sales", field)])
    c.selectVisual("m")
    c._record_report_step()  # the visual is its own undo step, as after the app's short wait
    if field == "t" and pick == "Min":  # OI-842: refused now; an older saved file still holds the choice
        visual(c)["field_aggregations"] = {field: "min"}
    else:
        c.set_field_aggregation("Values", field, pick)
    return app, c, tmp_path / "p.npa"


def visual(c, title="m"):
    return next(v for v in c._active_page()["visuals"] if v["title"] == title)


def cells(app, c) -> dict:
    data = star.pump(app, c, lambda x: x.visualMatrixData("m"))
    return {row["values"][0]: row["values"][1] for row in data["rows"]}


def save(c, path, boxes):
    assert c._save_to(path), (c.statusMessage, boxes)
    assert path.is_file()


def reopen(app, c, path, boxes):
    assert c.open_project_path(path), (c.statusMessage, boxes)
    app.processEvents()


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("pick", PICKS)
def test_save_and_reopen_keeps_choice_and_numbers(tmp_path, boxes, size, pick):
    key, how = PICKS[pick]
    app, c, path = made(size, tmp_path, pick)
    before = cells(app, c)
    assert before == expected(how), c.statusMessage
    save(c, path, boxes)
    reopen(app, c, path, boxes)
    assert visual(c)["field_aggregations"] == {"n": key}
    assert cells(app, c) == before


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("other", ("card", "column", "table"))
@pytest.mark.parametrize("pick", PICKS)
def test_type_switch_save_reopen_switch_back(tmp_path, boxes, size, other, pick):
    key, how = PICKS[pick]
    app, c, path = made(size, tmp_path, pick)
    c.set_visual_type("m", other)
    assert visual(c)["type"] == other and visual(c)["field_aggregations"] == {"n": key}
    save(c, path, boxes)
    reopen(app, c, path, boxes)
    c.set_visual_type("m", "matrix")
    assert visual(c)["field_aggregations"] == {"n": key}
    if other == "card":  # a card keeps one well, so the Rows field is put back by hand
        assert not visual(c)["fields"].get("Rows")
        c.selectVisual("m")
        c.selectTable(star.table_source(c, "sales"))
        c.add_field_to_well("Rows", "q")
    assert cells(app, c) == expected(how), (visual(c)["fields"], c.statusMessage)


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("pick", ("Distinct count", "Min"))
def test_text_column_saves_and_reads_the_same(tmp_path, boxes, size, pick):
    app, c, path = made(size, tmp_path, pick, field="t")

    def shown():
        data = star.pump(app, c, lambda x: x.visualMatrixData("m"))
        return [row["values"] for row in data["rows"]], data.get("error", "")

    before = shown()
    if pick == "Distinct count":
        assert dict(before[0]) == expected(PICKS[pick][1], column=2), before
    save(c, path, boxes)
    reopen(app, c, path, boxes)
    assert visual(c)["field_aggregations"] == {"t": PICKS[pick][0]}
    assert shown() == before


@pytest.mark.parametrize("size", SIZES)
def test_undo_redo_then_save(tmp_path, boxes, size):
    app, c, path = made(size, tmp_path, "Max")
    assert c.undo(), c.statusMessage
    assert visual(c).get("field_aggregations", {}).get("n") != "max"
    assert c.redo(), c.statusMessage
    assert visual(c)["field_aggregations"] == {"n": "max"}
    save(c, path, boxes)
    reopen(app, c, path, boxes)
    assert cells(app, c) == expected(max)


@pytest.mark.parametrize("size", SIZES)
def test_backup_loads_with_the_choice(tmp_path, boxes, size):
    app, c, path = made(size, tmp_path, "Distinct count")
    save(c, path, boxes)
    save(c, path, boxes)
    path.write_text("{ broken")
    document, recovered = load_project(path)
    assert recovered
    assert document["report"]["pages"][0]["visuals"][-1]["field_aggregations"] == {"n": "distinctcount"}
    reopen(app, c, path, boxes)
    assert cells(app, c) == expected(PICKS["Distinct count"][1])


@pytest.mark.parametrize("size", SIZES)
def test_filter_slicer_and_top_n_work_after_the_pick(tmp_path, boxes, size):
    app, c, path = made(size, tmp_path, "Min")
    table = next(t["id"] for t in c._table_catalog if t["name"] == "sales")
    assert c.addVisualFilter("m", table, "q", "a"), c.statusMessage
    assert cells(app, c) == expected(min, keep=("a",))
    assert c.removeVisualFilter(0), c.statusMessage
    star.add(c, "slicer", "s", [("Fields", "sales", "q")])
    c.toggle_cross_filter("s", "b")
    assert cells(app, c) == expected(min, keep=("b",)), c.statusMessage
    c.toggle_cross_filter("s", "b")
    assert cells(app, c) == expected(min)
    top = max(("a", "b"), key=lambda q: sum(n for group, n, _t in ROWS if group == q))
    assert c.addVisualTopNFilter("m", table, "q", "top", 1, "n"), c.statusMessage
    assert cells(app, c) == expected(min, keep=(top,)), c.statusMessage
    save(c, path, boxes)


def test_only_the_six_values_are_accepted(tmp_path, boxes):
    app, c, path = made("small", tmp_path, "Min")
    save(c, path, boxes)
    document, _ = load_project(path)
    saved = document["report"]["pages"][0]["visuals"][-1]
    for value in ("median", "MIN"):
        saved["field_aggregations"] = {"n": value}
        with pytest.raises(ProjectFileError, match=r"sum, count, or average \(or min, max, distinctcount\)"):
            validate_project(document)
    kept = {"n": "sum", "q": "count", "t": "average"}
    saved["field_aggregations"] = dict(kept)
    assert validate_project(document)["report"]["pages"][0]["visuals"][-1]["field_aggregations"] == kept
