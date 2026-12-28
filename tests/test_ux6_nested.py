"""UX6.3 (DT-011, DT-012): nested JSON and XML cells.

Expected tables are written out in plain Python from the synthetic files below, never read back from the code under test.
Rules: a JSON object is a Record cell and an array a List cell (Power Query, from docs, not measured); an XML file loads
the way Xml.Tables shapes it (attribute columns, Element:Text, repeated children as a Table column; measured answers
tests/pq_xml_tables_answers.json).
"""

from __future__ import annotations

import json
from decimal import Decimal

import pytest

from analytics_studio.file_import import FileImportError, parse_file
from analytics_studio.power_query_values import (
    cell_to_text,
    is_supported_cell_value,
    nested_kind,
)
from analytics_studio.transformations import infer_column_types


def _write(tmp_path, name, text):
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


def _plain(value):
    """A nested cell as plain Python (dict / list), for comparison."""
    if isinstance(value, dict):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_plain(item) for item in value]
    return value


def test_json_nested_object_is_a_record_column(tmp_path):
    records = [{"id": i + 1, "name": f"cust{i + 1}", "address": {"city": f"City{i + 1}", "zip": 1000 + i}} for i in range(4)]
    candidate = parse_file(_write(tmp_path, "c16.json", json.dumps(records)))
    assert candidate.headers == ["id", "name", "address"]
    assert len(candidate.rows) == 4
    for row, record in zip(candidate.rows, records):
        assert nested_kind(row["address"]) == "Record"
        assert _plain(row["address"]) == record["address"]
        assert row["id"] == record["id"]


def test_json_nested_array_is_a_list_column_and_only_top_level_is_expanded(tmp_path):
    payload = '[{"id":1,"tags":["a","b"],"deep":{"inner":{"x":1},"list":[{"k":2}]}},{"id":2,"tags":[],"deep":null}]'
    candidate = parse_file(_write(tmp_path, "list.json", payload))
    assert candidate.headers == ["id", "tags", "deep"]
    first, second = candidate.rows
    assert nested_kind(first["tags"]) == "List" and _plain(first["tags"]) == ["a", "b"]
    assert nested_kind(second["tags"]) == "List" and _plain(second["tags"]) == []
    assert nested_kind(first["deep"]) == "Record"
    assert nested_kind(first["deep"]["inner"]) == "Record"
    assert nested_kind(first["deep"]["list"]) == "List"
    assert second["deep"] is None


def test_json_numbers_inside_nested_cells_keep_decimal(tmp_path):
    candidate = parse_file(_write(tmp_path, "num.json", '[{"a":{"p":1.5,"q":2}}]'))
    cell = candidate.rows[0]["a"]
    assert cell["p"] == Decimal("1.5") and cell["q"] == 2 and is_supported_cell_value(cell)


def test_nested_column_type_is_any_and_text_boundary_is_the_kind_word(tmp_path):
    candidate = parse_file(_write(tmp_path, "t.json", '[{"id":1,"r":{"a":1},"l":[1]}]'))
    types = infer_column_types(candidate.headers, candidate.rows, import_rules=2)
    assert types["r"] == "any" and types["l"] == "any" and types["id"] != "any"
    assert cell_to_text(candidate.rows[0]["r"]) == "[Record]"
    assert cell_to_text(candidate.rows[0]["l"]) == "[List]"


def test_flat_json_is_unchanged(tmp_path):
    records = [{"id": i + 1, "name": f"cust{i + 1}", "amount": (i + 1) * 2.5, "active": i % 2 == 0} for i in range(6)]
    candidate = parse_file(_write(tmp_path, "flat.json", json.dumps(records)))
    assert candidate.headers == ["id", "name", "amount", "active"]
    assert [dict(row) for row in candidate.rows] == [
        {"id": r["id"], "name": r["name"], "amount": Decimal(str(r["amount"])), "active": r["active"]} for r in records
    ]


def test_json_too_deep_nesting_is_refused_with_an_import_error(tmp_path):
    deep = "[{\"a\":" + "[" * 200 + "1" + "]" * 200 + "}]"
    with pytest.raises(FileImportError):
        parse_file(_write(tmp_path, "deep.json", deep))


def test_xml_attribute_and_repeated_elements_load(tmp_path):
    xml = "<orders>" + "".join(
        f'<order id="{i + 1}"><customer>cust{i + 1}</customer><item>a{i + 1}</item><item>b{i + 1}</item></order>'
        for i in range(4)
    ) + "</orders>"
    candidate = parse_file(_write(tmp_path, "c17.xml", xml))
    # Xml.Tables order: one column per child-name group, then the attribute columns (answers a08b_root_attr_children_T).
    assert candidate.headers == ["customer", "item", "Attribute:id"]
    assert len(candidate.rows) == 4
    for i, row in enumerate(candidate.rows, 1):
        assert row["customer"] == f"cust{i}"
        assert row["Attribute:id"] == str(i)
        assert nested_kind(row["item"]) == "Table"
        assert _plain(row["item"]) == [{"Element:Text": f"a{i}"}, {"Element:Text": f"b{i}"}]


def test_xml_nested_group_with_structure_is_a_table_with_union_columns(tmp_path):
    # answers a01_mixed_sibling_names_T: a nested table has the union of its instances' columns, null where absent.
    xml = "<r><rec><i><a>1</a><b>2</b></i><i><a>3</a><c>4</c></i></rec><rec><i><a>5</a></i></rec></r>"
    candidate = parse_file(_write(tmp_path, "u.xml", xml))
    assert candidate.headers == ["i"]
    first, second = candidate.rows
    assert _plain(first["i"]) == [{"a": "1", "b": "2", "c": None}, {"a": "3", "b": None, "c": "4"}]
    # one instance that has children is not a simple leaf: it is still a one-row Table (answers a05_deep5_single_T)
    assert nested_kind(second["i"]) == "Table" and _plain(second["i"]) == [{"a": "5"}]


def test_xml_attributes_only_record_and_deeper_nesting(tmp_path):
    xml = '<r><rec k="v1"><sub><x>1</x><x>2</x></sub></rec><rec k="v2"><sub><x>3</x><x>4</x></sub></rec></r>'
    candidate = parse_file(_write(tmp_path, "d.xml", xml))
    assert candidate.headers == ["sub", "Attribute:k"]
    assert [row["Attribute:k"] for row in candidate.rows] == ["v1", "v2"]
    assert _plain(candidate.rows[0]["sub"]) == [{"x": [{"Element:Text": "1"}, {"Element:Text": "2"}]}]
    assert _plain(candidate.rows[1]["sub"]) == [{"x": [{"Element:Text": "3"}, {"Element:Text": "4"}]}]


def test_flat_xml_is_unchanged(tmp_path):
    xml = "<rows>" + "".join(f"<row><name>n{i + 1}</name><qty>{i + 1}</qty></row>" for i in range(4)) + "</rows>"
    candidate = parse_file(_write(tmp_path, "flat.xml", xml))
    assert candidate.headers == ["name", "qty"]
    assert [dict(row) for row in candidate.rows] == [{"name": f"n{i + 1}", "qty": str(i + 1)} for i in range(4)]


def test_xml_irregular_records_load_and_mixed_content_drops_its_text(tmp_path):
    # answers a01_mixed_sibling_names_T: siblings with different child names give one table, null where absent.
    candidate = parse_file(_write(tmp_path, "irregular.xml", "<r><x><a>1</a></x><x><b>2</b></x></r>"))
    assert candidate.headers == ["a", "b"]
    assert [dict(row) for row in candidate.rows] == [{"a": "1", "b": None}, {"a": None, "b": "2"}]
    # answers a02_mixed_content_T (UX26.B2 OI-683): text beside child elements is dropped.
    mixed = parse_file(_write(tmp_path, "mixed.xml", "<r><x><a>1</a>tail</x><x><a>2</a></x></r>"))
    assert [dict(row) for row in mixed.rows] == [{"a": "1"}, {"a": "2"}]
    # UX27.B5 OI-720: text-only records load (ux27_pbi "OI-720 two text records")
    text = parse_file(_write(tmp_path, "text.xml", "<r><x>abc</x><x>def</x></r>"))
    assert [dict(row) for row in text.rows] == [{"Element:Text": "abc"}, {"Element:Text": "def"}]


@pytest.mark.parametrize("key,xml,column,value", [
    ("r527_T", "<r><a>x</a></r>", "a", "x"), ("r309_T", "<r><a>1</a></r>", "a", "1"),
    ("a09b_one_child_T", "<r><i>1</i></r>", "i", "1")])
def test_xml_one_child_with_text_only_loads(tmp_path, key, xml, column, value):
    # UX27.B1 OI-708: saved Power BI answers of tests/pq_xml_tables_answers.json, one row and one text column.
    candidate = parse_file(_write(tmp_path, f"{key}.xml", xml))
    assert candidate.headers == [column]
    assert [dict(row) for row in candidate.rows] == [{column: value}]


@pytest.mark.parametrize("xml", [
    "<r><x>abc</x><x><a>1</a></x></r>", "<r><x><a>1</a></x><x>abc</x></r>", '<r><x id="1">abc</x></r>'])
def test_xml_other_text_records_stay_refused(tmp_path, xml):
    with pytest.raises(FileImportError):
        parse_file(_write(tmp_path, "text.xml", xml))


# ---------------------------------------------------------------- Part B: the expand steps

from analytics_studio.power_query_m import parse_m_script, steps_to_m_script  # noqa: E402
from analytics_studio.transformations import (  # noqa: E402
    TransformationError,
    apply_transformations,
    column_types_after_steps,
)


def _json_candidate(tmp_path, records):
    return parse_file(_write(tmp_path, "x.json", json.dumps(records)))


def test_expand_record_column_makes_address_city_and_zip(tmp_path):
    records = [{"id": i + 1, "address": {"city": f"City{i + 1}", "zip": 1000 + i}, "n": i} for i in range(4)]
    records[2]["address"] = None
    records[3]["address"] = {"city": "Only"}
    steps = [{"op": "expand_record_column", "column": "address", "fields": ["city", "zip"],
              "new_names": ["address.city", "address.zip"]}]
    result = apply_transformations(_json_candidate(tmp_path, records), steps)
    assert result.headers == ["id", "address.city", "address.zip", "n"]  # the new columns take the old column's place
    assert [dict(row) for row in result.rows] == [
        {"id": 1, "address.city": "City1", "address.zip": 1000, "n": 0},
        {"id": 2, "address.city": "City2", "address.zip": 1001, "n": 1},
        {"id": 3, "address.city": None, "address.zip": None, "n": 2},   # null record -> null (measured r7_tbl_nullrow)
        {"id": 4, "address.city": "Only", "address.zip": None, "n": 3},  # missing field -> null (measured r7_ac_rec_missing)
    ]
    types = column_types_after_steps(["id", "address", "n"], steps)
    assert list(types) == ["id", "address.city", "address.zip", "n"] and types["address.city"] == "any"


def test_expand_table_column_gives_one_row_per_nested_row(tmp_path):
    xml = "<orders>" + "".join(
        f'<order id="{i + 1}"><customer>c{i + 1}</customer><item>a{i + 1}</item><item>b{i + 1}</item></order>' for i in range(3)
    ) + "</orders>"
    candidate = parse_file(_write(tmp_path, "o.xml", xml))
    steps = [{"op": "expand_table_column", "column": "item", "fields": ["Element:Text"], "new_names": ["item.Element:Text"]}]
    result = apply_transformations(candidate, steps)
    assert result.headers == ["customer", "item.Element:Text", "Attribute:id"]
    expected = []
    for i in range(1, 4):
        for letter in "ab":
            expected.append({"customer": f"c{i}", "item.Element:Text": f"{letter}{i}", "Attribute:id": str(i)})
    assert [dict(row) for row in result.rows] == expected


def test_expand_list_to_rows_and_extract_values(tmp_path):
    records = [{"id": 1, "tags": ["a", "b"]}, {"id": 2, "tags": []}, {"id": 3, "tags": None}, {"id": 4, "tags": ["c"]}]
    candidate = _json_candidate(tmp_path, records)
    rows = apply_transformations(candidate, [{"op": "expand_list_to_rows", "column": "tags"}])
    assert [(row["id"], row["tags"]) for row in rows.rows] == [(1, "a"), (1, "b"), (2, None), (3, None), (4, "c")]
    joined = apply_transformations(
        _json_candidate(tmp_path, records), [{"op": "extract_list_values", "column": "tags", "delimiter": ";"}]
    )
    assert [(row["id"], row["tags"]) for row in joined.rows] == [(1, "a;b"), (2, ""), (3, None), (4, "c")]


def test_expand_refuses_a_non_record_cell_and_a_name_clash(tmp_path):
    candidate = _json_candidate(tmp_path, [{"id": 1, "a": {"x": 1}}, {"id": 2, "a": 5}])
    step = {"op": "expand_record_column", "column": "a", "fields": ["x"], "new_names": ["a.x"]}
    with pytest.raises(TransformationError):
        apply_transformations(candidate, [step])
    clash = {**step, "new_names": ["id"]}
    with pytest.raises(TransformationError):
        apply_transformations(_json_candidate(tmp_path, [{"id": 1, "a": {"x": 1}}]), [clash])


@pytest.mark.parametrize("steps, text", [
    ([{"op": "expand_record_column", "column": "address", "fields": ["city", "zip"], "new_names": ["address.city", "address.zip"]}],
     'Table.ExpandRecordColumn(Source, "address", {"city", "zip"}, {"address.city", "address.zip"})'),
    ([{"op": "expand_table_column", "column": "item", "fields": ["Element:Text"], "new_names": ["item.Element:Text"]}],
     'Table.ExpandTableColumn(Source, "item", {"Element:Text"}, {"item.Element:Text"})'),
    ([{"op": "expand_list_to_rows", "column": "tags"}], 'Table.ExpandListColumn(Source, "tags")'),
    ([{"op": "extract_list_values", "column": "tags", "delimiter": ";"}],
     'Table.TransformColumns(Source, {{"tags", each Text.Combine(List.Transform(_, Text.From), ";"), type text}})'),
])
def test_expand_steps_write_m_and_parse_it_back(steps, text):
    script = steps_to_m_script(steps, "Q")
    assert text in script
    assert parse_m_script(script, "Q") == steps
    assert "Expanded" in script or "Extracted Values" in script


# ---------------------------------------------------------------- Part B / C: the real editor and the real load path

import os  # noqa: E402
import tempfile
from pathlib import Path  # noqa: E402

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

SHOT_DIR = Path(os.environ.get("UX6_SHOT_DIR") or Path(tempfile.gettempdir()) / "ux6_shots") / "ux6_3_ui"


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication(["ux6 nested tests"])


def _shot(widget, name):
    SHOT_DIR.mkdir(parents=True, exist_ok=True)
    widget.grab().save(str(SHOT_DIR / f"{name}_light.png"))


def _controller(qapp, root, name="settings.ini"):
    from PySide6.QtCore import QSettings

    from analytics_studio.controller import StudioController

    return StudioController(qapp, QSettings(str(root / name), QSettings.Format.IniFormat))


def _click_header_expand(dialog, column_name):
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest

    header = dialog.preview_header
    index = dialog._selected_preview_candidate().headers.index(column_name)
    centre = header._expand_icon_rect(index).center()
    QTest.mouseClick(header.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(centre.x(), centre.y()))


def test_editor_shows_kind_words_header_icon_and_expands_a_record(qapp, tmp_path):
    from PySide6.QtCore import QTimer, Qt
    from PySide6.QtTest import QTest

    from analytics_studio.local_table_dialogs import TransformDataDialog

    records = [{"id": i + 1, "name": f"cust{i + 1}", "address": {"city": f"City{i + 1}", "zip": 1000 + i}} for i in range(6)]
    raw = parse_file(_write(tmp_path, "c16.json", json.dumps(records)))
    dialog = TransformDataDialog(raw)
    dialog.resize(1100, 640)
    dialog.show()
    qapp.processEvents()
    model = dialog.preview.model()
    address_column = raw.headers.index("address")
    # cell text: the kind word, italic, accent colour
    shown = model.index(0, address_column)
    assert model.data(shown, Qt.ItemDataRole.DisplayRole) == "Record"
    assert model.data(shown, Qt.ItemDataRole.FontRole).italic()
    assert model.data(shown, Qt.ItemDataRole.ForegroundRole).color().name() == "#106ebe"
    assert model.data(model.index(0, 0), Qt.ItemDataRole.DisplayRole) == "1"
    # only the nested column has the expand icon
    profiles = dialog.preview_header._profiles
    assert [bool(p.get("nested")) for p in profiles] == [False, False, True]
    _shot(dialog, "editor_record_before")

    seen = {}

    def drive():
        expand = dialog.expand_dialog
        seen["fields"] = expand._checked_fields()
        seen["prefix"] = expand.prefix_check.isChecked()
        seen["title"] = expand.windowTitle()
        _shot(expand, "expand_dialog_record")
        QTest.mouseClick(expand.ok_button, Qt.MouseButton.LeftButton)

    QTimer.singleShot(50, drive)
    _click_header_expand(dialog, "address")
    qapp.processEvents()
    assert seen == {"fields": ["city", "zip"], "prefix": True, "title": "Expand address"}
    assert dialog._steps == [{
        "op": "expand_record_column", "column": "address", "fields": ["city", "zip"],
        "new_names": ["address.city", "address.zip"],
    }]
    assert dialog._preview_candidate.headers == ["id", "name", "address.city", "address.zip"]
    assert [row["address.city"] for row in dialog._preview_candidate.rows] == [f"City{i + 1}" for i in range(6)]
    assert [row["address.zip"] for row in dialog._preview_candidate.rows] == [1000 + i for i in range(6)]
    qapp.processEvents()
    _shot(dialog, "editor_record_after")
    dialog.deleteLater()


def test_expand_a_table_and_a_list_through_the_dialog(qapp, tmp_path):
    from PySide6.QtCore import QTimer, Qt
    from PySide6.QtTest import QTest

    from analytics_studio.local_table_dialogs import TransformDataDialog

    xml = "<orders>" + "".join(
        f'<order id="{i + 1}"><customer>c{i + 1}</customer><item>a{i + 1}</item><item>b{i + 1}</item></order>' for i in range(3)
    ) + "</orders>"
    dialog = TransformDataDialog(parse_file(_write(tmp_path, "o.xml", xml)))
    dialog.show()
    qapp.processEvents()
    model = dialog.preview.model()
    assert model.data(model.index(0, 1), Qt.ItemDataRole.DisplayRole) == "Table"
    # untick the prefix: the new column keeps its own name
    def drive():
        expand = dialog.expand_dialog
        assert expand._checked_fields() == ["Element:Text"]
        expand.prefix_check.setChecked(False)
        _shot(expand, "expand_dialog_table")
        QTest.mouseClick(expand.ok_button, Qt.MouseButton.LeftButton)

    QTimer.singleShot(50, drive)
    _click_header_expand(dialog, "item")
    assert dialog._steps[-1] == {
        "op": "expand_table_column", "column": "item", "fields": ["Element:Text"], "new_names": ["Element:Text"],
    }
    assert len(dialog._preview_candidate.rows) == 6
    dialog.deleteLater()

    path = _write(tmp_path, "l.json", json.dumps([{"id": 1, "tags": ["a", "b"]}, {"id": 2, "tags": ["c"]}]))
    dialog = TransformDataDialog(parse_file(path))
    dialog.show()
    qapp.processEvents()

    def drive_list():
        expand = dialog.expand_dialog
        assert expand.rows_radio.isChecked() and not expand.delimiter_edit.isEnabled()
        expand.values_radio.setChecked(True)
        expand.delimiter_edit.setText(";")
        _shot(expand, "expand_dialog_list")
        QTest.mouseClick(expand.ok_button, Qt.MouseButton.LeftButton)

    QTimer.singleShot(50, drive_list)
    _click_header_expand(dialog, "tags")
    assert dialog._steps[-1] == {"op": "extract_list_values", "column": "tags", "delimiter": ";"}
    assert [(row["id"], row["tags"]) for row in dialog._preview_candidate.rows] == [(1, "a;b"), (2, "c")]
    dialog.deleteLater()


def test_close_and_apply_save_reopen_replays_the_expand_step(qapp, tmp_path):
    from analytics_studio.local_table_dialogs import TransformDataDialog

    source = _write(tmp_path, "c16.json", json.dumps(
        [{"id": i + 1, "address": {"city": f"City{i + 1}", "zip": 1000 + i}} for i in range(3)]
    ))
    controller = _controller(qapp, tmp_path)
    raw = parse_file(source)
    assert controller._commit_import(source, raw)
    source_id = controller.activeTableId
    dialog = TransformDataDialog(raw)
    assert dialog._insert_step_after_selection({
        "op": "expand_record_column", "column": "address", "fields": ["city", "zip"],
        "new_names": ["address.city", "address.zip"],
    })
    dialog._accept_candidate()
    assert controller._commit_transform_steps(source_id, dialog.steps, dialog.candidate, previewed_source=raw)
    dialog.deleteLater()
    assert controller._rows == [
        {"id": i + 1, "address.city": f"City{i + 1}", "address.zip": 1000 + i} for i in range(3)
    ]
    project = tmp_path / "p.npa"
    assert controller._save_to(project)
    # the source changes on disk: the reopened project recomputes the values from the source
    source.write_text(json.dumps([{"id": 9, "address": {"city": "Z", "zip": 7}}]), encoding="utf-8")
    reopened = _controller(qapp, tmp_path, "reopened.ini")
    assert reopened.open_project_path(project)
    assert reopened._rows == [{"id": 9, "address.city": "Z", "address.zip": 7}]


def test_load_with_a_nested_column_left_shows_text_placeholder_and_hint(qapp, tmp_path):
    source = _write(tmp_path, "c16.json", json.dumps(
        [{"id": i + 1, "address": {"city": f"City{i + 1}"}, "tags": ["a"]} for i in range(3)]
    ))
    controller = _controller(qapp, tmp_path)
    assert controller._commit_import(source, parse_file(source))
    assert controller._rows == [{"id": i + 1, "address": "[Record]", "tags": "[List]"} for i in range(3)]
    assert "Columns address and tags hold nested values; expand them in Transform Data." in controller.statusMessage
    project = tmp_path / "n.npa"
    assert controller._save_to(project)
    reopened = _controller(qapp, tmp_path, "r2.ini")
    assert reopened.open_project_path(project)
    assert reopened._rows == [{"id": i + 1, "address": "[Record]", "tags": "[List]"} for i in range(3)]


def test_step_names_follow_power_bi(qapp):
    from analytics_studio.power_query_step_names import power_bi_step_name

    assert power_bi_step_name({"op": "expand_record_column", "column": "address"}) == "Expanded address"
    assert power_bi_step_name({"op": "extract_list_values", "column": "tags"}) == "Extracted Values"


def test_projects_saved_before_ux6_3_open_with_the_same_rows_and_types(qapp, tmp_path):
    """Fixtures written by the build before UX6.3 (format 95): a flat JSON and a flat XML source, opened unchanged."""
    import shutil

    fixture = Path(__file__).parent / "fixtures" / "ux6_3_old_project"
    for item in fixture.iterdir():
        shutil.copy(item, tmp_path / item.name)
    controller = _controller(qapp, tmp_path)
    assert controller.open_project_path(tmp_path / "flat.json.npa")
    assert controller._rows == [
        {"id": i + 1, "name": f"cust{i + 1}", "amount": Decimal(str((i + 1) * 2.5)), "active": i % 2 == 0} for i in range(5)
    ]
    table = controller._project["model"]["tables"][0]
    assert table["column_types"] == {"id": "whole_number", "name": "text", "amount": "decimal_number", "active": "boolean"}
    assert controller._project["format_version"] == 95 or controller._project["format_version"] > 95
    controller = _controller(qapp, tmp_path, "x.ini")
    assert controller.open_project_path(tmp_path / "flat.xml.npa")
    assert controller._rows == [{"name": f"n{i + 1}", "qty": str(i + 1)} for i in range(4)]
    assert controller._project["model"]["tables"][0]["column_types"] == {"name": "text", "qty": "whole_number"}


def test_nested_hint_wording_and_it_shows_after_close_and_apply(qapp, tmp_path):
    from analytics_studio.local_table_dialogs import TransformDataDialog

    source = _write(tmp_path, "h.json", json.dumps(
        [{"id": i + 1, "address": {"city": "C"}, "phones": ["1"], "tags": ["t"]} for i in range(2)]
    ))
    controller = _controller(qapp, tmp_path)
    raw = parse_file(source)
    assert controller._commit_import(source, raw)
    assert "Columns address, phones and tags hold nested values; expand them in Transform Data." in controller.statusMessage
    source_id = controller.activeTableId
    dialog = TransformDataDialog(raw)
    assert dialog._insert_step_after_selection({
        "op": "expand_list_to_rows", "column": "phones",
    })
    dialog._accept_candidate()
    assert controller._commit_transform_steps(source_id, dialog.steps, dialog.candidate, previewed_source=raw)
    dialog.deleteLater()
    assert "Columns address and tags hold nested values; expand them in Transform Data." in controller.statusMessage
