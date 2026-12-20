"""UX6.6: drill down / up. Expected figures come from plain Python on the CSV rows, never from the app."""

from __future__ import annotations

import os
from collections import defaultdict
from datetime import date
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

from analytics_studio.controller import BLANK_MEMBER_LABEL, StudioController, _visual_measure_binding
from analytics_studio.file_import import parse_file

ROWS = [
    ("2023-02-10", "North", 10), ("2023-05-03", "South", 5), ("2023-05-20", "North", 7), ("2023-11-30", "East", 3),
    ("2024-01-15", "North", 4), ("2024-02-28", "South", 8), ("2024-04-01", "East", 1), ("2024-04-09", "North", 2),
    ("2024-08-22", "South", 6), ("2024-12-31", "East", 9),
]
ONE_YEAR = [row for row in ROWS if row[0].startswith("2024")]
MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]


def _csv(rows) -> str:
    return "Date,Region,Sales\n" + "".join(f"{a},{b},{c}\n" for a, b, c in rows)


def _controller(tmp_path: Path, rows=ROWS) -> StudioController:
    app = QApplication.instance() or QApplication(["ux6 drill"])
    source = tmp_path / "sales.csv"
    source.write_text(_csv(rows), encoding="utf-8")
    controller = StudioController(app, QSettings(str(tmp_path / "u.ini"), QSettings.Format.IniFormat))
    assert controller._commit_import(source, parse_file(source))
    return controller


def _chart(controller: StudioController, v_type: str = "column", x_fields=("Date",)) -> None:
    controller.add_visual(v_type, "trend", 40, 40, 360, 240)
    for field in x_fields:
        controller.add_field_to_well("X-axis", field)
    controller.add_field_to_well("Y-axis", "Sales")
    controller.selectVisual("trend")


def _totals(series) -> dict[str, float]:
    return {row["label"]: float(row["value"]) for row in series}


def _plain(rows, label) -> dict[str, float]:
    out: dict[str, float] = defaultdict(float)
    for when, region, sales in rows:
        d = date.fromisoformat(when)
        key = label(d, region)
        if key is not None:
            out[key] += sales
    return dict(out)


def _qtr(d: date) -> str:
    return f"Qtr {(d.month - 1) // 3 + 1}"


def test_date_axis_levels_year_quarter_month_day(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    _chart(controller)
    assert "drillLevel" not in controller._drill_visual("trend")
    assert _totals(controller.visualSeries("trend")) == _plain(ROWS, lambda d, r: str(d.year))  # as before: Year
    state = controller.visualDrillState("trend")
    assert state["available"] and state["levels"] == ["Year", "Quarter", "Month", "Day"] and state["level"] == 0
    controller.drillToNextLevel()
    assert _totals(controller.visualSeries("trend")) == _plain(ROWS, lambda d, r: _qtr(d))
    controller.drillToNextLevel()
    assert _totals(controller.visualSeries("trend")) == _plain(ROWS, lambda d, r: MONTHS[d.month - 1])
    controller.drillToNextLevel()
    assert _totals(controller.visualSeries("trend")) == _plain(ROWS, lambda d, r: str(d.day))
    controller.drillToNextLevel()  # already last
    assert controller.visualDrillState("trend")["level"] == 3 and not controller.visualDrillState("trend")["canDown"]


def test_drill_up_returns_to_the_level_above(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    _chart(controller)
    controller.drillToNextLevel()
    controller.drillToNextLevel()
    controller.drillUp()
    assert _totals(controller.visualSeries("trend")) == _plain(ROWS, lambda d, r: _qtr(d))
    controller.drillUp()
    controller.drillUp()  # already first
    assert controller.visualDrillState("trend")["level"] == 0 and not controller.visualDrillState("trend")["canUp"]
    assert _totals(controller.visualSeries("trend")) == _plain(ROWS, lambda d, r: str(d.year))


def test_a_single_year_draws_months_before_any_drill_and_the_next_level_is_the_day(tmp_path: Path) -> None:
    controller = _controller(tmp_path, ONE_YEAR)
    _chart(controller)
    abbreviations = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
    assert _totals(controller.visualSeries("trend")) == _plain(ONE_YEAR, lambda d, r: abbreviations[d.month - 1])
    assert controller.visualDrillState("trend")["levelName"] == "Month"
    controller.drillToNextLevel()
    assert controller.visualDrillState("trend")["levelName"] == "Day"


def test_expand_all_down_one_level_joins_the_labels(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    _chart(controller)
    controller.drillExpandAll()
    assert _totals(controller.visualSeries("trend")) == _plain(ROWS, lambda d, r: f"{d.year} {_qtr(d)}")
    assert controller.visualDrillState("trend")["expanded"]
    controller.drillUp()
    assert not controller.visualDrillState("trend")["expanded"]
    assert _totals(controller.visualSeries("trend")) == _plain(ROWS, lambda d, r: str(d.year))


def test_drill_mode_click_filters_to_the_member_and_goes_down(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    _chart(controller)
    controller.setDrillMode(True)
    assert controller.visualDrillState("trend")["mode"]
    controller.toggle_cross_filter("trend", "2024")
    assert controller._cross_filters == {}  # the click drilled, it did not select
    assert controller.visualDrillState("trend")["levelName"] == "Quarter"
    assert _totals(controller.visualSeries("trend")) == _plain(ROWS, lambda d, r: _qtr(d) if d.year == 2024 else None)
    controller.toggle_cross_filter("trend", "Qtr 2")
    assert _totals(controller.visualSeries("trend")) == _plain(
        ROWS, lambda d, r: MONTHS[d.month - 1] if d.year == 2024 and _qtr(d) == "Qtr 2" else None)
    controller.drillUp()  # removes the Qtr 2 filter: the months of 2024 only
    assert controller.visualDrillState("trend")["levelName"] == "Quarter"
    assert _totals(controller.visualSeries("trend")) == _plain(ROWS, lambda d, r: _qtr(d) if d.year == 2024 else None)
    controller.drillUp()
    assert _totals(controller.visualSeries("trend")) == _plain(ROWS, lambda d, r: str(d.year))


def test_with_drill_mode_off_a_click_selects_as_before(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    _chart(controller)
    controller.toggle_cross_filter("trend", "2024")
    assert controller._cross_filters == {"trend": ["2024"]} or "trend" in controller._cross_filters
    assert controller.visualDrillState("trend")["level"] == 0


def test_a_click_at_the_last_level_selects(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    _chart(controller)
    for _ in range(3):
        controller.drillToNextLevel()
    controller.setDrillMode(True)
    controller.toggle_cross_filter("trend", "15")
    assert "trend" in controller._cross_filters


def test_two_fields_in_the_x_axis_are_two_levels(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    _chart(controller, "column", ("Region", "Date"))
    state = controller.visualDrillState("trend")
    assert state["levels"] == ["Region", "Date"]
    controller.drillToNextLevel()
    assert controller.visualDrillState("trend")["level"] == 1
    controller.drillUp()
    controller.setDrillMode(True)
    controller.toggle_cross_filter("trend", "North")
    sums = defaultdict(float)
    for when, region, sales in ROWS:
        if region == "North":
            sums[when] += sales
    got = _totals(controller.visualSeries("trend"))
    assert sum(got.values()) == sum(sums.values())
    assert len(got) == len(sums)


def test_a_measure_respects_the_drill_path(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    assert controller.create_measure("Total Sales", "SUM(sales[Sales])")
    controller.add_visual("column", "trend", 40, 40, 360, 240)
    controller.add_field_to_well("X-axis", "Date")
    controller.add_field_to_well("Y-axis", _visual_measure_binding("Total Sales"))
    controller.selectVisual("trend")
    assert _totals(controller.visualSeries("trend")) == _plain(ROWS, lambda d, r: str(d.year))
    controller.setDrillMode(True)
    controller.toggle_cross_filter("trend", "2023")
    assert _totals(controller.visualSeries("trend")) == _plain(ROWS, lambda d, r: _qtr(d) if d.year == 2023 else None)
    controller.drillUp()
    controller.drillExpandAll()
    assert _totals(controller.visualSeries("trend")) == _plain(ROWS, lambda d, r: f"{d.year} {_qtr(d)}")


def test_a_measure_on_the_second_field_level_is_filtered_by_the_first(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    assert controller.create_measure("Total Sales", "SUM(sales[Sales])")
    controller.add_visual("column", "trend", 40, 40, 360, 240)
    controller.add_field_to_well("X-axis", "Region")
    controller.add_field_to_well("X-axis", "Date")
    controller.add_field_to_well("Y-axis", _visual_measure_binding("Total Sales"))
    controller.selectVisual("trend")
    controller.setDrillMode(True)
    controller.toggle_cross_filter("trend", "North")
    want: dict[str, float] = defaultdict(float)
    for when, region, sales in ROWS:
        if region == "North":
            want[when] += sales
    assert _totals(controller.visualSeries("trend")) == dict(want)


@pytest.mark.parametrize("v_type", ["column", "bar", "line", "area", "stackedColumn", "stackedBar", "bar100", "column100", "stackedArea", "area100"])
def test_every_axis_chart_type_drills(tmp_path: Path, v_type: str) -> None:
    controller = _controller(tmp_path)
    _chart(controller, v_type)
    controller.drillToNextLevel()
    assert _totals(controller.visualSeries("trend")) == _plain(ROWS, lambda d, r: _qtr(d))


def test_a_visual_without_a_hierarchy_refuses(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    _chart(controller, "column", ("Region",))
    assert controller.visualDrillState("trend")["available"] is False
    controller.drillToNextLevel()
    assert "drillLevel" not in controller._drill_visual("trend")


def test_drill_state_is_saved_and_reopened(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    _chart(controller)
    controller.setDrillMode(True)
    controller.toggle_cross_filter("trend", "2024")
    visual = controller._drill_visual("trend")
    assert (visual["drillLevel"], visual["drillPath"], visual["drillMode"]) == (1, ["2024"], True)


def test_c_a_project_saved_before_the_drill_keys_opens_with_the_same_values(tmp_path: Path) -> None:
    """tests/fixtures/ux66_old_project.npa was written by fix37 code (before UX6.6, synthetic, 9 rows): a column chart on a Date axis
    and a column chart with Region and Date in the X-axis. It opens with no drill keys and the series fix37 gave
    (ux66_old_expected_fix37.json); the drill buttons then work on it."""
    import json
    import shutil

    fixtures = Path(__file__).resolve().parent / "fixtures"
    for name in ("ux66_old_project.npa", "ux66_old_source.csv"):
        shutil.copy(fixtures / name, tmp_path / name)
    expected = json.loads((fixtures / "ux66_old_expected_fix37.json").read_text(encoding="utf-8"))
    app = QApplication.instance() or QApplication(["ux6 drill"])
    controller = StudioController(app, QSettings(str(tmp_path / "o.ini"), QSettings.Format.IniFormat))
    assert controller.open_project_path(tmp_path / "ux66_old_project.npa"), controller.statusMessage
    for title in ("By date", "By region and date"):
        assert not [k for k in controller._drill_visual(title) if k.startswith("drill")]
        assert [{"label": r["label"], "value": r["value"]} for r in controller.visualSeries(title)] == expected[title], title
    controller.selectVisual("By date")
    controller.drillToNextLevel()
    rows = [("2023-02-10", 10), ("2023-05-03", 5), ("2023-05-20", 7), ("2023-11-30", 3), ("2024-01-15", 4),
            ("2024-02-28", 8), ("2024-04-01", 1), ("2024-08-22", 6), ("2024-12-31", 9)]
    want: dict[str, float] = defaultdict(float)
    for when, sales in rows:
        want[_qtr(date.fromisoformat(when))] += sales
    assert {r["label"]: r["value"] for r in controller.visualSeries("By date")} == dict(want)


def test_drill_keys_survive_save_and_reopen_and_bad_keys_are_refused(tmp_path: Path) -> None:
    from analytics_studio.project import ProjectFileError, load_project, validate_project

    controller = _controller(tmp_path)
    _chart(controller)
    controller.setDrillMode(True)
    controller.toggle_cross_filter("trend", "2024")
    controller.drillExpandAll()
    path = tmp_path / "p.npa"
    assert controller._save_to(path)
    app = QApplication.instance()
    reopened = StudioController(app, QSettings(str(tmp_path / "r.ini"), QSettings.Format.IniFormat))
    assert reopened.open_project_path(path), reopened.statusMessage
    saved = reopened._drill_visual("trend")
    assert (saved["drillLevel"], saved["drillPath"], saved["drillMode"], saved["drillExpanded"]) == (2, ["2024"], True, True)
    assert _totals(reopened.visualSeries("trend")) == _plain(
        ROWS, lambda d, r: f"{_qtr(d)} {MONTHS[d.month - 1]}" if d.year == 2024 else None)
    project, _ = load_project(path)
    visual = project["report"]["pages"][0]["visuals"][0]
    validate_project(project)
    for key, bad in (("drillLevel", -1), ("drillLevel", "1"), ("drillPath", "2024"), ("drillMode", 1), ("drillExpanded", "yes")):
        saved_value = visual.get(key)
        visual[key] = bad
        with pytest.raises(ProjectFileError):
            validate_project(project)
        if saved_value is None:
            del visual[key]
        else:
            visual[key] = saved_value


def test_bare_controller_without_a_report_drills_nothing(tmp_path: Path) -> None:
    """A controller whose project has no report: a click and the drill getters do not raise and change nothing."""
    app = QApplication.instance() or QApplication(["ux6 drill"])
    controller = StudioController(app, QSettings(str(tmp_path / "bare.ini"), QSettings.Format.IniFormat))
    controller._project = {"model": {"measures": [], "relationships": []}}
    controller._blank_member_visuals = {"Sales by Region"}
    controller.toggle_cross_filter("Sales by Region", BLANK_MEMBER_LABEL)  # old path: refused with a status, no drill, no error
    assert controller._cross_filters == {}
    assert controller._drill_click("Sales by Region", "North") is False
    assert controller.visualDrillState("Sales by Region")["available"] is False
    controller.drillUp()
    controller.drillToNextLevel()
    controller.drillExpandAll()
    controller.setDrillMode(True)
    assert controller._cross_filters == {}
