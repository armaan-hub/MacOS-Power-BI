"""A deterministic work budget for one M evaluation run (LIM1).

A pasted script can run for a long time or allocate huge lists and texts. The engine counts its own work in the
current run: evaluation steps, list items, table rows and record fields, and text or binary characters. A run past
its limit stops with ``EvaluationLimit``. The counts do not depend on the machine, so the same file gives the same
answer everywhere. A clock is a backstop only: it is checked every ``CLOCK_EVERY`` steps and on every read of a list
or table longer than ``BIG_READ``.

Work is charged for work the engine creates, not for input data already in memory. Each limit is a base plus an
allowance for the size of the input:

==========  ===========  ==================================================
counter     base         allowance
==========  ===========  ==================================================
steps        60,000,000  200 per input row
items        12,000,000  20 per input cell (rows x columns)
characters  100,000,000  500 per input row and 8 per input text character
==========  ===========  ==================================================

The character allowance per input character lets a per-row text function over long input text (for example the input
in upper case joined to the input in lower case) pass. The clock backstop is 60 seconds. A script query has no input,
so it has the base limits only; at 200,000 to 900,000 steps a second the clock is reached before the step limit, and
that refusal depends on the machine's speed.

Items are list items, table rows and record fields. Table cells are not counted. A function whose result is the product
of two sizes calls ``will_items`` or ``will_chars`` before or while it builds the result.

``EvaluationLimit`` is a BaseException on purpose: ``except Exception`` and ``except MError`` do not catch it. Every
entry point opens a budget and turns it into its own refusal (see ``refusal_text``).

Hot paths test ``local.budget is None`` first, so a run with no budget pays one attribute read per call.
"""

from __future__ import annotations

import threading
import time
from contextlib import contextmanager
from typing import Any, Callable, Iterable, Iterator, Optional

STEP_BASE, STEP_PER_ROW = 60_000_000, 200
ITEM_BASE, ITEM_PER_CELL = 12_000_000, 20
CHAR_BASE, CHAR_PER_ROW, CHAR_PER_INPUT_CHAR = 100_000_000, 500, 8
MAX_TEXT_CHARS = 64_000_000  # one text above this size is refused, whatever the total
SECONDS = 60.0
CLOCK_EVERY = 1_000  # steps between clock checks
BIG_READ = 10_000  # a read of a list or table this long checks the clock


class _Local(threading.local):
    budget: Optional["_Budget"] = None


local = _Local()
ENGAGED = [0]  # budgets open in any thread: while it is 0 the hot paths skip the thread-local read
_engage_lock = threading.Lock()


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
        self.next_clock = CLOCK_EVERY
        self.clock = clock
        self.deadline = clock() + seconds
        self.stopped: Optional[str] = None  # the first limit exceeded
        # The hot path compares the step count with ``trip`` only: the next clock check or the step limit.
        self.trip = min(self.next_clock, self.max_steps + 1)

    def stop(self, limit: str) -> None:
        # Every later check must raise again: the maxima become -1 and the trip point 0, so each check fails.
        if self.stopped is None:
            self.stopped = limit
        self.max_steps = self.max_items = self.max_chars = -1
        self.trip = 0
        raise EvaluationLimit(self.stopped)

    def check_clock(self) -> None:
        if self.stopped is not None or self.clock() > self.deadline:
            self.stop("time")

    def step(self, n: int) -> None:
        steps = self.steps = self.steps + n
        if steps >= self.trip:
            self.trip_hit(steps)

    def trip_hit(self, steps: int) -> None:
        if steps >= self.next_clock:
            self.next_clock = steps + CLOCK_EVERY
            self.check_clock()
        if self.stopped is not None or steps > self.max_steps:
            self.stop("steps")
        self.trip = min(self.next_clock, self.max_steps + 1)

    def read(self, size: int) -> None:
        if size > BIG_READ:
            self.check_clock()

    def will_items(self, n: int) -> None:
        if self.items + n > self.max_items:
            self.stop("list size")

    def items_add(self, n: int) -> None:
        items = self.items = self.items + n
        if items > self.max_items:
            self.stop("list size")

    def will_chars(self, n: int) -> None:
        if n > MAX_TEXT_CHARS or self.chars + n > self.max_chars:
            self.stop("text size")

    def chars_add(self, n: int) -> None:
        chars = self.chars = self.chars + n
        if n > MAX_TEXT_CHARS or chars > self.max_chars:
            self.stop("text size")


def current() -> Optional[_Budget]:
    return local.budget


def active() -> bool:
    return local.budget is not None


@contextmanager
def limit(input_rows: int = 0, clock: Callable[[], float] = time.monotonic, *, steps: Optional[int] = None,
          items: Optional[int] = None, chars: Optional[int] = None, seconds: Optional[float] = None,
          input_cells: int = 0, input_chars: int = 0) -> Iterator[_Budget]:
    """Open a budget for one run. ``steps``, ``items``, ``chars`` and ``seconds`` replace the base limits (tests use
    small ones). The allowances grow with ``input_rows`` (steps, characters), ``input_cells`` (items) and
    ``input_chars``, the characters of the input text (characters). A nested use keeps the outer budget."""
    outer = local.budget
    if outer is not None:
        yield outer
        return
    budget = _Budget(
        (STEP_BASE if steps is None else steps) + STEP_PER_ROW * input_rows,
        (ITEM_BASE if items is None else items) + ITEM_PER_CELL * input_cells,
        (CHAR_BASE if chars is None else chars) + CHAR_PER_ROW * input_rows + CHAR_PER_INPUT_CHAR * input_chars,
        SECONDS if seconds is None else seconds,
        clock,
    )
    with _engage_lock:
        ENGAGED[0] += 1
    local.budget = budget
    try:
        yield budget
    finally:
        local.budget = None
        with _engage_lock:
            ENGAGED[0] -= 1


def text_chars(rows: Iterable[dict[str, Any]]) -> int:
    """The characters of the text cells of input rows: the allowance the character limit grows by."""
    return sum(len(value) for row in rows for value in row.values() if isinstance(value, str))


def step(n: int = 1) -> None:
    budget = local.budget
    if budget is not None:
        budget.step(n)


def read(size: int) -> None:
    """A list or table of ``size`` items or rows is read: past ``BIG_READ`` the clock is checked."""
    budget = local.budget
    if budget is not None:
        budget.read(size)


def items(n: int) -> None:
    """Charge ``n`` list items, table rows or record fields that now exist."""
    budget = local.budget
    if budget is not None:
        budget.items_add(n)


def chars(n: int) -> None:
    """Charge ``n`` text or binary characters that now exist."""
    budget = local.budget
    if budget is not None:
        budget.chars_add(n)


def will_items(n: int) -> None:
    """Refuse before allocating ``n`` more items if that would pass the limit (charges nothing)."""
    budget = local.budget
    if budget is not None:
        budget.will_items(n)


def will_chars(n: int) -> None:
    """Refuse before allocating ``n`` characters if that would pass the limit (charges nothing)."""
    budget = local.budget
    if budget is not None:
        budget.will_chars(n)


def refusal_text(stop: EvaluationLimit) -> str:
    return ("This query was stopped: it needs more work than Analytics Studio allows in one run "
            f"({stop.limit} limit). Nothing was changed.")
