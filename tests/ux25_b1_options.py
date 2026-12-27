"""The options a NEW import really has, asked of the import dialog's own code (UX25.B1), never a copied list."""
from __future__ import annotations

import functools
import tempfile
from pathlib import Path

from PySide6.QtWidgets import QApplication

from analytics_studio.import_preview_dialog import FileImportPreviewDialog


@functools.lru_cache(maxsize=None)
def _asked(suffix: str) -> tuple:
    QApplication.instance() or QApplication(["options"])
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / f"t{suffix}"
        if suffix == ".csv":
            path.write_text("a,b\n1,2\n")
        else:
            from openpyxl import Workbook

            book = Workbook()
            book.active.title = "S"
            book.active.append(["a", "b"])
            book.active.append([1, 2])
            book.save(path)
        dialog = FileImportPreviewDialog(path, replacing=False)
        try:
            return tuple(dialog._base_options.items())
        finally:
            dialog.close()
            dialog.deleteLater()


def new_import_options(suffix: str = ".csv") -> dict:
    return dict(_asked(suffix))
