"""WIRE1: a Power Query script step stores Duration columns (as days) and all-null columns.

The expected values come from the measured load model (duration_days, copied here so the test does not import
anything outside the repository). Refusals that stay: datetimezone, list, record, table, binary, function.
"""

from __future__ import annotations

import json
import random
import re
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from typing import Any

import pytest

from analytics_studio.file_import import ImportCandidate
from analytics_studio.m_script_step import output_types
from analytics_studio.transformations import TransformationError, apply_transformations

TICKS_PER_DAY = 864_000_000_000
ANSWERS = Path(__file__).with_name("pq_wire_answers.json")
INITIAL = {"Stamp": "text", "Amount": "whole_number"}
HEADERS = ["Stamp", "Amount"]


def duration_days(ticks: int) -> float:
    """The loaded double of a duration: the correctly rounded ticks / 864e9 (measured)."""
    return float(Fraction(ticks, TICKS_PER_DAY))


def source() -> ImportCandidate:
    return ImportCandidate("inline", list(HEADERS),
                           [{"Stamp": "2026-01-02 03:04:05", "Amount": "7"}], {}, [])


def run(script: str):
    steps = [{"op": "m_script", "script": script, "source_binding": "Source"}]
    return apply_transformations(source(), steps, initial_types=INITIAL)


def script_of(body: str) -> str:
    return f"let Source = Sales, R = {body} in R"


C107 = ('Table.AddColumn(Table.AddColumn(Source, "Dur", each #datetime(2026,1,2,3,4,5) - #datetime(2026,1,1,0,0,0),'
        ' type duration), "Days", each Duration.Days([Dur]), Int64.Type)')
C107_HOURS = ('Table.AddColumn(Table.AddColumn(Source, "Dur", each #datetime(2026,1,2,3,4,5) - #datetime(2026,1,1,0,0,0),'
              ' type duration), "Hours", each Duration.TotalHours([Dur]), type number)')
C010 = 'Table.SelectColumns(Source, {"Stamp", "Nope", "Amount"}, MissingField.UseNull)'


def test_duration_column_matrix_stored_as_days() -> None:
    seconds = [0, 1, -1, 4.5, 86400, -2 * 86400 - 3 * 3600 - 4 * 60 - 5.5, 123 * 86400, 1e-7 * 3, 2 * 86400 + 24 * 3600]
    rng = random.Random(1123)
    seconds += [rng.randint(-10**9, 10**9) + rng.choice([0, 0.5, 0.25]) for _ in range(40)]
    # tick-level and sub-second edges: one tick, one second, k * 864e9 / n +- 1 tick
    seconds += [1e-7, -1e-7, 2e-7, 1.0, -1.0, 0.5, -0.5, 86400.0, 86400.0 + 1e-7, 86400.0 - 1e-7,
                86400 / 3, -86400 / 7, 0.1, 0.3, 86400 * 1000 / 7 + 1e-7, -86400 * 1000 / 7 - 1e-7]
    cells = ", ".join(f"{{#duration(0,0,0,{s!r})}}" for s in seconds)
    out = run(script_of(f"#table(type table [a=duration], {{{cells}}})"))
    assert out.headers == ["a"]
    column = [row["a"] for row in out.rows]
    expected = [Decimal(repr(duration_days(round(Fraction(s) * 10**7)))) for s in seconds]
    assert column == expected


def test_derived_duration_columns_match_m_values() -> None:
    out = run(script_of(C107))
    row = out.rows[0]
    one_day_3h4m5s = TICKS_PER_DAY + (3 * 3600 + 4 * 60 + 5) * 10**7
    assert row["Dur"] == Decimal(repr(duration_days(one_day_3h4m5s)))
    assert row["Days"] == 1


def test_c107_hours_column_is_a_double() -> None:
    out = run(script_of(C107_HOURS))
    assert float(out.rows[0]["Hours"]) == pytest.approx(27.0 + 4 / 60 + 5 / 3600)
    assert output_types(HEADERS, INITIAL, script_of(C107_HOURS), "Source") == {
        "Stamp": "text", "Amount": "whole_number", "Dur": "decimal_number", "Hours": "decimal_number"}


def test_c107_preview_types_and_reopen() -> None:
    types = output_types(HEADERS, INITIAL, script_of(C107), "Source")
    assert types == {"Stamp": "text", "Amount": "whole_number", "Dur": "decimal_number", "Days": "whole_number"}
    first = run(script_of(C107))
    # reopen: the stored columns feed the next step with the types the preview gave them
    reopen = "let Source = Sales, R = Table.SelectColumns(Source, {\"Dur\", \"Days\"}) in R"
    again = apply_transformations(first, [{"op": "m_script", "script": reopen, "source_binding": "Source"}],
                                  initial_types={"Stamp": "text", "Amount": "whole_number",
                                                 "Dur": "decimal_number", "Days": "whole_number"})
    assert again.rows == [{"Dur": first.rows[0]["Dur"], "Days": 1}]


def test_c010_all_null_column_is_stored_blank() -> None:
    out = run(script_of(C010))
    assert out.headers == ["Stamp", "Nope", "Amount"]
    assert out.rows == [{"Stamp": "2026-01-02 03:04:05", "Nope": None, "Amount": 7}]
    assert output_types(HEADERS, INITIAL, script_of(C010), "Source")["Nope"] == "any"


@pytest.mark.parametrize("body", [
    'Table.AddColumn(Source, "X", each #datetimezone(2026,1,2,3,4,5,4,0), type datetimezone)',
    'Table.AddColumn(Source, "X", each {1}, type list)',
    'Table.AddColumn(Source, "X", each [a = 1], type record)',
    'Table.AddColumn(Source, "X", each #table({"a"}, {{1}}), type table)',
    'Table.AddColumn(Source, "X", each #binary({1, 2}), type binary)',
    'Table.AddColumn(Source, "X", each (x) => x, type function)',
])
def test_refusals_kept(body: str) -> None:
    with pytest.raises(TransformationError, match="cannot be stored"):
        run(script_of(body))


def test_mixed_any_column_with_duration_is_refused() -> None:
    body = '#table({"a"}, {{#duration(0,0,0,1)}, {"x"}})'
    with pytest.raises(TransformationError, match="A column that holds durations together with other values cannot be stored"):
        run(script_of(body))


def test_any_column_of_only_durations_is_stored_as_days() -> None:
    body = 'Table.AddColumn(Source, "X", each #duration(0,0,0,1.5))'
    out = run(script_of(body))
    assert out.rows[0]["X"] == Decimal(repr(duration_days(15_000_000)))


def test_saved_power_bi_rows_with_one_duration_column() -> None:
    rows = json.loads(ANSWERS.read_text(encoding="utf-8"))
    checked = 0
    for row in rows:
        match = re.fullmatch(r"#table\(type table \[a=duration\],\{\{#duration\(([^)]*)\)\}\}\)", row["m"])
        if match is None:
            continue
        args = [float(x) for x in match.group(1).split(",")]
        seconds = args[3] + args[2] * 60 + args[1] * 3600 + args[0] * 86400
        expected = float(row["answer"].split("DATA\n", 1)[1].split("\n")[1].split("{")[0].split("|")[1])
        out = run(script_of(f"#table(type table [a=duration], {{{{#duration({match.group(1)})}}}})"))
        assert float(out.rows[0]["a"]) == expected, (row["id"], seconds)
        checked += 1
    assert checked == 1


# ---- WIRE1 pass 2 --------------------------------------------------------------------------------------------------

def chain(*scripts: str):
    steps = [{"op": "m_script", "script": script, "source_binding": "Source"} for script in scripts]
    return apply_transformations(source(), steps, initial_types=INITIAL)


def test_mixed_column_reports_the_blocker_first() -> None:
    body = '#table({"a"}, {{#duration(0,0,0,1)}, {#datetimezone(2026,1,2,3,4,5,4,0)}})'
    with pytest.raises(TransformationError, match="A datetimezone value cannot be stored"):
        run(script_of(body))


def test_later_step_cannot_read_a_stored_duration_column() -> None:
    with pytest.raises(TransformationError, match="reads a duration column of an earlier step.*Dur"):
        chain(script_of(C107), script_of('Table.AddColumn(Source, "Y", each [Dur] - #duration(0,1,0,0), type duration)'))


def test_later_step_cannot_read_duration_columns_implicitly() -> None:
    with pytest.raises(TransformationError, match="reads a duration column of an earlier step"):
        chain(script_of(C107), script_of('Table.AddColumn(Source, "Y", each List.Count(Record.FieldValues(_)))'))


def test_later_steps_that_do_not_name_the_duration_column_run() -> None:
    out = chain(script_of(C107), script_of('Table.SelectRows(Source, each [Amount] > 0)'),
                script_of('Table.SelectColumns(Source, {"Stamp", "Amount"})'))
    assert out.headers == ["Stamp", "Amount"]
    assert out.rows == [{"Stamp": "2026-01-02 03:04:05", "Amount": 7}]
    kept = chain(script_of(C107), script_of('Table.SelectRows(Source, each [Amount] > 0)'))
    assert kept.rows[0]["Dur"] == Decimal(repr(duration_days(TICKS_PER_DAY + (3 * 3600 + 4 * 60 + 5) * 10**7)))


def test_preview_shows_days_for_a_duration_cell() -> None:
    from analytics_studio.m_script_view import preview_step

    stored = run(script_of(C107))
    preview = preview_step(stored, script_of('Table.SelectRows(Source, each true)'), "Source",
                           {"Stamp": "text", "Amount": "whole_number", "Dur": "decimal_number",
                            "Days": "whole_number"}, "R")
    assert preview.rows[0]["Dur"] == Decimal(repr(duration_days(TICKS_PER_DAY + (3 * 3600 + 4 * 60 + 5) * 10**7)))
    assert preview.column_types["Dur"] == "decimal_number"


def test_duration_into_number_column_stores_days() -> None:
    # UNMEASURED (guess): a duration cell in a column ascribed type number is stored as days, the double load model
    out = run(script_of('Table.AddColumn(Source, "X", each #duration(0,0,0,1.5), type number)'))
    assert out.rows[0]["X"] == Decimal(repr(duration_days(15_000_000)))


def test_null_typed_column_with_values_stores_the_values() -> None:
    # UNMEASURED (guess): type null with non-null values keeps the values, stored as any
    out = run(script_of('Table.AddColumn(Source, "X", each 1, type null)'))
    assert out.rows[0]["X"] == Decimal("1")


PROBE_COLUMNS = {
    "02:b01": ("id", "d", "td", "th", "dy", "hr"),
    "03:c01": ("id", "d"),
    "04:d01": ("id", "ticks", "d"),
    "11:e01": ("id", "d", "td", "th", "dy"),
}


def _power_bi_rows(answer: str) -> tuple[list[tuple[str, str]], dict[str, dict[str, str]]]:
    lines = answer.split("\n")
    header = lines[lines.index("DATA") + 1]
    columns = [re.match(r"MWire__\[(\w+)\]:(\w+)", part).groups() for part in header[2:].split("|")]
    rows: dict[str, dict[str, str]] = {}
    for line in lines[lines.index("DATA") + 2:]:
        if line.startswith(("DROPPED", "XQ|")):
            break
        if not line.startswith("R|"):
            continue
        cells = [re.sub(r"\{\w+\}$", "", part) for part in line[2:].split("|")]
        rows[cells[0]] = dict(zip([name for name, _ in columns], cells))
    return columns, rows


def _same_double(app: Any, power_bi: str) -> bool:
    if power_bi == "<null>" or app is None:
        return power_bi == "<null>" and app is None
    return float(f"{float(app):.15g}") == float(f"{float(power_bi):.15g}")


@pytest.mark.parametrize("probe", sorted(PROBE_COLUMNS))
def test_saved_power_bi_probe_replays_through_the_script_step(probe: str) -> None:
    rows = {row["id"]: row for row in json.loads(ANSWERS.read_text(encoding="utf-8"))}
    m = rows[probe]["m"]
    answer = rows[probe]["answer"]
    types, power_bi = _power_bi_rows(answer)
    out = run(f"let Source = Sales, R = ({m}) in R")
    checked = 0
    for app_row in out.rows:
        pbi = power_bi[str(app_row["id"])]
        for name in PROBE_COLUMNS[probe]:
            kind = dict(types)[name]
            expected = pbi[name]
            if kind == "Int64":
                assert app_row[name] == (None if expected == "<null>" else int(expected)), (probe, name, app_row["id"])
            else:
                assert _same_double(app_row[name], expected), (probe, name, app_row["id"], app_row[name], expected)
            checked += 1
    assert checked >= 2 * len(PROBE_COLUMNS[probe])
