"""UX30.B2 OI-747: the formula bar says a table name with a space needs its quotes."""
from __future__ import annotations

from pathlib import Path

import test_ux8_tooltip_pages as ux85
from analytics_studio.file_import import parse_file


def test_the_formula_bar_says_the_table_name_needs_quotes(tmp_path: Path) -> None:
    controller = ux85._controller(tmp_path)
    source = tmp_path / "Append query.csv"
    source.write_text("Region,amount\nA,1\nB,2\n", encoding="utf-8")
    assert controller._commit_import(source, parse_file(source))
    bar = controller.formulaBar
    assert bar.beginNewMeasure()
    bar.setText("Total = SUM(Append query[amount])")
    words = "The table name Append query needs single quotes: write 'Append query'."
    assert bar.validate() == words
    assert not bar.commit()
    bar.setText("Total = SUM('Append query'[amount])")
    assert bar.commit()
