"""Changed Type and Changed Type with Locale: the app path against Power BI's saved answers.

Every row of tests/pq_change_type_answers.json is run through parse_m_query_script and apply_transformations, the
same path the app uses. Each row must end in one of: the same value as Power BI, an error cell where Power BI also
gives an error, or a refusal (UnsupportedTextConversion, "is not supported by this engine yet"). A different value,
or an error cell where Power BI has a value, fails the test. Rows the app path cannot run are listed as skipped
with the reason.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from datetime import date, datetime, time
from decimal import Decimal
from pathlib import Path

import pytest

from analytics_studio.file_import import ImportCandidate
from analytics_studio.power_query_m import PowerQueryMScriptError, parse_m_query_script
from analytics_studio.power_query_values import PowerQueryCellError, is_cell_error
from analytics_studio.transformations import (
    TransformationError,
    UnsupportedTextConversion,
    apply_transformations,
)

ANSWERS = Path(__file__).with_name("pq_change_type_answers.json")
MEASURED_CULTURES = {"en-US", "en-GB", "en-IN", "de-DE", "fr-FR"}
M_TYPES = {
    "type number", "Int64.Type", "type date", "type datetime", "type time", "type logical",
    "Currency.Type", "Percentage.Type", "type text",
}
EXPRESSION = re.compile(
    r'Table\.TransformColumnTypes\(#table\(\{"a"\},\{\{(?P<src>"(?:[^"]|"")*"|-?[0-9.]+(?:e[-+]?[0-9]+)?)\}\}\), '
    r'\{\{"a", (?P<type>[^}]*)\}\}(?:, "(?P<culture>[^"]*)")?\)\{0\}\[a\]$'
)


def _unescape_text(literal: str) -> str:
    text = literal[1:-1].replace('""', '"')
    text = text.replace("#(#)", "#")
    return re.sub(r"#\(([0-9A-F]{4})\)", lambda match: chr(int(match.group(1), 16)), text)


def _classify(expression: str) -> tuple[str, tuple | None]:
    """Return ("run", (source, type, culture)) or ("skip", reason)."""
    if expression.startswith("Table.RowCount("):
        return "skip", "RowCount over an empty table: no cell value to convert"
    if expression.startswith("(try "):
        return "skip", "try wraps the answer in an error record, not a cell"
    match = EXPRESSION.match(expression)
    if match is None:
        return "skip", "expression shape not handled by this harness (fraction source, record option or other)"
    culture = match["culture"]
    if culture is not None and culture not in MEASURED_CULTURES:
        return "skip", f"culture {culture!r} is rejected by the app's culture check, not a conversion"
    type_name = match["type"] if match["type"] in M_TYPES else None
    if type_name is None:
        return "skip", f"type {match['type']!r} is not a Changed Type the app path runs"
    if type_name == "type text":
        return "skip", "text target with a culture: the app has no locale text conversion (step validation rejects it)"
    if type_name in {"Currency.Type", "Percentage.Type"}:
        return "skip", "Currency.Type and Percentage.Type are not in the local M subset (refused before data runs)"
    source = match["src"]
    value = _unescape_text(source) if source.startswith('"') else float(source)
    return "run", (value, type_name, culture)


def _script(target: str, culture: str | None) -> str:
    culture_text = f', "{culture}"' if culture else ""
    return f'let Source = #"S", T = Table.TransformColumnTypes(Source,{{{{"a", {target}}}}}{culture_text}) in T'


def _app_value(source_value, target: str, culture: str | None):
    """Run one probe through the app path. Returns the cell value, or raises what the app raises."""
    script = _script(target, culture)
    initial = "text" if isinstance(source_value, str) else "number"
    _, steps = parse_m_query_script(script, "S", initial_column_types={"a": initial})
    result = apply_transformations(
        ImportCandidate(kind="csv", headers=["a"], rows=[{"a": source_value}], options={}, notices=[]),
        steps,
        initial_types={"a": initial},
    )
    return result.rows[0]["a"]


def _power_bi_value(answer: str):
    """Parse a saved Power BI answer. Returns ("error", None), ("value", value) or ("unknown", None)."""
    if answer.startswith("ERR:"):
        return "error", None
    if answer == "V:null":
        return "value", None
    if answer.startswith("V:number:"):
        return "value", Decimal(answer[len("V:number:"):])
    if answer.startswith("V:date:"):
        return "value", date.fromisoformat(answer[len("V:date:"):])
    if answer.startswith("V:datetime:"):
        text = answer[len("V:datetime:"):]
        head, _, fraction = text.partition(".")
        digits = fraction[:6].ljust(6, "0")
        assert not fraction[6:].strip("0"), f"fraction beyond microseconds: {answer}"
        return "value", datetime.fromisoformat(f"{head}.{digits}")
    if answer.startswith("V:time:"):
        text = answer[len("V:time:"):]
        head, _, fraction = text.partition(".")
        digits = fraction[:6].ljust(6, "0")
        assert not fraction[6:].strip("0"), f"fraction beyond microseconds: {answer}"
        return "value", time.fromisoformat(f"{head}.{digits}" if fraction else head)
    if answer in ("V:true", "V:false"):
        return "value", answer == "V:true"
    return "unknown", None


def _outcome(source_value, target: str, culture: str | None, answer: str) -> str:
    """Compare one app result with one Power BI answer. Returns one outcome label."""
    kind, expected = _power_bi_value(answer)
    if kind == "unknown":
        return "skipped_unknown_answer"
    try:
        value = _app_value(source_value, target, culture)
    except PowerQueryMScriptError:
        return "refused_before_data"
    except UnsupportedTextConversion:
        return "refused"
    except TransformationError as exc:
        if "is not supported by this engine yet" in str(exc):
            return "refused"
        return "both_error" if kind == "error" else "DIFF_app_raised"
    if is_cell_error(value) or isinstance(value, PowerQueryCellError):
        return "both_error" if kind == "error" else "DIFF_error_cell"
    if kind == "error":
        return "DIFF_value_where_power_bi_errors"
    if isinstance(expected, Decimal) and isinstance(value, (int, float, Decimal)):
        return "same" if Decimal(str(value)) == expected else "DIFF_value"
    return "same" if value == expected and type(value) is type(expected) else "DIFF_value"


def _rows() -> list[dict]:
    return json.loads(ANSWERS.read_text(encoding="utf-8"))["probes"]


def test_every_saved_answer_row_matches_or_is_refused():
    counts: Counter[str] = Counter()
    skipped: Counter[str] = Counter()
    diffs: list[str] = []
    for probe in _rows():
        status, detail = _classify(probe["expression"])
        if status == "skip":
            skipped[detail] += 1
            continue
        source_value, target, culture = detail
        outcome = _outcome(source_value, target, culture, probe["power_bi_answer"])
        counts[outcome] += 1
        if outcome.startswith("DIFF") or outcome.startswith("skipped_unknown"):
            diffs.append(f"{probe['id']} {outcome}: {probe['expression'][:160]} => {probe['power_bi_answer'][:80]}")
    print("outcomes:", dict(counts))
    print("skipped reasons:")
    for reason, number in skipped.items():
        print(f"  {number:4d}  {reason}")
    print("skipped:", sum(skipped.values()), dict(skipped))
    assert not diffs, "\n".join(diffs[:40])
    assert counts["DIFF_value"] == 0
    assert counts["DIFF_error_cell"] == 0
    assert counts["DIFF_value_where_power_bi_errors"] == 0


@pytest.mark.parametrize("source,target", [
    ("1 aprıl 2024", "type date"),
    ("frıday, 5 April 2024", "type date"),
    ("aprİl 5 2024", "type date"),
    ("1$000", "type number"),
    ("1%000", "type number"),
    ("5 PM", "type time"),
])
def test_unmeasured_shapes_are_refused_not_stored_or_crashed(source, target):
    with pytest.raises(UnsupportedTextConversion, match="is not supported by this engine yet"):
        _app_value(source, target, "en-US")
