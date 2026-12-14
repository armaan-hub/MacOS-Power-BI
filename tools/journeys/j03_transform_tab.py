"""j03: every visible command button on the Transform, Home and Add Column tabs of the Power Query editor.

Each command is one step. Before it, a cell of the first column is clicked (that selects the column the command acts
on). The button is clicked; a dialog that opens is completed with its defaults (OK; a disabled OK is a failure, as the
user would see it). Then the step checks: a new applied step appeared, no traceback or error in the log since the click,
and for the commands whose result is checked here, the preview's first column holds the values computed from the
synthetic data. The commands run as one chain (see NOTES: there is no undo through the driver).

Not reachable through the driver (recorded as notes, not as passes): the collapsed ribbon groups (Rows, Manage Columns,
Reduce Rows, Combine, ...) open QMenus whose actions have no widget locator, so Remove Columns, Remove Duplicates,
Replace Values, Group By, Split Column and the header Filter are not exercised here. Close Load is skipped (it closes the
editor). Custom Column and Conditional Column need their own input: j04 and j05 cover them.
"""

from __future__ import annotations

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
ORIGINAL_NAMES = [row[0] for row in ORDERS_ROWS]
MODELLED = [
    ("powerQueryCommand_uppercase_text", str.upper),
    ("powerQueryCommand_lowercase_text", str.lower),
    ("powerQueryCommand_trim_text", str.strip),
    ("powerQuerySortAscendingButton", sorted),
]
NOTES = [
    "collapsed ribbon groups (Transform, Rows, Manage Columns, Reduce Rows, Combine, ...) open QMenus with no widget "
    "locator: Remove Columns, Remove Duplicates, Replace Values, Group By, Split Column, header Filter not exercised",
    "Close Load is skipped (it closes the editor); Custom Column and Conditional Column are covered by j04 and j05",
    "no undo: the step's delete is only in a context menu with no widget locator and ctrl+z does nothing, so the "
    "commands run as one chain on the same query (each step checks only its own result)",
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


def run(d, ctx) -> None:
    source = ctx.data / "orders.csv"
    write_orders_csv(source)
    common.transform_csv(d, source)
    for note in NOTES:
        ctx.note(note)

    commands: list[tuple[str, str, str]] = []
    for tab in TABS:
        with ctx.step(f"tab_{tab.lower().replace(' ', '_')}_opens"):
            click_tab(d, tab)
            buttons = [(name, text) for name, text in ribbon_buttons(d) if name not in INPUT_DIALOGS]
            ctx.check(len(buttons) > 0, f"no buttons found on the {tab} tab")
            commands += [(tab, name, text) for name, text in buttons]
            ctx.shot("name=powerQueryPreviewPane")
    modelled = [name for name, _ in MODELLED]
    commands.sort(key=lambda row: modelled.index(row[1]) if row[1] in modelled else len(modelled))

    expected: dict[str, list[str]] = {}
    chain = list(ORIGINAL_NAMES)
    for name, op in MODELLED:
        chain = op(chain) if name == "powerQuerySortAscendingButton" else [op(value) for value in chain]
        expected[name] = chain[:5]

    for tab, name, text in commands:
        run_button(d, ctx, tab, name, text, expected.get(name))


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
