"""UX12.1: busy_s of a driver action, the busy sources behind idle, the target counter and large_timing --compare."""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import large_timing  # noqa: E402
import daily_journeys  # noqa: E402
from daily import j_large  # noqa: E402

from analytics_studio.drive import actions, server  # noqa: E402


def fake_driver(**controller):
    ctx = SimpleNamespace(controller=SimpleNamespace(**controller), _pools=[], window=None, app=None,
                          _last_busy=time.monotonic() - 10, _last_tick=time.monotonic())
    ctx._debounce_pending = lambda: server.DriveServer._debounce_pending(ctx)
    ctx.tick = lambda: server.DriveServer._tick_busy(ctx)
    ctx.idle = lambda: server.DriveServer.is_idle(ctx, actions.IDLE_QUIET_MS)
    return ctx


def test_a_quiet_app_is_idle():
    ctx = fake_driver(reportBusy=False, storeCalculating=0)
    ctx.tick()
    assert ctx.idle()


@pytest.mark.parametrize("controller", [{"reportBusy": True}, {"storeCalculating": 1}])
def test_a_busy_controller_is_never_idle(controller):
    ctx = fake_driver(**controller)
    ctx.tick()
    assert not ctx.idle()


def test_a_working_pool_is_busy():
    ctx = fake_driver()
    ctx._pools = [SimpleNamespace(activeThreadCount=lambda: 1)]
    ctx.tick()
    assert not ctx.idle()


def test_a_running_tooltip_delay_is_busy():
    ctx = fake_driver()
    ctx.window = object()
    ctx._debounces = [SimpleNamespace(property=lambda name: name == "running")]
    ctx.tick()
    assert not ctx.idle()


@pytest.mark.parametrize("name", ["tooltipDelay", "validateTimer"])
def test_each_watched_qml_timer_is_by_name(name):
    assert name in server.DEBOUNCE_QML


@pytest.mark.parametrize("name", ["_evaluation_timer", "_file_refresh_timer"])
@pytest.mark.parametrize("active", [True, False])
def test_a_running_dialog_timer_is_busy(name, active):
    ctx = fake_driver()
    ctx.app = SimpleNamespace(activeModalWidget=lambda: SimpleNamespace(**{name: SimpleNamespace(isActive=lambda: active)}))
    ctx.tick()
    assert ctx.idle() is (not active)


def test_a_dialog_without_timers_or_no_dialog_is_idle():
    ctx = fake_driver()
    ctx.app = SimpleNamespace(activeModalWidget=lambda: None)
    ctx.tick()
    assert ctx.idle()


def test_d86_regions_only_is_a_missing_feature_that_stops_the_wait(monkeypatch):
    want = {"pieces": {("N", "Online"): 500, ("S", "Shop"): 700}, "regions": {"N": 500, "S": 700}}
    monkeypatch.setattr(j_large, "table_of", lambda d, chart: (["Region", "Amount"], [["N", "5.00"], ["S", "7.00"], ["Total", "12.00"]]))
    wrong = j_large.regions_and_pieces(None, "c", want)
    assert wrong.startswith("missing feature:")
    monkeypatch.setattr(j_large, "table_of", lambda d, chart: (["Region", "Online", "Shop"], [["N", "5.00", ""], ["S", "", "7.00"]]))
    assert j_large.regions_and_pieces(None, "c", want) == ""
    monkeypatch.setattr(j_large, "table_of", lambda d, chart: (["Region", "Amount"], [["N", "1.00"]]))
    wrong = j_large.regions_and_pieces(None, "c", want)
    assert wrong and not wrong.startswith("missing feature:")


def test_a_blocked_thread_is_not_idle_before_or_after_the_late_tick():
    ctx = fake_driver()
    ctx._last_tick = time.monotonic() - 0.5
    assert not ctx.idle()  # the tick that sees the gap has not run yet
    ctx.tick()
    assert not ctx.idle() and time.monotonic() - ctx._last_busy < 0.1


def test_busy_s_counts_the_time_the_input_blocked():
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    ctx = SimpleNamespace(app=app, window_ids=lambda popups=True: {}, quick_windows=lambda: [], _last_busy=time.monotonic())
    ctx.touch = lambda: setattr(ctx, "_last_busy", time.monotonic())
    ctx.is_idle = lambda quiet_ms: time.monotonic() - ctx._last_busy >= quiet_ms / 1000
    got: list[dict] = []
    actions.perform(ctx, lambda result, **kwargs: got.append(result), lambda: time.sleep(0.5), "click")
    deadline = time.monotonic() + 10
    while not got and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.01)
    assert got and 0.5 <= got[0]["busy_s"] < 0.6, got  # the 100 ms quiet tail is not in it


@pytest.mark.parametrize("command,args,expected", [
    ("drag", {"from": "name=a", "to": "name=b"}, True),
    ("click", {"locator": "name=visualPropertyToggle_table_totals"}, True),
    ("click", {"locator": "name=slicerItem_North"}, True),
    ("click", {"locator": "name=applyFieldFilterButton"}, True),
    ("click", {"locator": "name=visualHeader_drillUp"}, True),
    ("click", {"locator": "name=chartCard_Chart", "offset": [120, 80]}, True),
    ("click", {"locator": "name=chartCard_Chart", "offset": [4, 4]}, False),
    ("click", {"locator": "name=visualTypeButton_slicer"}, False),
    ("key", {"keys": "Return"}, False),
])
def test_what_counts_as_a_change(command, args, expected):
    assert j_large.is_change(command, args) is expected


def test_targets_count_changes_and_name_the_misses():
    state = {"changes": [("s", "drag a", 1.5), ("t", "drag b", 3.0)], "seconds": {"load": 2.0}}
    small = j_large.targets_of("D83", state)
    assert (small["changes"], small["within"], small["met"]) == (2, 1, False)
    assert small["over"] == ["D83 t: drag b took 3 s, target 2 s"]
    big = j_large.targets_of("D92", state)  # 1,000,000 rows: 5 s
    assert big["within"] == 2 and big["met"]
    assert not j_large.targets_of("D92", {"seconds": {"load": 6.0}})["met"]
    assert not j_large.targets_of("D92", {})["met"]  # never loaded


def test_the_summary_counts_a_journey_only_when_it_also_passed():
    met = {"met": True, "changes": 2, "within": 2, "over": []}
    text, over = daily_journeys.targets_summary([{"status": "PASS", "targets": met}, {"status": "FAIL", "targets": met}])
    assert text == "; targets 1/2 (changes within target 4 of 4)" and over == []
    assert daily_journeys.targets_summary([]) == ("", [])


@pytest.mark.parametrize("colours,tail", [(True, " 7.1:1 fg#000000 bg#ffffff"), (False, "")])
def test_the_table_readout_has_the_cell_texts_with_and_without_colours(colours, tail):
    from daily.j_report import table_grid

    asked = []
    text = f'QQuickItem#tableCell_Table_0_0 @1,1 9x9\n  QQuickText "12.50" @1,1 9x9{tail}'
    driver = SimpleNamespace(snapshot=lambda scope=None, contrast=True: asked.append(contrast) or {"text": text})
    cell = table_grid(driver, colours=colours)[0][0]
    assert cell["text"] == "12.50" and cell["bg"] == ("ffffff" if colours else None) and asked == [colours]


def test_split_and_compare():
    assert large_timing.split(3.0, 1.0, 0.5) == {"app": 3.0, "query": 1.0, "build": 0.5, "rest": 1.5}
    assert large_timing.split(1.0, 1.0, 0.5)["rest"] == 0.0
    run = {"card": {**large_timing.split(2.0, 1.0, 0.0), **{k: 1 for k in large_timing.COUNTS}, "getters": {}, "error": ""}}
    new = {"100k": large_timing.summarise([run])}
    old = {"100k": {"card": {"median": {"app": 3.5}}}}
    assert "| 100k | card | 3.5 | 2.0 | -1.50 |" in large_timing.compare(old, new)
    assert "| 100k | card | - | 2.0 | - |" in large_timing.compare({}, new)


def test_an_open_type_ahead_window_is_not_idle_until_it_has_passed():
    ctx = fake_driver()
    ctx._typeahead_until = time.monotonic() + 0.3
    assert not ctx.idle()
    ctx._typeahead_until = time.monotonic() - 0.01
    assert ctx.idle()


def test_a_key_in_a_combo_or_list_opens_the_type_ahead_window_and_a_text_field_does_not():
    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtGui import QKeyEvent
    from PySide6.QtWidgets import QApplication, QComboBox, QLineEdit

    app = QApplication.instance() or QApplication([])
    owner = SimpleNamespace(app=app, _keep=[], _last_busy=0.0)
    server.DriveServer._install_activity_filter(owner)
    combo, edit = QComboBox(), QLineEdit()
    for widget, opens in ((edit, False), (combo, True)):
        owner._typeahead_until = 0.0
        app.sendEvent(widget, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_A, Qt.KeyboardModifier.NoModifier, "a"))
        assert (owner._typeahead_until > time.monotonic()) is opens
        assert (owner._typeahead_until - time.monotonic() < QApplication.keyboardInputInterval() / 1000.0 + 0.05)
