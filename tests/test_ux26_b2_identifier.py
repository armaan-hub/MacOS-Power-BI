"""UX26.B2 OI-671: a column is typed Text by its header only when a whole word of it says identifier. Real CSV import."""
from __future__ import annotations

import pytest

from analytics_studio.file_import import parse_file

from tests.test_ux25_b2_writers import app, studio  # noqa: F401

# cells: header -> (two cell texts, the type the cells give)
BY_CELLS = {"Paid": ("10", "20"), "Amount Paid": ("10", "20"), "Liquid": ("true", "false"), "Valid": ("1", "2"),
            "Monkey": ("1.5", "2.5"), "Barcode": ("3", "4"), "Prefer": ("5", "6"), "AmountPaid": ("7", "8")}
CELL_TYPES = {"10": "whole_number", "true": "boolean", "1": "whole_number", "1.5": "decimal_number",
              "3": "whole_number", "5": "whole_number", "7": "whole_number"}
IDENTIFIERS = ("Customer ID", "Order Key", "Ref", "Code", "CustomerID", "customerid", "orderKey", "order_id",
               "OrderID", "ItemCode", "Invoice Number", "InvoiceNumber", "accountnumber", "zipcode", "PaymentRef")


def types_of(controller, tmp_path, headers, cells):
    path = tmp_path / "t.csv"
    path.write_text(",".join(headers) + "\n" + "".join(
        ",".join(cell[row] for cell in cells) + "\n" for row in range(2)))
    options = {"power_bi_cells": True, "power_bi_dates": True, "power_bi_typed": True}
    assert controller._commit_import(path, parse_file(path, options)), controller.statusMessage
    return controller._project["model"]["tables"][-1]["column_types"], path


def test_a_word_that_only_ends_like_one_is_typed_by_its_cells(studio, tmp_path) -> None:
    types, _ = types_of(studio(), tmp_path, list(BY_CELLS), list(BY_CELLS.values()))
    assert types == {header: CELL_TYPES[cells[0]] for header, cells in BY_CELLS.items()}


def test_identifier_headers_stay_text(studio, tmp_path) -> None:
    types, _ = types_of(studio(), tmp_path, list(IDENTIFIERS), [("10", "20")] * len(IDENTIFIERS))
    assert types == {header: "text" for header in IDENTIFIERS}


def test_a_project_saved_before_keeps_its_text_column(studio, tmp_path) -> None:
    """A table without the new-import option (saved before): open and Refresh keep Paid text."""
    controller = studio()
    path = tmp_path / "t.csv"
    path.write_text("Paid\n10\n20\n")
    assert controller._commit_import(path, parse_file(path, {})), controller.statusMessage
    assert controller._project["model"]["tables"][-1]["column_types"] == {"Paid": "text"}
    assert controller._save_to(tmp_path / "p.npa"), controller.statusMessage
    again = studio("again")
    assert again.open_project_path(tmp_path / "p.npa"), again.statusMessage
    again.refresh_all_sources()
    assert again._project["model"]["tables"][-1]["column_types"] == {"Paid": "text"}
