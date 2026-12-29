"""Drive the real Analytics Studio app from another process (like Playwright for web pages).

CLI (one command per process; the app stays up between calls):

    PYTHONPATH=. python3 tools/studio_drive.py [--out DIR] [--session FILE] start [--palette dark|light] [--project F] [--owner PID]
    PYTHONPATH=. python3 tools/studio_drive.py snapshot [--scope LOCATOR] [--json] [--all]
    PYTHONPATH=. python3 tools/studio_drive.py click LOCATOR [--double] [--right] [--offset X Y]
    PYTHONPATH=. python3 tools/studio_drive.py hover LOCATOR [--offset X Y]
    PYTHONPATH=. python3 tools/studio_drive.py type LOCATOR TEXT [--clear]
    PYTHONPATH=. python3 tools/studio_drive.py key KEYS [--on LOCATOR]
    PYTHONPATH=. python3 tools/studio_drive.py drag FROM TO
    PYTHONPATH=. python3 tools/studio_drive.py shot FILE.png [--target LOCATOR]
    PYTHONPATH=. python3 tools/studio_drive.py logs [--since TS] [--level LEVEL]
    PYTHONPATH=. python3 tools/studio_drive.py wait idle|visible|enabled|gone|log [LOCATOR] [--timeout S]
    PYTHONPATH=. python3 tools/studio_drive.py files PATH...
    PYTHONPATH=. python3 tools/studio_drive.py call NAME '{"json": "args"}'
    PYTHONPATH=. python3 tools/studio_drive.py stop

Exit 0 on ok, 1 when a command failed (the error and the closest candidates are printed), 3 when there is no session.
The app quits by itself when nobody can drive it any more. As a library: when the process that started it ends, also
after a crash or kill -9. From the command line `start` ends at once, so the limit is idle time: no request for
$STUDIO_DRIVE_IDLE_S seconds (default 900); `--owner PID` also ends the app when that process ends.

Default output folder: $STUDIO_DRIVE_OUT, else <system temp>/studio_drive. Screenshots may not go inside the repo.
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
REQUEST_TIMEOUT_S = 150.0
READY_TIMEOUT_S = 90.0
IDLE_TIMEOUT_S = 900.0  # command-line use only


class DriveError(Exception):
    def __init__(self, message: str, candidates: list[str] | None = None) -> None:
        super().__init__(message)
        self.candidates = candidates or []


def default_out() -> Path:
    return Path(os.environ.get("STUDIO_DRIVE_OUT") or Path(tempfile.gettempdir()) / "studio_drive")


def _quit_reason(session: dict[str, Any]) -> str:
    """OI-757: what the app wrote when it ended itself (analytics_studio/drive/watch.py); "" when it did not."""
    try:
        text = Path(session["log"]).read_text(encoding="utf-8", errors="replace")
    except (KeyError, OSError):
        return ""
    reasons = [line[len("DRIVE EXIT "):].strip() for line in text.splitlines() if line.startswith("DRIVE EXIT ")]
    return f" (the app quit by itself: {reasons[-1]})" if reasons else ""


class StudioDriver:
    """One running app. Use as a context manager, or call start() and stop() yourself."""

    def __init__(self, palette: str | None = None, project: str | None = None, app: str | None = None,
                 onscreen: bool = False, out: str | Path | None = None, session: str | Path | None = None,
                 owner: int | None = None, idle_s: float | None = None) -> None:
        self.palette = palette
        self.project = project
        self.app = app
        self.onscreen = onscreen
        self.out = Path(out) if out else default_out()
        self.session_file = Path(session) if session else self.out / "session.json"
        self.session: dict[str, Any] | None = None
        # OI-756: the app ends with its owner process; with no owner given and no idle limit, the owner is this process
        self.owner = owner
        self.idle_s = idle_s

    def __enter__(self) -> "StudioDriver":
        self.start()
        return self

    def __exit__(self, *exc_info: object) -> None:
        if self.session is not None:
            try:
                self.stop()
            except DriveError:
                pass

    # ------------------------------------------------------------ process
    def _command(self) -> list[str]:
        if self.app is None:
            return [sys.executable, "-m", "analytics_studio.main"]
        app = Path(self.app)
        if app.suffix == ".app":
            executables = sorted(glob.glob(str(app / "Contents" / "MacOS" / "*")))
            if not executables:
                raise DriveError(f"no executable inside {app}")
            return [executables[0]]
        return [str(app)]

    def start(self) -> dict[str, Any]:
        self.out.mkdir(parents=True, exist_ok=True)
        socket_name = f"sd{os.getpid()}x{uuid.uuid4().hex[:6]}"
        log_path = self.out / "app.log"
        command = [*self._command(), "--drive", "--drive-socket", socket_name]
        if self.palette:
            command += ["--drive-palette", self.palette]
        if self.project:
            command.append(str(Path(self.project).resolve()))
        env = os.environ.copy()
        env["PYTHONPATH"] = str(ROOT) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        owner = self.owner if self.owner is not None or self.idle_s else os.getpid()
        for flag, name, value in (("--drive-owner", "STUDIO_DRIVE_OWNER", owner), ("--drive-idle", "STUDIO_DRIVE_IDLE", self.idle_s)):
            env.pop(name, None)
            if not value:
                continue
            if self.app is None:
                command += [flag, str(value)]
            else:
                env[name] = str(value)  # an older build would read an unknown flag as the project to open
        if self.onscreen:
            print("warning: --onscreen shows the app on the user's screen; only with the user's OK", file=sys.stderr)
        else:
            env["QT_QPA_PLATFORM"] = "offscreen"
        with log_path.open("w", encoding="utf-8") as log:
            process = subprocess.Popen(command, cwd=str(ROOT), env=env, stdout=log, stderr=subprocess.STDOUT,
                                       start_new_session=True)
        deadline = time.monotonic() + READY_TIMEOUT_S
        full_name = None
        while time.monotonic() < deadline and full_name is None:
            text = log_path.read_text(encoding="utf-8", errors="replace") if log_path.exists() else ""
            for line in text.splitlines():
                if line.startswith("DRIVE READY "):
                    full_name = line[len("DRIVE READY "):].strip()
                    break
            if full_name is None:
                if process.poll() is not None:
                    raise DriveError(f"the app exited with code {process.returncode}; see {log_path}")
                time.sleep(0.2)
        if full_name is None:
            process.kill()
            raise DriveError(f"the app did not report DRIVE READY within {READY_TIMEOUT_S:g} s; see {log_path}")
        self.session = {"pid": process.pid, "socket": full_name, "palette": self.palette, "log": str(log_path),
                        "out": str(self.out), "app": self.app or "python -m analytics_studio.main",
                        "onscreen": self.onscreen, "started": time.time()}
        self.session_file.parent.mkdir(parents=True, exist_ok=True)
        self.session_file.write_text(json.dumps(self.session, indent=2), encoding="utf-8")
        return self.session

    def _load(self) -> dict[str, Any]:
        if self.session is None:
            if not self.session_file.exists():
                raise FileNotFoundError(self.session_file)
            self.session = json.loads(self.session_file.read_text(encoding="utf-8"))
        return self.session

    def stop(self) -> dict[str, Any]:
        session = self._load()
        result: dict[str, Any] = {}
        try:
            result = self.request("stop")
        except DriveError as exc:
            result = {"stop_error": str(exc)}
        exit_code = _wait_for_exit(session["pid"], 10.0)
        result["exit_code"] = exit_code
        self.session = None
        return result

    # ------------------------------------------------------------ protocol
    def request(self, cmd: str, **args: Any) -> Any:
        session = self._load()
        message = {"id": uuid.uuid4().int % 10**9, "cmd": cmd, **args, "sent": time.time()}
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(max(REQUEST_TIMEOUT_S, float(args.get("timeout") or 0) + 30.0))  # a wait may outlast the normal cap
            try:
                sock.connect(session["socket"])
            except OSError as exc:
                raise DriveError(f"cannot reach the app at {session['socket']}{_quit_reason(session)}: {exc}") from exc
            sock.sendall((json.dumps(message) + "\n").encode("utf-8"))
            buffer = b""
            while b"\n" not in buffer:
                chunk = sock.recv(65536)
                if not chunk:
                    raise DriveError("the app closed the connection without replying")
                buffer += chunk
        reply = json.loads(buffer.split(b"\n", 1)[0].decode("utf-8"))
        if not hasattr(self, "driver_log"):
            self.driver_log = []
        # (when the reply arrived, the server's own reading time or None for a non-read, the wait for the window thread)
        self.driver_log.append((time.monotonic(), reply.get("driver_s"), float(reply.get("wait_s") or 0.0)))
        for entry in reply.get("new_logs", []):
            _append_journey(session, entry)
        if not reply.get("ok"):
            raise DriveError(reply.get("error") or "command failed", reply.get("candidates"))
        return reply.get("result")

    def snapshot(self, scope: str | None = None, all: bool = False, findings: bool = True,
                 json: bool = False, contrast: bool = True) -> dict[str, Any]:
        return self.request("snapshot", scope=scope, all=all, findings=findings, json=json, contrast=contrast)

    def click(self, locator: str, double: bool = False, button: str = "left",
              modifiers: list[str] | None = None, offset: tuple[int, int] | None = None) -> dict[str, Any]:
        """Click the target; `offset` (x, y) is from the target's top-left corner (default: its centre)."""
        extra = {"offset": [int(offset[0]), int(offset[1])]} if offset is not None else {}
        return self.request("click", locator=locator, double=double, button=button, modifiers=modifiers or [], **extra)

    def hover(self, locator: str, offset: tuple[int, int] | None = None) -> dict[str, Any]:
        """Move the mouse over the target (no button); `offset` (x, y) is from its top-left corner."""
        extra = {"offset": [int(offset[0]), int(offset[1])]} if offset is not None else {}
        return self.request("hover", locator=locator, **extra)

    def type(self, locator: str, text: str, clear: bool = False) -> dict[str, Any]:
        return self.request("type", locator=locator, text=text, clear=clear)

    def key(self, keys: str, on: str | None = None) -> dict[str, Any]:
        return self.request("key", keys=keys, on=on)

    def drag(self, source: str, destination: str) -> dict[str, Any]:
        return self.request("drag", **{"from": source, "to": destination})

    def scroll(self, locator: str, dy: int = -120, dx: int = 0) -> dict[str, Any]:
        return self.request("scroll", locator=locator, dy=dy, dx=dx)

    def resize(self, width: int, height: int, target: str | None = None) -> dict[str, Any]:
        return self.request("resize", width=width, height=height, target=target)

    def shot(self, path: str | Path, target: str | None = None) -> dict[str, Any]:
        return self.request("shot", path=str(Path(path).resolve()), target=target)

    def logs(self, since: float | None = None, level: str | None = None) -> list[dict[str, Any]]:
        return self.request("logs", since=since, level=level)["entries"]

    def wait(self, what: str, locator: str | None = None, timeout: float = 10.0) -> dict[str, Any]:
        return self.request("wait", what=what, locator=locator, timeout=timeout)

    def files(self, *paths: str | Path) -> dict[str, Any]:
        return self.request("files", paths=[str(Path(p).resolve()) for p in paths])

    def pq_state(self, max_rows: int = 200, full: bool = False) -> dict[str, Any]:
        """READ-ONLY: the open Power Query editor's columns, types, cells, steps, formula bar and count label."""
        return self.request("pq_state", max_rows=max_rows, full=full)

    def call(self, name: str, args: Any = None) -> dict[str, Any]:
        return self.request("call", name=name, args=args if args is not None else {})


def _wait_for_exit(pid: int, seconds: float) -> int | None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            done, status = os.waitpid(pid, os.WNOHANG)
        except ChildProcessError:
            done, status = 0, 0
        if done:
            return os.waitstatus_to_exitcode(status) if hasattr(os, "waitstatus_to_exitcode") else status
        try:
            os.kill(pid, 0)
        except OSError:
            return None
        time.sleep(0.2)
    try:
        os.kill(pid, 9)
    except OSError:
        pass
    return None


def _append_journey(session: dict[str, Any], entry: dict[str, Any]) -> None:
    journey = Path(session["out"]) / "journey.log"
    with journey.open("a", encoding="utf-8") as handle:
        handle.write(f"{entry['ts']:.3f} {entry['level']:<8} {entry['source']:<8} {entry['text']}\n")


# ------------------------------------------------------------ CLI

def _print(value: Any) -> None:
    print(json.dumps(value, indent=2, default=str))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", help="output folder (default $STUDIO_DRIVE_OUT or <temp>/studio_drive)")
    parser.add_argument("--session", help="session file (default <out>/session.json)")
    sub = parser.add_subparsers(dest="command", required=True)

    start = sub.add_parser("start")
    start.add_argument("--app", help="path to a .app bundle or to a python interpreter (default: this python)")
    start.add_argument("--palette", choices=["dark", "light"])
    start.add_argument("--project")
    start.add_argument("--onscreen", action="store_true")
    start.add_argument("--owner", type=int, help="the app also quits when this process ends")

    snap = sub.add_parser("snapshot")
    snap.add_argument("--scope")
    snap.add_argument("--json", action="store_true")
    snap.add_argument("--all", action="store_true")
    snap.add_argument("--no-findings", action="store_true")

    click = sub.add_parser("click")
    click.add_argument("locator")
    click.add_argument("--double", action="store_true")
    click.add_argument("--right", action="store_true")
    click.add_argument("--modifier", action="append", default=[])
    click.add_argument("--offset", nargs=2, type=int, metavar=("X", "Y"), help="from the target's top-left corner")

    hover = sub.add_parser("hover")
    hover.add_argument("locator")
    hover.add_argument("--offset", nargs=2, type=int, metavar=("X", "Y"), help="from the target's top-left corner")

    typ = sub.add_parser("type")
    typ.add_argument("locator")
    typ.add_argument("text")
    typ.add_argument("--clear", action="store_true")

    key = sub.add_parser("key")
    key.add_argument("keys")
    key.add_argument("--on")

    drag = sub.add_parser("drag")
    drag.add_argument("source")
    drag.add_argument("destination")

    scroll = sub.add_parser("scroll")
    scroll.add_argument("locator")
    scroll.add_argument("--dy", type=int, default=-120)
    scroll.add_argument("--dx", type=int, default=0)

    resize = sub.add_parser("resize")
    resize.add_argument("width", type=int)
    resize.add_argument("height", type=int)
    resize.add_argument("--target", help="a window=<title> locator; default is the main window")

    shot = sub.add_parser("shot")
    shot.add_argument("file")
    shot.add_argument("--target")

    logs = sub.add_parser("logs")
    logs.add_argument("--since", type=float)
    logs.add_argument("--level", choices=["debug", "info", "warning", "error", "critical"])

    wait = sub.add_parser("wait")
    wait.add_argument("what", choices=["idle", "visible", "enabled", "gone", "log"])
    wait.add_argument("locator", nargs="?")
    wait.add_argument("--timeout", type=float, default=10.0)

    files = sub.add_parser("files")
    files.add_argument("paths", nargs="+")

    call = sub.add_parser("call")
    call.add_argument("name")
    call.add_argument("args", nargs="?", default="{}")

    sub.add_parser("stop")

    ns = parser.parse_args(argv)
    out = Path(ns.out) if ns.out else default_out()
    session_file = Path(ns.session) if ns.session else out / "session.json"

    if ns.command == "start":
        try:
            idle_s = float(os.environ.get("STUDIO_DRIVE_IDLE_S") or IDLE_TIMEOUT_S)
        except ValueError:
            idle_s = 0.0
        if not idle_s > 0:  # without a limit nothing would ever end an app that the command line started
            print("error: STUDIO_DRIVE_IDLE_S must be a number of seconds, more than 0", file=sys.stderr)
            return 1
        driver = StudioDriver(palette=ns.palette, project=ns.project, app=ns.app, onscreen=ns.onscreen, out=out,
                              session=session_file, owner=ns.owner, idle_s=idle_s)
        try:
            session = driver.start()
        except DriveError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        _print(session)
        return 0

    if not session_file.exists():
        print(f"no session at {session_file}; run start first", file=sys.stderr)
        return 3
    driver = StudioDriver(out=out, session=session_file)
    try:
        if ns.command == "snapshot":
            result = driver.snapshot(scope=ns.scope, all=ns.all, findings=not ns.no_findings, json=ns.json)
            if ns.json:
                _print(result)
            else:
                print(result["text"])
                print(f"windows {result['windows']}, nodes {result['nodes']}, counts {json.dumps(result['counts'])}",
                      file=sys.stderr)
            return 0
        if ns.command == "click":
            result = driver.click(ns.locator, double=ns.double, button="right" if ns.right else "left",
                                  modifiers=ns.modifier, offset=tuple(ns.offset) if ns.offset else None)
        elif ns.command == "hover":
            result = driver.hover(ns.locator, offset=tuple(ns.offset) if ns.offset else None)
        elif ns.command == "type":
            result = driver.type(ns.locator, ns.text, clear=ns.clear)
        elif ns.command == "key":
            result = driver.key(ns.keys, on=ns.on)
        elif ns.command == "drag":
            result = driver.drag(ns.source, ns.destination)
        elif ns.command == "scroll":
            result = driver.scroll(ns.locator, dy=ns.dy, dx=ns.dx)
        elif ns.command == "resize":
            result = driver.resize(ns.width, ns.height, target=ns.target)
        elif ns.command == "shot":
            result = driver.shot(ns.file, target=ns.target)
        elif ns.command == "logs":
            result = driver.request("logs", since=ns.since, level=ns.level)
        elif ns.command == "wait":
            result = driver.wait(ns.what, ns.locator, timeout=ns.timeout)
        elif ns.command == "files":
            result = driver.files(*ns.paths)
        elif ns.command == "call":
            result = driver.call(ns.name, json.loads(ns.args))
        else:
            result = driver.stop()
        _print(result)
        return 0
    except DriveError as exc:
        print(f"error: {exc}", file=sys.stderr)
        for candidate in exc.candidates:
            print(f"  closest: {candidate}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
