"""Journey model of the daily-use runner: steps, checks, screens, the result row and the percent maths."""

from __future__ import annotations

import contextlib
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterator

CORE_TOTAL = 43
WATCHDOG_S = 180.0


class DriverGap(Exception):
    """The journey cannot be driven because the app has no objectName or driver hook for it (not an app defect)."""

    def __init__(self, what: str) -> None:
        super().__init__(f"driver gap: {what}")


@dataclass
class Journey:
    id: str
    title: str
    area: str
    fn: Callable[[Any, "Ctx"], None]


REGISTRY: dict[str, Journey] = {}


def journey(jid: str, title: str, area: str):
    def wrap(fn):
        REGISTRY[jid] = Journey(jid, title, area, fn)
        return fn
    return wrap


def percent(passed: int, total: int) -> float:
    return round(100.0 * passed / total, 1) if total else 0.0


def summary_line(passed: int, failed: int, total: int, out: str | Path) -> str:
    return f"DAILY JOURNEYS: core {passed}/{total} ({percent(passed, total):g} %) PASS, {failed} FAIL, out {out}"


def classify(reason: str) -> str:
    return "driver gap" if reason.startswith("driver gap:") else "app or check"


@dataclass
class Ctx:
    """What a journey gets: a temp data folder, named steps, checks, and PNGs under <out>/<Dnn>_<step>.png."""

    jid: str
    palette: str
    data: Path
    out: Path
    driver: Any = None
    steps: list[dict[str, Any]] = field(default_factory=list)
    pngs: list[str] = field(default_factory=list)
    current: str | None = None
    failing_step: str | None = None
    reason: str = ""
    state: dict[str, Any] = field(default_factory=dict)

    @contextlib.contextmanager
    def step(self, name: str) -> Iterator[None]:
        self.current = name
        started = time.monotonic()
        error = None
        try:
            yield
        except Exception as exc:  # the first failing step ends the journey
            error = str(exc) if isinstance(exc, (DriverGap, AssertionError)) else f"{type(exc).__name__}: {exc}"
            self.failing_step = name
            self.reason = error
            self._try_shot(f"{name}_FAIL")
            raise
        finally:
            self.steps.append({"step": name, "status": "FAIL" if error else "PASS",
                               "detail": error or "", "seconds": round(time.monotonic() - started, 2)})
            self.current = None

    def check(self, condition: bool, message: str) -> None:
        if not condition:
            raise AssertionError(message)

    def gap(self, what: str) -> None:
        raise DriverGap(what)

    def shot(self, target: str | None = None) -> None:
        name = re.sub(r"[^A-Za-z0-9_.-]+", "_", self.current or "screen")
        path = self.out / f"{self.jid}_{name}.png"
        self.driver.shot(path, target=target)
        self.pngs.append(str(path))

    def _try_shot(self, name: str) -> None:
        try:
            path = self.out / f"{self.jid}_{re.sub(r'[^A-Za-z0-9_.-]+', '_', name)}.png"
            self.driver.shot(path)
            self.pngs.append(str(path))
        except Exception:
            pass


def report_row(j: Journey, status: str, ctx: Ctx | None, reason: str = "") -> dict[str, Any]:
    return {"id": j.id, "title": j.title, "area": j.area, "status": status,
            "failing_step": ctx.failing_step if ctx else None, "reason": reason, "pngs": list(ctx.pngs) if ctx else [],
            "kind": classify(reason) if reason else ""}
