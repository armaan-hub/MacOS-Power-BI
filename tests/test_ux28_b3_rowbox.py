"""UX28.B3 OI-726: the Keep / Remove Rows box accepts what the step accepts, by table kind (import 100,000)."""

from analytics_studio.transformations import MAX_QUERY_ROWS
from analytics_studio.file_import import MAX_DATA_ROWS
from tests.test_ux22_a2_mixed import _import, studio  # noqa: F401  (studio is a fixture)
from tests.test_ux25_b2_writers import edit


def test_row_count_box_of_an_import_table_stops_at_the_import_limit(tmp_path, studio):
    path = tmp_path / "t.csv"
    path.write_text("a\n1\n2\n3\n")
    c = studio()
    _import(c, path)
    seen = {}

    def look(dialog):
        for op in ("keep_top_rows", "remove_top_rows", "keep_range_rows"):
            dialog._select_ribbon_operation(op)
            seen[op] = dialog.value_edit.validator().top()
        seen["first row"] = dialog.range_first_row_edit.validator().top()

    edit(c, look)
    assert MAX_DATA_ROWS == 100_000 < MAX_QUERY_ROWS
    assert set(seen.values()) == {100_000}, seen
