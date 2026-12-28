"""UX27.B4 OI-723: after Sort, an XML import's preview shows typed cells as the CSV import of the same rows does."""

from PySide6.QtCore import Qt

from analytics_studio.file_import import default_options, normalize_options, parse_file
from analytics_studio.import_preview_dialog import FileImportPreviewDialog
from tests.test_ux25_b2_writers import add, app, edit, studio  # noqa: F401  (fixtures)

NAMES = ("Id", "Price", "Flag", "Qty", "Day")
ROWS = [("b", "1.50", "TRUE", "007", "2026-01-05"), ("a", "2.00", "false", "8", "2026-01-06"), ("c", "20.10", "true", "9", "")]
# Plain Python: sorted by Id; a true/false cell shows as TRUE / FALSE, a blank typed cell as (null), other text as loaded.
EXPECTED = [[n if i != 2 else n.upper() for i, n in enumerate(row[:4])] + [row[4] or "(null)"] for row in sorted(ROWS)]
LOADED = [list(row) for row in sorted(ROWS)]


def _import(studio, path, options=None):
    if options is None:
        window = FileImportPreviewDialog(path, False)
        options = dict(window._base_options)
        window.deleteLater()
    controller = studio()
    assert controller._commit_import(path, parse_file(path, options)), controller.statusMessage
    return controller


def _sorted_previews(controller):
    shown = {}

    def read(dialog, key):
        model = dialog.preview.model()
        shown[key] = [[model.data(model.index(r, c), Qt.ItemDataRole.DisplayRole) for c in range(model.columnCount())]
                      for r in range(model.rowCount())]

    def sort(dialog):
        add(dialog, {"op": "sort_rows", "column": "Id", "direction": "asc"})
        read(dialog, "sorted")

    edit(controller, sort)
    edit(controller, lambda dialog: read(dialog, "after apply"))
    return shown


def _xml(tmp_path):
    path = tmp_path / "t.xml"
    path.write_text("<rows>" + "".join(
        "<row>" + "".join(f"<{n}>{v}</{n}>" for n, v in zip(NAMES, row)) + "</row>" for row in ROWS) + "</rows>")
    return path


def test_new_xml_import_shows_typed_cells_after_sort(studio, tmp_path):
    shown = _sorted_previews(_import(studio, _xml(tmp_path)))
    assert shown == {"sorted": EXPECTED, "after apply": EXPECTED}


def test_xml_source_saved_without_the_option_is_unchanged(studio, tmp_path):
    path = _xml(tmp_path)
    old = {**default_options("xml"), "root_attributes": True, "power_bi_numbers": True}
    assert "power_bi_typed" not in normalize_options("xml", old)
    shown = _sorted_previews(_import(studio, path, old))
    assert shown == {"sorted": LOADED, "after apply": LOADED}
