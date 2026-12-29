"""UX29.A2 (OI-756): a driven app quits by itself when nobody drives it any more (drive mode only).

A daemon thread, not a QTimer: it must also work when the window thread hangs. It ends the process with os._exit when the
owner process is gone, or when no request came for the idle time. Standard library only.
"""

from __future__ import annotations

import os
import sys
import threading
import time

TICK_S = 0.5
CLIENT_PATIENCE_S = 150.0  # the client's own time limit of one request (tools/studio_drive.py REQUEST_TIMEOUT_S)

_lock = threading.Lock()
_running: dict[object, float] = {}  # request token -> when its client has given up
_last_request = time.monotonic()
_socket_path: str | None = None


def request_began(token: object, timeout: float = 0.0) -> None:
    global _last_request
    with _lock:
        _last_request = time.monotonic()
        _running[token] = _last_request + max(CLIENT_PATIENCE_S, timeout + 30.0)


def request_ended(token: object) -> None:
    global _last_request
    with _lock:
        if _running.pop(token, None) is not None:
            _last_request = time.monotonic()


def remove_at_exit(socket_path: str) -> None:
    global _socket_path
    _socket_path = socket_path


def _idle_for() -> float:
    """Seconds since the last request; 0 while a request is in progress and its client still waits for it."""
    now = time.monotonic()
    with _lock:
        if any(now < until for until in _running.values()):
            return 0.0
        return now - _last_request


def _owner_gone(owner: int, is_parent: bool) -> bool:
    if is_parent:
        return os.getppid() != owner  # also true for a dead parent that nobody has reaped yet
    try:
        os.kill(owner, 0)
    except ProcessLookupError:
        return True
    except OSError:
        pass  # it exists and is not ours to signal
    return False


def _end(reason: str) -> None:
    def flush() -> None:
        try:
            print(f"DRIVE EXIT {reason}", flush=True)
            sys.stderr.flush()
            if _socket_path:
                os.unlink(_socket_path)
        except (OSError, ValueError):
            pass

    writer = threading.Thread(target=flush, daemon=True)
    writer.start()
    writer.join(1.0)
    os._exit(0)


def start(owner: int | None, idle_s: float | None) -> None:
    """Watch the owner pid and / or the idle time; with neither (an app started by hand with --drive) nothing runs."""
    global _last_request
    if owner is None and not idle_s:
        return
    _last_request = time.monotonic()
    is_parent = owner is not None and os.getppid() == owner

    def watch() -> None:
        while True:
            time.sleep(TICK_S)
            if owner is not None and _owner_gone(owner, is_parent):
                _end(f"the owner process {owner} is gone")
            if idle_s and _idle_for() >= idle_s:
                _end(f"no request for {idle_s:g} s")

    threading.Thread(target=watch, name="drive-watch", daemon=True).start()
