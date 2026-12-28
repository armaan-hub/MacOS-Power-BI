"""UX28.A3 OI-504: one M run with no work budget (ENGAGED == 0). Not named test_m_*, so the default budget fixture leaves it alone."""
from analytics_studio.m_engine import budget as B
from analytics_studio.m_engine.evaluator import evaluate, root_env
from analytics_studio.m_engine.parser import parse


def test_text_list_record_and_table_values_build_without_a_budget():
    assert B.ENGAGED[0] == 0 and B.local.budget is None
    value = lambda source: evaluate(parse(source), root_env())  # noqa: E731
    assert value('"ab" & "cd"').value == "abcd"
    assert len(value("{1, 2, 3} & {4}").items) == 4
    assert [name for name, _ in value('[a = 1, b = "x"]').fields] == ["a", "b"]
    assert len(value('#table({"a"}, {{1}, {2}, {3}})').rows) == 3
