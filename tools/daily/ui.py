"""Driver helpers of the daily journeys: read the Data view, the field list, cards; open and load files."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from journeys import common

TIMEOUT = 60


@dataclass
class DataView:
    headers: list[tuple[str, str]]  # (name, type text)
    rows: list[list[str]]  # the visible rows (the grid is virtualised: first page only)
    page_range: str  # "Rows 1–20 of 20"
    info: str  # "orders.csv · 20 rows · 4 columns"

    @property
    def total_rows(self) -> int:
        match = re.search(r"of (\d[\d,]*)", self.page_range)
        return int(match.group(1).replace(",", "")) if match else -1

    @property
    def names(self) -> list[str]:
        return [name for name, _ in self.headers]

    def types(self) -> dict[str, str]:
        return dict(self.headers)


def goto(d, view: str) -> None:
    d.click(f"name=workspaceNavigationButton_{view}")
    d.wait("idle")


def active_table(d) -> str:
    match = re.search(r'QQuickTextField "(.*?)"', common.text_of(d, "name=activeTableComboBox"))
    return match.group(1) if match else ""


def select_table(d, table: str) -> None:
    """Pick a table in the Data view's table combo (keyboard: the popup items have no objectName)."""
    for key in ("up", "down"):
        for _ in range(40):
            if active_table(d) == table:
                return
            d.key(key, on="name=activeTableComboBox")
            d.wait("idle")
    raise AssertionError(f"table {table!r} is not in the Data view's table list (active: {active_table(d)!r})")


def load_file(d, path: Path, kind: str = "csv") -> None:
    (common.open_csv if kind == "csv" else common.open_excel)(d, path)
    d.click("name=navigatorLoadButton")
    d.wait("idle", timeout=common.wait_cap(30))


def data_view(d, table: str | None = None) -> DataView:
    """The Data view of the current table: headers with types, the visible cells by row, the row counters."""
    goto(d, "Data")
    if table:
        select_table(d, table)
    d.wait("visible", "name=dataViewWorkspace", timeout=common.wait_cap(20))
    text = common.text_of(d, "name=dataViewWorkspace")
    headers: list[tuple[str, str]] = []
    lines = text.splitlines()
    for i, line in enumerate(lines):
        if re.search(r"#dataColumnHeaderName_\d+ ", line):
            name = re.search(r'"(.*?)" @', line).group(1)
            kind = re.search(r'"(.*?)" @', lines[i + 1]).group(1) if i + 1 < len(lines) else ""
            headers.append((name, kind))
    cells: dict[int, dict[int, str]] = {}
    inside, cell_indent, current = False, None, None
    for line in lines:
        if "QQuickTableView#dataViewTable" in line:
            inside = True
            continue
        if inside and ("ScrollBar" in line or "dataViewPagingControls" in line):
            break
        if not inside:
            continue
        indent = len(line) - len(line.lstrip())
        rect = re.search(r"QQuickRectangle(?:_QML_\d+)? @(-?\d+),(-?\d+)", line)
        if rect and (cell_indent is None or indent == cell_indent):
            cell_indent = indent
            current = (int(rect.group(2)), int(rect.group(1)))
            cells.setdefault(current[0], {})[current[1]] = ""
            continue
        tm = re.search(r'QQuickText "(.*)" @', line)
        if tm and current is not None:
            cells[current[0]][current[1]] = tm.group(1)
    rows = [[cells[y][x] for x in sorted(cells[y])] for y in sorted(cells)]
    page = re.search(r'dataViewPageRange "(.*?)"', text)
    info = re.search(r'QQuickText "([^"]*· \d[\d,]* rows? · \d+ columns?[^"]*)"', text)
    return DataView(headers, rows, page.group(1) if page else "", info.group(1) if info else "")


def card_texts(d) -> list[str]:
    """Big value texts of every card visual on the report page (QQuickText lines inside a cardVisual_)."""
    text = common.text_of(d)
    out: list[str] = []
    lines = text.splitlines()
    for i, line in enumerate(lines):
        if "#cardVisual_" in line:
            indent = len(line) - len(line.lstrip())
            for follow in lines[i + 1:]:
                if len(follow) - len(follow.lstrip()) <= indent:
                    break
                match = re.search(r'QQuickText "([^"]*)" @', follow)
                if match and re.fullmatch(r"[-+()$%\d.,\s KMBkmb]+|\(?Blank\)?", match.group(1)):
                    out.append(match.group(1))
    return out


def parse_number(text: str) -> float:
    return float(re.sub(r"[^0-9.\-]", "", text))


def ensure_field(d, table: str, field: str) -> None:
    if f"reportFieldName_{field} " not in common.text_of(d):
        d.click(f"name=fieldTable_{table}")
        d.wait("idle")


def add_visual(d, vtype: str, wells: dict[str, str], table: str) -> None:
    """Select the type on the Report page and drag each field onto its well (well name like Y_axis, Values, Fields)."""
    goto(d, "Report")
    d.click(f"name=visualTypeButton_{vtype}")
    d.wait("idle")
    for well, field in wells.items():
        ensure_field(d, table, field)
        d.drag(f"name=reportFieldName_{field}", f"name=visualFieldDrop_{well}")
        d.wait("idle")


def new_measure(d, name: str, formula: str) -> None:
    common.click_named(d, "ribbonTab_Home")
    d.click("name=ribbonCommand_data.newMeasure")
    d.wait("visible", "name=measureNameBox", timeout=30)
    d.type("name=measureNameBox", name, clear=True)
    d.wait("idle")


def combo_pick(d, name: str, text: str) -> None:
    """Choose an entry of a (editable-looking) QComboBox: click it, type the entry's text, Return (type-ahead)."""
    d.click(f"name={name}")
    d.type(f"name={name}", text)
    d.key("Return")
    d.wait("idle")
