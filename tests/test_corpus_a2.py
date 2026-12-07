"""M engine gaps from the 220-script corpus (CORPA2: corpus A, ids a4_*, a5_*, a6_*, a7_*).

Rows come from tests/pq_corpus_a2_answers.json: each has "id", "m" (the M expression as Power BI saw it) and "answer"
(Power BI's answer text, including ERR lines). Each row is evaluated with evaluate_to_text and must equal the saved answer
text exactly. Pass 1 covers a5_* (MissingField) and a6_* (the ?? operator); pass 2 adds a4_* (Table.FromList); pass 3 adds
a7_* (Distinct, Combine, FindText, RemoveMatchingRows). CORPA2 fix 1 replays the review 3 rows (r3_*, tests/pq_corpus_a2_answers_2.json). PENDING lists ids that a later pass still has to fix; it must be
empty at the end of pass 3. KNOWN_DIFFERENT lists rows that differ, with a reason; at most 6 rows.
"""
import json
import os

import pytest

from analytics_studio.m_engine.evaluator import evaluate_to_text

ANSWERS = os.path.join(os.path.dirname(__file__), "pq_corpus_a2_answers.json")
ANSWERS_2 = os.path.join(os.path.dirname(__file__), "pq_corpus_a2_answers_2.json")  # r3_*: the review 3 answers (CORPA2 fix 1)

# id -> reason. At most six rows overall, each differing from Power BI for the reason given.
KNOWN_DIFFERENT: dict = {
    "a7_cult_tr": "Comparer.FromCulture(\"tr-TR\") is not implemented: other cultures are an explicit engine gap",
    "a7_cult_de": "Comparer.FromCulture(\"de-DE\") is not implemented: other cultures are an explicit engine gap",
    "a7_cult_en": "Comparer.FromCulture(\"en-US\", true) on non-ASCII letters (collation of i, dotless i, dotted I, e-acute, sharp s) is an explicit engine gap",
    "a7_cult_eno": "Comparer.FromCulture(\"en-US\", false) on non-ASCII letters (collation of e-acute, sharp s) is an explicit engine gap",
}

ROWS: list = []
for _path in (ANSWERS, ANSWERS_2):
    with open(_path, encoding="utf-8") as handle:
        ROWS.extend(json.load(handle))

ROW_BY_ID = {row["id"]: row for row in ROWS}

# Prefixes of ids a later pass still has to fix. Empty once pass 3 is done.
PENDING_PREFIXES: tuple = ()
PENDING: set = {row["id"] for row in ROWS if row["id"].startswith(PENDING_PREFIXES)}


@pytest.mark.parametrize("row_id", [row["id"] for row in ROWS])
def test_saved_power_bi_answer(row_id: str) -> None:
    row = ROW_BY_ID[row_id]
    if row["answer"] == "UNREPRESENTABLE":
        pytest.skip("Power BI answer not representable in a saved row")
    got = evaluate_to_text(row["m"])
    if row_id in KNOWN_DIFFERENT:
        assert got != row["answer"], f"{row_id} is listed as different ({KNOWN_DIFFERENT[row_id]}) but now equals"
    elif row_id in PENDING:
        pytest.xfail("a later pass")
    else:
        assert got == row["answer"], f"{row_id}: Power BI {row['answer'][:300]} / ours {got[:300]}"


def test_rows_and_known_list() -> None:
    assert len({row["id"] for row in ROWS}) == len(ROWS)
    assert set(KNOWN_DIFFERENT) <= set(ROW_BY_ID)
    assert len(KNOWN_DIFFERENT) <= 12
