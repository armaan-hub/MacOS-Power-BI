"""UX25.A2 row 5: a command both paths answer gives the same values and model types on the small and the large table."""
from __future__ import annotations

import pytest

from test_ux24_b2_cleaning import (
    BLANKED, ERROR_TEXTS, KINDS, LARGE_COMMANDS, LARGE_KINDS, MODEL, REPEAT, _app, canon, large_calls, large_start, model_types,
    record, small_run, small_steps, wait,
)

# the large table refuses these in words (pinned sentences), so there is no second result to compare
CASES = [(c, k) for c in LARGE_COMMANDS for k in LARGE_KINDS if c not in ("trim", "clean")]


@pytest.fixture(autouse=True)
def _qt():
    yield _app()


def large_table(controller):
    table = record(controller)["table"]
    types = model_types(controller)
    with controller._project_store.read_lease() as store:
        names = [r[0] for r in store.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_name = ? ORDER BY ordinal_position", [table])]
        shown = [n for n in names if n != "__rn" and not n.startswith("__failed:") and n != "Id"]
        rows = []
        for name in shown:
            flag = f'"__failed:{name}"' if f"__failed:{name}" in names else "NULL"
            got = store.execute(f'SELECT CAST("{name}" AS VARCHAR), {flag} FROM "{table}" ORDER BY "__rn"')
            rows.append(["ERR" if failed else canon(v, types[name]) for v, failed in got])
    return shown, rows, {n: types[n] for n in shown}


@pytest.mark.parametrize("command,kind", CASES)
def test_small_and_large_give_the_same(command, kind, tmp_path):
    blank = command == "remove_blank_rows"
    controller, sid = large_start(tmp_path, kind, blank)
    try:
        calls = large_calls(controller, sid, command, kind)
        if command == "fill":
            calls = calls[:1]
        state = record(controller)["table"]
        for slot, *args in calls:
            getattr(controller, slot)(*args)
            wait(controller)
        if record(controller)["table"] == state:
            pytest.skip(f"the large table refuses in words: {controller.statusMessage}")
        headers, large, types = large_table(controller)
    finally:
        controller._close_project_store()
    steps = small_steps(command, kind)[:1] if command == "fill" else small_steps(command, kind)
    # UX30.A2 (OI-762): the second Change Type replaces the first on both sizes, so both read the file's cells
    replaced = (command, kind) == ("change_type", "errors")
    small_headers, rows, small_types = small_run(
        kind, steps, repeat=REPEAT, blank=blank, command=command, type_replaced=replaced)
    if small_headers is None:
        pytest.skip(f"the small table refuses in words: {small_types or rows}")
    for name, cells in zip(headers, large):
        mt = types[name]
        assert small_types.get(name, "text") == mt, f"{name}: model type small {small_types.get(name)} large {mt}"
        want = [canon(row[name], mt) for row in rows]
        assert cells == want, f"{name}: large {cells[:10]} != small {want[:10]}"
    if replaced:
        assert large[headers.index("V")] == ERROR_TEXTS * REPEAT, large[headers.index("V")][:10]
