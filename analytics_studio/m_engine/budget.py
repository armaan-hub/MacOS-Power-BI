"""A deterministic work budget for one M evaluation run (LIM1).

A pasted script can run for a long time or allocate huge lists and texts. The engine counts its own work in the
current run: evaluation steps, list items and table rows, and text and binary characters. A run that goes past its
limit stops with ``EvaluationLimit``. The counts do not depend on the machine, so the same file gives the same
answer everywhere. A clock is a backstop only.

``EvaluationLimit`` is a BaseException on purpose: ``except Exception`` and ``except MError`` do not catch it. Every
entry point opens a budget and turns it into its own refusal (see ``refusal_text``).
"""

from __future__ import annotations

import threading
import time
from contextlib import contextmanager
from typing import Callable, Iterator, Optional

STEP_BASE, STEP_PER_ROW = 5_000_000, 200
ITEM_BASE, ITEM_PER_ROW = 4_000_000, 100
CHAR_BASE, CHAR_PER_ROW = 100_000_000, 500
MAX_TEXT_CHARS = 64_000_000  # one text above this size is refused, whatever the total
SECONDS = 60.0
CLOCK_EVERY = 1_000  # steps between clock checks

_local = threading.local()


class EvaluationLimit(BaseException):
    """The run used more work than its budget allows. ``limit`` names the limit that was passed."""

    def __init__(self, limit: str) -> None:
        super().__init__(limit)
        self.limit = limit


class _Budget:
    def __init__(self, max_steps: int, max_items: int, max_chars: int, seconds: float,
                 clock: Callable[[], float]) -> None:
        self.max_steps, self.max_items, self.max_chars = max_steps, max_items, max_chars
        self.steps = self.items = self.chars = 0
        self.clock = clock
        self.deadline = clock() + seconds
        self.seconds = seconds
        self.stopped: Optional[str] = None  # the limit that was exceeded; every later call raises again

    def stop(self, limit: str) -> None:
        self.stopped = limit
        raise EvaluationLimit(limit)

    def step(self, n: int) -> None:
        if self.stopped is not None:
            raise EvaluationLimit(self.stopped)
        before = self.steps
        self.steps = before + n
        if self.steps > self.max_steps:
            self.stop("steps")
        if self.steps // CLOCK_EVERY != before // CLOCK_EVERY and self.clock() > self.deadline:
            self.stop("time")

    def will_items(self, n: int) -> None:
        if self.stopped is not None or self.items + n > self.max_items:
            self.stop(self.stopped or "list size")

    def items_add(self, n: int) -> None:
        self.will_items(n)
        self.items += n

    def will_chars(self, n: int) -> None:
        if self.stopped is not None or n > MAX_TEXT_CHARS or self.chars + n > self.max_chars:
            self.stop(self.stopped or "text size")

    def chars_add(self, n: int) -> None:
        self.will_chars(n)
        self.chars += n


def current() -> Optional[_Budget]:
    return getattr(_local, "budget", None)


def active() -> bool:
    return getattr(_local, "budget", None) is not None


@contextmanager
def limit(input_rows: int = 0, clock: Callable[[], float] = time.monotonic, *, steps: Optional[int] = None,
          items: Optional[int] = None, chars: Optional[int] = None,
          seconds: Optional[float] = None) -> Iterator[_Budget]:
    """Open a budget for one run. ``steps``, ``items``, ``chars`` and ``seconds`` replace the base limits (tests use
    small ones); the per-row allowance is added for ``input_rows``. A nested use keeps the outer budget."""
    outer = current()
    if outer is not None:
        yield outer
        return
    budget = _Budget(
        (STEP_BASE if steps is None else steps) + STEP_PER_ROW * input_rows,
        (ITEM_BASE if items is None else items) + ITEM_PER_ROW * input_rows,
        (CHAR_BASE if chars is None else chars) + CHAR_PER_ROW * input_rows,
        SECONDS if seconds is None else seconds,
        clock,
    )
    _local.budget = budget
    try:
        yield budget
    finally:
        _local.budget = None


def step(n: int = 1) -> None:
    budget = getattr(_local, "budget", None)
    if budget is not None:
        budget.step(n)


def items(n: int) -> None:
    """Charge ``n`` list items or table rows that now exist."""
    budget = getattr(_local, "budget", None)
    if budget is not None:
        budget.items_add(n)


def chars(n: int) -> None:
    """Charge ``n`` text or binary characters that now exist."""
    budget = getattr(_local, "budget", None)
    if budget is not None:
        budget.chars_add(n)


def will_items(n: int) -> None:
    """Refuse before allocating ``n`` more items or rows if that would pass the limit (charges nothing)."""
    budget = getattr(_local, "budget", None)
    if budget is not None:
        budget.will_items(n)


def will_chars(n: int) -> None:
    """Refuse before allocating a text or binary of ``n`` characters if that would pass the limit (charges nothing)."""
    budget = getattr(_local, "budget", None)
    if budget is not None:
        budget.will_chars(n)


def refusal_text(stop: EvaluationLimit) -> str:
    return ("This query was stopped: it needs more work than Analytics Studio allows in one run "
            f"({stop.limit} limit). Nothing was changed.")
