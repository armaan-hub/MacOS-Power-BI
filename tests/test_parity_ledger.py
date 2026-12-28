"""Every answer saved from Power BI Desktop is replayed against the local engine on each test run.

``tools/parity_check.py`` owns the replay and the baseline of locked items (``tools/parity/baseline.json.gz``).  A locked
item that stops matching, any difference from Power BI, or an engine crash fails the suite; items Power BI answers but
the engine still refuses are the work list in ``PARITY_LEDGER.md`` and do not fail it.  A difference listed in
``tools/parity/known_diffs.json`` with the app's recorded answer is a known-diff and does not fail it either; an unlisted difference,
a listed one whose answer changed, and a crash do.
"""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

from tools import parity_check


def _replay() -> tuple[list, dict]:
    dax_rows = parity_check.replay_dax()
    table_rows, digests, _notes = parity_check.replay_tables()
    return dax_rows + table_rows, digests


def replay_once_per_run() -> tuple[list, dict]:
    """With --dist worksteal the tests of the class land on several workers: one replays under a file lock and the
    others read its answer (UX21.B3 OI-435).  The file is named by the run and the parent process: a later run, and a
    child pytest that inherits the run id, compute their own.  The parent removes it when its session ends."""
    run = os.environ.get("PYTEST_XDIST_TESTRUNUID")
    owner = os.environ.get("AS_XDIST_WORKER_PID")  # set by conftest in an xdist worker; its child pytests inherit it
    if not run or owner not in (None, str(os.getpid())):
        return _replay()  # a child pytest of a worker shares no file with its sibling (OI-506)
    import fcntl

    kept = Path(tempfile.gettempdir()) / f"as-parity-replay-{run}-{os.getppid()}.json"
    with open(kept.with_suffix(".lock"), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)  # released when the file is closed, also when the holder dies
        if kept.exists():
            results, digests = json.loads(kept.read_text("utf-8"))
        else:
            results, digests = _replay()
            part = kept.with_suffix(".part")
            part.write_text(json.dumps([results, digests]), "utf-8")
            part.replace(kept)
    return results, digests


class ParityLedgerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.baseline = parity_check.load_baseline()
        cls.results, cls.digests = replay_once_per_run()

    def test_every_battery_has_saved_power_bi_answers(self) -> None:
        self.assertEqual([r for r in self.results if r["status"] == "NOT-FROZEN"], [])

    def test_no_difference_from_power_bi_and_no_crash(self) -> None:
        bad = [f"{r['id']}: Power BI {r['powerbi'][:40]} vs app {r['ours'][:60]}" for r in self.results if r["status"] in {"DIFF", "CRASH"}]
        self.assertEqual(bad, [])

    def test_known_diffs_listed_rows_exist_and_are_never_locked(self) -> None:
        known = parity_check.load_known_diffs()
        ids = {r["id"] for r in self.results}
        self.assertEqual([i for i in known if i not in ids], [])
        self.assertEqual([i for i in known if i in set(self.baseline["locked"])], [])

    def test_locked_items_still_match(self) -> None:
        locked = set(self.baseline["locked"])
        self.assertGreater(len(locked), 0)
        regressions = [f"{r['id']} ({r['status']})" for r in self.results if r["id"] in locked and r["status"] not in {"match", "error-vs-refusal"}]
        self.assertEqual(regressions, [])

    def test_imported_tables_are_unchanged(self) -> None:
        for name, digest in self.digests.items():
            self.assertEqual(self.baseline.get("import_digests", {}).get(name, digest), digest, name)


if __name__ == "__main__":
    unittest.main()
