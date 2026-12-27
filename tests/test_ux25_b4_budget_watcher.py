"""UX25.B4 OI-529 (a): the budget watcher has ended when cancel() returns, with and without a cancel event."""
from __future__ import annotations

import threading

import pytest

from analytics_studio.store import dax_route


@pytest.mark.parametrize("cancel_event", [None, threading.Event()], ids=["no cancel event", "cancel event"])
def test_cancel_leaves_no_watcher_thread(cancel_event):
    for _ in range(20):
        budget = dax_route._Budget(lambda: None, 3600.0, cancel_event)
        budget.start()
        budget.cancel()
        assert not budget._thread.is_alive()
