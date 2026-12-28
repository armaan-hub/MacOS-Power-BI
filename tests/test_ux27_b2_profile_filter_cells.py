"""UX27.B2 OI-721: after Sort on an XML table, column profile and filter value list show what the preview cells show.
Expected values are plain Python on the synthetic rows: 1.50 and 1.5 are one number, TRUE and true one logical."""
from __future__ import annotations

from decimal import Decimal

from PySide6.QtCore import Qt

from analytics_studio.file_import import parse_file

from tests.test_ux25_b2_writers import add, app, edit, studio  # noqa: F401

ROWS = [("a", "1.50", "TRUE"), ("b", "1.5", "false"), ("c", "20.00", "true")]


def test_profile_and_filter_list_count_values_not_loaded_text(studio, tmp_path) -> None:
    path = tmp_path / "t.xml"
    path.write_text("<rows>" + "".join(f"<row><Id>{a}</Id><Price>{b}</Price><Flag>{c}</Flag></row>" for a, b, c in ROWS)
                    + "</rows>")
    controller = studio()
    assert controller._commit_import(path, parse_file(path, {})), controller.statusMessage
    want = {"Price": len({Decimal(b) for _, b, _ in ROWS}), "Flag": len({c.lower() for _, _, c in ROWS})}

    def then(dialog):
        add(dialog, {"op": "sort_rows", "column": "Price", "direction": "asc"})
        headers = dialog.preview.model()._headers
        for name, count in want.items():
            index = headers.index(name)
            assert dialog.preview_header._profiles[index]["distinct"] == count, name
            values = dialog._build_preview_column_menu(index).panel.value_list
            assert values.count() - 1 == count, name  # the first entry is (Select All)
        # untick the first Flag value (False) in the list: the rows left are the plain Python True ones
        panel = dialog._build_preview_column_menu(headers.index("Flag")).panel
        panel.value_list.item(1).setCheckState(Qt.CheckState.Unchecked)
        dialog._apply_column_value_selection("Flag", panel)
        assert [row["Id"] for row in dialog._preview_candidate.rows] == [a for a, _, c in ROWS if c.lower() == "true"]

    edit(controller, then)
