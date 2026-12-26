"""Helpers shared by the journeys: reading snapshot text, checking rows and contrast, and the usual screen openers."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

from studio_drive import DriveError, StudioDriver

RATIO = re.compile(r"(\d+(?:\.\d+)?):1")
GATE_WAIT_CAP_S = 180.0  # UX3.7: under --gate (the runner sets STUDIO_JOURNEY_GATE) a wait that only times out under load may last this long


def wait_cap(seconds: float) -> float:
    """The cap for a wait-for-object: the given seconds, or GATE_WAIT_CAP_S when that is longer and the run is --gate."""
    return max(seconds, GATE_WAIT_CAP_S) if os.environ.get("STUDIO_JOURNEY_GATE") else seconds


def text_of(d: StudioDriver, scope: str | None = None, contrast: bool = False) -> str:
    """The snapshot text. contrast=True adds the measured "N:1 fg.. bg.." of each text (slower: it grabs the window)."""
    return d.snapshot(scope=scope, contrast=contrast)["text"]


def row_state(text: str, label: str) -> str | None:
    """'checked', 'unchecked' or None for the first tree or table row whose text is exactly label."""
    for line in text.splitlines():
        match = re.match(rf'\s*row "{re.escape(label)}"(?: (checked|unchecked))?', line)
        if match:
            return match.group(1)
    return None


def row_present(text: str, label: str) -> bool:
    return any(re.match(rf'\s*row "{re.escape(label)}"', line) for line in text.splitlines())


def field_names(text: str) -> set[str]:
    return set(re.findall(r'reportFieldName_(.+?) "', text))


def fields_under(text: str, table: str) -> set[str]:
    """Field names listed under the field-list row of table (a collapsed table lists none)."""
    names: set[str] = set()
    inside = False
    for line in text.splitlines():
        if "fieldTable_" in line:
            inside = f"fieldTable_{table} " in line or line.rstrip().endswith(f"fieldTable_{table}")
            continue
        if inside:
            names.update(re.findall(r'reportFieldName_(.+?) "', line))
    return names


def line_with(text: str, fragment: str) -> str | None:
    for line in text.splitlines():
        if fragment in line:
            return line
    return None


def contrast_of(text: str, fragment: str) -> float | None:
    """The pixel-measured contrast ratio printed on the snapshot line that holds fragment (None when not measured)."""
    line = line_with(text, fragment)
    if line is None:
        return None
    match = RATIO.search(line)
    return float(match.group(1)) if match else None


def findings(d: StudioDriver, scope: str | None = None, kind: str | None = None) -> list[dict[str, Any]]:
    rows = d.snapshot(scope=scope)["findings"]
    return [row for row in rows if kind is None or row["kind"] == kind]


def open_excel(d: StudioDriver, path: Path) -> None:
    d.click("name=ribbonCommandPrimary_data.openPicker")
    d.files(path)
    d.click("name=getDataSource_Excel Workbook")
    d.click("name=getDataConnectButton")
    d.wait("visible", "name=navigatorTree", timeout=60)


def open_csv(d: StudioDriver, path: Path) -> None:
    d.click("name=ribbonCommandPrimary_data.openPicker")
    d.files(path)
    d.wait("visible", "name=getDataSource_Text/CSV")  # on a loaded machine the source list opens late
    d.click("name=getDataSource_Text/CSV")
    d.click("name=getDataConnectButton")
    d.wait("visible", "name=navigatorTransformDataButton", timeout=60)


def transform_csv(d: StudioDriver, path: Path) -> None:
    open_csv(d, path)
    d.click("name=navigatorTransformDataButton")
    d.wait("visible", "name=powerQueryCloseApplyButton", timeout=wait_cap(60))


def row_labels(text: str, scope_line: str | None = None) -> list[str]:
    """Labels of every row line, in order (only rows after scope_line when given)."""
    labels: list[str] = []
    started = scope_line is None
    for line in text.splitlines():
        if not started and scope_line in line:
            started = True
            continue
        match = re.match(r'\s*row "(.*)"', line)
        if started and match:
            labels.append(match.group(1))
    return labels


def preview_first_column(d) -> list[str]:
    """Visible values of the first column of the Power Query preview (the only column the snapshot exposes)."""
    return row_labels(text_of(d, "name=powerQueryDataPreview"))


def fg_of(text: str) -> str | None:
    """The fg#rrggbb colour printed on the first line of a snapshot scope (its own widget)."""
    match = re.search(r"fg#([0-9a-fA-F]{6})", text.splitlines()[0] if text else "")
    return f"#{match.group(1).lower()}" if match else None


def click_tab(d: StudioDriver, tab: str) -> None:
    """Select a Power Query ribbon tab from the tab bar (a collapsed group of the same name opens a QMenu instead)."""
    for index in (1, 0):
        try:
            d.click(f"text={tab} index={index}")
            break
        except DriveError as exc:
            if index == 0 or "only" not in str(exc):
                raise
    d.wait("idle")


def click_named(d: StudioDriver, name: str) -> None:
    d.click(f"name={name}")
    d.wait("idle")
