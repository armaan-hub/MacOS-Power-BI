"""UX20.A3 OI-216: the column profile the Data view asks for is computed once per table version, not once per signal.

Expected values: plain Python on the synthetic rows.
"""

from __future__ import annotations

import threading
import time
from collections import Counter
from pathlib import Path
from unittest.mock import patch

from PySide6.QtWidgets import QApplication

from analytics_studio import file_import
from analytics_studio.controller import StudioController
from analytics_studio.store import duck_store
from tests.test_controller_store_remove_column_menu import FIXTURES, Window  # noqa: F401
from tests.test_controller_store_remove_column import no_blocking_dialogs, qapp  # noqa: F401

ROWS = 100_000


def _rows():
    return [(i, f"R{i % 4}", i % 97) for i in range(ROWS)]


def test_the_load_asks_each_profile_statement_once(qapp: QApplication, tmp_path: Path) -> None:
    path = tmp_path / "big.csv"
    path.write_text("Id,Region,Amount\n" + "".join(f"{a},{b},{c}\n" for a, b, c in _rows()), encoding="utf-8")
    controller = StudioController()
    controller._effective_app_data_dir = lambda: str(tmp_path / "appdata")  # type: ignore[method-assign]
    (tmp_path / "appdata").mkdir()
    window = Window(controller)

    class LargeDialog:  # the Load button of the large-file preview
        def __init__(self, source, **_kwargs) -> None:
            self.candidate = None
            self.selected_action = "load"
            self.large_request = {"path": str(Path(source).resolve()), "kind": "csv",
                                  "options": {"delimiter": ",", "has_header": True}, "limit_kind": "rows"}

        def exec(self) -> int:
            return 1

    seen: list[str] = []
    original = duck_store._validate_select

    def counting(cursor, sql):
        if threading.current_thread() is threading.main_thread():
            seen.append(sql)
        return original(cursor, sql)

    with patch.object(duck_store, "_validate_select", counting), \
            patch.object(file_import, "MAX_DATA_ROWS", 500), \
            patch("analytics_studio.import_preview_dialog.FileImportPreviewDialog", new=LargeDialog), \
            patch.object(type(controller), "_run_store_summary_dialog", lambda self, candidate: None):
        assert controller._import_file_path(path) is True
        deadline = time.monotonic() + 100
        while controller._large_import_job is not None:
            assert time.monotonic() < deadline, controller.statusMessage
            qapp.processEvents()
            time.sleep(0.01)
        window.process()

    # a profile statement is one that groups the whole column; each one must run once, however often the view asks
    profile = Counter(sql for sql in seen if "__pv_c" in sql or ("COUNT(*) >= " in sql))
    print(f"window-thread statements {len(seen)}, profile statements {sum(profile.values())}, repeats {profile}")
    assert profile, "the Data view asked for a profile"
    assert max(profile.values()) == 1, profile

    first = controller.profileColumn("Id")
    assert (first["rowCount"], first["distinctCount"], first["uniqueCount"]) == (ROWS, ROWS, ROWS)
    assert [t["value"] for t in first["topValues"]] == sorted(str(i) for i in range(ROWS))[:5]
    region = controller.profileColumn("Region")
    assert [(t["value"], t["count"]) for t in region["topValues"]] == [(f"R{i}", ROWS // 4) for i in range(4)]
    amounts = Counter(str(c) for _, _, c in _rows())
    assert [(t["value"], t["count"]) for t in controller.profileColumn("Amount")["topValues"]] == \
        sorted(amounts.items(), key=lambda kv: (-kv[1], kv[0]))[:5]
    # the kept answer is a copy: a caller cannot spoil it
    region["topValues"].clear()
    assert len(controller.profileColumn("Region")["topValues"]) == 4
    # a changed table is read again: one appended row (Id is new, Region R0, Amount 0)
    table = controller._active_store_candidate.store_table
    owner = controller._project_store.store
    values = {"Id": ROWS, "Region": "R0", "Amount": 0}
    extra = [str(values[name]) if kind == "text" else values[name] for name, kind in owner.columns(table)]
    controller._project_store.call(lambda store: store.append_rows(table, [extra]))
    assert controller.profileColumn("Id")["rowCount"] == ROWS + 1
    assert controller.profileColumn("Region")["topValues"][0] == {"value": "R0", "count": ROWS // 4 + 1}
    window.close()
    controller._close_project_store()
