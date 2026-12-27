"""UX24.B3 OI-404: the refusal of a text operation after a reshaping step says what to do, and doing it works."""

from __future__ import annotations

import pytest

from analytics_studio.power_query_m import PowerQueryMScriptError, steps_to_m_script

STEPS = [{"op": "promote_headers"}, {"op": "split_column", "column": "Code", "delimiter": ":"}]


def test_the_split_refusal_names_the_next_step():
    with pytest.raises(PowerQueryMScriptError) as refused:
        steps_to_m_script(STEPS, "Sales Data")
    assert str(refused.value) == (
        "M text operation 'split_column' after a schema reshaping step requires an explicit text conversion "
        "for 'Code': change the type of 'Code' to Text first."
    )


def test_the_named_step_lifts_the_refusal():
    cast = {"op": "convert_type", "column": "Code", "type": "text"}
    assert "Splitter.SplitTextByEachDelimiter" in steps_to_m_script([STEPS[0], cast, STEPS[1]], "Sales Data")
