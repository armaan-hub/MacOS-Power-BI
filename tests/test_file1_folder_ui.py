"""FILE1 pass 3: the folder choice in the query dialog and the controller, mirroring tests/test_csv1_file_chooser.py.

A query that reads Folder.Files asks for a folder ("Choose folder..."), keeps the chosen folder like a chosen file
(create, change, refresh, save and reopen), refuses a file picked as a folder, and refuses a folder over the size limit.
Every folder lives in a temporary directory; the folder chooser is patched and never opens.
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

from analytics_studio import m_query_source as query_source
from analytics_studio.controller import StudioController
from analytics_studio.file_import import ImportCandidate
from analytics_studio.power_query_m import BLANK_QUERY_TEMPLATE, PowerQueryMEditorDialog

SCRIPT_PATH = "\\\\Fixtures\\share\\data"
FOLDER_SCRIPT = (
    "let\n"
    f'    Source = Folder.Files("{SCRIPT_PATH}"),\n'
    '    CsvOnly = Table.SelectRows(Source, each Text.Lower([Extension]) = ".csv"),\n'
    '    Parsed = Table.AddColumn(CsvOnly, "Data", each Table.PromoteHeaders(Csv.Document([Content], [Delimiter=",", Encoding=65001, QuoteStyle=QuoteStyle.Csv]))),\n'
    "    Combined = Table.Combine(Parsed[Data])\n"
    "in\n    Combined\n"
)


class FolderUITestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication(["Analytics Studio tests"])

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        for target in ("analytics_studio.controller.QMessageBox", "analytics_studio.power_query_m.QMessageBox"):
            patcher = patch(target)
            patcher.start()
            self.addCleanup(patcher.stop)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def folder(self, name: str, files: dict[str, bytes]) -> Path:
        path = self.root / name
        path.mkdir(parents=True, exist_ok=True)
        for file_name, data in files.items():
            (path / file_name).write_bytes(data)
        return path

    def controller(self, name: str = "settings.ini") -> StudioController:
        return StudioController(self.app, QSettings(str(self.root / name), QSettings.Format.IniFormat))

    def make_dialog(self) -> PowerQueryMEditorDialog:
        empty = ImportCandidate(
            kind="m_query", headers=[], rows=[], options={"name": "Query1"}, notices=[],
            source_id="blank-query", column_types={},
        )
        dialog = PowerQueryMEditorDialog(empty, [], "Query1", initial_script=BLANK_QUERY_TEMPLATE, whole_query=True)
        dialog.editor.setPlainText(FOLDER_SCRIPT)
        dialog._preview_whole_query(FOLDER_SCRIPT)
        return dialog

    def choose(self, dialog: PowerQueryMEditorDialog, folder: Path | str) -> None:
        with patch("analytics_studio.power_query_m.QFileDialog.getExistingDirectory", return_value=str(folder)):
            dialog.choose_file_button.click()

    @staticmethod
    def source_files(controller: StudioController, source_id: str) -> list[str]:
        source = next(item for item in controller._project["data_sources"] if item.get("id") == source_id)
        return [entry["path"] for entry in source.get("files", [])]


class FolderDialogTests(FolderUITestCase):
    def test_folder_read_asks_for_a_folder_and_creates_the_query(self) -> None:
        folder = self.folder("chosen", {"a.csv": b"Count,Name\n3,Anna\n", "b.txt": b"skip"})
        dialog = self.make_dialog()
        self.assertFalse(dialog.done_button.isEnabled())
        self.assertEqual(dialog.choose_file_button.text(), "Choose folder...")
        self.assertIn("Choose that folder on this Mac.", dialog.status_label.text())
        self.choose(dialog, folder)
        self.assertTrue(dialog.done_button.isEnabled())
        self.assertEqual(dialog.previewed_files, {SCRIPT_PATH: str(folder)})
        controller = self.controller()
        self.assertTrue(controller.create_query_from_script("Query1", FOLDER_SCRIPT, candidate=dialog.candidate,
                                                            files=dialog.previewed_files))
        source_id = str(controller.activeTableId)
        self.assertEqual(controller._loaded_candidates[source_id].rows[0]["Count"], "3")
        self.assertEqual(self.source_files(controller, source_id), [str(folder.resolve())])

    def test_change_folder_keeps_the_last_good_preview(self) -> None:
        first = self.folder("first", {"a.csv": b"Count,Name\n3,Anna\n"})
        second = self.folder("second", {"a.csv": b"Count,Name\n5,Eve\n"})
        dialog = self.make_dialog()
        self.choose(dialog, first)
        self.choose(dialog, second)
        self.assertTrue(dialog.done_button.isEnabled())
        self.assertEqual(dialog.previewed_files, {SCRIPT_PATH: str(second)})
        self.assertEqual(dialog._candidate.rows[0]["Name"], "Eve")

    def test_a_file_picked_as_the_folder_is_refused(self) -> None:
        folder = self.folder("chosen", {"a.csv": b"Count,Name\n3,Anna\n"})
        dialog = self.make_dialog()
        self.choose(dialog, folder)
        self.assertTrue(dialog.done_button.isEnabled())
        self.choose(dialog, folder / "a.csv")
        self.assertFalse(dialog.done_button.isEnabled())
        self.assertIsNone(dialog._candidate)
        self.assertEqual(dialog.previewed_files, {})

    def test_cancelled_folder_chooser_keeps_the_previous_good_preview(self) -> None:
        folder = self.folder("chosen", {"a.csv": b"Count,Name\n3,Anna\n"})
        dialog = self.make_dialog()
        self.choose(dialog, folder)
        self.choose(dialog, "")
        self.assertTrue(dialog.done_button.isEnabled())
        self.assertEqual(dialog.previewed_files, {SCRIPT_PATH: str(folder)})

    def test_folder_over_the_size_limit_is_refused(self) -> None:
        folder = self.folder("big", {"a.csv": b"Count,Name\n3,Anna\n"})
        dialog = self.make_dialog()
        with patch.object(query_source, "MAX_SOURCE_BYTES", 4):
            self.choose(dialog, folder)
        self.assertFalse(dialog.done_button.isEnabled())
        self.assertIn("larger than", dialog.status_label.text())


class FolderControllerTests(FolderUITestCase):
    def make_query(self, controller: StudioController, folder: Path) -> str:
        self.assertTrue(controller.create_query_from_script("Sales", FOLDER_SCRIPT, files={SCRIPT_PATH: str(folder)}))
        return str(controller.activeTableId)

    def test_refresh_reads_the_changed_folder(self) -> None:
        folder = self.folder("live", {"a.csv": b"Count,Name\n3,Anna\n"})
        controller = self.controller()
        source_id = self.make_query(controller, folder)
        self.assertEqual(len(controller._loaded_candidates[source_id].rows), 1)
        (folder / "b.csv").write_bytes(b"Count,Name\n4,Ben\n")
        controller.refresh_all_sources()
        self.assertEqual(len(controller._loaded_candidates[source_id].rows), 2)

    def test_save_and_reopen_keep_the_folder(self) -> None:
        folder = self.folder("project_data", {"a.csv": b"Count,Name\n3,Anna\n"})
        controller = self.controller()
        source_id = self.make_query(controller, folder)
        project_path = self.root / "one.aproj"
        self.assertTrue(controller._save_to(project_path))
        reopened = self.controller("reopened.ini")
        self.assertTrue(reopened.open_project_path(project_path))
        self.assertEqual(reopened._loaded_candidates[source_id].rows[0]["Name"], "Anna")
        self.assertEqual(self.source_files(reopened, source_id), [str(folder.resolve())])


if __name__ == "__main__":
    unittest.main()
