"""AUDIT1: lock 479 everyday Power Query answers from the audit against Power BI."""

from __future__ import annotations

import collections
import json
import os
from pathlib import Path
import time
import unittest

from analytics_studio.m_engine.evaluator import evaluate_to_text

ANSWERS_PATH = Path(__file__).parent / "pq_audit1_answers.json"

EXPECTED_EQ_COUNT = 454
EXPECTED_REF_KEYS = sorted([
    "83", "118", "215", "219", "253", "254", "255", "256", "257", "262", "263",
    "264", "328", "399", "423", "437", "438", "451", "453", "469", "471", "472", "474",
])
EXPECTED_ENGERR_KEYS: list[str] = []
EXPECTED_BOTHERR_KEYS = ["393", "406"]

# Exact engine text of every row that is not EQ (23 REF + 2 BOTHERR = 25 rows; key 466 became EQ and key 451
# moved from ENGERR to REF on Json.FromValue of binary, same as 453). Any change in a refused row fails loudly.
PINNED_ENGINE_TEXT: dict[str, str] = {
    "83": "ERR:Expression.Error: The profile of a typed column with nulls or no values is not supported by this engine yet.",
    "118": "ERR:Expression.Error: The duration text is not supported by this engine yet.",
    "215": "ERR:Expression.Error: The Json.FromValue of this kind is not supported by this engine yet.",
    "219": "ERR:Expression.Error: The Json.FromValue of this kind is not supported by this engine yet.",
    "253": "ERR:Expression.Error: The result of Number.Power for this input cannot be reproduced exactly by the local engine.",
    "254": "ERR:Expression.Error: The JSON number that is not finite is not supported by this engine yet.",
    "255": "ERR:Expression.Error: The result of Number.Log for this input cannot be reproduced exactly by the local engine.",
    "256": "ERR:Expression.Error: The JSON number that is not finite is not supported by this engine yet.",
    "257": "ERR:Expression.Error: The JSON number that is not finite is not supported by this engine yet.",
    "262": "ERR:Expression.Error: The JSON number that is not finite is not supported by this engine yet.",
    "263": "ERR:Expression.Error: The JSON number that is not finite is not supported by this engine yet.",
    "264": "ERR:Expression.Error: The JSON number that is not finite is not supported by this engine yet.",
    "328": "ERR:Expression.Error: The culture 'es-ES' is not supported by this engine yet.",
    "393": "ERR:SYNTAX: Expected ')', found '=>'",
    "399": "ERR:Expression.Error: The JSON number that is not finite is not supported by this engine yet.",
    "406": "ERR:SYNTAX: Expected a primitive type, found 'Int64.Type'",
    "423": "ERR:Expression.Error: The Value.Divide precision argument is not supported by this engine yet.",
    "437": "ERR:Expression.Error: The Function.ScalarVector (it is a hook for connector authors, not for report queries) is not supported by this engine yet.",
    "438": "ERR:Expression.Error: The Function.IsDataSource of a value that is not a function written in M is not supported by this engine yet.",
    "451": "ERR:Expression.Error: The Json.FromValue of this kind is not supported by this engine yet.",
    "453": "ERR:Expression.Error: The Json.FromValue of this kind is not supported by this engine yet.",
    "469": "ERR:Expression.Error: The Table.View (it is a hook for connector authors, not for report queries) is not supported by this engine yet.",
    "471": "ERR:Expression.Error: The Json.FromValue of this kind is not supported by this engine yet.",
    "472": "ERR:Expression.Error: The number column with a cell of another type is not supported by this engine yet.",
    "474": "ERR:Expression.Error: The table row whose length differs from the column count is not supported by this engine yet.",
}


def _is_error(text: str) -> bool:
    return "E1:" in text or text.startswith("ERR")


def _classify(powerbi: str, engine: str) -> str:
    if engine == powerbi:
        return "EQ"
    if "not supported" in engine or "cannot be reproduced" in engine:
        return "REF"
    if engine.startswith("EXC"):
        return "EXC"
    if _is_error(powerbi) and _is_error(engine):
        return "BOTHERR"
    if _is_error(powerbi):
        return "PBI-ERR"
    if _is_error(engine):
        return "ENGERR"
    return "DIFF"


class Audit1Tests(unittest.TestCase):
    by_class: dict[str, list[tuple[str, str, str]]]

    @classmethod
    def setUpClass(cls) -> None:
        if not hasattr(time, "tzset"):
            raise unittest.SkipTest("time.tzset is required to pin Asia/Kolkata")
        old_tz = os.environ.get("TZ")
        os.environ["TZ"] = "Asia/Kolkata"
        time.tzset()
        try:
            rows = json.loads(ANSWERS_PATH.read_text(encoding="utf-8"))
            by_class: dict[str, list[tuple[str, str, str]]] = collections.defaultdict(list)
            for row in rows:
                key = str(row["key"])
                powerbi = str(row["powerbi"])
                try:
                    engine = evaluate_to_text(row["script"])
                except Exception as exc:
                    engine = "EXC " + repr(exc)
                cls_name = _classify(powerbi, engine)
                by_class[cls_name].append((key, powerbi, engine))
            cls.by_class = by_class
        finally:
            if old_tz is None:
                os.environ.pop("TZ", None)
            else:
                os.environ["TZ"] = old_tz
            time.tzset()

    def test_no_silent_difference(self) -> None:
        unexpected: list[tuple[str, str, str, str]] = []
        for cls_name in ("DIFF", "PBI-ERR", "EXC"):
            for key, powerbi, engine in self.by_class[cls_name]:
                unexpected.append((cls_name, key, powerbi, engine))
        if unexpected:
            for cls_name, key, powerbi, engine in unexpected:
                print(f"{cls_name} key={key}\n  PBI={powerbi}\n  ENG={engine}")
            self.fail(
                f"Expected 0 DIFF/PBI-ERR/EXC, found {len(unexpected)}: "
                + ", ".join(f"{cls_name}:{key}" for cls_name, key, _, _ in unexpected)
            )

    def test_equal_count(self) -> None:
        self.assertEqual(len(self.by_class["EQ"]), EXPECTED_EQ_COUNT)

    def test_refused_count(self) -> None:
        ref_keys = sorted(key for key, _, _ in self.by_class["REF"])
        self.assertEqual(len(ref_keys), len(EXPECTED_REF_KEYS))
        self.assertEqual(ref_keys, EXPECTED_REF_KEYS)

    def test_known_engine_errors(self) -> None:
        engerr_keys = sorted(key for key, _, _ in self.by_class["ENGERR"])
        botherr_keys = sorted(key for key, _, _ in self.by_class["BOTHERR"])
        self.assertEqual(engerr_keys, EXPECTED_ENGERR_KEYS)
        self.assertEqual(botherr_keys, EXPECTED_BOTHERR_KEYS)

    def test_pinned_non_equal_rows(self) -> None:
        actual = {
            key: engine
            for cls_name, items in self.by_class.items()
            if cls_name != "EQ"
            for key, _powerbi, engine in items
        }
        self.assertEqual(sorted(actual), sorted(PINNED_ENGINE_TEXT))
        for key, expected in PINNED_ENGINE_TEXT.items():
            self.assertEqual(actual[key], expected, f"key={key}")
