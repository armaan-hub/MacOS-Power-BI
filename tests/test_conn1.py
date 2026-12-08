"""CONN1: a connector or server/account/service library name gets the live-source refusal, counted apart.

Such a name (Sql.Database, Odbc.DataSource, Python.Execute, Snowflake.Databases ...) reads a live source this engine
cannot reach, so it is refused with the live-source text and never run or guessed. Every other gap keeps the generic
text. The name list is literal data in m_engine/live_source_names.py (derived once from PBI_LIBRARY_NAMES).
"""

from __future__ import annotations

import pytest

from analytics_studio.file_import import ImportCandidate
from analytics_studio.m_engine import values as V
from analytics_studio.m_engine.evaluator import evaluate_to_text, root_env
from analytics_studio.m_engine.live_source_names import (
    LIVE_SOURCE_PHRASE,
    NEEDS_LIVE_SOURCE,
    NEEDS_LOCAL_RUNTIME,
    gap_message,
    is_gap_message,
    live_source_count,
    local_runtime_count,
    needs_live_source,
    needs_local_runtime,
)
from analytics_studio.m_engine.pbi_library_names import PBI_LIBRARY_NAMES
from analytics_studio.m_engine.refused_fns import is_refused
from analytics_studio.m_engine.stdlib import GLOBALS

CORE_NAMESPACES = frozenset("""Table List Text Number Date DateTime DateTimeZone Time Duration Record Value Binary
BinaryFormat Logical Currency Decimal Double Single Int8 Int16 Int32 Int64 Percentage Character Guid Uri Json Xml Csv
Excel File Folder Lines Splitter Combiner Replacer Comparer Function Type Error Diagnostics Expression Action Cube
Identity AccessControlEntry Variable Culture Tables Parquet Pdf Html Web OData Embedded Graph Module Resource""".split())
# Engine-unbound names that stay on the generic gap text (core, local-file, web, or ambiguous).
GENERIC_GAP_NAMES = ("Html.Table", "Parquet.Document", "Web.Contents", "OData.Feed", "Pdf.Tables")
AMBIGUOUS_NAMES = ("RData.FromBinary", "Twilio.URL", "Supermetrics.Render")
# Table helpers and a local folder: generic text (CONN1 review item c).
GENERIC_HELPER_NAMES = ("HexagonSmartApi.Typecast", "HexagonSmartApi.ApplyUnitsOfMeasure",
                        "HexagonSmartApi.ApplySelectList", "DeltaLake.Table", "DeltaLake.Metadata")
LIVE_CALLS = (
    'Sql.Database("server", "db")',
    'Odbc.DataSource("dsn")',
    'Odbc.InferOptions("dsn=x")',
    'Snowflake.Databases("a", "b")',
)
SCRIPT_HEADERS = ["Region", "Day"]
SCRIPT_TYPES = {"Region": "text", "Day": "date"}
SCRIPT_RAW = [["North", "2024-01-15"], ["South", "2024-01-20"]]
GENERIC_PHRASE = "is not supported by this engine yet"


def _implemented() -> frozenset:
    return frozenset(n for n in PBI_LIBRARY_NAMES if n in GLOBALS and not is_refused(n))


def _run_script(script: str):
    from analytics_studio.transformations import apply_transformations

    candidate = ImportCandidate("inline", list(SCRIPT_HEADERS),
                                [dict(zip(SCRIPT_HEADERS, row)) for row in SCRIPT_RAW], {}, [])
    step = [{"op": "m_script", "script": script, "source_binding": "Source"}]
    return apply_transformations(candidate, step, initial_types=SCRIPT_TYPES)


def _script(body: str) -> str:
    return "\n".join(["let", "    Source = Sales,", f'    Added = Table.AddColumn(Source, "N", {body}, type any)',
                      "in", "    Added"])


def test_live_source_names_are_library_names_and_not_implemented() -> None:
    assert NEEDS_LIVE_SOURCE <= PBI_LIBRARY_NAMES
    assert not (NEEDS_LIVE_SOURCE & _implemented())
    assert not any(name in root_env().vars for name in NEEDS_LIVE_SOURCE)


def test_no_live_source_name_is_a_core_namespace() -> None:
    assert not {name.split(".")[0] for name in NEEDS_LIVE_SOURCE} & CORE_NAMESPACES
    assert not any(name.startswith("#") for name in NEEDS_LIVE_SOURCE)


def test_known_connectors_are_listed() -> None:
    for name in ("Sql.Database", "Odbc.DataSource", "Odbc.Query", "Odbc.InferOptions",
                 "Snowflake.Databases", "AzureStorage.Blobs", "SharePoint.Files", "Exchange.Contents",
                 "Salesforce.Data", "Anaplan.Contents", "Oracle.Database"):
        assert needs_live_source(name), name


@pytest.mark.parametrize("name", GENERIC_GAP_NAMES + AMBIGUOUS_NAMES + GENERIC_HELPER_NAMES)
def test_generic_and_ambiguous_names_stay_generic(name: str) -> None:
    assert name in PBI_LIBRARY_NAMES
    assert not needs_live_source(name)
    assert gap_message(name) == f"The function {name} is not supported by this engine yet."


def test_count_helper_matches_the_set() -> None:
    assert live_source_count() == len(NEEDS_LIVE_SOURCE)
    assert len(NEEDS_LIVE_SOURCE) == 306
    assert local_runtime_count() == len(NEEDS_LOCAL_RUNTIME) == 3


def test_names_are_disjoint_from_implemented_set() -> None:
    assert not (NEEDS_LIVE_SOURCE & _implemented())


@pytest.mark.parametrize("call", LIVE_CALLS)
def test_live_call_notes_live_source_gap(call: str) -> None:
    name = call.split("(")[0]
    before = V.engine_gap_count()
    text = evaluate_to_text(call)
    assert text.startswith("ERR:"), text
    assert V.engine_gap_count() == before + 1
    assert V.last_engine_gap_message() == gap_message(name)
    assert LIVE_SOURCE_PHRASE in V.last_engine_gap_message()
    assert GENERIC_PHRASE not in V.last_engine_gap_message()


@pytest.mark.parametrize("name", ["Sql.Database", "Odbc.DataSource", "Odbc.InferOptions", "Snowflake.Databases"])
def test_live_call_is_refused_by_script_step(name: str) -> None:
    from analytics_studio.transformations import TransformationError

    with pytest.raises(TransformationError) as raised:
        _run_script(_script(f'each try {name}("a") otherwise 0'))
    message = str(raised.value)
    assert is_gap_message(message)
    assert f"The function {name} reads a live data source" in message
    assert "It cannot be run or checked here without that source, so this engine does not run it." in message


def test_non_connector_gap_keeps_generic_text() -> None:
    before = V.engine_gap_count()
    text = evaluate_to_text('Html.Table("a")')
    assert text.startswith("ERR:"), text
    assert V.engine_gap_count() == before + 1
    assert V.last_engine_gap_message() == "The function Html.Table is not supported by this engine yet."


def test_gap_message_helper_and_detector() -> None:
    assert is_gap_message(gap_message("Sql.Database"))
    assert is_gap_message(gap_message("Table.Foo"))
    assert not is_gap_message("The import Sql.Database matches no exports.")
    assert not is_gap_message(None)


LOCAL_RUNTIME_TEXT = ("The function {name} needs a local runtime or driver (a Python or R installation, or an Access "
                      "database driver). It cannot be run or checked here, so this engine does not run it.")
LIVE_SOURCE_TEXT = ("The function {name} reads a live data source (a server, an account or a service). It cannot be "
                    "run or checked here without that source, so this engine does not run it.")
GENERIC_TEXT = "The function {name} is not supported by this engine yet."


def test_local_runtime_names_are_exact() -> None:
    assert NEEDS_LOCAL_RUNTIME == frozenset({"Python.Execute", "R.Execute", "Access.Database"})
    for name in NEEDS_LOCAL_RUNTIME:
        assert needs_local_runtime(name) and not needs_live_source(name)
        assert gap_message(name) == LOCAL_RUNTIME_TEXT.format(name=name)


def test_live_and_generic_texts_are_exact() -> None:
    assert gap_message("Odbc.InferOptions") == LIVE_SOURCE_TEXT.format(name="Odbc.InferOptions")
    assert gap_message("Sql.Database") == LIVE_SOURCE_TEXT.format(name="Sql.Database")
    for name in GENERIC_HELPER_NAMES:
        assert gap_message(name) == GENERIC_TEXT.format(name=name)


def test_python_r_access_calls_give_local_runtime_text() -> None:
    for call, name in (('Python.Execute("x")', "Python.Execute"), ('R.Execute("x")', "R.Execute"),
                       ('Access.Database("x")', "Access.Database")):
        before = V.engine_gap_count()
        text = evaluate_to_text(call)
        assert text.startswith("ERR:"), text
        assert V.engine_gap_count() == before + 1
        assert V.last_engine_gap_message() == LOCAL_RUNTIME_TEXT.format(name=name)


def test_odbc_infer_options_gives_live_text() -> None:
    before = V.engine_gap_count()
    evaluate_to_text('Odbc.InferOptions("dsn=x")')
    assert V.engine_gap_count() == before + 1
    assert V.last_engine_gap_message() == LIVE_SOURCE_TEXT.format(name="Odbc.InferOptions")


def test_hexagon_and_deltalake_helpers_give_generic_text() -> None:
    for name in GENERIC_HELPER_NAMES:
        before = V.engine_gap_count()
        evaluate_to_text(f"{name}(1)")
        assert V.engine_gap_count() == before + 1
        assert V.last_engine_gap_message() == GENERIC_TEXT.format(name=name)


def test_is_gap_message_detects_all_three_texts() -> None:
    assert is_gap_message(LOCAL_RUNTIME_TEXT.format(name="R.Execute"))
    assert is_gap_message(LIVE_SOURCE_TEXT.format(name="Sql.Database"))
    assert is_gap_message(GENERIC_TEXT.format(name="Table.Foo"))
    assert not is_gap_message("The import R.Execute matches no exports.")
