"""UX12.1: counts and seconds of the large-table path, for tools/large_timing.py. Drive mode only, and only with
STUDIO_DRIVE_TRACE set.

install() wraps PLAIN methods on their classes before the controller exists (never a Qt slot or property). take()
returns what happened since the last take() and starts again:
query_s = wall time in which at least one request runs on a worker; build_s = window-thread time inside the wrapped
Python methods (outermost call only). SQL statements are the calls of StoreReader.execute and DuckStore.execute; SQL a
method sends to DuckDB in another way is not counted.
"""

from __future__ import annotations

import functools
import os
import threading
import time
from collections import Counter
from typing import Any

ENV = "STUDIO_DRIVE_TRACE"
# method name -> the counter it raises per call (None: only its time is counted); a "getter:" one is counted per visual
BUILDERS = {"_store_rows_for": "getter:rows", "_visual_table_data_core": "getter:table",
            "_visual_matrix_data_core": "getter:matrix", "_scatter_data": "getter:scatter", "_store_snapshot": "snapshots",
            "_store_visual_spec": None, "_store_slot_key": None, "_ensure_wide": None, "_reset_store_requests": None}

_lock = threading.Lock()
_counts: Counter = Counter()
_times = {"query_s": 0.0, "build_s": 0.0}
_running = 0
_running_since = 0.0
_depth = threading.local()
_installed = False


def enabled() -> bool:
    return _installed


def count(key: str) -> None:
    with _lock:
        _counts[key] += 1


def _built(fn, counter: str | None):
    @functools.wraps(fn)
    def wrapped(self, *args, **kwargs):
        if counter:
            visual = args[0] if args else kwargs.get("visual_name", "")
            count(f"{counter}:{visual}" if counter.startswith("getter:") else counter)
        if threading.current_thread() is not threading.main_thread():
            return fn(self, *args, **kwargs)
        depth = getattr(_depth, "value", 0)
        _depth.value = depth + 1
        started = time.perf_counter()
        try:
            return fn(self, *args, **kwargs)
        finally:
            _depth.value = depth
            if depth == 0:
                with _lock:
                    _times["build_s"] += time.perf_counter() - started

    return wrapped


def _counted(fn, counter: str):
    @functools.wraps(fn)
    def wrapped(*args, **kwargs):
        count(counter)
        return fn(*args, **kwargs)

    return wrapped


def _queried(fn):
    @functools.wraps(fn)
    def wrapped(self):
        global _running, _running_since
        with _lock:
            if _running == 0:
                _running_since = time.perf_counter()
            _running += 1
        try:
            return fn(self)
        finally:
            with _lock:
                _running -= 1
                if _running == 0:
                    _times["query_s"] += time.perf_counter() - _running_since

    return wrapped


def install() -> None:
    """Wrap the methods (once), when the environment variable is set. Call before the controller is made."""
    global _installed
    if _installed or not os.environ.get(ENV):
        return
    from analytics_studio.controller import StudioController
    from analytics_studio.store import duck_store, route_requests

    for name, counter in BUILDERS.items():
        setattr(StudioController, name, _built(getattr(StudioController, name), counter))
    StudioController._store_submit = _counted(StudioController._store_submit, "requests")
    route_requests.StoreRouteTask.run = _queried(route_requests.StoreRouteTask.run)
    for cls in (duck_store.StoreReader, duck_store.DuckStore):
        cls.execute = _counted(cls.execute, "sql")
    _installed = True


def _new_chart_cards(window) -> int:
    """Chart cards on the page that the last take() did not see (one rebuilt twice inside a step counts once)."""
    new = 0
    stack = [window.contentItem()] if window is not None else []
    while stack:
        item = stack.pop()
        if item.objectName().startswith("chartCard_") and not item.property("_traceSeen"):
            item.setProperty("_traceSeen", True)
            new += 1
        stack.extend(item.childItems())
    return new


def take(window: Any = None) -> dict:
    """The counts and seconds since the last call."""
    global _running_since
    if not _installed:
        return {"on": False}
    cards = _new_chart_cards(window)
    with _lock:
        if _running:
            now = time.perf_counter()
            _times["query_s"] += now - _running_since
            _running_since = now
        getters = {key[len("getter:"):]: n for key, n in _counts.items() if key.startswith("getter:")}
        result = {"on": True, "requests": _counts["requests"], "sql": _counts["sql"],
                  "state_changed": _counts["state_changed"], "snapshots": _counts["snapshots"], "getters": getters,
                  "chart_cards_new": cards, "query_s": round(_times["query_s"], 3), "build_s": round(_times["build_s"], 3)}
        _counts.clear()
        _times.update(query_s=0.0, build_s=0.0)
    return result
