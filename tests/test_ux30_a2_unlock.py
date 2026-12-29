"""UX30.A2 OI-762: the Data type box and Apply stay open where a second Change Type is answered; driven through the real
controls. The cells are the file's own texts. OI-485: after a re-open only the one column is detected, once."""
from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parent))
from ux28_b4_large_pair import column, pair, settle  # noqa: E402

from analytics_studio.store import type_detect  # noqa: E402

CSV = "V,Q\n007,1\n008,2\n010,3\n011,4\n"
FILE = ["007", "008", "010", "011"]


def _type(app, c, kind):
    assert c.setColumnType("V", kind), c.statusMessage
    settle(app, c)


def test_the_lock_is_open_only_where_a_second_type_answers(tmp_path):
    app, _small, large = pair(CSV)
    assert large.keepTopStoreRows(large._active_source_id, 3), large.statusMessage
    settle(app, large)
    _type(app, large, "whole_number")
    assert large.storeConvertedColumns == []  # Undo's table is there
    emitted = []
    large.storeConvertedChanged.connect(lambda: emitted.append(1))
    assert large._save_to(tmp_path / "p.npa"), large.statusMessage
    assert large.storeConvertedColumns == ["V"] and emitted  # other steps before it and that table gone: refused


def test_after_a_reopen_one_column_is_detected_once(tmp_path):
    app, _small, large = pair(CSV)
    _type(app, large, "whole_number")
    assert large._save_to(tmp_path / "p.npa") and large.open_project_path(tmp_path / "p.npa"), large.statusMessage
    settle(app, large)
    assert large.storeConvertedColumns == []
    seen = []
    real = type_detect.detect_column_types

    def spy(view, table, **rules):
        seen.append([name for name, _ in view.columns(table)])
        return real(view, table, **rules)

    with patch.object(type_detect, "detect_column_types", spy):
        _type(app, large, "text")
    assert column(app, large, "V") == FILE
    assert seen == [["V"]]
