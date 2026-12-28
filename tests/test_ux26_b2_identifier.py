"""UX26.B2 OI-671: a column is typed Text by its header only when a whole word of it says identifier. Real CSV import."""
from __future__ import annotations

from pathlib import Path
import json

import pytest

from analytics_studio.file_import import parse_file

from tests.test_ux25_b2_writers import app, studio  # noqa: F401

# cells: header -> (two cell texts, the type the cells give)
BY_CELLS = {"Paid": ("10", "20"), "Amount Paid": ("10", "20"), "Liquid": ("true", "false"), "Valid": ("1", "2"),
            "Monkey": ("1.5", "2.5"), "Barcode": ("3", "4"), "Prefer": ("5", "6"), "AmountPaid": ("7", "8")}
CELL_TYPES = {"10": "whole_number", "true": "boolean", "1": "whole_number", "1.5": "decimal_number",
              "3": "whole_number", "5": "whole_number", "7": "whole_number"}
IDENTIFIERS = ("Customer ID", "Order Key", "Ref", "Code", "CustomerID", "customerid", "orderKey", "order_id",
               "OrderID", "ItemCode", "Invoice Number", "InvoiceNumber", "accountnumber", "zipcode", "PaymentRef",
               "orderid", "userid", "productid", "invoiceid", "empid", "partnumber", "productcode", "storekey", "postcode")


def types_of(controller, tmp_path, headers, cells):
    path = tmp_path / "t.csv"
    path.write_text(",".join(headers) + "\n" + "".join(
        ",".join(cell[row] for cell in cells) + "\n" for row in range(2)))
    options = {"power_bi_cells": True, "power_bi_dates": True, "power_bi_typed": True,
               "power_bi_word_ids": True}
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


@pytest.mark.parametrize("refresh", [False, True])
def test_a_project_made_by_fix37_keeps_its_types_and_cells(studio, tmp_path, refresh) -> None:
    """The fixture was saved by fix37 (fa5631f2) from a new CSV import, so it holds power_bi_typed."""
    (tmp_path / "t.csv").write_text("Paid,userid,Barcode\n10,30,50\n20,40,60\n")
    path = tmp_path / "p.npa"
    fixture = Path(__file__).parent / "fixtures" / "ux26_b2_fix37_identifiers.npa"
    path.write_text(fixture.read_text().replace('"path": "t.csv"', f'"path": {json.dumps(str(tmp_path / "t.csv"))}'))
    controller = studio()
    assert controller.open_project_path(path), controller.statusMessage
    assert not controller._source_load_errors, controller._source_load_errors
    if refresh:
        controller.refresh_all_sources()
    table = controller._project["model"]["tables"][-1]
    assert table["column_types"] == {"Paid": "text", "userid": "text", "Barcode": "text"}
    [candidate] = controller._loaded_candidates.values()
    assert [dict(row) for row in candidate.rows] == [
        {"Paid": "10", "userid": "30", "Barcode": "50"}, {"Paid": "20", "userid": "40", "Barcode": "60"}]
