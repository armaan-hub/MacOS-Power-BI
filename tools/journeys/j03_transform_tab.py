"""j03: every visible command button on the Transform, Home and Add Column tabs of the Power Query editor, and the
Transform commands that open a collapsed ribbon group (a QMenu) or a dialog.

Each command is one step. Before it, a cell of the first column is clicked (that selects the column the command acts
on). The button is clicked; a dialog that opens is completed with its minimum input (or its defaults, as the user would
accept them). Then the step checks: a new applied step appeared, no traceback or error in the log since the click, and
for the commands in CHAIN the preview's first column holds the values computed in this file from the synthetic data.

The CHAIN runs on one query, in this order, each step changing the table that the next one sees (there is no undo
through the driver). Its expected values come from the model below, not from the app:
    Uppercase, Lowercase, Trim (text), Replace Values (beta -> bee), Remove Duplicates (whole rows), Sort ascending,
    Change Type (Name to Text), Filter Rows (Name equals bee), Group By (Name, Count Rows), Remove Columns (Name).
The collapsed ribbon groups are reached through their QMenu (name=menu_action:<text>, UX1.5 r2 driver change).

Not exercised (recorded as NOTE, not as passes): the other menu actions of the collapsed groups (Keep and Remove Rows
variants, Advanced Filter, Sort Rows, Choose Columns, Data Type, Detect Data Types, Merge, Append, Combine Files, the
parameter, source and query commands). Close Load is skipped (it closes the editor). Custom Column and Conditional
Column are covered by j04 and j05.
"""

from __future__ import annotations

import re
import time

from journeys import common
from journeys.synthetic import ORDERS_ROWS, write_orders_csv

NAME = "j03"
TABS = ["Transform", "Home", "Add Column"]
SKIP = {"powerQueryCloseApplyButton", "powerQueryRibbonCollapsedGroup", "powerQueryFileButton",
        "powerQueryCommand_custom_column_placeholder"}
VIEW_BUTTONS = {"powerQueryRefreshPreviewButton", "powerQueryPropertiesButton", "powerQueryManageQueriesButton",
                "openPowerQueryMEditorHomeButton", "managePowerQueryFunctionsButton"}
INPUT_DIALOGS = {"powerQueryCommand_add_custom_column", "powerQueryCommand_conditional_column"}
EDITOR = "window=orders - Power Query Editor"
NOTES = [
    "Close Load is skipped (it closes the editor); Custom Column and Conditional Column are covered by j04 and j05",
    "not exercised (menu actions of the collapsed ribbon groups, not in the chain): Keep Rows and the Remove Rows "
    "variants, Advanced Filter, Sort Rows, Sort by Columns, Choose Columns, Data Type, Use First Row as Headers, "
    "Detect Data Types, Merge, Append and Combine Files (disabled: need a second query), Manage Parameters, Data "
    "Source Settings, New Source, Recent Sources, Enter Data",
    "no undo: the chain runs on one query, so each step checks its own result and the value of the first column",
    "Split Column by Delimiter: follow-up UX1.5-driver-followup (driver typing into combo fields); until then the step "
    "is a NOTE",
    "Group By: the Count values are not readable through the driver (the preview exposes only its first column); the "
    "check reads the column and row count from the status label instead",
]


def ribbon_buttons(d) -> list[tuple[str, str]]:
    """(objectName, text) of every named tool button on the open ribbon page, in order, from the snapshot tree."""
    tree = d.snapshot(scope="name=powerQueryRibbonPage", json=True)["tree"]
    found: list[tuple[str, str]] = []

    def walk(node) -> None:
        name = node.get("objectName") or ""
        if node.get("class") == "QToolButton" and name and name not in SKIP:
            found.append((name, str(node.get("text") or "").replace("\n", " ")))
        for child in node.get("children", []) or []:
            walk(child)

    for root in tree:
        walk(root)
    return found


def applied_steps(d) -> list[str]:
    pane = common.text_of(d, "name=powerQueryAppliedStepsPane")
    return [] if "powerQueryStepsEmptyState" in pane else common.row_labels(pane)


def problems_since(d, since: float) -> list[str]:
    return [row["text"] for row in d.logs(since=since)
            if row["level"] in ("error", "critical") or "Traceback" in row["text"]]


click_tab = common.click_tab


# ------------------------------------------------------------------ model of the chain (rows: lists of str)

def _map_first(rows, fn):
    return [[fn(row[0])] + row[1:] for row in rows]


def _dedupe(rows):
    seen, kept = set(), []
    for row in rows:
        key = tuple(row)
        if key not in seen:
            seen.add(key)
            kept.append(row)
    return kept


def _group_count(rows):
    order: list[str] = []
    counts: dict[str, int] = {}
    for row in rows:
        if row[0] not in counts:
            order.append(row[0])
            counts[row[0]] = 0
        counts[row[0]] += 1
    return [[key, str(counts[key])] for key in order]


def _replace_beta(value: str) -> str:
    return "bee" if value == "beta" else value


MODEL = {
    "powerQueryCommand_uppercase_text": lambda rows: _map_first(rows, str.upper),
    "powerQueryCommand_lowercase_text": lambda rows: _map_first(rows, str.lower),
    "powerQueryCommand_trim_text": lambda rows: _map_first(rows, str.strip),
    "menu:Replace Values": lambda rows: _map_first(rows, _replace_beta),
    "menu:Remove Duplicates": _dedupe,
    "powerQuerySortAscendingButton": lambda rows: sorted(rows, key=lambda row: row[0]),
    "powerQueryCommand_convert_type": lambda rows: rows,
    "menu:Filter Rows": lambda rows: [row for row in rows if row[0] == "bee"],
    "menu:Group By": _group_count,
    "menu:Remove Columns": lambda rows: [row[1:] for row in rows],
}
CHAIN = list(MODEL)
TITLES = {
    "menu:Replace Values": "Replace Values", "menu:Remove Duplicates": "Remove Duplicates",
    "menu:Filter Rows": "Filter Rows",
    "menu:Group By": "Group By", "menu:Remove Columns": "Remove Columns",
}
# menu path: (tab, collapsed group index on that tab, action texts, what the dialog needs)
MENU = {
    "menu:Replace Values": ("Home", 2, ["Replace Values", "Replace Values"],
                            [("type", "name=replaceValuesFind", "beta"),
                             ("type", "name=replaceValuesWith", "bee"),
                             ("click", "name=replaceValuesOkButton", None)]),
    "menu:Remove Duplicates": ("Home", 1, ["Remove Rows", "Remove Duplicates"], []),
    "menu:Filter Rows": ("Transform", 0, ["Filter Rows"],
                         [("type", "name=powerQueryStep_value_edit", "bee"),
                          ("click", "name=powerQueryOperationOkButton", None)]),
    "menu:Group By": ("Home", 2, ["Group By"], [("click", "name=groupByOkButton", None)]),
    "menu:Remove Columns": ("Home", 0, ["Remove Columns"], []),
}


def expected_chain() -> tuple[dict[str, list[str]], dict[str, tuple[int, int]]]:
    """The first five values of each step, and each step's (rows, columns)."""
    rows = [list(row) for row in ORDERS_ROWS]
    expected: dict[str, list[str]] = {}
    shape: dict[str, tuple[int, int]] = {}
    for key in CHAIN:
        rows = MODEL[key](rows)
        expected[key] = [row[0] for row in rows][:5]
        shape[key] = (len(rows), len(rows[0]) if rows else 0)
    return expected, shape


def run(d, ctx) -> None:
    source = ctx.data / "orders.csv"
    write_orders_csv(source)
    common.transform_csv(d, source)
    for note in NOTES:
        ctx.note(note)

    ribbon: dict[str, tuple[str, str]] = {}
    rest: list[tuple[str, str, str]] = []
    for tab in TABS:
        with ctx.step(f"tab_{tab.lower().replace(' ', '_')}_opens"):
            click_tab(d, tab)
            buttons = [(name, text) for name, text in ribbon_buttons(d) if name not in INPUT_DIALOGS]
            ctx.check(len(buttons) > 0, f"no buttons found on the {tab} tab")
            ribbon_problems = [row for row in common.findings(d, scope="name=powerQueryRibbonPage")
                               if row["kind"] in ("button_without_icon", "clipped_text")]
            ctx.check(not ribbon_problems,
                      f"{tab} tab: {len(ribbon_problems)} ribbon buttons without icon or clipped: {ribbon_problems[:3]}")
            for name, text in buttons:
                if name in CHAIN:
                    ribbon[name] = (tab, text)
                else:
                    rest.append((tab, name, text))
            ctx.shot("name=powerQueryPreviewPane")

    expected, shape = expected_chain()
    for key in CHAIN:
        if key.startswith("menu:"):
            run_menu(d, ctx, key, expected[key], shape[key] if key == "menu:Group By" else None)
        else:
            tab, text = ribbon[key]
            run_button(d, ctx, tab, key, text, expected[key])
    for tab, name, text in rest:
        run_button(d, ctx, tab, name, text, None)
    run_split_not_exercised(d, ctx)


def run_split_not_exercised(d, ctx) -> None:
    with ctx.step("menu_split_column_by_delimiter"):
        click_tab(d, "Home")
        select_first_column(d)
        d.click("name=powerQueryRibbonCollapsedGroup index=2")
        d.wait("idle")
        d.click("name=menu_action:Split Column")
        d.wait("idle")
        d.click("name=menu_action:By Delimiter...")
        d.wait("idle")
        d.click("name=splitCancelButton")
        d.wait("idle")
        ctx.skip("Split Column by Delimiter is reached (its dialog opens), but a delimiter typed into the editable "
                 "combo does not reach the field after the chain (OK stays disabled, the combo shows --Custom--); "
                 "follow-up UX1.5-driver-followup: driver typing into combo fields, then this step gets its checks")


def select_first_column(d) -> None:
    first = common.preview_first_column(d)
    d.click(f"name=powerQueryDataPreview item={first[0].strip()}")


def run_menu(d, ctx, key: str, expected_first: list[str], expected_shape: tuple[int, int] | None = None) -> None:
    tab, group, path, fills = MENU[key]
    step = "menu_" + TITLES[key].lower().replace(" ", "_").replace("-", "_")
    with ctx.step(step):
        click_tab(d, tab)
        select_first_column(d)
        d.click(f"name=powerQueryRibbonCollapsedGroup index={group}")
        d.wait("idle")
        before = applied_steps(d)
        started = time.time()
        for action in path:
            reply = d.click(f"name=menu_action:{action}")
            d.wait("idle")
        ctx.check(not reply.get("disabled"), f"'{TITLES[key]}' is disabled")
        if reply.get("opened"):
            for kind, locator, value in fills:
                if kind == "type":
                    d.type(locator, value, clear=True)
                else:
                    d.click(locator)
                d.wait("idle")
        after = applied_steps(d)
        problems = problems_since(d, started)
        ctx.check(not problems, f"'{TITLES[key]}' logged errors: {problems[:3]}")
        ctx.check(len(after) == len(before) + 1, f"'{TITLES[key]}' added {len(after) - len(before)} applied steps: "
                  f"{after[-3:]}")
        first = common.preview_first_column(d)[:5]
        ctx.check(first == expected_first, f"'{TITLES[key]}' preview first column {first}, expected {expected_first}")
        if expected_shape is not None:
            label = common.line_with(common.text_of(d), "powerQueryCountLabel") or ""
            match = re.search(r"(\d+) columns\D+(\d+) rows", label)
            found = (int(match.group(2)), int(match.group(1))) if match else None
            ctx.check(found == expected_shape, f"'{TITLES[key]}' status label {label!r}, expected "
                      f"{expected_shape[1]} columns and {expected_shape[0]} rows (Name and Count)")
        ctx.shot("name=powerQueryPreviewPane")


def run_button(d, ctx, tab: str, name: str, text: str, expected_first: list[str] | None) -> None:
    step = f"btn_{tab.lower().replace(' ', '_')}_{name.replace('powerQueryCommand_', '').replace('powerQuery', '')}"
    with ctx.step(step):
        click_tab(d, tab)
        if name not in VIEW_BUTTONS:
            first = common.preview_first_column(d)
            ctx.check(bool(first), "the preview has no rows to select a column in")
            d.click(f"name=powerQueryDataPreview item={first[0].strip()}")
        before = applied_steps(d)
        started = time.time()
        reply = d.click(f"name={name}")
        d.wait("idle")
        ctx.check(not reply.get("disabled"), f"'{text}' is disabled")
        if reply.get("opened"):
            if name in VIEW_BUTTONS:
                d.key("escape")
                d.wait("idle")
            else:
                ok = d.click("text=OK")
                d.wait("idle")
                if ok.get("disabled"):
                    d.key("escape")
                    d.wait("idle")
                    ctx.skip(f"'{text}' needs input: its OK stays disabled with the defaults")
        after = applied_steps(d)
        problems = problems_since(d, started)
        ctx.check(not problems, f"'{text}' logged errors: {problems[:3]}")
        if name in VIEW_BUTTONS:
            ctx.shot("name=powerQueryPreviewPane")
            return
        if reply.get("opened") and len(after) == len(before):
            ctx.skip(f"'{text}' needs input: its defaults add no applied step")
        ctx.check(len(after) == len(before) + 1, f"'{text}' added {len(after) - len(before)} applied steps: {after[-3:]}")
        if expected_first is not None:
            first = common.preview_first_column(d)[:5]
            ctx.check(first == expected_first, f"'{text}' preview first column {first}, expected {expected_first}")
        ctx.shot("name=powerQueryPreviewPane")
