"""UX29.A1 OI-747: an unquoted table name with a space is refused with a sentence that says it needs quotes."""
import pytest

from test_ux19_a3_large import pair

QUOTES = "The table name Append query needs single quotes: write 'Append query'."


@pytest.fixture(scope="module")
def both(tmp_path_factory):
    made = pair(tmp_path_factory, ["Region", "E", "Amount", "Qty"], [["a", "x", "1", "1"], ["b", "y", "2", "1"]] * 10)
    for controller in made[1:]:
        controller._project["model"]["tables"][0]["name"] = "Append query"
        controller._refresh_model_view()
    return made


@pytest.mark.parametrize("size", [1, 2], ids=["memory", "large"])
@pytest.mark.parametrize("expression", ["SUM(Append query[Amount])", "COUNTROWS(Append query)", "sum(append  query[Amount])"])
def test_the_refusal_names_the_quoted_table(both, size, expression):
    assert not both[size].create_measure("m", expression)
    assert both[size].statusMessage == "Could not create measure: " + QUOTES


@pytest.mark.parametrize("size", [1, 2], ids=["memory", "large"])
def test_another_unknown_function_reads_as_before(both, size):
    assert not both[size].create_measure("m", "SUM(Other query[Amount])")
    assert both[size].statusMessage == "Could not create measure: Function OTHER is not supported by the local DAX engine."


def test_an_edited_measure_says_it_too(both):  # the large table: its route knows the table by its model name
    controller = both[2]
    assert controller.create_measure("kept", "SUM('Append query'[Amount])"), controller.statusMessage
    assert not controller.update_measure("kept", "kept", "SUM(Append query[Amount])")
    assert controller.statusMessage == "Could not update measure: " + QUOTES
