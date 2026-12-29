"""UX28.B4 OI-735: the Data view of a large table shows a true/false column as the small table does (plain str.upper of
the file's cells). A project imported before power_bi_ux28 keeps the file's spelling."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from ux28_b4_large_pair import pair  # noqa: E402

CELLS = ["false", "TRUE", "True", "false", "FALSE"]


def _shown(c):
    model = c.dataModel
    at = model._headers.index("V")
    return [model.data(model.index(r, at)) for r in range(model.rowCount())]


def test_data_view_of_a_large_table():
    app, small, large = pair("V,Qty\n" + "".join(f"{cell},1\n" for cell in CELLS))
    assert _shown(small) == _shown(large) == [cell.upper() for cell in CELLS]
    large._active_store_candidate.options.pop("power_bi_ux28")  # as a table imported before the option
    assert _shown(large) == CELLS
