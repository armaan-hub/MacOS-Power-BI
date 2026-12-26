"""UX20.B3 OI-428: a dropped wide blank line is not counted as a row."""
from pathlib import Path

import pytest

from analytics_studio import file_import as fi

OPTIONS = {"delimiter": ",", "encoding": "utf-8-sig", "power_bi_cells": True}


def parse(text, has_header=True, max_rows=None):
    return fi._parse_csv_text(
        text, Path("x.csv"), {**OPTIONS, "has_header": has_header}, max_rows=max_rows
    )


def text_of(rows, blanks, has_header=True):
    lines = ["a,b"] if has_header else []
    for i in range(rows):
        lines.append(f"{i},x")
        if i < blanks:
            lines.append(",,,,")  # five fields, the table has two
    lines.append("z,z")
    return "\n".join(lines) + "\n"


@pytest.mark.parametrize("has_header", [True, False])
def test_preview_of_exactly_max_rows_has_no_large_file_notice(has_header):
    result = parse(text_of(4, 3, has_header), has_header, max_rows=5)
    assert len(result.rows) == 5
    assert result.notices == []


@pytest.mark.parametrize("has_header", [True, False])
def test_preview_one_over_keeps_max_rows_and_says_large(has_header):
    result = parse(text_of(5, 3, has_header), has_header, max_rows=5)
    assert len(result.rows) == 5
    assert result.notices == ["Showing the first 5 of a large file."]


@pytest.mark.parametrize("has_header", [True, False])
def test_row_limit_at_and_over(monkeypatch, has_header):
    monkeypatch.setattr(fi, "MAX_DATA_ROWS", 5)
    assert len(parse(text_of(4, 4, has_header), has_header).rows) == 5
    with pytest.raises(fi.ImportLimitError):
        parse(text_of(5, 4, has_header), has_header)


def test_cell_limit_ignores_dropped_lines(monkeypatch):
    monkeypatch.setattr(fi, "MAX_CELLS", 10)
    assert len(parse(text_of(4, 4)).rows) == 5


def test_blank_line_that_becomes_narrow_enough_still_counts(monkeypatch):
    text = "a,b\n1,2\n,,\n3,4,5\n"  # the last line widens the table to 3: the ',,' row stays
    assert len(parse(text).rows) == 3
    monkeypatch.setattr(fi, "MAX_DATA_ROWS", 2)
    with pytest.raises(fi.ImportLimitError):
        parse(text)
