"""UX7.1: the daily-journeys runner (arguments, report shape, a passing and a failing fake journey, percent maths).
No app run: a fake driver stands in for the real one."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT))

import daily_journeys  # noqa: E402
from daily import core  # noqa: E402


class FakeDriver:
    def __init__(self, **kwargs) -> None:
        self.session = None
        self.shots: list[Path] = []

    def start(self):
        return {}

    def stop(self):
        return {}

    def shot(self, path, target=None):
        Path(path).write_bytes(b"png")
        self.shots.append(Path(path))


def fake_journey(jid: str, fn) -> core.Journey:
    return core.Journey(jid, f"fake {jid}", "test", fn)


def run_fake(j: core.Journey, tmp_path: Path) -> dict:
    return daily_journeys.run_journey(j, "light", tmp_path, None, driver_factory=FakeDriver)


def test_percent_maths():
    assert core.percent(43, 43) == 100.0
    assert core.percent(0, 43) == 0.0
    assert core.percent(31, 43) == 72.1
    assert core.percent(0, 0) == 0.0
    assert core.summary_line(31, 43, 40, 58, 5, 12, 6, 12, 7, 11, 45, 93, "/x") == (
        "DAILY JOURNEYS: core-43 31/43 (72.1 %); core-58 40/58 (69 %); user-12 5/12; new-12 6/12; large-11 7/11; core-N 45/93 (48.4 %) PASS, 48 FAIL, out /x")
    assert core.is_core("D58") and not core.is_core("F01")
    assert core.is_core_58("D58") and not core.is_core_58("D59") and core.is_user_12("D59") and core.is_user_12("D70")
    assert not core.is_user_12("D58") and not core.is_user_12("D71") and not core.is_user_12("F01")
    assert core.is_core_43("D43") and not core.is_core_43("D44") and not core.is_core_43("F01")


def test_parse_args_defaults_and_limits(tmp_path):
    ns = daily_journeys.parse_args(["--out", str(tmp_path)])
    assert (ns.jobs, ns.palettes, ns.only, ns.app) == (3, "light", None, None)
    assert daily_journeys.usage_error(ns) is None
    too_many = daily_journeys.parse_args(["--out", str(tmp_path), "--jobs", "5"])
    assert "--jobs" in daily_journeys.usage_error(too_many)
    inside = daily_journeys.parse_args(["--out", str(ROOT / "x")])
    assert "repository" in daily_journeys.usage_error(inside)
    bad = daily_journeys.parse_args(["--out", str(tmp_path), "--palettes", "blue"])
    assert "palette" in daily_journeys.usage_error(bad)


def test_main_usage_errors_exit_2(tmp_path):
    assert daily_journeys.main(["--out", str(tmp_path), "--jobs", "9"]) == 2
    assert daily_journeys.main(["--out", str(tmp_path), "--only", "D99"]) == 2
    assert daily_journeys.main([]) == 2


def test_select_only():
    registry = {"D01": fake_journey("D01", None), "D02": fake_journey("D02", None), "D07": fake_journey("D07", None)}
    assert [j.id for j in daily_journeys.select("d07,D01", registry)] == ["D07", "D01"]
    assert [j.id for j in daily_journeys.select(None, registry)] == ["D01", "D02", "D07"]
    with pytest.raises(KeyError):
        daily_journeys.select("D03", registry)


def test_passing_journey(tmp_path):
    def ok(d, ctx):
        with ctx.step("first"):
            ctx.check(True, "never")
            ctx.shot()

    row = run_fake(fake_journey("D90", ok), tmp_path)
    assert row["status"] == "PASS" and row["reason"] == "" and row["failing_step"] is None
    assert row["pngs"] == [str(tmp_path / "D90_first.png")] and Path(row["pngs"][0]).exists()


def test_failing_journey_names_step_and_reason(tmp_path):
    def bad(d, ctx):
        with ctx.step("good"):
            pass
        with ctx.step("bad_total"):
            ctx.check(1 + 1 == 3, "total is 2, expected 3")

    row = run_fake(fake_journey("D91", bad), tmp_path)
    assert row["status"] == "FAIL" and row["failing_step"] == "bad_total"
    assert row["reason"] == "total is 2, expected 3" and row["kind"] == "app or check"
    assert any(p.endswith("D91_bad_total_FAIL.png") for p in row["pngs"])


def test_driver_gap_reason(tmp_path):
    def gap(d, ctx):
        with ctx.step("read"):
            ctx.gap("chart canvas exposes no bar values")

    row = run_fake(fake_journey("D92", gap), tmp_path)
    assert row["status"] == "FAIL" and row["reason"] == "driver gap: chart canvas exposes no bar values"
    assert row["kind"] == "driver gap"


def test_run_all_report_and_last_line(tmp_path):
    def ok(d, ctx):
        with ctx.step("s"):
            pass

    def bad(d, ctx):
        with ctx.step("s"):
            ctx.check(False, "no")

    jobs = [fake_journey("D01", ok), fake_journey("D02", bad), fake_journey("D03", ok)]
    rows = daily_journeys.run_all(jobs, ["light"], tmp_path, None, 2,
                                  runner=lambda j, p, o, a: daily_journeys.run_journey(j, p, o, a, driver_factory=FakeDriver))
    last = daily_journeys.write_report(tmp_path, rows)
    assert last == f"DAILY JOURNEYS: core-43 2/3 (66.7 %); core-58 2/3 (66.7 %); user-12 0/0; new-12 0/0; large-11 0/0; core-N 2/3 (66.7 %) PASS, 1 FAIL, out {tmp_path}"
    loaded = json.loads((tmp_path / "report.json").read_text())
    assert loaded["summary"] == {"core_43": {"pass": 2, "total": 3, "percent": 66.7}, "core_58": {"pass": 2, "total": 3, "percent": 66.7},
                                 "user_12": {"pass": 0, "total": 0, "percent": 0.0},
                                 "new_12": {"pass": 0, "total": 0, "percent": 0.0},
                                 "large_11": {"pass": 0, "total": 0, "percent": 0.0}, "core_n": {"pass": 2, "total": 3, "percent": 66.7}}
    report = loaded["rows"]
    assert [r["id"] for r in report] == ["D01", "D02", "D03"]
    assert set(report[0]) >= {"id", "title", "area", "status", "failing_step", "reason", "pngs"}


def test_watchdog_marks_timeout(tmp_path):
    import time

    def slow(d, ctx):
        with ctx.step("wait"):
            time.sleep(0.3)
            raise RuntimeError("app killed")

    row = daily_journeys.run_journey(fake_journey("D93", slow), "light", tmp_path, None, timeout=0.05,
                                     driver_factory=FakeDriver)
    assert row["status"] == "FAIL" and row["reason"].startswith("watchdog:")


def test_two_numbers_and_feature_alias(tmp_path):
    def row(jid, status):
        return {"id": jid, "title": "t", "area": "a", "status": status, "failing_step": None, "reason": "", "pngs": []}

    rows = [row("D01", "PASS"), row("D43", "FAIL"), row("D44", "PASS"), row("D58", "FAIL"), row("D59", "PASS"), row("D70", "FAIL"), row("F01", "PASS")]
    last = daily_journeys.write_report(tmp_path, rows).splitlines()
    assert last[0] == "FEATURE JOURNEYS: 1/1 PASS, 0 FAIL"
    loaded = json.loads((tmp_path / "report.json").read_text())
    assert loaded["summary"]["core_43"]["total"] == 2 and loaded["summary"]["core_58"]["total"] == 4
    assert loaded["summary"]["user_12"] == {"pass": 1, "total": 2, "percent": 50.0} and loaded["summary"]["core_n"]["total"] == 6
    assert last[1] == f"DAILY JOURNEYS: core-43 1/2 (50 %); core-58 2/4 (50 %); user-12 1/2; new-12 0/0; large-11 0/0; core-N 3/6 (50 %) PASS, 3 FAIL, out {tmp_path}"


def test_registry_has_the_94_core_and_the_two_feature_journeys():
    import daily.journeys  # noqa: F401  (registers every journey)

    ids = set(core.REGISTRY)
    assert {f"D{n:02d}" for n in range(1, 95)} <= ids
    assert {"F01", "F02"} <= ids
    assert {j for j in ids if core.is_core(j)} == {f"D{n:02d}" for n in range(1, 95)}  # UX12.3 added D94
    assert {j for j in ids if core.is_large_11(j)} == {f"D{n}" for n in range(83, 94)}
    assert {j for j in ids if core.REGISTRY[j].heavy} == {"D92", "D93"}
    assert {j for j in ids if core.is_new_12(j)} == {f"D{n}" for n in range(71, 83)}
    assert {j for j in ids if core.is_user_12(j)} == {f"D{n}" for n in range(59, 71)}
    assert sum(1 for j in ids if core.is_core_43(j)) == 43


def test_heavy_journeys_run_alone_after_the_others(tmp_path):
    import threading
    import time

    running: set[str] = set()
    seen: list[tuple[str, set[str]]] = []
    lock = threading.Lock()

    def runner(j, palette, out, app):
        with lock:
            running.add(j.id)
            seen.append((j.id, set(running)))
        time.sleep(0.05)
        with lock:
            seen.append((j.id, set(running)))
            running.discard(j.id)
        return {"id": j.id, "title": j.title, "area": j.area, "status": "PASS", "reason": "", "failing_step": None, "pngs": []}

    jobs = [core.Journey(jid, "t", "a", lambda d, c: None, heavy=heavy)
            for jid, heavy in (("D92", True), ("D01", False), ("D93", True), ("D02", False), ("D03", False))]
    rows = daily_journeys.run_all(jobs, ["light"], tmp_path, None, 3, runner=runner)
    assert [r["id"] for r in rows] == ["D01", "D02", "D03", "D92", "D93"]
    for jid, together in seen:
        if jid in ("D92", "D93"):
            assert together == {jid}, f"{jid} ran beside {together}"
    assert max(len(together) for _, together in seen) > 1, "the light ones still run in parallel"
