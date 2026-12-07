"""The one clock of the M engine (CLK1).

Every clock function (``DateTime.LocalNow``, ``DateTimeZone.UtcNow``, ``DateTime.FixedLocalNow``, every ``IsIn*`` and
``FromFileTime``) reads the time through this module and nowhere else.

Rules (measured on the Power BI guest, zone +05:30 with no DST, 2026-12-07):

* ONE sample per query evaluation. ``begin_evaluation()`` takes it at the top-level entry of an evaluation and every
  clock function of that evaluation uses the same instant. Power BI's ``LocalNow`` and ``FixedLocalNow`` differ by
  0.03 to 6 seconds between calls, which is not reproducible, so this engine gives them the same sample. A nested
  ``begin_evaluation()`` keeps the outer sample.
* Values keep 100 ns ticks. The zone is the machine's local zone at that instant (``local_offset_minutes``).
* Outside an evaluation a clock function takes a fresh sample on each call.
* ``freeze(local_datetime, offset_minutes)`` is a context manager for tests: while it is open every sample is that
  wall clock in that zone.

Ticks follow the DateTime convention of the engine: 100 ns since 0001-01-01T00:00:00.
"""

from __future__ import annotations

import contextlib
import datetime as _dt
import threading
import time
from dataclasses import dataclass
from typing import Iterator, Optional

TICKS_PER_MINUTE = 600_000_000
# ticks from 0001-01-01 to 1970-01-01 (the Unix epoch)
EPOCH_TICKS = (_dt.date(1970, 1, 1).toordinal() - 1) * 864_000_000_000
# ticks from 0001-01-01 to 1601-01-01 (the Windows file time epoch)
FILETIME_EPOCH_TICKS = (_dt.date(1601, 1, 1).toordinal() - 1) * 864_000_000_000


@dataclass(frozen=True)
class Sample:
    utc_ticks: int          # the instant, UTC ticks since 0001-01-01
    offset_minutes: int     # the zone offset at that instant


class _State(threading.local):
    def __init__(self) -> None:
        self.depth = 0
        self.sample: Optional[Sample] = None
        self.frozen: Optional[Sample] = None


_state = _State()


def _machine_offset_minutes(utc_ticks: int) -> int:
    """The machine's zone offset at a UTC instant (the zone rules of the platform; DST at that instant is a guess).

    An instant before 1970-01-01 gets the offset the zone has at 1970-01-01 (guess): the platform's pre-standard local
    mean time (e.g. +03:41 for Asia/Dubai) is not used."""
    if utc_ticks < EPOCH_TICKS:
        utc_ticks = EPOCH_TICKS
    epoch_seconds = (utc_ticks - EPOCH_TICKS) // 10_000_000
    try:
        return int(time.localtime(epoch_seconds).tm_gmtoff // 60)
    except (OverflowError, OSError, ValueError):
        return int(time.localtime().tm_gmtoff // 60)


def _take() -> Sample:
    """A fresh reading of the machine clock, in 100 ns ticks."""
    utc_ticks = EPOCH_TICKS + time.time_ns() // 100
    return Sample(utc_ticks, _machine_offset_minutes(utc_ticks))


def current() -> Sample:
    """The sample every clock function of this evaluation uses."""
    if _state.frozen is not None:
        return _state.frozen
    if _state.sample is not None:
        return _state.sample
    return _take()


def now_ticks() -> int:
    """The UTC instant of the current sample, in ticks since 0001-01-01."""
    return current().utc_ticks


def local_offset_minutes(utc_ticks: int) -> int:
    """The zone offset at a UTC instant: the frozen offset under ``freeze``, else the machine's zone."""
    if _state.frozen is not None:
        return _state.frozen.offset_minutes
    return _machine_offset_minutes(utc_ticks)


@contextlib.contextmanager
def begin_evaluation() -> Iterator[Sample]:
    """Open one evaluation: the outermost use takes the sample, nested uses keep it."""
    if _state.depth == 0:
        _state.sample = _take()
    _state.depth += 1
    try:
        yield current()
    finally:
        _state.depth -= 1
        if _state.depth == 0:
            _state.sample = None


@contextlib.contextmanager
def freeze(local_wall: "int | _dt.datetime", offset_minutes: int) -> Iterator[Sample]:
    """Test helper: every clock reading is the wall clock ``local_wall`` (ticks since 0001-01-01, or a datetime) in the
    zone ``offset_minutes`` while the block is open. Ticks keep the 100 ns digits a datetime cannot hold."""
    local_ticks = local_wall if isinstance(local_wall, int) else _ticks_of(local_wall)
    sample = Sample(local_ticks - offset_minutes * TICKS_PER_MINUTE, offset_minutes)
    previous = _state.frozen
    _state.frozen = sample
    try:
        yield sample
    finally:
        _state.frozen = previous


def _ticks_of(value: _dt.datetime) -> int:
    delta = value - _dt.datetime(1, 1, 1)
    return (delta.days * 86_400 + delta.seconds) * 10_000_000 + delta.microseconds * 10
