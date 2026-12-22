"""Journey model of the daily-use runner: steps, checks, screens, the result row and the percent maths."""

from __future__ import annotations

import contextlib
import inspect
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
    timeout: float | None = None  # seconds; None = the runner's watchdog
    heavy: bool = False  # UX11.1: runs alone, after all others, whatever --jobs says


REGISTRY: dict[str, Journey] = {}


def journey(jid: str, title: str, area: str, timeout: float | None = None, heavy: bool = False):
    def wrap(fn):
        REGISTRY[jid] = Journey(jid, title, area, fn, timeout, heavy)
        return fn
    return wrap


def percent(passed: int, total: int) -> float:
    return round(100.0 * passed / total, 1) if total else 0.0


def is_core(jid: str) -> bool:
    """Core journeys are every D id (D01...); feature journeys (F01...) are counted apart."""
    return str(jid).startswith("D")


def is_core_43(jid: str) -> bool:
    """The original 43: D01..D43 (the number the earlier stages were measured by)."""
    match = re.fullmatch(r"D(\d+)", str(jid))
    return bool(match) and 1 <= int(match.group(1)) <= CORE_TOTAL


def is_core_58(jid: str) -> bool:
    """D01..D58: the UX8 set, comparable with UX8's 58/58."""
    match = re.fullmatch(r"D(\d+)", str(jid))
    return bool(match) and 1 <= int(match.group(1)) <= 58


def is_user_12(jid: str) -> bool:
    """D59..D70: the user-side journeys (UX9.1), the honest measure."""
    match = re.fullmatch(r"D(\d+)", str(jid))
    return bool(match) and 59 <= int(match.group(1)) <= 70


def is_new_12(jid: str) -> bool:
    """D71..D82: the second user batch (UX10.1)."""
    match = re.fullmatch(r"D(\d+)", str(jid))
    return bool(match) and 71 <= int(match.group(1)) <= 82


def is_large_11(jid: str) -> bool:
    """D83..D93: the large-table journeys (UX11.1)."""
    match = re.fullmatch(r"D(\d+)", str(jid))
    return bool(match) and 83 <= int(match.group(1)) <= 93


def not_reached(fn: Callable, failing_step: str | None) -> list[str]:
    """Names of the `ctx.step("...")` blocks written after the failing one in the journey's source."""
    names = re.findall(r'ctx\.step\("([^"]+)"\)', inspect.getsource(fn))
    return names[names.index(failing_step) + 1:] if failing_step in names else []


def summary_line(p43: int, t43: int, p58: int, t58: int, pu: int, tu: int, pn: int, tn: int, pl: int, tl: int, pall: int,
                 tall: int, out: str | Path, targets: str = "") -> str:
    """Six numbers: core-43, core-58, user-12 (D59-D70), new-12 (D71-D82), large-11 (D83-D93) and core-N (every D id);
    FAIL is the core-N failure count."""
    return (f"DAILY JOURNEYS: core-43 {p43}/{t43} ({percent(p43, t43):g} %); core-58 {p58}/{t58} ({percent(p58, t58):g} %); "
            f"user-12 {pu}/{tu}; new-12 {pn}/{tn}; large-11 {pl}/{tl}{targets}; core-N {pall}/{tall} ({percent(pall, tall):g} %) PASS, {tall - pall} FAIL, out {out}")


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
    row = {"id": j.id, "title": j.title, "area": j.area, "status": status,
            "failing_step": ctx.failing_step if ctx else None, "reason": reason, "pngs": list(ctx.pngs) if ctx else [],
            "kind": classify(reason) if reason else ""}
    if ctx and "targets" in ctx.state:
        row["targets"] = ctx.state["targets"]
    return row
