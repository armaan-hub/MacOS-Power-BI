"""UX24.B3 OI-446: the large-table Change type note names only a form that type really refuses."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.test_p2_store_convert_wording import (  # noqa: F401 (fixtures)
    convert, make_controller, no_blocking_dialogs, qapp, wait_for_job,
)

# day first is refused; 05/01/2026 (month first) converts
NAMED = {"whole_number": "1.000,50", "decimal_number": "1.000,50", "date": "25/01/2026", "datetime": "25/01/2026"}
LABELS = {"whole_number": "Whole number", "decimal_number": "Decimal number", "date": "Date", "datetime": "Date/time"}


@pytest.mark.parametrize("type_name", list(NAMED))
def test_the_note_names_a_form_this_type_refuses(tmp_path: Path, type_name: str, qapp, no_blocking_dialogs) -> None:  # noqa: F811
    controller, sid = make_controller(tmp_path, ["id", "w"], [["a", NAMED[type_name]], ["b", "apple"]])
    try:
        assert convert(controller, sid, "w", type_name) is True
        wait_for_job(controller)
        assert controller.statusMessage == (
            f"None of the 2 values in this column can be converted to {LABELS[type_name]} (forms that depend on a "
            f"regional setting, such as {NAMED[type_name]}, are not converted yet)."
            " Column 'w' was not changed: replace its values first, or keep it as text."
        )
    finally:
        controller._close_project_store()
