"""UX29.A2 OI-756: a driven app quits by itself when its owner process is gone, or (CLI use) after an idle time.

Each test starts its own app, and in a `finally` kills only the pids it started itself."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# starts a driven app, writes its pid, then does what argv[2] says
CHILD = """
import json, sys, time
from pathlib import Path
sys.path.insert(0, "tools")
from studio_drive import StudioDriver
out = Path(sys.argv[1])
d = StudioDriver(out=out, session=out / "session.json")
d.start()
(out / "pid").write_text(str(d.session["pid"]))
if sys.argv[2] == "hang":
    time.sleep(600)
"""


def _env(**extra: str) -> dict[str, str]:
    env = os.environ.copy()
    env.update(QT_QPA_PLATFORM="offscreen", PYTHONPATH=str(ROOT), PYTHONDONTWRITEBYTECODE="1")
    env.pop("STUDIO_DRIVE_IDLE_S", None)
    env.update(extra)
    return env


def _alive(pid: int) -> bool:
    """True while the process runs; a zombie (ended, not yet reaped) counts as gone."""
    done = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True)
    state = done.stdout.strip()
    return bool(state) and not state.startswith("Z")


def _gone_within(pid: int, seconds: float) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if not _alive(pid):
            return True
        time.sleep(0.2)
    return not _alive(pid)


def _kill(pid: int | None) -> None:
    if pid and _alive(pid):
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass


def _wait_pid(out: Path, child: subprocess.Popen) -> int:
    deadline = time.monotonic() + 100
    while time.monotonic() < deadline:
        path = out / "pid"
        if path.exists() and path.read_text():
            return int(path.read_text())
        if child.poll() is not None and not path.exists():
            break
        time.sleep(0.2)
    raise AssertionError(f"the child did not start an app: exit {child.poll()}")


class DriveExitTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory(prefix="ux29a2_")
        self.addCleanup(temp.cleanup)
        self.out = Path(temp.name)

    def _child(self, mode: str) -> tuple[subprocess.Popen, int]:
        child = subprocess.Popen([sys.executable, "-c", CHILD, str(self.out), mode], cwd=ROOT, env=_env())
        try:
            return child, _wait_pid(self.out, child)
        except BaseException:
            _kill(child.pid)
            raise

    def test_app_ends_when_its_driver_is_killed(self) -> None:
        child, app = self._child("hang")
        try:
            os.kill(child.pid, signal.SIGKILL)
            child.wait(timeout=10)
            self.assertTrue(_gone_within(app, 15), f"app {app} still runs after its driver was killed")
        finally:
            _kill(child.pid)
            _kill(app)

    def test_app_ends_when_its_driver_exits_without_stop(self) -> None:
        child, app = self._child("exit")
        try:
            self.assertEqual(child.wait(timeout=30), 0)
            self.assertTrue(_gone_within(app, 15), f"app {app} still runs after its driver exited")
        finally:
            _kill(child.pid)
            _kill(app)

    def _cli(self, *args: str, **env: str) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(ROOT / "tools" / "studio_drive.py"), "--out", str(self.out), *args],
                              cwd=ROOT, env=_env(**env), capture_output=True, text=True, timeout=150)

    def test_cli_app_ends_after_the_idle_time(self) -> None:
        app = None
        try:
            done = self._cli("start", STUDIO_DRIVE_IDLE_S="5")
            self.assertEqual(done.returncode, 0, done.stderr)
            app = json.loads(done.stdout)["pid"]
            self.assertTrue(_alive(app), "the app must outlive the CLI start process")
            # a wait longer than the idle time is a request in progress, not idle
            waited = self._cli("wait", "visible", "name=noSuchItemEver", "--timeout", "8")
            self.assertIn("timed out", (waited.stdout + waited.stderr).lower())
            self.assertTrue(_alive(app), "the app quit during a long wait")
            self.assertTrue(_gone_within(app, 20), f"app {app} still runs after the idle time")
            later = self._cli("snapshot")  # OI-757: the next command says why the app is not there
            self.assertIn("quit by itself: no request for 5 s", later.stdout + later.stderr)
        finally:
            _kill(app)

    def test_cli_refuses_an_idle_time_of_zero(self) -> None:
        done = self._cli("start", STUDIO_DRIVE_IDLE_S="0")
        app = json.loads(done.stdout)["pid"] if done.returncode == 0 else None
        try:
            self.assertEqual(done.returncode, 1, done.stdout)
            self.assertIn("more than 0", done.stderr)
        finally:
            _kill(app)

    def test_cli_owner(self) -> None:
        app = None
        owner = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"])
        try:
            done = self._cli("start", "--owner", str(owner.pid))
            self.assertEqual(done.returncode, 0, done.stderr)
            app = json.loads(done.stdout)["pid"]
            time.sleep(4)
            self.assertTrue(_alive(app))
            owner.kill()
            owner.wait(timeout=10)
            self.assertTrue(_gone_within(app, 15), f"app {app} still runs after --owner ended")
        finally:
            _kill(owner.pid)
            _kill(app)

    def test_app_stays_while_its_owner_lives(self) -> None:
        sys.path.insert(0, str(ROOT / "tools"))
        from studio_drive import StudioDriver

        driver = StudioDriver(out=self.out)
        os.environ["STUDIO_DRIVE_IDLE_S"] = "3"  # an owner, so the idle limit does not apply
        try:
            driver.start()
            app = driver.session["pid"]
        finally:
            os.environ.pop("STUDIO_DRIVE_IDLE_S", None)
        try:
            driver.wait("idle", timeout=30)
            time.sleep(8)
            self.assertTrue(_alive(app), "the app quit although its owner lives")
            self.assertTrue(driver.snapshot()["nodes"])
            driver.stop()
            self.assertTrue(_gone_within(app, 15))
        finally:
            _kill(app)


if __name__ == "__main__":
    unittest.main()
