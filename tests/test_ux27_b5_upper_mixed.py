"""UX27.B5 OI-519 (2): Uppercase on an appended mixed column makes the number an error cell, as Power BI does."""
import json
from pathlib import Path
from unittest.mock import patch

from test_ux22_a2_mixed import (  # noqa: F401  (studio is a fixture)
    MIXED, AppendQueriesDialog, QDialog, TransformDataDialog, _edit, _import, _source, studio,
)
from analytics_studio.transformations import apply_transformations, validate_steps
from analytics_studio.file_import import ImportCandidate
from analytics_studio.mixed_columns import MixedNumber
from decimal import Decimal

PBI = json.loads((Path(__file__).with_name("ux27_b5_pbi_fixtures.json")).read_text())["OI-519_2"]["answer"]
UPPER = {"op": "uppercase_text", "column": "c"}


def test_uppercase_after_append(tmp_path, studio):
    c = studio()
    source_id = _source(tmp_path, c)
    _edit(c, [MIXED])
    other = tmp_path / "other.csv"
    other.write_text("a,n,k,c\n20,1,k,y\n", encoding="utf-8")
    _import(c, other)
    c.selectTable(source_id)
    before = set(c._loaded_candidates)

    def accept(dialog):
        dialog._accept_query()
        return QDialog.DialogCode.Accepted

    with patch.object(AppendQueriesDialog, "exec", new=accept):
        assert c.append_queries_dialog(), c.statusMessage
    child = next(key for key in c._loaded_candidates if key not in before)
    c.selectTable(child)
    steps, shown = [], []

    def keep(dialog):
        steps.extend(dialog._steps)
        shown.extend(getattr(row["c"], "message", row["c"]) for row in dialog._preview_candidate.rows)

    _edit(c, [UPPER], check=keep)
    loaded = [row["c"] for row in c._loaded_candidates[child].rows]
    print("RUN steps", steps, "preview", shown, "loaded", loaded)
    assert shown == [PBI, "X", "X", "Y"]
    assert loaded == [None, "X", "X", "Y"]  # an error cell loads as empty
    c.refresh_all_sources()
    assert [row["c"] for row in c._loaded_candidates[child].rows] == loaded, c.statusMessage


def test_a_saved_step_keeps_the_number_as_text():
    source = ImportCandidate(kind="csv", headers=["c"], rows=[{"c": MixedNumber(Decimal(2))}, {"c": "x"}], options={}, notices=[])
    result = apply_transformations(source, validate_steps([UPPER]))
    assert [row["c"] for row in result.rows] == ["2", "X"]
